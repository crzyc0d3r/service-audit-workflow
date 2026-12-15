import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from audit import FIXTURE, classify, counts, history, load, save
from compare import ask_local, compare, require_local_model
from fleet import collect, fixture_server, read_round, validate_snapshot
from report import write_report


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "history.sqlite"
        self.rows = [(number, read_round(FIXTURE, number)) for number in range(1, 6)]

    def test_five_http_audits_and_stored_history(self):
        for number, expected in self.rows:
            observed = collect(expected)
            self.assertEqual(observed, expected)
            save(self.db, number, observed)
        rows = load(self.db)
        self.assertEqual([r for r, _ in rows], [1, 2, 3, 4, 5])
        self.assertEqual([list(counts(s).values()) for _, s in rows], [
            [12, 0, 0], [11, 1, 0], [11, 1, 0], [11, 0, 1], [11, 0, 1]])
        events = history(rows)
        self.assertEqual([(e["round"], e["service"], e["event"]) for e in events], [
            (2, "payments", "down"), (3, "checkout", "rollback"), (3, "payments", "down"),
            (4, "payments", "recovered"), (4, "webhooks", "flapping"), (5, "webhooks", "flapping")])
        self.assertEqual((events[1]["from"], events[1]["to"]), ("1.4.0", "1.3.2"))

    def test_fixture_requires_key_and_hides_it(self):
        with fixture_server(self.rows[0][1]) as (port, key, marker):
            conn = HTTPConnection("127.0.0.1", port)
            self.addCleanup(conn.close)
            conn.request("GET", "/health/auth/1")
            denied = conn.getresponse()
            self.assertEqual(denied.status, 401)
            denied.read()
            conn.request("GET", "/health/auth/1", headers={"Authorization": "Bearer " + key})
            allowed = conn.getresponse()
            self.assertEqual(allowed.status, 200)
            self.assertEqual(allowed.getheader("X-Internal-Diagnostic"), marker)
            self.assertNotIn(key, str(allowed.getheaders()))

    def test_projection_discards_private_values(self):
        with patch("fleet.secrets.token_urlsafe", return_value="synthetic-private-key"), patch(
            "fleet.secrets.token_hex", return_value="synthetic-private-marker"
        ):
            save(self.db, 1, collect(self.rows[0][1]))
        self.assertNotIn(b"synthetic-private", self.db.read_bytes())
        page = self.db.with_suffix(".html")
        write_report(page, load(self.db))
        self.assertNotIn("synthetic-private", page.read_text(encoding="utf-8"))

    def test_schema_and_numeric_version_ordering(self):
        ok = {"one": {"checks": [204, 299], "version": "1.10.0"}}
        self.assertEqual(collect(ok), ok)
        self.assertEqual(classify([300, 500]), "down")
        self.assertEqual(classify([200, 503]), "flapping")
        for version in ["1.0", "x.y.z", "01.2.3", "1٢.2.3"]:
            with self.subTest(version=version), self.assertRaises(ValueError):
                validate_snapshot({"test": {"version": version, "checks": [200, 200]}})
        higher = {"one": {"checks": [200, 200], "version": "1.11.0"}}
        self.assertEqual(history([(1, ok), (2, higher)]), [])
        self.assertEqual(history([(1, higher), (2, ok)])[0]["event"], "rollback")

    def test_idempotence_and_rollback_on_conflict_or_gap(self):
        first = self.rows[0][1]
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda _: save(self.db, 1, first), range(8)))
        for number, invalid in [(1, self.rows[1][1]), (4, first), (2, {"auth": first["auth"]})]:
            with self.subTest(number=number), self.assertRaises(ValueError):
                save(self.db, number, invalid)
        self.assertEqual(load(self.db), self.rows[:1])

    def test_model_comparator_reads_its_own_five_reports(self):
        expected_reports = []
        def oracle(model, rules, data):
            if len(expected_reports) == 5:
                self.assertEqual([r["report"] for r in data], expected_reports)
                return {"events": history(self.rows)}, 10, 0.02
            result = {"services": {s: {"state": classify(i["checks"]), "version": i["version"]}
                                   for s, i in data.items()}}
            expected_reports.append(result)
            return result, 20, 0.05
        result = compare("local-test", self.rows, ask=oracle)
        self.assertTrue(result["all_match"])
        self.assertEqual(result["total_reported_tokens"], 110)
        self.assertEqual(len(result["calls"]), 6)

    def test_model_comparator_rejects_out_of_order_history(self):
        def wrong(model, rules, data):
            if isinstance(data, dict):
                return {"services": {name: {"state": classify(v["checks"]), "version": v["version"]}
                                     for name, v in data.items()}}, 20, 0.01
            return {"events": list(reversed(history(self.rows)))}, 10, 0.01
        self.assertFalse(compare("fixture", self.rows, ask=wrong)["all_match"])
        with self.assertRaises(ValueError):
            compare("fixture", self.rows[:2], ask=wrong)

    def test_ollama_api_contract_and_local_model_guard(self):
        with patch("compare.post_local", return_value={"remote_host": "example.invalid", "model_info": {"x": 1}}):
            with self.assertRaises(ValueError):
                require_local_model("example")
        with patch("compare.post_local", return_value={"message": {"content": '{"ok":true}'},
                   "eval_count": 9, "prompt_eval_count": 2}) as post:
            answer, count, _ = ask_local("tiny", "audit", {"x": 1})
            self.assertEqual((answer, count), ({"ok": True}, 11))
            route, request = post.call_args.args
            self.assertEqual((route, request["format"], request["stream"]), ("/api/chat", "json", False))
        with patch("compare.post_local", return_value={"message": {"content": "{}"}, "eval_count": 2}):
            with self.assertRaises(ValueError):
                ask_local("tiny", "audit", {})

    def test_history_read_only_and_report_path_guard(self):
        with self.assertRaises(sqlite3.OperationalError):
            load(self.db)
        self.assertFalse(self.db.exists())
        for number, snapshot in self.rows:
            save(self.db, number, snapshot)
        html = self.db.with_suffix(".html")
        write_report(html, load(self.db))
        self.assertEqual(html.read_text(encoding="utf-8").count("<small>"), 60)
        root = Path(__file__).resolve().parents[1]
        guarded = subprocess.run([sys.executable, "-B", str(root / "audit.py"), "--db", str(self.db),
                                  "report", str(self.db)], capture_output=True)
        self.assertNotEqual(guarded.returncode, 0)
        self.assertEqual(load(self.db), self.rows)


if __name__ == "__main__":
    unittest.main()
