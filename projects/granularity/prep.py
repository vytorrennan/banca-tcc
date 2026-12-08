"""Datasets of the redundancy-granularity study (train / evaluation values only).

  ghcnd   GHCN-Daily station-day records (sembench structured track): train / development
  casas   CASAS free-living homes as single Zigbee2MQTT events: train / development
  lote    gateway reports batching 16 consecutive Zigbee2MQTT events of one home-day
          (long messages, where segmentation and spreading can pay off)
  agentes robot, arm, camera and watch messages of the IoRT home (Home Assistant
          campaign): train days / development day 2015-01-04

Output: data/<name>.json = {"train": [...], "eval": [...]}
"""

import gzip
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJ = ROOT.parent
GHCN = PROJ / "semantic-communication-evaluation" / "data" / "ghcnd" / "splits"
IORT = PROJ / "iort-home"
BATCH = 16


def jl(path):
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def h(*parts):
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def batches(groups, per_group, rng):
    """One 16-event window per home-day group, at a hashed offset."""
    by_home = defaultdict(list)
    for g in groups:
        _, home, day = g.split("-", 2)
        by_home[home].append(day)
    out = []
    for home, days in sorted(by_home.items()):
        days = set(days)
        cur, events = None, []
        with gzip.open(IORT / "data" / "z2m" / "events" / f"{home}.jsonl.gz", "rt") as f:
            byday = defaultdict(list)
            for line in f:
                e = json.loads(line)
                d = e["ts"][:10]
                if d in days:
                    byday[d].append({"topic": e["topic"], "payload": e["payload"]})
        for d in sorted(byday):
            ev = byday[d]
            if len(ev) < BATCH:
                continue
            for k in range(per_group):
                off = h(home, d, k) % (len(ev) - BATCH + 1)
                out.append({"events": ev[off : off + BATCH]})
    rng.shuffle(out)
    return out


def main():
    rng = random.Random(739)
    out = ROOT / "data"
    out.mkdir(exist_ok=True)

    tr = [r["value"] for r in jl(GHCN / "train.jsonl")]
    ev = [r["value"] for r in jl(GHCN / "development.jsonl")]
    (out / "ghcnd.json").write_text(json.dumps({"train": tr, "eval": ev}))

    train = jl(IORT / "data" / "iort" / "train.jsonl")
    casas_tr = [r for r in train if r["id"].startswith("casas-")]
    agents_tr = [r["value"] for r in train if r["id"].startswith("iort-agents")]
    dev = jl(IORT / "data" / "z2m" / "sembench" / "splits" / "development.jsonl")
    (out / "casas.json").write_text(json.dumps({"train": [r["value"] for r in casas_tr],
                                                "eval": [r["value"] for r in dev]}))

    tr_groups = sorted({r["group"] for r in casas_tr})
    rng.shuffle(tr_groups)
    lote_tr = batches(tr_groups[:3000], 1, rng)
    lote_ev = batches(sorted({r["group"] for r in dev}), 1, rng)
    (out / "lote.json").write_text(json.dumps({"train": lote_tr, "eval": lote_ev}))

    msgs = [r["value"] for r in jl(IORT / "runs" / "c1" / "msgs-0104.jsonl") if r["link"] != "sensor"]
    (out / "agentes.json").write_text(json.dumps({"train": agents_tr, "eval": msgs}))

    for p in sorted(out.glob("*.json")):  # canonical key order, as in the sembench tracks
        d = json.loads(p.read_text())
        d = {k: [json.loads(json.dumps(v, sort_keys=True)) for v in vs] for k, vs in d.items()}
        p.write_text(json.dumps(d))
        print(p.name, len(d["train"]), len(d["eval"]))


if __name__ == "__main__":
    main()
