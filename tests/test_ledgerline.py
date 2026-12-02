import json
import os
import sqlite3
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ledgerline.core import DEFAULT_DB, FilingStore
from ledgerline.keys import KeyStore
from ledgerline import server as server_module

VALID = "ll_live_1234567890abcdef"
STATE_KEY = "ll_live_statekey12345678"
PI_KEY = "ll_live_pireports1234567"


def record(state, charter, name, date_value, agent, address, city="City"):
    return {
        "id": charter,
        "filing_state": state,
        "charter_number": charter,
        "name": name,
        "name_raw": name.upper(),
        "entity_type": "LLC",
        "origin": "domestic",
        "filing_date": date_value,
        "address": address,
        "city": city,
        "state": state,
        "zip": "70000",
        "county": None,
        "parish": None,
        "region": None,
        "registered_agent": agent,
        "agents": [agent] if agent else [],
        "source_url": "https://example.com/public-register",
        "category": "other-unclassified",
        "category_label": "Other / Unclassified",
    }


def create_fixture_db(path):
    rows = []
    rows.append(record("LA", "S1", "Signal Target LLC", "2025-01-10", "Busy Agent", "100 Main St", "New Orleans"))
    for i in range(9):
        rows.append(record("LA", f"B{i}", f"Burst Company {i} LLC", f"2025-01-{11 + i:02d}", f"Burst Agent {i}", "100 Main St", "New Orleans"))
    rows.append(record("LA", "OLD1", "Signal Target LLC, Dissolved January 5, 2025", "2024-12-20", "Old Agent", "100 Main St", "New Orleans"))
    for i in range(99):
        rows.append(record("LA", f"A{i}", f"Busy Agent Client {i} LLC", "2020-01-01", "Busy Agent", f"{200 + i} Other St", "Baton Rouge"))
    rows.append(record("CO", "S2", "Signal Target LLC", "2025-02-01", "Colorado Agent", "200 Pine St", "Denver"))
    rows.append(record("FL", "S3", "Signal Target LLC", "2025-03-01", "Florida Agent", "300 Palm St", "Miami"))
    rows.append(record("LA", "S4", "Signal Target LLC", "2010-01-01", "Separate Louisiana Agent", "900 Separate St", "Shreveport"))
    rows.append(record("IA", "C1", "Quiet Corner LLC", "2018-01-01", "Quiet Agent", "1 Quiet Road", "Ames"))

    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE filings (
        filing_state TEXT NOT NULL, charter_number TEXT, city TEXT, city_lower TEXT,
        region TEXT, region_lower TEXT, parish TEXT, parish_lower TEXT,
        county TEXT, county_lower TEXT, category TEXT, entity_type TEXT,
        entity_type_lower TEXT, origin TEXT, filing_date TEXT, name_raw TEXT,
        name_lower TEXT, name_raw_lower TEXT, record_json TEXT NOT NULL
    )""")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    by_state = {}
    for item in rows:
        by_state[item["filing_state"]] = by_state.get(item["filing_state"], 0) + 1
        con.execute(
            "INSERT INTO filings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                item["filing_state"], item["charter_number"], item["city"], item["city"].lower(),
                None, None, None, None, None, None, item["category"], item["entity_type"],
                item["entity_type"].lower(), item["origin"], item["filing_date"], item["name_raw"],
                item["name"].lower(), item["name_raw"].lower(), json.dumps(item),
            ),
        )
    meta = {
        "built_at": "2026-11-26T05:56:12Z",
        "total_records": str(len(rows)),
        "states": json.dumps(sorted(by_state)),
        "records_by_state": json.dumps(by_state),
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    con.commit()
    con.close()
    return path


def key_cfg():
    return {"keys": [
        {"key": VALID, "plan": "Investigator", "products": ["entity_risk", "pi_reports"], "daily_limit": 100, "monthly_limit": 1000, "report_monthly_limit": 10, "scope": {"type": "all"}},
        {"key": STATE_KEY, "plan": "Investigator", "products": ["entity_risk"], "daily_limit": 100, "scope": {"type": "state", "state": "LA"}},
        {"key": PI_KEY, "plan": "PI Desk", "products": ["pi_reports"], "daily_limit": 100, "report_monthly_limit": 5, "scope": {"type": "all"}},
        {"key": "demo-free-key-0001", "plan": "Demo", "products": ["entity_risk"], "daily_limit": 100},
    ]}


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = create_fixture_db(str(Path(cls.tmp.name) / "fixture.db"))
        cls.store = FilingStore(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def entity(self, state, charter):
        return self.store.get_entity(state, charter)[0]

    def test_search_and_profile(self):
        count, results = self.store.search("Signal Target", state="LA", limit=10)
        self.assertGreaterEqual(count, 2)
        self.assertEqual(self.entity("LA", "S1")["name"], "Signal Target LLC")
        self.assertEqual(self.entity("LA", "S1")["source_ref"]["source"]["record_id"], "S1")
        self.assertEqual(len(self.entity("LA", "S1")["source_ref"]["extract_hash"]), 64)

    def test_network_counts_match_fixture_sql(self):
        entity = self.entity("LA", "S1")
        network = self.store.network(entity)
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)
        sql_count = con.execute(
            "SELECT COUNT(*) FROM filings WHERE filing_state='LA' AND lower(trim(json_extract(record_json, '$.registered_agent'))) = lower(trim('Busy Agent'))"
        ).fetchone()[0]
        self.assertEqual(sql_count, 100)
        self.assertEqual(network["counts"]["same_registered_agent"], sql_count)
        self.assertEqual(network["counts"]["same_business_address"], 11)
        self.assertFalse(network["shared_officers"]["available"])

    def test_same_name_entities_stay_separate_in_search_and_network(self):
        count, results = self.store.search("Signal Target LLC", limit=25)
        by_id = {item["record_id"]: item for item in results}
        self.assertIn("LA:S1", by_id)
        self.assertIn("CO:S2", by_id)
        self.assertIn("FL:S3", by_id)
        self.assertIn("LA:S4", by_id)
        self.assertEqual(by_id["LA:S1"]["entity_identity"]["key"], "LA:S1")
        self.assertEqual(by_id["CO:S2"]["entity_identity"]["key"], "CO:S2")
        self.assertFalse(by_id["CO:S2"]["entity_identity"]["shared_name_is_identity"])
        self.assertNotEqual(
            by_id["LA:S1"]["entity_identity"]["address_of_record"],
            by_id["LA:S4"]["entity_identity"]["address_of_record"],
        )

        colorado_network = self.store.network(self.entity("CO", "S2"))
        related_ids = {item["record_id"] for item in colorado_network["related_entities"]}
        self.assertNotIn("LA:S1", related_ids)
        self.assertNotIn("FL:S3", related_ids)
        self.assertNotIn("LA:S4", related_ids)
        self.assertEqual(colorado_network["links"], [])

        louisiana_network = self.store.network(self.entity("LA", "S1"))
        louisiana_related_ids = {item["record_id"] for item in louisiana_network["related_entities"]}
        self.assertNotIn("CO:S2", louisiana_related_ids)
        self.assertNotIn("FL:S3", louisiana_related_ids)
        self.assertNotIn("LA:S4", louisiana_related_ids)
        for link in louisiana_network["links"]:
            self.assertIn(link["link_type"], {"registered_agent", "business_address_of_record"})
            self.assertEqual(len(link["supporting_records"]), 2)
            self.assertEqual(len(link["supporting_source_refs"]), 2)

    def test_honest_negative_for_clean_control(self):
        clean = self.store.risk_signals(self.entity("IA", "C1"))
        self.assertTrue(clean["honest_negative"])
        self.assertIn("No named rule fired", clean["result_statement"])
        self.assertIn("IA", clean["coverage_states"])

    def test_all_risk_rules_fire_on_constructed_case(self):
        result = self.store.risk_signals(self.entity("LA", "S1"))
        rules = {item["rule"] for item in result["signals"]}
        self.assertIn("registered_agent_concentration", rules)
        self.assertIn("formation_burst_at_address", rules)
        self.assertIn("same_name_many_states_short_window", rules)
        self.assertIn("status_marked_record_and_reformation_pattern", rules)
        for item in result["signals"]:
            self.assertTrue(item["source_refs"])
            self.assertTrue(item["supporting_records"])
            self.assertTrue(item["explanation"])
            self.assertTrue(item["rule_statement"])
            self.assertEqual(len(item["source_refs"]), len(item["supporting_records"]))

    def test_status_marker_rule_and_clean_control(self):
        marked = self.store.risk_signals(self.entity("LA", "OLD1"))
        self.assertIn("status_marker_in_name_as_filed", {item["rule"] for item in marked["signals"]})
        clean = self.store.risk_signals(self.entity("IA", "C1"))
        self.assertEqual(clean["signals"], [])

    def test_report_shape_and_html(self):
        report = self.store.build_report(self.entity("LA", "S1"))
        self.assertEqual(report["subject"]["record_id"], "LA:S1")
        self.assertEqual(report["people_as_filed"]["registered_agents"], ["Busy Agent"])
        self.assertFalse(report["people_as_filed"]["officers"]["available"])
        self.assertFalse(report["entity_resolution"]["same_name_is_identity"])
        self.assertEqual(report["entity_resolution"]["selected_entity_key"], "LA:S1")
        self.assertTrue(report["fact_evidence"])
        self.assertTrue(all(item["source_ref"]["extract_hash"] for item in report["fact_evidence"]))
        self.assertNotIn("federal_contract_footprint", report)
        html = __import__("ledgerline.core", fromlist=["render_report_html"]).render_report_html(report)
        self.assertIn("Ledgerline Business Background Report", html)
        self.assertIn("Signal Target LLC", html)


class KeyTests(unittest.TestCase):
    def test_valid_unknown_demo_and_product_scope(self):
        store = KeyStore(key_cfg(), source="private-test-store")
        self.assertTrue(store.available)
        ok, status, info = store.check(VALID, "entity_risk")
        self.assertTrue(ok, info)
        ok, status, info = store.check("ll_live_unknown123456", "entity_risk")
        self.assertFalse(ok)
        self.assertEqual(status, 401)
        ok, status, info = store.check("demo-free-key-0001", "entity_risk")
        self.assertFalse(ok)
        self.assertEqual(info["error"], "demo_or_sample_key_refused")
        ok, status, info = store.check(PI_KEY, "entity_risk")
        self.assertFalse(ok)
        self.assertEqual(status, 403)

    def test_no_store_and_demo_only_store_fail_closed(self):
        empty = KeyStore.load(env={})
        ok, status, info = empty.check(VALID, "entity_risk")
        self.assertFalse(ok)
        self.assertEqual(status, 503)
        demo_only = KeyStore({"keys": [{"key": "demo-free-key-0001", "products": ["entity_risk"], "daily_limit": 5}]}, source="demo-only")
        self.assertFalse(demo_only.available)
        ok, status, info = demo_only.check("demo-free-key-0001", "entity_risk")
        self.assertFalse(ok)
        self.assertEqual(status, 503)

    def test_deferred_report_quota_consumes_only_on_commit(self):
        cfg = {"keys": [{"key": PI_KEY, "plan": "PI Desk", "products": ["pi_reports"], "daily_limit": 100, "report_monthly_limit": 5}]}
        store = KeyStore(cfg, source="private-test-store")
        ok, status, info = store.check(PI_KEY, "pi_reports", consume=False)
        self.assertTrue(ok, info)
        self.assertEqual(info["usage"]["report_monthly"]["used"], 0)
        ok, status, info = store.check(PI_KEY, "pi_reports", consume=False)
        self.assertTrue(ok, info)
        self.assertEqual(info["usage"]["report_monthly"]["used"], 0)
        ok, status, info = store.commit(PI_KEY, "pi_reports")
        self.assertTrue(ok, info)
        self.assertEqual(info["usage"]["report_monthly"]["used"], 1)

    def test_quota(self):
        cfg = {"keys": [{"key": VALID, "plan": "Trial", "products": ["entity_risk"], "daily_limit": 1}]}
        store = KeyStore(cfg, source="private-test-store")
        self.assertTrue(store.check(VALID, "entity_risk")[0])
        ok, status, info = store.check(VALID, "entity_risk")
        self.assertFalse(ok)
        self.assertEqual(status, 429)


class HttpFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = create_fixture_db(str(Path(cls.tmp.name) / "fixture.db"))
        cls.keys = KeyStore(key_cfg(), source="private-test-store")
        cls.httpd = server_module.build_server("127.0.0.1", 0, cls.db, "combined", cls.keys)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, path, key=None, data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data)
        if key:
            req.add_header("X-API-Key", key)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_http_search_network_and_report(self):
        status, body = self.request("/v1/entities/search?q=Signal%20Target&state=LA", VALID)
        self.assertEqual(status, 200)
        self.assertIn("Signal Target LLC", body)
        status, body = self.request("/v1/entities/LA/S1/network", VALID)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["network"]["counts"]["same_registered_agent"], 100)
        status, body = self.request("/v1/reports/business?name=Signal%20Target%20LLC&state=LA&charter_number=S1&format=html", VALID)
        self.assertEqual(status, 200)
        self.assertIn("Ledgerline Business Background Report", body)
        self.assertIn("Entity resolution", body)

    def test_http_same_name_disambiguation_and_honest_no_match(self):
        status, body = self.request("/v1/entities/search?q=Signal%20Target%20LLC", VALID)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        ids = {item["record_id"] for item in payload["results"]}
        self.assertTrue({"LA:S1", "CO:S2", "FL:S3", "LA:S4"}.issubset(ids))
        self.assertFalse(payload["entity_resolution"]["results_merged_by_name"])
        status, body = self.request("/v1/reports/business?name=Signal%20Target%20LLC&state=LA", VALID)
        self.assertEqual(status, 409)
        payload = json.loads(body)
        self.assertEqual(payload["error"], "ambiguous_entity_match")
        self.assertEqual(payload["candidate_count"], 2)
        status, body = self.request("/v1/entities/search?q=No%20Such%20Company%20ZZZ&state=LA", VALID)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["match_status"], "no_match")
        self.assertEqual(payload["coverage_states"], ["LA"])
        self.assertIn("No match in the states covered: LA", payload["result_statement"])
        status, body = self.request("/v1/reports/business?name=No%20Such%20Company%20ZZZ&state=LA", VALID)
        self.assertEqual(status, 404)
        payload = json.loads(body)
        self.assertEqual(payload["match_status"], "no_match")
        self.assertIn("CO", payload["coverage_states"])

    def test_http_refusals_and_state_scope(self):
        status, _ = self.request("/v1/entities/search?q=Signal", "ll_live_unknown123456")
        self.assertEqual(status, 401)
        status, _ = self.request("/v1/entities/search?q=Signal", "demo-free-key-0001")
        self.assertEqual(status, 401)
        status, _ = self.request("/v1/entities/search?q=Signal&state=CO", STATE_KEY)
        self.assertEqual(status, 403)


@unittest.skipUnless(os.environ.get("LEDGERLINE_RUN_REAL") == "1", "set LEDGERLINE_RUN_REAL=1 for the real store pass")
class RealStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = FilingStore(DEFAULT_DB)

    def test_real_search_profile_network_and_report(self):
        count, results = self.store.search("Arrowpoint Specialty Services", state="LA", limit=10)
        self.assertGreaterEqual(count, 1)
        entity = next(item for item in results if item["charter_number"] == "46214501K")
        self.assertEqual(entity["name"], "Arrowpoint Specialty Services LLC")

        # Independent hand check: parse the JSON in Python instead of using
        # the service SQL json_extract path.
        con = sqlite3.connect(f"file:{DEFAULT_DB}?mode=ro", uri=True)
        hand_count = 0
        for (raw,) in con.execute("SELECT record_json FROM filings WHERE filing_state = 'LA'"):
            parsed = json.loads(raw)
            if (parsed.get("registered_agent") or "").strip().lower() == entity["registered_agent"].strip().lower():
                hand_count += 1
        network = self.store.network(entity)
        self.assertEqual(network["counts"]["same_registered_agent"], hand_count)
        self.assertGreater(hand_count, 0)

        report = self.store.build_report(entity)
        self.assertEqual(report["subject"]["record_id"], "LA:46214501K")
        from ledgerline.core import render_report_html
        self.assertIn("Arrowpoint Specialty Services LLC", render_report_html(report))


if __name__ == "__main__":
    unittest.main()
