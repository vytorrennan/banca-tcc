"""Compare what Home Assistant did in a run against the reference (clean) run.

Per watched entity, the sequence of states (lights: on/off plus brightness) of the run is
aligned with the reference sequence by edit distance. Reported:

  action_accuracy  1 - sum(edit distance) / sum(reference length), over all entities
  per_entity       same, per entity, plus both lengths
  final_counters   door/fridge counter values at the end (reference vs run)
"""

import json
import sys
from collections import defaultdict


def seqs(run):
    out = defaultdict(list)
    for c in run["changes"]:
        s = c["state"]
        if c["entity"].startswith("light.") and s == "on":
            s = f"on@{c['brightness']}"
        out[c["entity"]].append(s)
    return out


def edit(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
        prev = cur
    return prev[-1]


def compare(ref, run):
    r, x = seqs(ref), seqs(run)
    per = {}
    tot_ed = tot_len = 0
    for e in sorted(set(r) | set(x)):
        ed = edit(r.get(e, []), x.get(e, []))
        n = len(r.get(e, []))
        per[e] = {"ref": n, "run": len(x.get(e, [])), "edit": ed}
        tot_ed += ed
        tot_len += n
    last = lambda s, e: (s.get(e) or ["0"])[-1]
    return {"action_accuracy": 1 - tot_ed / max(1, tot_len), "edits": tot_ed, "reference_actions": tot_len,
            "final_counters": {e: [last(r, e), last(x, e)] for e in r if e.startswith("counter.")},
            "per_entity": per}


if __name__ == "__main__":
    ref = json.load(open(sys.argv[1]))
    run = json.load(open(sys.argv[2]))
    res = compare(ref, run)
    print(json.dumps({k: v for k, v in res.items() if k != "per_entity"}))
    for e, v in res["per_entity"].items():
        if v["edit"]:
            print(" ", e, v)
