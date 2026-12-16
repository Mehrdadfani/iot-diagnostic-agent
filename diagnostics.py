"""Offline diagnostic pipeline. One JSON object per sample, one device per report."""
import argparse
import json
import re
import sqlite3
from pathlib import Path

SCENARIOS = ("healthy", "memory", "wifi", "mqtt", "reboot", "gap", "combined")
FIELDS = {"device", "ts", "uptime_s", "heap_bytes", "rssi_dbm", "wifi", "mqtt", "reset"}


def simulate(case):
    if case not in SCENARIOS:
        raise ValueError("unknown scenario")
    for i in range(12):
        weak = case in ("wifi", "combined") and i >= 7
        wifi = not (weak and i in (8, 10))
        reboot = case == "reboot" and i >= 9
        yield dict(device="esp32-s3-demo", ts=1800000000 + 10*i + 60*(case == "gap" and i >= 6),
                   uptime_s=10*(i-9) if reboot else 900 + 10*i,
                   heap_bytes=92000 - (7000*i if case in ("memory", "combined") else 0),
                   rssi_dbm=(-84 if weak else -54) if wifi else None,
                   wifi=wifi, mqtt=wifi and not (case == "mqtt" and i >= 8),
                   reset="watchdog" if reboot else "power_on")


def validate(row):
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError("unexpected or missing fields")
    for key in ("device", "reset"):
        if not isinstance(row[key], str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", row[key]):
            raise ValueError(f"invalid {key}")
    for key in ("ts", "uptime_s", "heap_bytes"):
        if type(row[key]) is not int or not 0 <= row[key] < 2**63:
            raise ValueError(f"invalid {key}")
    if any(type(row[k]) is not bool for k in ("wifi", "mqtt")):
        raise ValueError("expected boolean connection states")
    rssi = row["rssi_dbm"]
    if row["wifi"]:
        if type(rssi) is not int or not -127 <= rssi <= 0:
            raise ValueError("invalid RSSI")
    elif rssi is not None or row["mqtt"]:
        raise ValueError("Wi-Fi offline requires null RSSI and MQTT offline")


def ingest(db, rows):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS samples(device TEXT, ts INTEGER, payload TEXT, PRIMARY KEY(device,ts))")
        for index, row in enumerate(rows, 1):
            try:
                validate(row)
            except ValueError as exc:
                raise ValueError(f"sample {index}: {exc}") from exc
            key = row["device"], row["ts"]
            payload = json.dumps(row, sort_keys=True)
            saved = db.execute("SELECT payload FROM samples WHERE device=? AND ts=?", key).fetchone()
            if saved and saved[0] != payload:
                raise ValueError(f"conflicting sample {key}")
            if not saved:
                db.execute("INSERT INTO samples VALUES(?,?,?)", (*key, payload))


def diagnose(db, device, now=None):
    rows = [json.loads(x[0]) for x in db.execute(
        "SELECT payload FROM samples WHERE device=? ORDER BY ts DESC LIMIT 60", (device,))]
    if not rows:
        raise ValueError("no samples for device")
    boots = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='packets'").fetchone():
        boots = dict(db.execute("SELECT ts,boot FROM packets WHERE device=? AND ts>=?",
                                (device, rows[-1]["ts"])))
    rows.reverse()
    last = rows[-1]["ts"]
    if now is not None and now < last:
        raise ValueError("evaluation time precedes last sample")
    findings = []

    def flag(code, ts, evidence, check):
        findings.append(dict(code=code, ts=ts, evidence=evidence, next_check=check))

    previous = None
    offline = weak = 0
    history = []
    for r in rows:
        t = r["ts"]
        gap = previous and t - previous["ts"] > 30
        restart = previous and r["uptime_s"] < previous["uptime_s"]
        changed_boot = previous and t in boots and previous["ts"] in boots and boots[t] != boots[previous["ts"]]
        if gap:
            flag("gap", t, f'{t-previous["ts"]} s between samples', "Compare UART capture and collector timestamps.")
        if changed_boot and not restart:
            flag("reboot", t, f'Boot ID changed. Reset reason {r["reset"]}.', "Check for planned resets.")
        if restart:
            flag("reboot", t, f'Uptime fell from {previous["uptime_s"]} to {r["uptime_s"]} s. Reset reason {r["reset"]}.',
                 "Review the boot log and any panic backtrace.")
        if gap or restart or changed_boot:
            history.clear()
            offline = weak = 0
        history.append(r["heap_bytes"])
        if len(history) >= 5 and history[-1] < 24576 and all(a > b for a,b in zip(history[-5:-1],history[-4:])):
            if not any(f["code"] == "memory" for f in findings):
                flag("memory", t, f"Free heap fell from {history[-5]} to {history[-1]} bytes over 5 samples.",
                     "Repeat the workload and trace allocations to check whether memory recovers.")
        weak = weak + 1 if not r["wifi"] or r["rssi_dbm"] <= -78 else 0
        if weak == 3:
            flag("wifi", t, "3 consecutive samples with Wi-Fi down or RSSI at or below -78 dBm.",
                 "Compare disconnect reason codes and RSSI near the access point.")
        offline = offline + 1 if r["wifi"] and not r["mqtt"] else 0
        if offline == 3:
            flag("mqtt", t, "MQTT offline while Wi-Fi was connected for 3 consecutive samples.",
                 "Check IP connectivity, DNS, TLS logs and broker connection responses.")
        previous = r
    if now is not None and now - last > 30:
        flag("gap", now, f"{now-last} s since last sample", "Check device power and the collection path.")
    return dict(device=device, samples=len(rows), start=rows[0]["ts"], end=last,
                status="findings" if findings else "limited_data" if len(rows)<5 else "no_rule_matched",
                findings=findings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--demo", choices=SCENARIOS)
    source.add_argument("--input", type=Path)
    source.add_argument("--emit", choices=SCENARIOS)
    parser.add_argument("--db", default=":memory:")
    parser.add_argument("--device", default="esp32-s3-demo")
    parser.add_argument("--now", type=int, help="Unix seconds for silence detection")
    args = parser.parse_args()
    if args.emit:
        for row in simulate(args.emit):
            print(json.dumps(row))
        return
    try:
        db = sqlite3.connect(args.db)
        if args.input:
            with args.input.open(encoding="utf-8-sig") as src:
                ingest(db, (json.loads(line) for line in src if line.strip()))
        elif args.demo or args.db == ":memory:":
            ingest(db, simulate(args.demo or "combined"))
        print(json.dumps(diagnose(db, args.device, args.now), indent=2))
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
