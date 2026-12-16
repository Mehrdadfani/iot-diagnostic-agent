"""Receive ESP32 telemetry via MQTT or replay a capture through the same validator."""
import argparse
import json
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

from diagnostics import ingest, validate

TOPIC = "iot/+/telemetry"


def decode(topic, payload):
    if len(payload) > 16384:
        raise ValueError("payload too large")
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("expected schema version 1")
    for field in ("device_id", "boot_id", "firmware", "reset_reason"):
        if not isinstance(data.get(field), str) or not re.fullmatch(r"[a-zA-Z0-9._+-]{1,64}", data[field]):
            raise ValueError(f"invalid {field}")
    if topic != f"iot/{data['device_id']}/telemetry":
        raise ValueError("device ID and topic disagree")
    for field in ("sequence", "min_free_heap", "free_heap", "uptime_sec"):
        if type(data.get(field)) is not int or not 0 <= data[field] < 2**63:
            raise ValueError(f"invalid {field}")
    if data["min_free_heap"] > data["free_heap"]:
        raise ValueError("minimum heap exceeds current heap")
    stamp = data.get("timestamp")
    if not isinstance(stamp, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp):
        raise ValueError("expected UTC timestamp in whole seconds")
    ts = int(datetime.fromisoformat(stamp[:-1] + "+00:00").timestamp())
    if "wifi_rssi" not in data:
        raise ValueError("missing wifi_rssi")
    row = dict(device=data["device_id"], ts=ts, uptime_s=data["uptime_sec"],
               heap_bytes=data["free_heap"], rssi_dbm=data["wifi_rssi"],
               wifi=data["wifi_rssi"] is not None, mqtt=data.get("mqtt_connected"),
               reset=data["reset_reason"])
    validate(row)
    return data, row


def receive(db, topic, payload):
    data, row = decode(topic, payload)
    key = row["device"], data["boot_id"], data["sequence"]
    encoded = json.dumps(data, sort_keys=True, allow_nan=False)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS packets(
            device TEXT, boot TEXT, seq INTEGER, ts INTEGER, received_ns INTEGER,
            payload TEXT, PRIMARY KEY(device,boot,seq), UNIQUE(device,ts))""")
        prior = db.execute("SELECT payload FROM packets WHERE device=? AND boot=? AND seq=?", key).fetchone()
        if prior:
            if prior[0] != encoded:
                raise ValueError("conflicting sequence")
            return False
        db.execute("INSERT INTO packets VALUES(?,?,?,?,?,?)",
                   (*key, row["ts"], time.time_ns(), encoded))
        # Last operation. ingest commits the packet and normalized sample together.
        ingest(db, [row])
    return True


def listen(db, args):
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=args.client_id)
    if args.ca:
        client.tls_set(args.ca, args.cert, args.key)

    def connected(client, userdata, flags, reason, properties):
        if reason.is_failure:
            raise ConnectionError(str(reason))
        result, _ = client.subscribe(TOPIC, qos=1)
        if result != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError("subscribe failed")

    def subscribed(client, userdata, mid, reasons, properties):
        if any(reason.is_failure for reason in reasons):
            raise ConnectionError("subscription rejected")
        print("Listening on", TOPIC, flush=True)

    def message(client, userdata, msg):
        try:
            if receive(db, msg.topic, msg.payload):
                print("Stored", msg.topic, flush=True)
        except (ValueError, sqlite3.IntegrityError, RecursionError) as exc:
            print("Rejected packet", exc, file=sys.stderr)

    client.on_connect = connected
    client.on_subscribe = subscribed
    client.on_message = message
    client.connect(args.host, args.port or (8883 if args.ca else 1883))
    try:
        client.loop_forever()
    finally:
        client.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="lab.sqlite")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    parser.add_argument("--client-id", default="iot-diagnostics-collector")
    for field in ("ca", "cert", "key"):
        parser.add_argument("--" + field)
    args = parser.parse_args()
    db = sqlite3.connect(args.db)
    try:
        if args.replay:
            with args.replay.open(encoding="utf-8") as src:
                for line in src:
                    item = json.loads(line)
                    receive(db, item["topic"], json.dumps(item["payload"]).encode())
        else:
            tls = (args.ca, args.cert, args.key)
            if (any(tls) or args.host != "127.0.0.1") and not all(tls):
                parser.error("provide --ca, --cert and --key together for remote MQTT")
            listen(db, args)
    except KeyboardInterrupt:
        pass
    finally:
        db.close()


if __name__ == "__main__":
    main()
