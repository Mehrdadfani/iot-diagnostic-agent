"""Publish a synthetic ESP32 trace on loopback or print it as JSONL."""
import argparse
import json
from datetime import datetime, timezone

from diagnostics import SCENARIOS, simulate


def packets(case):
    boot = seq = 0
    low = prior = None
    for sample in simulate(case):
        if prior is not None and prior > sample["uptime_s"]:
            boot += 1
            seq = 0
            low = None
        prior = sample["uptime_s"]
        low = sample["heap_bytes"] if low is None else min(low, sample["heap_bytes"])
        payload = dict(schema_version=1, device_id="ESP32-001", firmware="1.0.0",
                       boot_id=f"{case}-{boot}", sequence=seq, uptime_sec=prior,
                       timestamp=datetime.fromtimestamp(sample["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       free_heap=sample["heap_bytes"], min_free_heap=low,
                       wifi_rssi=sample["rssi_dbm"], mqtt_connected=sample["mqtt"],
                       reset_reason=sample["reset"])
        yield dict(topic="iot/ESP32-001/telemetry", payload=payload)
        seq += 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case", choices=SCENARIOS, default="combined")
    p.add_argument("--publish", action="store_true")
    args = p.parse_args()
    if args.publish:
        from paho.mqtt.publish import multiple
        multiple([(x["topic"], json.dumps(x["payload"]), 1, False)
                  for x in packets(args.case)], hostname="127.0.0.1")
    else:
        for x in packets(args.case):
            print(json.dumps(x))
