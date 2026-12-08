"""Conventional profiles worth calibrating: those on the (success, channel uses) Pareto front of
their family on any relevant channel in two earlier calibrations on other data (the official
IoRT telemetry calibration and the CASAS development run). Ties within 0.5 points are kept."""
import json
from pathlib import Path
P = Path(__file__).resolve().parents[2]
keep = {}
for f, chans in ((P / "semantic-communication-v2/results/iort-telemetry-cal/summary.json", None), (P / "iort-home/runs/casas-dev-summary.json", None)):
    rows = json.load(open(f))
    for ch in sorted({r["condition"] for r in rows}):
        if not ch.startswith(("wifi", "iot", "packet", "fading")) or ch in ("iot-m5", "iot-m10", "iot-0", "wifi-25"):
            continue
        for fam in ("rs", "conv", "ldpc5g", "polar5g"):
            c = sorted((r for r in rows if r["condition"] == ch and r["family"] == fam), key=lambda r: r["uses_mean"])
            m = 0
            for r in c:
                if r["success"] > max(m + 0.005, 0.6):
                    keep.setdefault(r["profile"], fam)
                    m = r["success"]
                if m >= 0.995:
                    break
from collections import Counter
print(len(keep), Counter(keep.values()))
json.dump(sorted(keep), open(Path(__file__).with_name("shortlist.json"), "w"), indent=0)
