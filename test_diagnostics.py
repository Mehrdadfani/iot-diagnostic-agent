import io
import json
import sqlite3
import unittest
from unittest.mock import patch
from diagnostics import diagnose, ingest, simulate
from explain import explain


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.rows = list(simulate("healthy"))
        self.device = self.rows[0]["device"]

    def test_scenarios(self):
        for case in ("memory", "wifi", "mqtt", "reboot", "gap", "healthy", "combined"):
            with self.subTest(case=case):
                ingest(self.db, [dict(r, device=case) for r in simulate(case)])
                codes = [f["code"] for f in diagnose(self.db, case)["findings"]]
                self.assertEqual(codes, {"healthy":[], "combined":["wifi","memory"]}.get(case,[case]))

    def test_wifi_outage(self):
        ingest(self.db, [dict(r, wifi=False, mqtt=False, rssi_dbm=None) for r in self.rows])
        self.assertEqual([f["code"] for f in diagnose(self.db,self.device)["findings"]],["wifi"])

    def test_repeat_and_reorder(self):
        ingest(self.db, reversed(self.rows))
        ingest(self.db, self.rows)
        self.assertEqual(diagnose(self.db,self.device)["samples"],12)
        self.assertEqual(diagnose(self.db,self.device)["findings"],[])

    def test_conflict_rolls_back(self):
        with self.assertRaises(ValueError):
            ingest(self.db,self.rows+[dict(self.rows[0],heap_bytes=1)])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0],0)

    def test_silence_boundary(self):
        ingest(self.db,self.rows)
        end = self.rows[-1]["ts"]
        self.assertFalse(diagnose(self.db,self.device,end+30)["findings"])
        self.assertEqual(diagnose(self.db,self.device,end+31)["findings"][0]["code"],"gap")

    def test_invalid_types(self):
        with self.assertRaises(ValueError):
            ingest(self.db,[dict(self.rows[0],heap_bytes=True)])

    def test_short_window(self):
        ingest(self.db,self.rows[:1])
        self.assertEqual(diagnose(self.db,self.device)["status"],"limited_data")

    @patch("explain.urllib.request.urlopen")
    def test_model_adapter(self, call):
        call.return_value = io.BytesIO(b'{"response":"Review heap"}')
        ingest(self.db, simulate("memory"))
        self.assertEqual(explain(diagnose(self.db,self.device),"test"),"Review heap")
        prompt = json.loads(call.call_args.args[0].data)["prompt"]
        self.assertIn("22000",prompt)
        self.assertNotIn(self.device,prompt)
