"""Convert CASAS free-living smart-home logs into real Zigbee2MQTT/Home Assistant traffic.

Every CASAS event (date, time, sensor location, message[, activity label]) becomes the
MQTT message a Zigbee sensor actually publishes in a Home Assistant installation that
uses Zigbee2MQTT:

    topic   zigbee2mqtt/<friendly_name>
    payload {"occupancy": true,  "last_seen": "...Z"}   motion  (CASAS ON/OFF)
            {"contact": false,   "last_seen": "...Z"}   door    (CASAS OPEN/CLOSE; contact=true means closed)
            {"temperature": 21.5, "last_seen": "...Z"}  sensors whose name contains "Temperature"

`last_seen` uses Zigbee2MQTT's ISO_8601 format (millisecond precision, "Z" suffix); CASAS
times are local clock times and are kept as they are.

Not converted (counted in the report):
  * numeric readings from sensors not named "Temperature": the public files name sensors by
    location only, and these readings mix light levels and door-sensor temperatures, so their
    unit cannot be told apart without inventing it;
  * malformed rows (bad value or timestamp).

Outputs
  events/<home>.jsonl.gz     full per-home stream (ts, topic, payload, activity label) for replay
  sembench/manifest.jsonl    sembench structured manifest: one group = one home-day; at most
                             --per-group records per group, picked by a seeded hash of the
                             record id (never by content)
  report.json                counts, dropped rows, per-home summary
"""

import argparse
import csv
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

SOURCE = "https://zenodo.org/records/15708568"
ATTRIBUTION = "WSU CASAS, Smart Home dataset - free living, motion, door, activity labels (Cook et al.)"


def friendly(name):
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")


def parse_ts(d, t):
    if "." not in t:
        t += ".0"
    return datetime.strptime(f"{d} {t}", "%Y-%m-%d %H:%M:%S.%f")


def iso(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def convert_row(row):
    """CASAS row -> (ts, topic, payload, label) or (None, reason)."""
    if len(row) < 4:
        return None, "short_row"
    d, t, sensor, msg = row[0].strip(), row[1].strip(), row[2].strip(), row[3].strip()
    label = row[4].strip() if len(row) > 4 else None
    try:
        ts = parse_ts(d, t)
    except ValueError:
        return None, "bad_timestamp"
    topic = "zigbee2mqtt/" + friendly(sensor)
    if msg in ("ON", "OFF"):
        payload = {"occupancy": msg == "ON"}
    elif msg in ("OPEN", "CLOSE"):
        payload = {"contact": msg == "CLOSE"}
    elif "temperature" in sensor.lower():
        try:
            v = float(msg)
        except ValueError:
            return None, "bad_temperature"
        if not -40.0 <= v <= 60.0:
            return None, "bad_temperature"
        payload = {"temperature": v}
    elif re.fullmatch(r"-?[0-9.]+", msg):
        return None, "ambiguous_numeric"
    else:
        return None, "unknown_message"
    payload["last_seen"] = iso(ts)
    return (ts, topic, payload, label), None


def h(*parts):
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16], 16)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="folder with CASAS labeled/*.csv")
    ap.add_argument("--output", required=True)
    ap.add_argument("--per-group", type=int, default=40)
    ap.add_argument("--seed", default="casas-z2m-1")
    a = ap.parse_args()
    out = Path(a.output)
    (out / "events").mkdir(parents=True, exist_ok=True)
    (out / "sembench").mkdir(exist_ok=True)
    drops, kinds, homes = Counter(), Counter(), {}
    manifest = open(out / "sembench" / "manifest.jsonl", "w")
    n_manifest = 0
    for path in sorted(Path(a.input).glob("*.csv")):
        home = path.stem
        by_day = defaultdict(list)
        n = 0
        with open(path, newline="", encoding="utf-8", errors="replace") as f, gzip.open(
            out / "events" / f"{home}.jsonl.gz", "wt"
        ) as ev:
            for row in csv.reader(f):
                row = [c.replace("\r", "") for c in row]
                rec, why = convert_row(row)
                if rec is None:
                    drops[why] += 1
                    continue
                ts, topic, payload, label = rec
                kinds[next(iter(payload))] += 1
                ev.write(json.dumps({"ts": iso(ts), "topic": topic, "payload": payload, "activity": label},
                                    separators=(",", ":")) + "\n")
                by_day[ts.date().isoformat()].append((ts, topic, payload))
                n += 1
        for day, recs in by_day.items():
            group = f"casas-{home}-{day}"
            ranked = sorted(range(len(recs)), key=lambda i: h(a.seed, group, i))[: a.per_group]
            for i in sorted(ranked):
                ts, topic, payload = recs[i]
                manifest.write(json.dumps({
                    "id": f"{group}-{i:06d}",
                    "group": group,
                    "modality": "structured",
                    "provenance": "real",
                    "stratum": "smart-home-zigbee2mqtt",
                    "timestamp": ts.isoformat(),
                    "attribution": ATTRIBUTION,
                    "license": "CC-BY-4.0",
                    "source_url": SOURCE,
                    "value": {"topic": topic, "payload": payload},
                }, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
                n_manifest += 1
        homes[home] = {"events": n, "days": len(by_day),
                       "devices": len({t for recs in by_day.values() for _, t, _ in recs})}
    manifest.close()
    report = {"source": SOURCE, "license": "CC-BY-4.0", "homes": len(homes),
              "home_days": sum(v["days"] for v in homes.values()),
              "events": sum(v["events"] for v in homes.values()), "kinds": kinds,
              "dropped": drops, "manifest_records": n_manifest, "per_group": a.per_group,
              "per_home": homes}
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "per_home"}, indent=1))


if __name__ == "__main__":
    main()
