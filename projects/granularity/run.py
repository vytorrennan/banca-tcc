"""Run the granularity grid: every (dataset, channel) cell of a shard, every variant.

Each message gets a fresh channel seeded by (dataset, message, trial, channel): all variants
see the same channel realisation sequence (common random numbers), as in sembench.

  python run.py --shard 0/6 --out results/
Output: results/<dataset>__<channel>.json, one row per variant (resumable).
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
from sembench.channel import Channel

from gran import Sources, Variant, critical, spec_id, specs

ROOT = Path(__file__).resolve().parent
CHANNELS = {
    "clean": {"id": "clean", "name": "clean"},
    "awgn-4": {"id": "awgn-4", "name": "awgn", "esn0_db": 4},
    "burst": {"id": "burst", "name": "burst", "enter": 0.01, "leave": 0.1, "p_bad": 0.4, "p_good": 0.001},
    "packet-loss": {"id": "packet-loss", "name": "awgn", "esn0_db": 8, "packet_loss": 0.02},
    "packet-loss-10": {"id": "packet-loss-10", "name": "awgn", "esn0_db": 8, "packet_loss": 0.1},
    "fading": {"id": "fading", "name": "rayleigh", "esn0_db": 8, "pilots": 32},
    "iot-10": {"id": "iot-10", "link": "iot", "esn0_db": 10},
    "iot-5": {"id": "iot-5", "link": "iot", "esn0_db": 5},
    "iot-0": {"id": "iot-0", "link": "iot", "esn0_db": 0},
    "wifi-10": {"id": "wifi-10", "link": "wifi", "esn0_db": 10},
    "wifi-5": {"id": "wifi-5", "link": "wifi", "esn0_db": 5},
    "cellular-fast-10": {"id": "cellular-fast-10", "link": "cellular", "esn0_db": 10, "speed_mps": 33.3},
}
DATASETS = {"agentes": {"n": 372, "trials": 2}, "ghcnd": {"n": 400, "trials": 1},
            "casas": {"n": 400, "trials": 1}, "lote": {"n": 200, "trials": 1}}
PRIOR = 16000


def seed(*parts):
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16], 16)


def cells():
    return [(d, c) for d in DATASETS for c in CHANNELS]


def run_cell(dataset, channel, out, src_cache):
    path = out / f"{dataset}__{channel}.json"
    done = json.loads(path.read_text()) if path.exists() else {}
    todo = [s for s in specs() if spec_id(s) not in done]
    if not todo:
        return
    if dataset not in src_cache:
        data = json.loads((ROOT / "data" / f"{dataset}.json").read_text())
        t = time.time()
        src_cache[dataset] = (Sources(data["train"], PRIOR), data["eval"][: DATASETS[dataset]["n"]])
        print(f"  trained {dataset} in {time.time() - t:.0f}s", flush=True)
    src, values = src_cache[dataset]
    crits = [critical(v) for v in values]
    cfg = CHANNELS[channel]
    for s in todo:
        t0 = time.time()
        v = Variant(s, src)
        enc = [v.encode(x) for x in values]
        row = {"spec": s, "state_bits": v.state_bits, "n": 0, "full": 0, "crit": 0, "full_silent": 0,
               "crit_silent": 0, "uses": 0, "coded_bits": 0, "blocks": 0}
        for trial in range(DATASETS[dataset]["trials"]):
            for i, (x, blocks) in enumerate(zip(values, enc)):
                ch = Channel(dict(cfg), np.random.default_rng(seed("gran-1", dataset, i, trial, channel)))
                arrived = []
                for b in blocks:
                    obs, cost = ch.transmit(b)
                    row["uses"] += cost["uses"]
                    row["coded_bits"] += len(b.values)
                    if obs is not None:
                        arrived.append(obs)
                full, crit = v.decode(arrived)
                row["n"] += 1
                row["blocks"] += len(blocks)
                if full is not None:
                    if full == x:
                        row["full"] += 1
                    else:
                        row["full_silent"] += 1
                if crit is not None:
                    if crit == crits[i]:
                        row["crit"] += 1
                    else:
                        row["crit_silent"] += 1
        row["seconds"] = round(time.time() - t0, 1)
        done[spec_id(s)] = row
        path.write_text(json.dumps(done))
    print(f"  {dataset} {channel}: {len(todo)} variants", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--out", default=str(ROOT / "results"))
    ap.add_argument("--only", default=None, help="dataset__channel,...")
    a = ap.parse_args()
    k, n = map(int, a.shard.split("/"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mine = cells()[k::n]
    if a.only:
        mine = [tuple(x.split("__")) for x in a.only.split(",")]
    cache = {}
    for d, c in mine:
        print(">>", d, c, flush=True)
        run_cell(d, c, out, cache)


if __name__ == "__main__":
    main()
