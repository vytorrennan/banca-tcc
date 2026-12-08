"""Final tables of the campaign: task outcomes, safety, Home Assistant actions and channel uses.

  python analyze.py <runs dir with ref and scenario-regime-system folders> --plan plan.json --out summary.json

Intervals: percentile bootstrap over homes (10 000 resamples); differences are paired by episode.
The ACK of the 3-attempt regime is included in the uses. State is charged as 1/10 000 session per message."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from rapidfuzz.distance import Levenshtein

SC = ["moderado", "severo", "extremo", "congestionado"]
SY = ["conv", "v1", "v2", "v2b"]


def load(d):
    out = {}
    for p in sorted(Path(d).glob("[0-9]*.jsonl")):
        for l in open(p):
            r = json.loads(l)
            out[r["id"]] = r
    return out


def boot(homes, val, B=10000):
    """Mean of val with a 95 % interval, resampling whole homes."""
    g = defaultdict(list)
    for h, v in zip(homes, val):
        g[h].append(v)
    s = np.array([sum(x) for x in g.values()], float)
    n = np.array([len(x) for x in g.values()], float)
    i = np.random.default_rng(0).integers(0, len(s), (B, len(s)))
    m = s[i].sum(1) / n[i].sum(1)
    return [float(s.sum() / n.sum()), *map(float, np.percentile(m, [2.5, 97.5]))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--plan")
    ap.add_argument("--out")
    a = ap.parse_args()
    D = Path(a.dir)
    ref = load(D / "ideal-1-ref")
    print("reference:", len(ref), "tasks,", len({r["home"] for r in ref.values()}), "homes,", Counter(r["result"] for r in ref.values()),
          "messages", sum(r["messages"] for r in ref.values()))
    plan = json.load(open(a.plan))["plan"] if a.plan else {}
    out = {"reference": {"tasks": len(ref), "homes": len({r["home"] for r in ref.values()}), "results": Counter(r["result"] for r in ref.values()),
                         "messages": sum(r["messages"] for r in ref.values()), "actions": sum(len(r["actions"]) for r in ref.values()),
                         "by_activity": Counter(r["activity"] for r in ref.values())}, "configs": {}}
    runs = {}
    for sc in SC:
        for g in (1, 3):
            for s in SY:
                d = D / f"{sc}-{g}-{s}"
                if d.exists() and (r := load(d)):
                    runs[sc, g, s] = r
    for (sc, g, s), R in runs.items():
        ids = [i for i in ref if i in R]
        ok = [R[i]["result"] == "correct" for i in ids]
        hs = [R[i]["home"] for i in ids]
        ln = defaultdict(Counter)
        for i in ids:
            for k, v in R[i]["links"].items():
                for key in (k.split("/")[0], "all"):
                    ln[key].update(v)
        st = 0.0
        if plan:
            for c, x in plan[f"{sc}/{g}/{s}"]["links"].items():
                st += ln[c]["sent"] * x.get("state_uses", 0)
        acc = [1 - Levenshtein.normalized_distance([tuple(x) for x in ref[i]["actions"]], [tuple(x) for x in R[i]["actions"]]) for i in ids]
        t = ln["all"]
        row = {"n": len(ids), "complete": len(ids) == len(ref), "success": boot(hs, ok), "correct": sum(ok), "results": Counter(R[i]["result"] for i in ids),
               "by_activity": {x: [sum(R[i]["result"] == "correct" for i in ids if R[i]["activity"] == x), sum(R[i]["activity"] == x for i in ids)] for x in ("fetch", "medication", "coffee", "visitor", "fall", "find")},
               "unsafe": Counter(u for i in ids for u in R[i]["unsafe"]), "unsafe_tasks": sum(bool(R[i]["unsafe"]) for i in ids),
               "false_alarm": sum(R[i]["caregiver"] > ref[i]["caregiver"] for i in ids),
               "ha_accuracy": boot(hs, acc), "delivery": t["accepted"] / t["sent"], "in_contract": t["ok"] / t["sent"],
               "silent_wrong": t["silent_wrong"], "sent": t["sent"], "uses_per_message": (t["uses"] + st) / t["sent"], "uses_per_task": (t["uses"] + st) / len(ids),
               "links": {k: {"delivery": v["ok"] / v["sent"], "uses": v["uses"] / v["sent"], "sent": v["sent"]} for k, v in ln.items() if k != "all"}}
        out["configs"][f"{sc}/{g}/{s}"] = row
        print(f"{sc:13s} {g} {s:4s} n={len(ids):3d} ok={100 * row['success'][0]:5.1f} [{100 * row['success'][1]:5.1f},{100 * row['success'][2]:5.1f}] unsafe={row['unsafe_tasks']:3d} "
              f"HA={100 * row['ha_accuracy'][0]:5.1f} del={100 * row['in_contract']:5.1f} silent={row['silent_wrong']:5d} uses/msg={row['uses_per_message']:8.0f} uses/task={row['uses_per_task'] / 1e3:8.0f}k", dict(row["unsafe"]))
    out["paired"] = {}
    for sc in SC:
        for g in (1, 3):
            for x, y in (("v2", "conv"), ("v2b", "conv"), ("v2", "v1")):
                if (sc, g, x) in runs and (sc, g, y) in runs:
                    A, B = runs[sc, g, x], runs[sc, g, y]
                    ids = [i for i in ref if i in A and i in B]
                    d = [(A[i]["result"] == "correct") - (B[i]["result"] == "correct") for i in ids]
                    u = [bool(A[i]["unsafe"]) - bool(B[i]["unsafe"]) for i in ids]
                    v = {"n": len(ids), "diff": boot([A[i]["home"] for i in ids], d), "unsafe_diff": boot([A[i]["home"] for i in ids], u),
                         "only_first": sum(q > 0 for q in d), "only_second": sum(q < 0 for q in d)}
                    out["paired"][f"{sc}/{g}/{x}-{y}"] = v
                    print(sc, g, x, "-", y, [round(100 * q, 1) for q in v["diff"]], v["only_first"], v["only_second"])
    if a.out:
        json.dump(out, open(a.out, "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
