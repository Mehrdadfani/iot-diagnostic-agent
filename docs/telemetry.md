# ESP32 input contract

Publish to `iot/{device_id}/telemetry` with QoS 1. Send only the inner payload from [examples/esp32.jsonl](../examples/esp32.jsonl). The outer topic and payload wrapper is for replay only.

| Required fields | Format |
|---|---|
| schema_version, device_id, firmware | Integer 1, ID matching topic, version string |
| boot_id, sequence | New ID each boot, nonnegative integer increasing within boot |
| timestamp, uptime_sec | UTC YYYY-MM-DDTHH:MM:SSZ, nonnegative seconds |
| free_heap, min_free_heap | Bytes, same pool, minimum at most current |
| wifi_rssi, mqtt_connected | Integer dBm or null when offline, JSON boolean |
| reset_reason | Boot reason token |

Use a 10-second cadence and unique timestamps per device. The collector stores the full payload and host receipt time in packets, and a normalized record in samples. Replays commit one message at a time. Conflicts are rejected. Keep offline replay and live device IDs separate. A missing message alone cannot distinguish power loss from a failed collection path.

For an AWS test endpoint use a separate collector identity with subscribe and receive access to the intended telemetry topics. Keep credentials outside the repository.

```sh
python collector.py --host YOUR_IOT_ENDPOINT --ca /path/root.pem --cert /path/collector.pem --key /path/collector.key --db aws.sqlite
```

Remote mode requires client TLS credentials. AWS integration and physical ESP32 operation remain unverified. Next hardware test: buffer readings through a 40-second access point outage, reconnect and compare the replay against UART timestamps. MCP, dashboard and AWS presence events are future work.

## Normalized offline format

One UTF-8 JSON object per line. See [examples/combined.jsonl](../examples/combined.jsonl). Target cadence is 10 seconds.

| Field | Meaning |
|---|---|
| device | Stable board ID, letters, digits, dot, underscore or hyphen |
| ts | Integer Unix seconds from a stable clock, unique per device |
| uptime_s | Integer seconds since boot |
| heap_bytes | Free heap in bytes, same memory pool across samples |
| wifi, mqtt | Boolean connection states. MQTT depends on Wi-Fi in this prototype |
| rssi_dbm | Integer from -127 through 0, null when offline |
| reset | Boot reason token such as power_on or watchdog |
