#!/usr/bin/env python3
"""Ledgerline HTTP service.

One local service carries two paid surfaces over the same read only store:
Entity Risk API and PI Reports. Every keyed route fails closed when no
valid private key store is live.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from ledgerline.core import DEFAULT_DB, FilingStore, render_report_html
    from ledgerline.keys import KeyStore
else:
    from .core import DEFAULT_DB, FilingStore, render_report_html
    from .keys import KeyStore

PLANS = {
    "entity_risk": [
        {"name": "Trial", "price_usd_monthly": 0, "daily_requests": 25, "note": "Trial keys expire on the date written into the private key store."},
        {"name": "Investigator", "price_usd_monthly": 99, "monthly_requests": 2000},
        {"name": "Agency Team", "price_usd_monthly": 499, "monthly_requests": 15000},
        {"name": "Enterprise", "price": "custom annual contract", "monthly_requests": "custom"},
    ],
    "pi_reports": [
        {"name": "Single Report", "price_usd_per_report": 39},
        {"name": "PI Desk", "price_usd_monthly": 149, "included_reports_monthly": 5, "additional_report_usd": 29},
        {"name": "PI Firm", "price_usd_monthly": 399, "included_reports_monthly": 15, "additional_report_usd": 24},
    ],
}

STORE = None
KEYS = None
SURFACE = "combined"


def scope_allows(info, state):
    scope = (info or {}).get("scope") or {"type": "all"}
    if scope.get("type") == "state":
        return bool(state) and scope.get("state") == state.upper()
    return True


def scope_error(info, state):
    return {
        "error": "state_outside_key_scope",
        "detail": "This key is scoped to one filing state and the request names another state.",
        "requested_state": state,
        "scope": (info or {}).get("scope"),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "Ledgerline/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def send_bytes(self, status, body, content_type, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "X-API-Key, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        for key, value in (extra or {}).items():
            self.send_header(key, str(value))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, value, extra=None):
        body = json.dumps(value, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, body, "application/json; charset=utf-8", extra)

    def do_OPTIONS(self):
        self.send_bytes(204, b"", "text/plain")

    def auth(self, product, consume=True):
        self._ledgerline_key = self.headers.get("X-API-Key")
        ok, status, info = KEYS.check(self._ledgerline_key, product, consume=consume)
        if not ok:
            self.send_json(status, info)
            return None
        return info

    def quota_headers(self, info):
        headers = {}
        usage = (info or {}).get("usage") or {}
        for kind, values in usage.items():
            prefix = "X-Ledgerline-" + kind.replace("_", "-").title()
            headers[prefix + "-Limit"] = values["limit"]
            headers[prefix + "-Used"] = values["used"]
            headers[prefix + "-Remaining"] = values["remaining"]
        return headers

    def surface_open(self, product):
        if SURFACE == "combined" or SURFACE == product:
            return True
        self.send_json(404, {"error": "surface_not_served_by_this_process", "surface": SURFACE})
        return False

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        params = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
        if path == "/health":
            return self.send_json(200, {
                "status": "ok" if KEYS.available else "closed",
                "service": "Ledgerline",
                "surface": SURFACE,
                "dataset": {
                    "records": STORE.total,
                    "states": STORE.states,
                    "records_by_state": STORE.records_by_state,
                    "store_built_at": STORE.built_at,
                    "access": "read only",
                },
                "key_store": KEYS.public_status(),
            })
        if path == "/":
            return self.send_json(200, {
                "service": "Ledgerline",
                "owner": "Second Desk",
                "products": {
                    "entity_risk": "Ledgerline Entity Risk API",
                    "pi_reports": "Ledgerline PI Reports",
                },
                "plans": PLANS,
                "auth": "X-API-Key header. Keyed routes fail closed when no valid private key store is live.",
                "entity_resolution": "Entities are keyed by filing state plus registration identity plus address of record. A shared name is never treated as the same company.",
                "coverage_states": STORE.states,
                "lawful_use": "Business due diligence and fraud investigation on public entity records only.",
            })
        if path.startswith("/v1/entities"):
            if not self.surface_open("entity_risk"):
                return
            info = self.auth("entity_risk")
            if info is None:
                return
            return self.handle_entities(path, params, info)
        if path == "/v1/reports/business":
            if not self.surface_open("pi_reports"):
                return
            info = self.auth("pi_reports", consume=False)
            if info is None:
                return
            return self.handle_report(params.get("name"), params.get("state"), params.get("format", "json"), info, params.get("charter_number"), params.get("address"))
        return self.send_json(404, {"error": "unknown_route", "path": path})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != "/v1/reports/business":
            return self.send_json(404, {"error": "unknown_route", "path": path})
        if not self.surface_open("pi_reports"):
            return
        info = self.auth("pi_reports", consume=False)
        if info is None:
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        content_type = self.headers.get("Content-Type") or ""
        try:
            if "application/json" in content_type:
                payload = json.loads(raw.decode("utf-8") or "{}")
            else:
                payload = {key: values[-1] for key, values in parse_qs(raw.decode("utf-8")).items()}
        except Exception:
            return self.send_json(400, {"error": "invalid_request_body"})
        return self.handle_report(payload.get("name"), payload.get("state"), payload.get("format", "json"), info, payload.get("charter_number"), payload.get("address"))

    def handle_entities(self, path, params, info):
        parts = [unquote(part) for part in path.split("/") if part]
        headers = self.quota_headers(info)
        if parts == ["v1", "entities", "search"]:
            state = params.get("state")
            if state and not scope_allows(info, state):
                return self.send_json(403, scope_error(info, state), headers)
            if not state:
                scope = info.get("scope") or {}
                if scope.get("type") == "state":
                    state = scope.get("state")
            try:
                limit = max(1, min(100, int(params.get("limit", 25))))
                offset = max(0, int(params.get("offset", 0)))
            except ValueError:
                return self.send_json(400, {"error": "invalid_pagination"}, headers)
            count, results = STORE.search(params.get("q", ""), state=state, limit=limit, offset=offset)
            coverage_states = [state.upper()] if state else STORE.states
            if count:
                match_status = "matched_distinct_entities"
                result_statement = "Each result is a separate distinct entity keyed by filing state, registration identity, and address of record. Results that share a name were not merged."
            else:
                match_status = "no_match"
                result_statement = "No match in the states covered: " + ", ".join(coverage_states) + ". This says only that the local store holds no matching record in that coverage. It does not prove that no such company exists elsewhere or under another filed name."
            return self.send_json(200, {
                "product": "Ledgerline Entity Risk API",
                "count": count,
                "limit": limit,
                "offset": offset,
                "match_status": match_status,
                "result_statement": result_statement,
                "coverage_states": coverage_states,
                "entity_resolution": {
                    "rule": "Filing state plus registration identity plus address of record. A shared name alone is not identity.",
                    "distinct_result_count_on_this_page": len({item.get("record_id") for item in results}),
                    "results_merged_by_name": False,
                },
                "results": results,
                "key": {"tier": info.get("tier"), "scope": info.get("scope")},
            }, headers)
        if len(parts) >= 4 and parts[:2] == ["v1", "entities"]:
            state, charter = parts[2].upper(), parts[3]
            if not scope_allows(info, state):
                return self.send_json(403, scope_error(info, state), headers)
            records = STORE.get_entity(state, charter)
            if not records:
                return self.send_json(404, {
                    "error": "entity_not_found",
                    "match_status": "no_match",
                    "result_statement": f"No match for registration identity {charter} in {state}, one of the states covered by the local store. No other same name record was substituted.",
                    "coverage_states": STORE.states,
                    "requested_entity_key": f"{state}:{charter}",
                    "state": state,
                    "charter_number": charter,
                }, headers)
            entity = records[0]
            if len(parts) == 4:
                return self.send_json(200, {"product": "Ledgerline Entity Risk API", "entity": entity, "entity_resolution": entity.get("entity_identity")}, headers)
            if len(parts) == 5 and parts[4] == "network":
                return self.send_json(200, {"product": "Ledgerline Entity Risk API", "network": STORE.network(entity)}, headers)
            if len(parts) == 5 and parts[4] == "risk-signals":
                return self.send_json(200, {"product": "Ledgerline Entity Risk API", "risk_signals": STORE.risk_signals(entity)}, headers)
        return self.send_json(404, {"error": "unknown_route", "path": path}, headers)

    def handle_report(self, name, state, output_format, info, charter_number=None, address=None):
        headers = self.quota_headers(info)
        if not name or not state:
            return self.send_json(400, {"error": "name_and_state_required", "detail": "Send a company name and a filing state."}, headers)
        state = state.upper()
        if not scope_allows(info, state):
            return self.send_json(403, scope_error(info, state), headers)
        count, results = STORE.search(name, state=state, limit=100, offset=0)
        if not results:
            return self.send_json(404, {
                "error": "entity_not_found",
                "match_status": "no_match",
                "result_statement": f"No match for that company name in {state}. The report search covered these states in the local store: " + ", ".join(STORE.states) + ". No record was substituted and no affiliation was guessed.",
                "coverage_states": STORE.states,
                "name": name,
                "state": state,
            }, headers)
        wanted = " ".join(str(name).upper().split())
        exact = [item for item in results if " ".join(str(item.get("name_as_filed") or item.get("name") or "").upper().split()) == wanted]
        candidates = exact if exact else results
        if charter_number:
            candidates = [item for item in candidates if str(item.get("charter_number")) == str(charter_number)]
        if address:
            wanted_address = " ".join(str(address).upper().split())
            candidates = [item for item in candidates if " ".join(str((item.get("business_address_of_record") or {}).get("address") or "").upper().split()) == wanted_address]
        if not candidates:
            return self.send_json(404, {
                "error": "entity_not_found_for_selector",
                "match_status": "no_match",
                "result_statement": "The name matched records in the covered state, but none matched the registration identity or address selector sent with the request. No different entity was substituted.",
                "coverage_states": STORE.states,
                "name": name,
                "state": state,
                "charter_number": charter_number,
                "address": address,
            }, headers)
        if len(candidates) > 1:
            return self.send_json(409, {
                "error": "ambiguous_entity_match",
                "match_status": "multiple_distinct_entities",
                "result_statement": "The name and state match more than one distinct registration. Ledgerline will not merge them or pick one silently. Send charter_number or the address of record to select the exact entity.",
                "coverage_states": STORE.states,
                "candidates": candidates,
                "candidate_count": len(candidates),
            }, headers)
        entity = candidates[0]
        report = STORE.build_report(entity)
        report["match"] = {
            "query_name": name,
            "query_state": state,
            "search_count": count,
            "exact_name_match": bool(exact),
            "selected_record_id": entity["record_id"],
            "selection_basis": "unique distinct entity after applying the name, state, and any registration identity or address selector sent",
            "same_name_records_merged": False,
        }
        ok, status, commit_info = KEYS.commit(getattr(self, "_ledgerline_key", None), "pi_reports")
        if not ok:
            return self.send_json(status, commit_info, headers)
        headers = self.quota_headers(commit_info)
        report["billing"] = {
            "report_unit_consumed": True,
            "tier": commit_info.get("tier"),
            "usage": commit_info.get("usage"),
            "note": "One report unit is consumed only when a report is delivered. No match and ambiguous match responses do not consume a report unit.",
        }
        if str(output_format).lower() == "html":
            return self.send_bytes(200, render_report_html(report).encode("utf-8"), "text/html; charset=utf-8", headers)
        return self.send_json(200, report, headers)


def build_server(host, port, db_path, surface="combined", key_store=None):
    global STORE, KEYS, SURFACE
    STORE = FilingStore(db_path)
    KEYS = key_store or KeyStore.load()
    SURFACE = surface
    print(f"key_source={KEYS.source} valid_keys={len(KEYS.keys)} rejected_keys={KEYS.rejected_count}", flush=True)
    if not KEYS.available:
        print("keyed routes are closed until a valid private key store is live", flush=True)
    return ThreadingHTTPServer((host, port), Handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ledgerline investigator products")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8793")))
    parser.add_argument("--db", default=os.environ.get("LEDGERLINE_DB", str(DEFAULT_DB)))
    parser.add_argument("--surface", choices=["combined", "entity_risk", "pi_reports"], default="combined")
    args = parser.parse_args(argv)
    server = build_server(args.host, args.port, args.db, args.surface)
    print(f"Ledgerline {args.surface} listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
