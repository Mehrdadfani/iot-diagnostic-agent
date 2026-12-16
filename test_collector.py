import json
import sqlite3
import unittest

from collector import receive
from demo import packets
from diagnostics import diagnose


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.trace = list(packets("combined"))

    def send(self, index=0, **changes):
        item = self.trace[index]
        return receive(self.db, item["topic"], json.dumps(dict(item["payload"], **changes)).encode())

    def codes(self):
        return [f["code"] for f in diagnose(self.db, "ESP32-001")["findings"]]

    def test_out_of_order_and_duplicate(self):
        for i in reversed(range(12)):
            self.assertTrue(self.send(i))
            self.assertFalse(self.send(i))
        self.assertEqual(self.codes(), ["wifi", "memory"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM packets").fetchone()[0], 12)

    def test_conflict(self):
        self.send()
        with self.assertRaises(ValueError):
            self.send(firmware="2.0")
        with self.assertRaises(sqlite3.IntegrityError):
            self.send(sequence=2)
        self.assertTrue(self.send(2))

    def test_validation(self):
        for change in (dict(device_id="other"), dict(schema_version=True), dict(sequence=-1),
                       dict(timestamp="yesterday"), dict(free_heap=True), dict(wifi_rssi=None),
                       dict(mqtt_connected=1), dict(min_free_heap=999999)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.send(**change)

    def test_boot_boundary(self):
        self.send()
        self.send(1, boot_id="new", sequence=0)
        self.assertEqual(self.codes(), ["reboot"])

    def test_malformed(self):
        for raw in (b"{", b"[]" , b"x"*16385, b"\xff"):
            with self.assertRaises(ValueError):
                receive(self.db, "iot/ESP32-001/telemetry", raw)

    def test_scenarios(self):
        for case in ("healthy", "reboot", "gap", "wifi", "mqtt", "memory"):
            self.db = sqlite3.connect(":memory:")
            self.addCleanup(self.db.close)
            self.trace = list(packets(case))
            for i in range(len(self.trace)):
                self.send(i)
            self.assertEqual(self.codes(), [] if case == "healthy" else [case])
