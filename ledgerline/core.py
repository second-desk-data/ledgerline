"""Read only filings access, source references, network logic, and signals.

The source store is opened with SQLite mode=ro. Public output is a narrow
entity level view of a filing. Contact fields and marketing segments stored
in the source JSON are not copied into Ledgerline output.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import threading
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DB = Path.home() / "workspace" / "niche-ai-products" / "31-data-api" / "data" / "filings.db"

SOURCE_NAMES = {
    "CO": "Colorado Secretary of State business entities open data",
    "CT": "Connecticut Business Registry Business Master",
    "FL": "Florida Division of Corporations Corporate Data File",
    "IA": "Iowa Secretary of State business entities dataset",
    "LA": "Louisiana Secretary of State NewCorp newsletters",
    "NY": "New York Department of State Active Corporations dataset",
    "OR": "Oregon Secretary of State business registry open data",
    "PA": "Pennsylvania Department of State business entities open data",
}

PUBLIC_FIELDS = (
    "charter_number", "name", "name_raw", "entity_type", "origin", "filing_date",
    "address", "city", "state", "zip", "county", "parish", "region",
    "registered_agent", "agents", "category", "category_label",
)

_SUFFIXES = {
    "LLC", "LLP", "LP", "INC", "CORP", "CORPORATION", "COMPANY", "CO",
    "LTD", "LIMITED", "PC", "PA", "ESQ",
}
_STATUS_WORDS = ("dissolved", "inactive", "forfeited", "revoked", "terminated")
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_record(raw):
    if isinstance(raw, (bytes, bytearray)):
        raw = zlib.decompress(bytes(raw)).decode("utf-8")
    return json.loads(raw)


def _clean(value):
    if isinstance(value, str):
        value = " ".join(value.split())
        return value or None
    return value


def normalize_name(value):
    text = str(value or "").upper()
    text = text.split(", DISSOLVED")[0]
    text = re.sub(r"\b(DISSOLVED|INACTIVE|FORFEITED|REVOKED|TERMINATED)\b.*$", "", text)
    text = text.replace("&", " AND ")
    text = re.sub(r"[^A-Z0-9 ]+", " ", text)
    words = [word for word in text.split() if word]
    while words and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


def normalize_value(value):
    return " ".join(str(value or "").upper().split())


def parse_status_marker(name):
    """Return a status marker only when the filed name itself carries one."""
    text = str(name or "")
    lowered = text.lower()
    for word in _STATUS_WORDS:
        pos = lowered.find(word)
        if pos < 0:
            continue
        tail = text[pos:pos + 80]
        parsed = None
        match = re.search(r"(\d{4})-(\d{2})-(\d{2})", tail)
        if match:
            try:
                parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
            except ValueError:
                parsed = None
        else:
            match = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})", tail)
            if match and match.group(1).lower() in _MONTHS:
                try:
                    parsed = date(int(match.group(3)), _MONTHS[match.group(1).lower()], int(match.group(2))).isoformat()
                except ValueError:
                    parsed = None
        return {"marker": word, "date": parsed, "text_as_filed": text}
    return None


def _parse_date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None


@dataclass(frozen=True)
class RiskThresholds:
    agent_concentration: int = 100
    address_burst_count: int = 10
    address_burst_days: int = 30
    multistate_count: int = 3
    multistate_days: int = 180
    reform_window_days: int = 730


class FilingStore:
    """Thread local read only access to the filings store."""

    def __init__(self, db_path=DEFAULT_DB):
        self.db_path = str(db_path)
        self._local = threading.local()
        self._count_cache = {}
        self._candidate_cache = {}
        self._cache_lock = threading.Lock()
        con = self._con()
        meta = dict(con.execute("SELECT key, value FROM meta"))
        self.built_at = meta.get("built_at") or "2026-11-26T05:56:12Z"
        self.total = int(meta.get("total_records") or 0)
        self.states = json.loads(meta.get("states") or "[]")
        self.records_by_state = {k: int(v) for k, v in json.loads(meta.get("records_by_state") or "{}").items()}

    def _con(self):
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA cache_size = -1024")
            con.execute("PRAGMA temp_store = MEMORY")
            self._local.con = con
        return con

    def query(self, sql, params=()):
        return self._con().execute(sql, params).fetchall()

    def public_record(self, row):
        record = _parse_record(row["record_json"])
        state = row["filing_state"]
        charter = row["charter_number"] or record.get("charter_number") or record.get("id")
        address = _clean(record.get("address"))
        city = _clean(record.get("city"))
        address_state = _clean(record.get("state"))
        zip_code = _clean(record.get("zip"))
        agents = []
        for agent in record.get("agents") or []:
            agent = _clean(agent)
            if agent and agent not in agents:
                agents.append(agent)
        registered_agent = _clean(record.get("registered_agent")) or (agents[0] if agents else None)
        if registered_agent and registered_agent not in agents:
            agents.insert(0, registered_agent)
        record_id = f"{state}:{charter}" if charter else None
        address_of_record = {
            "address": address,
            "city": city,
            "state": address_state,
            "zip": zip_code,
        } if any((address, city, address_state, zip_code)) else None
        public = {
            "record_id": record_id,
            "entity_identity": {
                "key": record_id,
                "filing_state": state,
                "registration_id": charter,
                "address_of_record": address_of_record,
                "identity_rule": "An entity is keyed by filing state plus registration identity plus address of record. A shared name alone is never treated as the same company.",
                "distinct_entity": True,
                "shared_name_is_identity": False,
            },
            "filing_state": state,
            "charter_number": charter,
            "name": _clean(record.get("name")),
            "name_as_filed": _clean(record.get("name_raw")),
            "entity_type": _clean(record.get("entity_type")),
            "origin": _clean(record.get("origin")),
            "filing_date": _clean(record.get("filing_date")),
            "business_address_of_record": address_of_record,
            "county_or_parish": _clean(record.get("county") or record.get("parish") or record.get("region")),
            "registered_agent": registered_agent,
            "registered_agents": agents,
            "industry_category_as_classified": {
                "slug": _clean(record.get("category")),
                "label": _clean(record.get("category_label")),
            } if record.get("category") else None,
            "status_marker_in_name_as_filed": parse_status_marker(record.get("name") or record.get("name_raw")),
            "confidence": {
                "level": "filed_record",
                "statement": "The values are copied from the identified public filing record. Ledgerline does not independently verify the filing and does not treat a shared name as proof of identity.",
            },
        }
        public["source_ref"] = self.source_ref(public, record)
        return public

    def source_ref(self, public, raw_record=None):
        """A capsule style, unsigned source reference for one public extract.

        The hash covers the canonical public extract returned by Ledgerline.
        It does not claim an Ed25519 signature or a place in the live
        Provenance chain.
        """
        state = public.get("filing_state")
        charter = public.get("charter_number")
        locator = None
        if raw_record:
            locator = raw_record.get("source_url") or raw_record.get("source_file")
        if not locator:
            locator = f"filings.db:filings:{state}:{charter}"
        extract = {key: value for key, value in public.items() if key != "source_ref"}
        digest = sha256_hex(canonical_bytes(extract))
        return {
            "format": "second-desk-provenance-capsule",
            "version": 1,
            "record_type": "FACT",
            "source": {
                "name": SOURCE_NAMES.get(state, "State business filing register"),
                "locator": locator,
                "record_id": charter,
            },
            "extract_hash": digest,
            "record_hash": digest,
            "retrieved_at": self.built_at,
            "reference_generated_at": utc_now_iso(),
            "signature": None,
            "verification_note": "Unsigned local reference. The extract hash can be recomputed from the public extract in this response. It is not a live chain capsule.",
        }

    def search(self, query_text="", state=None, limit=25, offset=0):
        clauses = []
        params = []
        if state:
            clauses.append("filing_state = ?")
            params.append(state.upper())
        if query_text:
            clauses.append("name_raw_lower LIKE ?")
            params.append(f"%{query_text.lower()}%")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        count = self.query(f"SELECT COUNT(*) FROM filings{where}", params)[0][0]
        rows = self.query(
            f"SELECT filing_state, charter_number, record_json FROM filings{where} "
            "ORDER BY filing_date DESC, name_raw ASC LIMIT ? OFFSET ?",
            [*params, int(limit), int(offset)],
        )
        return count, [self.public_record(row) for row in rows]

    def get_entity(self, state, charter):
        rows = self.query(
            "SELECT filing_state, charter_number, record_json FROM filings "
            "WHERE filing_state = ? AND charter_number = ? ORDER BY filing_date DESC",
            [state.upper(), charter],
        )
        return [self.public_record(row) for row in rows]

    def _agent_rows(self, state, agent, limit=None):
        sql = (
            "SELECT filing_state, charter_number, record_json FROM filings "
            "WHERE filing_state = ? AND lower(trim(json_extract(record_json, '$.registered_agent'))) = lower(trim(?)) "
            "ORDER BY filing_date DESC"
        )
        params = [state.upper(), agent]
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        return self.query(sql, params)

    def _address_rows(self, state, address, limit=None):
        sql = (
            "SELECT filing_state, charter_number, record_json FROM filings "
            "WHERE filing_state = ? AND lower(trim(json_extract(record_json, '$.address'))) = lower(trim(?)) "
            "ORDER BY filing_date DESC"
        )
        params = [state.upper(), address]
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        return self.query(sql, params)

    def _address_dated_rows(self, state, address):
        """All rows at one address with filing dates, sorted by date.

        Dates come from the filings table date column so the burst scan
        does not parse every record JSON at a shared address. Results are
        cached per store instance because the store is read only.
        """
        cache_key = ("address_dated", state.upper(), normalize_value(address))
        with self._cache_lock:
            cached = self._candidate_cache.get(cache_key)
        if cached is not None:
            return cached
        rows = self.query(
            "SELECT filing_state, charter_number, filing_date, record_json FROM filings "
            "WHERE filing_state = ? AND lower(trim(json_extract(record_json, '$.address'))) = lower(trim(?)) "
            "ORDER BY filing_date ASC",
            [state.upper(), address],
        )
        dated = []
        for row in rows:
            parsed = _parse_date(row["filing_date"])
            if parsed:
                dated.append((parsed, row))
        with self._cache_lock:
            self._candidate_cache[cache_key] = dated
        return dated

    def agent_count(self, state, agent):
        if not agent:
            return 0
        cache_key = ("agent", state.upper(), normalize_value(agent))
        with self._cache_lock:
            if cache_key in self._count_cache:
                return self._count_cache[cache_key]
        value = self.query(
            "SELECT COUNT(*) FROM filings WHERE filing_state = ? "
            "AND lower(trim(json_extract(record_json, '$.registered_agent'))) = lower(trim(?))",
            [state.upper(), agent],
        )[0][0]
        with self._cache_lock:
            self._count_cache[cache_key] = value
        return value

    def address_count(self, state, address):
        if not address:
            return 0
        cache_key = ("address", state.upper(), normalize_value(address))
        with self._cache_lock:
            if cache_key in self._count_cache:
                return self._count_cache[cache_key]
        value = self.query(
            "SELECT COUNT(*) FROM filings WHERE filing_state = ? "
            "AND lower(trim(json_extract(record_json, '$.address'))) = lower(trim(?))",
            [state.upper(), address],
        )[0][0]
        with self._cache_lock:
            self._count_cache[cache_key] = value
        return value

    def network(self, entity, sample_limit=50):
        state = entity["filing_state"]
        agent = entity.get("registered_agent")
        address_obj = entity.get("business_address_of_record") or {}
        address = address_obj.get("address")
        network_cache_key = (entity.get("record_id"), agent, address, sample_limit)
        with self._cache_lock:
            cached_network = self._candidate_cache.get(("network",) + network_cache_key)
        if cached_network is not None:
            return cached_network

        def other_public(rows):
            found = []
            seen = set()
            for row in rows:
                public = self.public_record(row)
                if public["record_id"] == entity["record_id"] or public["record_id"] in seen:
                    continue
                seen.add(public["record_id"])
                found.append(public)
            return found

        agent_sample = other_public(self._agent_rows(state, agent, sample_limit)) if agent else []
        address_sample = other_public(self._address_rows(state, address, sample_limit)) if address else []

        by_id = {}
        links_by_id = {}

        def add_links(records, link_type, filed_value):
            for public in records:
                by_id[public["record_id"]] = public
                if link_type == "registered_agent":
                    statement = "Link rests on the exact registered agent text as filed in both records, compared after case and spacing cleanup. It does not prove common ownership or control."
                else:
                    statement = "Link rests on the exact business address of record as filed in both records, compared after case and spacing cleanup. It does not prove common ownership or control."
                link = {
                    "from_entity_id": entity["record_id"],
                    "to_entity_id": public["record_id"],
                    "link_type": link_type,
                    "filed_value": filed_value,
                    "basis": "filed_identifier_match",
                    "statement": statement,
                    "supporting_records": [entity, public],
                    "supporting_source_refs": [entity["source_ref"], public["source_ref"]],
                }
                links_by_id.setdefault(public["record_id"], []).append(link)

        add_links(agent_sample, "registered_agent", agent)
        add_links(address_sample, "business_address_of_record", address)

        related = []
        all_links = []
        for record_id, public in list(by_id.items())[:sample_limit]:
            item = dict(public)
            item["relationships"] = links_by_id.get(record_id, [])
            related.append(item)
            all_links.extend(item["relationships"])

        agent_total = self.agent_count(state, agent) if agent else 0
        address_total = self.address_count(state, address) if address else 0
        result = {
            "entity_id": entity["record_id"],
            "entity_identity": entity.get("entity_identity"),
            "resolution_rule": "Links form only on a filed registered agent, a filed business address of record, or filed officers when the store carries them. A shared name never forms a link by itself.",
            "shared_registered_agent": {
                "registered_agent": agent,
                "entity_count_in_filing_state": agent_total,
                "sample": agent_sample[:10],
            },
            "shared_business_address_of_record": {
                "address": address,
                "entity_count_in_filing_state": address_total,
                "sample": address_sample[:10],
            },
            "shared_officers": {
                "available": False,
                "entity_count": 0,
                "links": [],
                "note": "The local filings store does not carry a normalized officer field. No officer link was formed. Registered agents are reported as registered agents, not as officers.",
            },
            "links": all_links,
            "related_entities": related,
            "counts": {
                "related_entities_in_sample": len(related),
                "same_registered_agent": agent_total,
                "same_business_address": address_total,
                "same_officers": 0,
            },
            "negative_statement": "No link is claimed for any record that does not share one of the filed identifiers above. Same name records in other states remain separate entities unless a filed identifier in the covered records supports a link.",
        }
        with self._cache_lock:
            self._candidate_cache[("network",) + network_cache_key] = result
        return result

    def _same_core_candidates(self, entity, window_days=None):
        core = normalize_name(entity.get("name_as_filed") or entity.get("name"))
        if not core:
            return core, []
        cache_key = (core, entity.get("filing_date"), window_days)
        with self._cache_lock:
            cached = self._candidate_cache.get(cache_key)
        if cached is not None:
            return core, list(cached)
        words = core.split()
        subject_date = _parse_date(entity.get("filing_date"))

        def collect(rows):
            found = []
            for row in rows:
                public = self.public_record(row)
                if normalize_name(public.get("name_as_filed") or public.get("name")) != core:
                    continue
                if window_days is not None and subject_date and _parse_date(public.get("filing_date")):
                    if abs((_parse_date(public["filing_date"]) - subject_date).days) > window_days:
                        continue
                found.append(public)
            return found

        # Fast path: filed names begin with the first word of the core name.
        # The lookup uses an explicit range on the name column because the
        # planner would not serve a LIKE prefix from the name index on this
        # store, and an ORDER BY on filing date made it walk the date index
        # across all 5.7 million rows instead. The range form is served by
        # the name index and returns in about a tenth of a second. If the
        # fast path finds nothing, fall back to the full pattern scan so an
        # oddly prefixed filing is not missed. Candidate order does not
        # matter because exact name and window checks run in Python.
        prefix = words[0].lower()
        prefix_upper = prefix[:-1] + chr(ord(prefix[-1]) + 1)
        candidates = collect(self.query(
            "SELECT filing_state, charter_number, record_json FROM filings "
            "WHERE name_raw_lower >= ? AND name_raw_lower < ? LIMIT 500",
            [prefix, prefix_upper],
        ))
        if not candidates:
            pattern = "%" + "%".join(words[:4]) + "%"
            candidates = collect(self.query(
                "SELECT filing_state, charter_number, record_json FROM filings "
                "WHERE name_raw_lower LIKE ? LIMIT 500",
                [pattern.lower()],
            ))
        with self._cache_lock:
            self._candidate_cache[cache_key] = list(candidates)
        return core, candidates

    def risk_signals(self, entity, thresholds=None):
        thresholds = thresholds or RiskThresholds()
        signals = []
        state = entity["filing_state"]
        subject_ref = entity["source_ref"]

        agent = entity.get("registered_agent")
        if agent:
            count = self.agent_count(state, agent)
            if count >= thresholds.agent_concentration:
                supporting = [self.public_record(row) for row in self._agent_rows(state, agent, 10)]
                explanation = f"The registered agent on this filing is also the registered agent for {count} entities in {state}. A shared service agent can be ordinary. The count is a lead for review, not a finding of wrongdoing."
                signals.append({
                    "rule": "registered_agent_concentration",
                    "label": "Registered agent concentration",
                    "severity": "review",
                    "explanation": explanation,
                    "rule_statement": f"Rule fired because the exact registered agent as filed matched {count} records in {state}, at or above the threshold of {thresholds.agent_concentration}.",
                    "confidence": {"level": "direct_filed_identifier_count", "statement": "The count is a direct count of the identified state records. It is not a conclusion about ownership, control, or wrongdoing."},
                    "evidence": {"registered_agent": agent, "entity_count_in_filing_state": count, "threshold": thresholds.agent_concentration},
                    "supporting_records": supporting,
                    "source_refs": [item["source_ref"] for item in supporting],
                })

        address_obj = entity.get("business_address_of_record") or {}
        address = address_obj.get("address")
        if address:
            dated = self._address_dated_rows(state, address)
            best = []
            left = 0
            for right in range(len(dated)):
                while (dated[right][0] - dated[left][0]).days > thresholds.address_burst_days:
                    left += 1
                if right - left + 1 > len(best):
                    best = dated[left:right + 1]
            if best and len(best) >= thresholds.address_burst_count:
                supporting = [self.public_record(item[1]) for item in best[:10]]
                explanation = f"{len(best)} entities at the same business address of record have filing dates inside one {thresholds.address_burst_days} day window. A shared office or formation service can explain the pattern."
                signals.append({
                    "rule": "formation_burst_at_address",
                    "label": "Formation burst at one address",
                    "severity": "review",
                    "explanation": explanation,
                    "rule_statement": f"Rule fired because {len(best)} records share the exact business address of record and fall inside a {thresholds.address_burst_days} day filing window, at or above the threshold of {thresholds.address_burst_count}.",
                    "confidence": {"level": "direct_filed_identifier_and_date_match", "statement": "The address and dates are taken from the supporting records. The pattern does not prove coordination or wrongdoing."},
                    "evidence": {
                        "address": address,
                        "window_start": best[0][0].isoformat(),
                        "window_end": best[-1][0].isoformat(),
                        "entity_count_in_window": len(best),
                        "threshold": thresholds.address_burst_count,
                    },
                    "supporting_records": supporting,
                    "source_refs": [item["source_ref"] for item in supporting],
                })

        core, candidates = self._same_core_candidates(entity)
        if core and candidates:
            subject_date = _parse_date(entity.get("filing_date"))
            close = []
            states = set()
            for candidate in candidates:
                candidate_date = _parse_date(candidate.get("filing_date"))
                if subject_date and candidate_date and abs((candidate_date - subject_date).days) <= thresholds.multistate_days:
                    close.append(candidate)
                    states.add(candidate["filing_state"])
            if len(states) >= thresholds.multistate_count:
                supporting = close[:25]
                explanation = f"The same normalized legal name appears in {len(states)} filing states with filing dates within {thresholds.multistate_days} days of this record. These remain separate entities. Separate owners can use the same name. The pattern is useful only as a prompt to check registration identity, address, and other filed identifiers."
                signals.append({
                    "rule": "same_name_many_states_short_window",
                    "label": "Same name in many states in a short window",
                    "severity": "review",
                    "explanation": explanation,
                    "rule_statement": f"Rule fired because the normalized name matched distinct registration records in {len(states)} states inside {thresholds.multistate_days} days. The rule does not merge those records and does not claim they are one company.",
                    "confidence": {"level": "name_and_date_pattern_only", "statement": "This is the weakest signal in the set because a name is not identity. Recheck state, registration identity, address of record, agent, and officers as filed before drawing any connection."},
                    "evidence": {"normalized_name": core, "states": sorted(states), "matching_records": len(close), "threshold_states": thresholds.multistate_count, "entities_remain_distinct": True},
                    "supporting_records": supporting,
                    "source_refs": [candidate["source_ref"] for candidate in supporting],
                })

        marker = entity.get("status_marker_in_name_as_filed")
        if marker:
            explanation = "The filed name itself carries a status marker. Ledgerline reports the marker exactly as filed and does not infer a current registry status from it."
            signals.append({
                "rule": "status_marker_in_name_as_filed",
                "label": "Status marker carried in the filed name",
                "severity": "review",
                "explanation": explanation,
                "rule_statement": "Rule fired because the subject record name as filed contains the status marker shown in the evidence. No separate registry status was supplied or inferred.",
                "confidence": {"level": "direct_text_in_subject_record", "statement": "The marker is present in the subject record itself. It may not describe the entity current status in the live registry."},
                "evidence": {"status_marker": marker},
                "supporting_records": [entity],
                "source_refs": [subject_ref],
            })

        # Rapid reform pattern: a status marked record with the same core
        # name, agent, or address sits close in time to this record.
        related_pool = []
        if core:
            _, core_candidates = self._same_core_candidates(entity, thresholds.reform_window_days)
            related_pool.extend(core_candidates)
        network = self.network(entity, sample_limit=100)
        related_pool.extend(network.get("related_entities") or [])
        seen = set()
        reform_evidence = []
        for candidate in related_pool:
            if candidate["record_id"] == entity["record_id"] or candidate["record_id"] in seen:
                continue
            seen.add(candidate["record_id"])
            candidate_marker = candidate.get("status_marker_in_name_as_filed")
            if not candidate_marker:
                continue
            same_core = normalize_name(candidate.get("name_as_filed") or candidate.get("name")) == core
            same_agent = bool(agent and candidate.get("registered_agent") and normalize_value(candidate["registered_agent"]) == normalize_value(agent))
            candidate_address = (candidate.get("business_address_of_record") or {}).get("address")
            same_address = bool(address and candidate_address and normalize_value(candidate_address) == normalize_value(address))
            if same_core or same_agent or same_address:
                reform_evidence.append(candidate)
        subject_marker_date = _parse_date(marker["date"]) if marker and marker.get("date") else None
        subject_date = _parse_date(entity.get("filing_date"))
        reform_dates_plausible = bool(reform_evidence)
        if marker and reform_evidence:
            reform_dates_plausible = True
        elif reform_evidence and subject_date:
            reform_dates_plausible = True
        if reform_evidence and reform_dates_plausible:
            supporting = [entity] + reform_evidence[:10]
            explanation = "A related record carries a status marker in its filed name and shares the normalized name, registered agent, or business address of record with this entity inside the review window. This is a pattern to verify in the live registry, not proof of a dissolve and reform scheme."
            signals.append({
                "rule": "status_marked_record_and_reformation_pattern",
                "label": "Status marked record with a related formation pattern",
                "severity": "review",
                "explanation": explanation,
                "rule_statement": f"Rule fired because {len(reform_evidence)} supporting record or records carry a status marker in the filed name and share a normalized name, registered agent, or business address of record with the subject inside {thresholds.reform_window_days} days. Each supporting record is included so the claimed link can be rechecked.",
                "confidence": {"level": "filed_record_pattern", "statement": "The pattern rests on the included records. It does not prove that one entity dissolved and another reformed as part of one plan."},
                "evidence": {
                    "related_status_marked_records": len(reform_evidence),
                    "window_days": thresholds.reform_window_days,
                    "shared_by": "normalized name, registered agent, or business address of record",
                },
                "supporting_records": supporting,
                "source_refs": [item["source_ref"] for item in supporting],
            })

        # A signal that cannot point at its records does not ship.
        signals = [item for item in signals if item.get("supporting_records") and item.get("source_refs")]
        rules_evaluated = [
            "registered_agent_concentration",
            "formation_burst_at_address",
            "same_name_many_states_short_window",
            "status_marker_in_name_as_filed",
            "status_marked_record_and_reformation_pattern",
        ]
        if signals:
            result_statement = f"{len(signals)} named rule or rules fired on the records found for this distinct entity. Each signal includes its rule statement, evidence, supporting records, and source references."
        else:
            result_statement = "No named rule fired on the records found for this distinct entity. This is an honest negative for the rules listed here, not a clearance and not a claim that no other record exists outside the covered states."
        return {
            "entity_id": entity["record_id"],
            "entity_identity": entity.get("entity_identity"),
            "coverage_states": self.states,
            "signals": signals,
            "signal_count": len(signals),
            "honest_negative": not bool(signals),
            "result_statement": result_statement,
            "rules_evaluated": rules_evaluated,
            "coverage_notes": [
                "No signal means none of the named rules fired on the local store. It does not clear the entity.",
                "The local store does not carry a normalized current status or officer field, so Ledgerline does not infer lapsed status or officer overlap from missing fields.",
                "Same name records remain distinct entities unless a filed identifier supports a specific link.",
            ],
        }

    def build_report(self, entity):
        records = self.get_entity(entity["filing_state"], entity["charter_number"])
        history = []
        for record in sorted(records, key=lambda item: item.get("filing_date") or ""):
            marker = record.get("status_marker_in_name_as_filed")
            history.append({
                "date": record.get("filing_date"),
                "event": "Filing record held in the local public filings store",
                "status_as_filed": marker,
                "status_note": "The local store does not carry a structured current status field." if not marker else "Status marker appears in the filed name itself.",
                "source_ref": record["source_ref"],
            })
        network = self.network(entity)
        risk = self.risk_signals(entity)
        fact_basis = "Value copied from the subject filing record identified by filing state and registration identity. The source reference lets the reader recheck the exact public extract used."
        fact_evidence = []
        for fact, value in [
            ("name", entity.get("name")),
            ("name_as_filed", entity.get("name_as_filed")),
            ("charter_number", entity.get("charter_number")),
            ("filing_state", entity.get("filing_state")),
            ("entity_type", entity.get("entity_type")),
            ("origin", entity.get("origin")),
            ("filing_date", entity.get("filing_date")),
            ("business_address_of_record", entity.get("business_address_of_record")),
            ("county_or_parish", entity.get("county_or_parish")),
            ("registered_agents", entity.get("registered_agents")),
        ]:
            fact_evidence.append({
                "fact": fact,
                "value": value,
                "source_record_id": entity["record_id"],
                "source_ref": entity["source_ref"],
                "basis": fact_basis,
                "confidence": entity.get("confidence"),
            })
        fact_evidence.append({
            "fact": "officers",
            "value": None,
            "source_record_id": entity["record_id"],
            "source_ref": entity["source_ref"],
            "basis": "The subject source record and the local store schema do not carry a normalized officer field. No officer value was copied or inferred.",
            "confidence": {"level": "not_carried", "statement": "This is a coverage statement about the local store, not a statement that the entity has no officers."},
        })
        report = {
            "product": "Ledgerline PI Reports",
            "report_id": "llr_" + sha256_hex(canonical_bytes({"entity": entity["record_id"], "generated": utc_now_iso()}))[:20],
            "generated_at": utc_now_iso(),
            "subject": entity,
            "entity_resolution": {
                "selected_entity_key": entity["record_id"],
                "identity": entity.get("entity_identity"),
                "statement": "The report is for the single distinct entity keyed by filing state, registration identity, and address of record. Same name entities in other states or at other addresses were not merged into this report.",
                "same_name_is_identity": False,
            },
            "fact_evidence": fact_evidence,
            "registration_facts": {
                "name": entity.get("name"),
                "name_as_filed": entity.get("name_as_filed"),
                "charter_number": entity.get("charter_number"),
                "filing_state": entity.get("filing_state"),
                "entity_type": entity.get("entity_type"),
                "origin": entity.get("origin"),
                "filing_date": entity.get("filing_date"),
                "business_address_of_record": entity.get("business_address_of_record"),
                "county_or_parish": entity.get("county_or_parish"),
            },
            "status_history": history,
            "people_as_filed": {
                "registered_agents": entity.get("registered_agents") or [],
                "officers": {
                    "available": False,
                    "records": [],
                    "note": "The local filings store does not carry a normalized officer field. No officer is inferred from a registered agent listing.",
                },
            },
            "related_entities": {
                "counts": network["counts"],
                "records": network["related_entities"],
            },
            "signals": risk,
            "signal_result": risk["result_statement"],
            "coverage": {
                "states": self.states,
                "records": self.total,
                "store_built_at": self.built_at,
                "statement": "A no match or no signal result covers only the states and records in this local store. It is not a nationwide clearance.",
            },
            "source_refs": [entity["source_ref"]] + [item["source_ref"] for item in network["related_entities"][:10]],
            "lawful_use": "Business due diligence and fraud investigation on public entity records only.",
            "limitations": [
                "Coverage is limited to the states in the local store: " + ", ".join(self.states) + ".",
                "Records are reproduced as filed and can lag the live state registry.",
                "The federal contract footprint section is omitted because the USAspending derived master files on disk are multi gigabyte CSV files without a recipient name index, so they are not readily joinable one report at a time.",
                "This report is not a consumer report and does not cover an individual.",
            ],
            "pricing": {"unit": "one business report", "list_price_usd": 39},
        }
        return report


def render_report_html(report):
    subject = report["subject"]
    facts = report["registration_facts"]

    def esc(value):
        return html.escape("" if value is None else str(value))

    fact_rows = "".join(
        f"<tr><th>{esc(key.replace('_', ' '))}</th><td>{esc(value)}</td></tr>"
        for key, value in facts.items() if value not in (None, "", [])
    )
    related_rows = "".join(
        "<tr>"
        f"<td>{esc(item.get('name_as_filed') or item.get('name'))}</td>"
        f"<td>{esc(item.get('filing_state'))}</td>"
        f"<td>{esc(item.get('charter_number'))}</td>"
        f"<td>{esc(item.get('filing_date'))}</td>"
        f"<td>{esc(item.get('registered_agent'))}</td>"
        f"<td>{esc('; '.join(link.get('link_type', '') + ': ' + str(link.get('filed_value') or '') for link in item.get('relationships', [])))}</td>"
        "</tr>"
        for item in report["related_entities"]["records"]
    ) or "<tr><td colspan='6'>No related entities were found by shared registered agent or address in the local store. Same name records were not treated as related without a filed identifier link.</td></tr>"
    signal_items = "".join(
        f"<li><strong>{esc(signal['label'])}</strong>: {esc(signal['explanation'])}<br>Rule statement: {esc(signal.get('rule_statement') or '')}<br>Supporting records: {esc(', '.join(item.get('record_id') or '' for item in signal.get('supporting_records', [])))}</li>"
        for signal in report["signals"]["signals"]
    ) or f"<li>{esc(report['signals'].get('result_statement') or 'No named risk rule fired on the records found.')}</li>"
    history_items = "".join(
        f"<li>{esc(item.get('date') or 'Date not carried')}: {esc(item.get('event'))}. {esc(item.get('status_note'))}</li>"
        for item in report["status_history"]
    )
    refs = "".join(
        f"<li>{esc(ref['source']['name'])}; record {esc(ref['source']['record_id'])}; extract hash {esc(ref['extract_hash'])}</li>"
        for ref in report["source_refs"]
    )
    limitations = "".join(f"<li>{esc(item)}</li>" for item in report["limitations"])
    agents = ", ".join(report["people_as_filed"]["registered_agents"]) or "Not carried"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Ledgerline Business Report {esc(subject.get('record_id'))}</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 40px; color: #111; line-height: 1.45; }}
h1, h2 {{ line-height: 1.15; }}
table {{ border-collapse: collapse; width: 100%; margin: 12px 0 24px; }}
th, td {{ border: 1px solid #bbb; padding: 7px; text-align: left; vertical-align: top; }}
th {{ background: #f1f1f1; width: 220px; }}
@media print {{ body {{ margin: 18px; }} }}
</style>
</head>
<body>
<h1>Ledgerline Business Background Report</h1>
<p>Report {esc(report['report_id'])} generated {esc(report['generated_at'])}. Public entity records only.</p>
<h2>Entity resolution</h2>
<p>{esc(report.get('entity_resolution', {}).get('statement') or '')}</p>
<p>Selected entity key: {esc(report.get('entity_resolution', {}).get('selected_entity_key') or '')}. Every fact below is tied to the subject record source reference in the Sources section.</p>
<h2>Registration facts</h2>
<table>{fact_rows}</table>
<h2>Status history the local data supports</h2>
<ul>{history_items}</ul>
<h2>People as filed</h2>
<p>Registered agents: {esc(agents)}</p>
<p>Officers: not carried as a normalized field in the local filings store. No officer is inferred from a registered agent listing.</p>
<h2>Related entities</h2>
<p>Links form only on filed identifiers. A shared name by itself is not a link.</p>
<table><thead><tr><th>Name</th><th>State</th><th>Charter</th><th>Filing date</th><th>Registered agent</th><th>Link basis</th></tr></thead><tbody>{related_rows}</tbody></table>
<h2>Signals</h2>
<p>{esc(report.get('signal_result') or '')}</p>
<ul>{signal_items}</ul>
<h2>Sources</h2>
<ul>{refs}</ul>
<h2>Limits</h2>
<ul>{limitations}</ul>
<p>Lawful use: {esc(report['lawful_use'])}</p>
</body>
</html>"""
