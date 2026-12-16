# IoT Diagnostic Agent

**Why did the ESP32 go quiet?** Replay the last two minutes of telemetry, separate a Wi-Fi outage from an MQTT interruption, and check whether free heap was falling before the device stopped reporting.

[Quick start](#quick-start) · [MQTT lab](#mqtt-lab) · [Telemetry contract](docs/telemetry.md) · [Sample report](examples/report.json) · [Roadmap](#roadmap)

**Python 3.10+** · **SQLite** · **MQTT** · **Optional local AI** · **Prototype**

![Synthetic ESP32 trace. A Wi-Fi warning at 90 seconds precedes a declining heap warning at 100 seconds.](docs/incident.svg)

In this simulated incident, Wi-Fi drops twice. At **90 seconds**, the third consecutive weak or offline reading triggers a warning. At **100 seconds**, the heap rule fires after free memory falls from 50,000 to 22,000 bytes over five samples. The trace gives us two leads. To check whether reconnects contribute to the decline, repeat the workload with a stable access point and compare heap recovery.

## Quick start

From the repository root, run the bundled scenario with Python 3.10 or later. It runs in memory with the standard library, without hardware, cloud credentials or a model.

```bash
python diagnostics.py
```

Look for `"samples": 12` and two findings in order, `wifi` then `memory`. Each includes a timestamp, the observed evidence and a next check. Compare the output with the [complete JSON report](examples/report.json).

To investigate a single symptom, replace `mqtt` with any scenario in the table.

```bash
python diagnostics.py --demo mqtt
```

| Scenario | What triggers the finding | What to check next |
|---|---|---|
| `wifi` | Three successive readings with Wi-Fi down or RSSI ≤ −78 dBm | Compare access point logs and disconnect reasons |
| `mqtt` | Three successive readings with Wi-Fi up and MQTT down | Check DNS, TLS and broker responses |
| `memory` | Five strictly declining heap readings ending below 24 KiB | Repeat the workload and trace allocations |
| `reboot` | Uptime decreases, or the collector sees a new boot ID | Check whether a restart was scheduled |
| `gap` | More than 30 seconds between samples | Compare device logs and collector uptime |
| `healthy` | No rule matches | Use as a baseline for the same workload |
| `combined` | Both Wi-Fi and heap rules match | Isolate one variable at a time |

The engine evaluates the latest 60 samples per device. A gap or reboot clears streaks. A warning can describe a past event that has already resolved. The thresholds are starting points for a 10-second sampling interval.

## How it works

```mermaid
flowchart TD
    A["MQTT broker"] --> C["Validate topic and payload"]
    B["Recorded JSONL packets"] --> C
    C --> D["Deduplicate and store in SQLite"]
    D --> E["Evaluate rules in device time"]
    F["In-memory simulator"] --> E
    E --> G["JSON report with next checks"]
    G -. "Optional" .-> H["Local Ollama summary"]
```

[collector.py](collector.py) stores the original payload and host receipt time alongside a normalized sample. [diagnostics.py](diagnostics.py) orders readings by device time, so a delayed packet can be placed back into the incident timeline. The same rules run with or without AI.

### Replay an MQTT capture

```bash
python collector.py --replay examples/esp32.jsonl --db lab.sqlite
python diagnostics.py --db lab.sqlite --device ESP32-001
```

Run both commands twice. The count stays at **12** because each packet has a device ID, boot ID and sequence number. A different payload with the same identity is rejected. Use a fresh database for different scenarios because the demos reuse timestamps.

To simulate a silent device, evaluate the capture 31 seconds after the last reading.

```bash
python diagnostics.py --db lab.sqlite --device ESP32-001 --now 1800000141
```

Expect an additional `gap` finding. Without `--now`, the engine only checks gaps between recorded samples.

## MQTT lab

Start a local MQTT broker listening on `127.0.0.1:1883`. In a Python virtual environment, run the collector in terminal one.

```bash
python -m pip install -r requirements.txt
python collector.py --db live.sqlite
```

After **Listening on iot/+/telemetry** appears, use the same environment in terminal two.

```bash
python demo.py --publish
python diagnostics.py --db live.sqlite --device ESP32-001
```

The simulator publishes a burst of historical readings. A real device must buffer readings during an outage or provide an independent log such as UART. Silence alone cannot identify a Wi-Fi failure.

See the [telemetry contract and mutual TLS setup](docs/telemetry.md) before connecting a board. The [example capture](examples/esp32.jsonl) wraps each payload with its MQTT topic. Publish only the inner payload to `iot/ESP32-001/telemetry`. Keep private keys, production logs and real device identifiers outside the repository.

## Optional local AI

With Ollama running locally, replace `MODEL_NAME` with an installed model.

```bash
python diagnostics.py | python explain.py MODEL_NAME
```

[explain.py](explain.py) sends only the findings to the local model for a troubleshooting note. Verify the note against the JSON. The model has no device controls. The adapter test uses a mock response.

## Verification

```bash
python -m unittest -v
```

The [collector tests](test_collector.py) cover malformed packets, topic mismatches, replay ordering, conflicts and boot boundaries. The [diagnostic tests](test_diagnostics.py) exercise the rules, storage and optional explanation adapter. [GitHub Actions](.github/workflows/tests.yml) is configured for Python 3.10 and 3.12.

To contribute a new rule, include a synthetic trace that triggers it, a similar trace that should stay quiet and a concrete next check for the engineer.

## Roadmap

| Stage | Acceptance test | Status |
|---|---|---|
| Local diagnostics | Replay the same incident offline and over MQTT and compare findings | Verified locally |
| ESP32-S3 and AWS IoT Core | Compare buffered telemetry, UART logs and broker events during a controlled outage | Planned |
| Read-only MCP tools | Answer a device question with timestamps and explicit gaps in evidence | Planned |
| Firmware comparison | Reproduce a regression under matched workloads across two releases | Planned |

Built by [Mehrdad Fani Disfani](https://github.com/Mehrdadfani) for firmware engineers investigating connected devices.
