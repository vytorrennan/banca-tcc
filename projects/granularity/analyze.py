"""Summaries of the granularity grid (results/<dataset>__<channel>.json).

For each dataset, channel and granularity family, the sembench selection rule: the
cheapest configuration (channel uses per message + shared state / 10 000 messages) whose
delivery reaches 99 %, either of the whole message ("full") or of its critical fields
("crit"). Families: msg (b=1), spread-b2, spread-b4, seg-k2, seg-k4, class-eq (r_c = r_t),
class-uep (r_c < r_t).
"""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gran import spec_id, specs  # noqa: E402

ROOT = Path(__file__).resolve().parent
CURRENT = {spec_id(s) for s in specs()}
TARGET, SESSION = 0.99, 10000
FAMILIES = ["msg", "spread-b2", "spread-b4", "seg-k2", "seg-k4", "class-eq", "class-uep"]
DATASETS = ["ghcnd", "casas", "agentes", "lote"]


def family(s):
    if s["kind"] == "msg":
        return "msg"
    if s["kind"] == "spread":
        return f"spread-b{s['b']}"
    if s["kind"] == "seg":
        return f"seg-k{s['k']}"
    return "class-eq" if s["rc"] == s["rt"] else "class-uep"


def label(s):
    if s["kind"] == "class":
        return f"rc={s['rc']} rt={s['rt']} m={s['m']}"
    return f"r={s['r']} m={s['m']}"


def pick(rows, metric):
    ok = [r for r in rows if r[metric] / r["n"] >= TARGET]
    if not ok:
        return None
    w = min(ok, key=lambda r: r["cost"])
    return {"cost": w["cost"], "uses": w["uses"] / w["n"], "config": label(w["spec"]),
            "full": w["full"] / w["n"], "crit": w["crit"] / w["n"]}


def main(res=ROOT / "results"):
    res = Path(res)
    table = defaultdict(dict)
    silent = defaultdict(int)
    for f in sorted(res.glob("*__*.json")):
        ds, ch = f.stem.split("__")
        rows = [r for k, r in json.loads(f.read_text()).items() if k in CURRENT]
        for r in rows:
            r["cost"] = r["uses"] / r["n"] + r["state_bits"] / SESSION
            silent[ds] += r["full_silent"] + r["crit_silent"]
        fam = defaultdict(list)
        for r in rows:
            fam[family(r["spec"])].append(r)
        cell = {}
        for fm, rs in fam.items():
            cell[fm] = {"full": pick(rs, "full"), "crit": pick(rs, "crit"), "configs": len(rs),
                        "trials": sum(r["n"] for r in rs)}
        table[ds][ch] = cell
    out = {"cells": table, "silent_errors": dict(silent)}
    # aggregate: channels reaching the target and median cost relative to msg
    agg = {}
    for ds, chans in table.items():
        a = {}
        for fm in FAMILIES:
            for metric in ("full", "crit"):
                reach = [c for c, cell in chans.items() if fm in cell and cell[fm][metric]]
                ratios = [chans[c][fm][metric]["cost"] / chans[c]["msg"][metric]["cost"]
                          for c in reach if chans[c].get("msg", {}).get(metric)]
                a[f"{fm}/{metric}"] = {"reach": len(reach), "of": len(chans),
                                       "median_ratio_vs_msg": statistics.median(ratios) if ratios else None,
                                       "best_ratio_vs_msg": min(ratios) if ratios else None,
                                       "worst_ratio_vs_msg": max(ratios) if ratios else None}
        agg[ds] = a
    out["aggregate"] = agg
    (res / "summary.json").write_text(json.dumps(out, indent=1))
    for ds in DATASETS:
        if ds not in table:
            continue
        print(f"\n== {ds}  (silent errors: {silent[ds]})")
        chans = sorted(table[ds])
        print(f"{'canal':16s}" + "".join(f"{fm:>12s}" for fm in FAMILIES) + "   | crit:" + "".join(f"{fm:>11s}" for fm in ("msg", "class-eq", "class-uep")))
        for c in chans:
            cell = table[ds][c]
            line = f"{c:16s}"
            for fm in FAMILIES:
                p = cell.get(fm, {}).get("full")
                line += f"{p['cost']:12.0f}" if p else f"{'-':>12s}"
            line += "   |      "
            for fm in ("msg", "class-eq", "class-uep"):
                p = cell.get(fm, {}).get("crit")
                line += f"{p['cost']:11.0f}" if p else f"{'-':>11s}"
            print(line)
        for k, v in agg[ds].items():
            print(f"   {k:16s} reach {v['reach']}/{v['of']}  median x msg {v['median_ratio_vs_msg']}")


if __name__ == "__main__":
    main(*sys.argv[1:])
