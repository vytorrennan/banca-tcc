"""Configuration, training and calibration. Never reads the final episodes.

  python calib.py config  --v2 <official-iort-telemetry.json> --v1 <casas-v1.json> --out config.json
  python calib.py train   --rec ref-train.jsonl --config config.json --system v2 --states states
  python calib.py search  --rec ref-calibration.jsonl --config config.json --system v2 --states states --out cal/v2.json
  python calib.py plan    --cal cal --out plan.json

Training messages come from the reference run in the training homes; calibration messages
from the reference run in the calibration homes. Every system sees the same messages in the
same canonical key order. A cell is (link class, channel, attempts).
"""

import argparse
import copy
import hashlib
import json
import os
import random
from collections import defaultdict
from multiprocessing import get_context
from pathlib import Path

import numpy as np

SCEN = {
    "moderado": {"sensor": "iot-20", "watch": "iot-20", "wifi": "wifi-10"},
    "severo": {"sensor": "iot-10", "watch": "iot-10", "wifi": "wifi-5"},
    "extremo": {"sensor": "iot-5", "watch": "iot-5", "wifi": "wifi-5"},
    "congestionado": {"sensor": "iot-10-perda10", "watch": "iot-10-perda10", "wifi": "wifi-10-perda10"},
}
CHANNELS = [{"id": "iot-20", "link": "iot", "esn0_db": 20}, {"id": "iot-10", "link": "iot", "esn0_db": 10}, {"id": "iot-5", "link": "iot", "esn0_db": 5},
            {"id": "wifi-10", "link": "wifi", "esn0_db": 10}, {"id": "wifi-5", "link": "wifi", "esn0_db": 5},
            {"id": "iot-10-perda10", "link": "iot", "esn0_db": 10, "packet_loss": 0.1}, {"id": "wifi-10-perda10", "link": "wifi", "esn0_db": 10, "packet_loss": 0.1}]
REGIMES = [1, 3]
FAMS = {"conv": ("rs", "conv", "ldpc5g", "polar5g"), "v1": ("semlink",), "v2": ("semcom",)}
TARGET, SESSION, N = 0.99, 10000, 1000
CELLS = sorted({(cls, ch, g) for s in SCEN.values() for cls, ch in s.items() for g in REGIMES})


def system_profiles(cfg, system):
    short = set(json.load(open(Path(__file__).with_name("shortlist.json"))))  # conventional only, see shortlist.py
    return [p for p in cfg["profiles"] if p["family"] in FAMS[system] and (system != "conv" or p["id"] in short)]


def rows_of(path):
    return [json.loads(x) for x in open(path)]


def skey(p):
    s = {k: v for k, v in p["settings"].items() if k not in ("phy", "fec", "repetitions", "framing", "bits_per_symbol")}
    return hashlib.sha256(json.dumps([p["factory"], s], sort_keys=True).encode()).hexdigest()[:12]


def cmd_config(a):
    import sys
    sys.path.insert(0, a.phys)
    from iort.contract import contract
    v2, v1 = json.load(open(a.v2)), json.load(open(a.v1))
    c = contract("telemetry")
    c["absolute_tolerances"]["/iot/temp_c"] = 0.1
    prof = v2["profiles"] + v1["profiles"]
    if a.extra:  # frozen grid of an earlier campaign with more low-rate conventional options
        have = {p["id"] for p in prof}
        prof += [p for p in json.load(open(a.extra))["profiles"] if p["id"] not in have and p["family"] != "semcom"]
    for p in prof:
        p.pop("code_artifacts", None)
    json.dump({"profiles": prof, "channels": CHANNELS, "contract": c}, open(a.out, "w"), indent=1)
    print(len(prof), "profiles", len(CELLS), "cells")


def fit_one(x):
    from sembench.core import resolve
    from sembench.data import PayloadView, read_manifest
    p, cfg, man, out = x
    f = Path(out) / f"fit-{skey(p)}.bin"
    if not f.exists():
        random.seed(7), np.random.seed(7)
        s = copy.deepcopy(p["settings"])
        s["contract"] = cfg["contract"]
        rows = read_manifest(man, ("structured",), load=False, verify=False)
        if p["family"] == "semlink":  # v1's dictionary addresses at most 127 field paths; these three types alone have 189
            rows = [r for r in rows if r["stratum"] not in ("scan", "fall", "det")]
        _, state = resolve(p["factory"])().fit(PayloadView(rows, Path(man).parent), s, "structured")
        f.with_suffix(".tmp").write_bytes(state)
        os.replace(f.with_suffix(".tmp"), f)
    return f.name, f.stat().st_size


def cmd_train(a):
    cfg = json.load(open(a.config))
    rows = rows_of(a.rec)
    random.Random(1).shuffle(rows)
    by = defaultdict(list)
    for r in rows:
        by[r["type"]].append(r)
    cap = a.cap // len(by)
    keep = [r for k in sorted(by) for r in by[k][:cap]]  # stratified: telemetry does not drown the rest
    man = Path(a.states) / "train.jsonl"
    man.parent.mkdir(parents=True, exist_ok=True)
    with open(man, "w") as f:
        for i, r in enumerate(keep):
            f.write(json.dumps({"id": f"tr-{i}", "group": r["home"], "modality": "structured", "provenance": "synthetic", "stratum": r["type"], "license": "generated",
                                "source_url": "iort2", "timestamp": "2026-01-01T00:00:00.000", "value": r["value"]}, sort_keys=True, ensure_ascii=False) + "\n")
    ps = system_profiles(cfg, a.system)
    uniq = {skey(p): p for p in ps}
    print(len(keep), "training messages;", len(uniq), "fits for", len(ps), "profiles", flush=True)
    with get_context("fork").Pool(a.workers) as pool:
        for x in pool.imap_unordered(fit_one, [(p, cfg, str(man), a.states) for p in uniq.values()]):
            print(x, flush=True)
    for p in ps:
        t = Path(a.states) / f"{p['id']}.bin"
        if not t.exists():
            os.link(Path(a.states) / f"fit-{skey(p)}.bin", t)


G = {}


def ints(v):
    if isinstance(v, dict):
        return {k: ints(x) for k, x in v.items()}
    if isinstance(v, list):
        return [ints(x) for x in v]
    return int(v) if isinstance(v, float) and v.is_integer() else v


def test(radio, pid, cell, sample, limit, full=False):
    """Stop when failures make TARGET impossible on `limit` messages. -> row."""
    from run import within
    from world import COORD
    cls, ch, g = cell
    ok = used = n = 0
    bad_max = int((1 - TARGET) * limit)
    for i, r in enumerate(sample[:limit]):
        s = int.from_bytes(hashlib.sha256(f"cal|{pid}|{cell}|{i}".encode()).digest()[:8], "big")
        acc, val, uses, _ = radio.send(cls, r["value"], np.random.default_rng(s), g if r["type"] in COORD else 1)
        if acc and pid.startswith("semlink") and isinstance(val, dict) and isinstance(val.get("hdr"), dict) and "hdr" in r["value"]:
            # v1 returns integers as floats and saturates time stamps at 2^31; its profile is chosen on the rest of the message
            val = ints(val)
            val = {**val, "hdr": {**val["hdr"], "t": r["value"]["hdr"]["t"], "seq": r["value"]["hdr"]["seq"]}}
        ok += acc and within(r["value"], val, G["cfg"]["contract"])
        used += uses
        n += 1
        bad = n - ok
        # sequential rejection: 5 failures in 100 or 8 in 250 have < 0.5 % chance for a profile that truly delivers 99 %
        if not full and (bad > bad_max or bad >= 5 and n <= 100 or bad >= 8 and n <= 250):
            break
    return {"profile": pid, "n": n, "ok": ok, "uses": used / n, "complete": n == min(limit, len(sample))}


def radio_for(p, cell):
    from run import Radio
    return Radio({"links": {cell[0]: {"profile": p["id"], "channel": cell[1]}}}, G["cfg"], G["states"])


def cost_job(x):
    """Single-attempt uses and state cost of a profile on each class, without decoding."""
    p = x
    out = {}
    for cls in ("sensor", "watch", "wifi"):
        try:
            cell = (cls, next(c[1] for c in CELLS if c[0] == cls), 1)
            rd = radio_for(p, cell)
            snd = rd.ends[cls][0]
            ch = rd.Channel(rd.ch[cls], np.random.default_rng(0))
            u = n = 0
            for r in G["sample"][cls][:80]:
                try:
                    bs = snd.encode(copy.deepcopy(r["value"]))
                except Exception:
                    continue
                n += 1
                u += sum(ch.transmit(b if isinstance(b, rd.TxBlock) else rd.TxBlock(np.asarray(b)))[1]["uses"] for b in bs)
            out[cls] = u / n
        except Exception as e:
            out[cls] = None
            print("cost", p["id"], cls, repr(e)[:200], flush=True)
    return p["id"], out, 8 * (Path(G["states"]) / f"{p['id']}.bin").stat().st_size / SESSION


EASIER = {"iot-10": ["iot-20"], "iot-5": ["iot-20", "iot-10"], "iot-10-perda10": ["iot-20", "iot-10"], "wifi-5": ["wifi-10"], "wifi-10-perda10": ["wifi-10"]}
QUALITY = ["iot-20", "iot-10", "iot-10-perda10", "iot-5", "wifi-10", "wifi-10-perda10", "wifi-5"]


def test_job(x):
    pid, cell, limit, full, state_cost = x
    try:
        p = next(p for p in G["ps"] if p["id"] == pid)
        r = test(radio_for(p, cell), pid, cell, G["sample"][cell[0]], limit, full)
    except Exception as e:
        return {"profile": pid, "error": repr(e)[:200]}
    r.update(cost=r["uses"] + state_cost, full=full)
    return r


def cell_search(pool, cell, costs, rejected):
    """Cheapest-first search of one cell, in cost order; keeps every row tried. A profile rejected
    for the same class on an easier channel, or with more attempts, is not tried again."""
    cls, ch, g = cell
    stc = {pid: s for pid, _, s in costs}
    skip = set()
    for c2 in [ch] + EASIER.get(ch, []):
        for g2 in REGIMES:
            if g2 >= g:
                skip |= rejected.get((cls, c2, g2), set())
    order = sorted((c[cls] + s, pid) for pid, c, s in costs if c[cls] is not None and pid not in skip)
    rows, best = [], None
    for i in range(0, len(order), 16):
        if best and order[i][0] >= best["cost"]:  # the single-attempt cost is a lower bound: nothing cheaper is left
            break
        for r in pool.map(test_job, [(pid, cell, N, False, stc[pid]) for _, pid in order[i:i + 16]], chunksize=1):
            rows.append(r)
            if r.get("complete") and r["ok"] / r["n"] >= TARGET and (best is None or r["cost"] < best["cost"]):
                best = r
    rejected[cell] = {r["profile"] for r in rows if "ok" in r and not r["complete"] and r["ok"] / r["n"] < 0.98}  # clear failures only
    if best is None:  # nothing reaches the target: compare the most promising ones in full
        prev = [r for r in G["tried"] if r["cls"] == cls and r["profile"] in skip and r["ch"] in EASIER.get(ch, []) + [ch]]
        top, seen = [], set()
        # profiles still in play first; those rejected on easier channels only fill the remaining places
        for r in sorted((r for r in rows + prev if "ok" in r), key=lambda r: (r["profile"] in skip, -(r["ok"] + 1) / (r["n"] + 3), r["cost"])):
            if r["profile"] not in seen:
                seen.add(r["profile"])
                top.append(r["profile"])
        full = pool.map(test_job, [(pid, cell, 600, True, stc[pid]) for pid in top[:24]], chunksize=1)
        m = max((q["ok"] / q["n"] for q in full if "ok" in q), default=0)
        near = [q for q in full if "ok" in q and q["ok"] / q["n"] >= m - 0.005]  # within half a point of the best: cheapest
        best = min(near, key=lambda q: q["cost"]) if near else None
        rows += full
    G["tried"] += [{**r, "cls": cls, "ch": ch} for r in rows if "ok" in r]
    return best, rows


def load(a):
    G.update(cfg=json.load(open(a.config)), states=a.states)
    G["ps"] = system_profiles(G["cfg"], a.system)
    rows = [r for r in rows_of(a.rec)]
    for r in rows:
        r["cls"] = r["link"]
    random.Random(2).shuffle(rows)
    G["sample"] = {c: [r for r in rows if r["cls"] == c][:4000] for c in ("sensor", "watch", "wifi")}


def cmd_search(a):
    load(a)
    with get_context("fork").Pool(a.workers) as pool:
        costs = pool.map(cost_job, G["ps"], chunksize=1)
        print("costs", sum(c[1]["wifi"] is not None for c in costs), "of", len(costs), flush=True)
        out, rejected = {}, {}
        G["tried"] = []
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        for cell in sorted(CELLS, key=lambda c: (c[0], QUALITY.index(c[1]), -c[2])):
            if a.classes and cell[0] not in a.classes.split(","):
                continue
            best, rows = cell_search(pool, cell, costs, rejected)
            out["/".join(map(str, cell))] = {"best": best, "rows": rows}
            print(cell, best and {k: best[k] for k in ("profile", "n", "ok", "cost")}, len(rows), flush=True)
            json.dump({"costs": [list(c) for c in costs], "cells": out}, open(a.out, "w"), indent=1)
    json.dump({"costs": [list(c) for c in costs], "cells": out}, open(a.out, "w"), indent=1)


def budget_search(pool, cell, budget, costs):
    stc = {pid: s for pid, _, s in costs}
    cand = sorted(((c[cell[0]] + s, pid) for pid, c, s in costs if c[cell[0]] is not None and c[cell[0]] + s <= budget), reverse=True)
    res = pool.map(test_job, [(pid, cell, 400, True, stc[pid]) for _, pid in cand[:32]], chunksize=1)
    res = sorted((r for r in res if "ok" in r and r["cost"] <= budget), key=lambda r: (-r["ok"] / r["n"], r["cost"]))
    fin = [q for q in pool.map(test_job, [(r["profile"], cell, 2 * N, True, stc[r["profile"]]) for r in res[:8]], chunksize=1) if q["cost"] <= budget * 1.01]
    return min(fin, key=lambda q: (-q["ok"] / q["n"], q["cost"])) if fin else None, res + fin


def cmd_budget(a):
    """v2 with the conventional system's budget: the most reliable profile that costs no more."""
    load(a)
    conv, v2 = json.load(open(Path(a.cal) / "conv.json")), json.load(open(Path(a.cal) / "v2.json"))
    out = {}
    with get_context("fork").Pool(a.workers) as pool:
        for cell in CELLS:
            k = "/".join(map(str, cell))
            best, rows = budget_search(pool, cell, conv["cells"][k]["best"]["cost"], v2["costs"])
            e = v2["cells"][k]["best"]
            if best is None or best["ok"] / best["n"] < e["ok"] / e["n"] and e["cost"] <= conv["cells"][k]["best"]["cost"]:
                best = e
            out[k] = {"best": best, "rows": rows}
            print(cell, {q: best[q] for q in ("profile", "n", "ok", "cost")}, flush=True)
    json.dump({"cells": out}, open(a.out, "w"), indent=1)


def cmd_repair(a):
    """Cells without a profile at the target: also compare in full every profile whose test there was cut
    short and the 12 best on the same channel, then choose again by the same rule."""
    load(a)
    d = json.load(open(a.out))
    stc = {pid: s for pid, _, s in d["costs"]}
    with get_context("fork").Pool(a.workers) as pool:
        for k, c in d["cells"].items():
            if c["best"] and c["best"]["ok"] / c["best"]["n"] >= TARGET:
                continue
            cls, ch, g = k.split("/")
            here = {r["profile"]: r for r in c["rows"] if r.get("full")}
            cand = {r["profile"] for r in c["rows"] if "ok" in r} | ({c["best"]["profile"]} if c["best"] else set())
            same = sorted((r for q, e in d["cells"].items() if q.split("/")[1] == ch for r in e["rows"] + [e["best"]] if r and r.get("full", True) and "ok" in r and r["n"] >= 600), key=lambda r: -r["ok"] / r["n"])
            top = list(dict.fromkeys(r["profile"] for r in same))[:12]
            new = pool.map(test_job, [(p, (cls, ch, int(g)), 600, True, stc[p]) for p in sorted((cand | set(top)) - set(here))], chunksize=1)
            c["rows"] += new
            full = [r for r in list(here.values()) + new if "ok" in r]
            m = max(r["ok"] / r["n"] for r in full)
            old, c["best"] = c["best"], min((r for r in full if r["ok"] / r["n"] >= m - 0.005), key=lambda r: r["cost"])
            print(k, len(new), *[(b["profile"], b["ok"], b["n"], round(b["cost"])) for b in (old, c["best"]) if b], flush=True)
            json.dump(d, open(a.out, "w"), indent=1)


def cmd_plan(a):
    cal = {s: json.load(open(Path(a.cal) / f"{s}.json"))["cells"] for s in ("conv", "v1", "v2", "v2b")}
    plan = {}
    for sc, links in SCEN.items():
        for g in REGIMES:
            for s, cells in cal.items():
                ls = {cls: {"channel": ch, **{k: cells[f"{cls}/{ch}/{g}"]["best"][k] for k in ("profile", "cost", "ok", "n")},
                            "state_uses": 8 * (Path(a.states) / f"{cells[f'{cls}/{ch}/{g}']['best']['profile']}.bin").stat().st_size / SESSION} for cls, ch in links.items()}
                plan[f"{sc}/{g}/{s}"] = {"links": ls}
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()  # noqa: E731
    here = Path(__file__).resolve().parent
    frozen = {str(p.relative_to(here)): sha(p) for p in sorted(here.rglob("*.py"))} | {"sensors.json": sha(here / "sensors.json"), "config.json": sha(a.config), "final.jsonl": sha(a.final)}
    frozen |= {f"state {x['profile']}": sha(Path(a.states) / f"{x['profile']}.bin") for p in plan.values() for x in p["links"].values()}
    if a.phys:  # code of the systems under test (v1, v2, bench)
        frozen |= {"systems": hashlib.sha256("".join(f"{p.relative_to(a.phys)} {sha(p)}\n" for p in sorted(Path(a.phys).rglob("*.py"))).encode()).hexdigest()}
    json.dump({"plan": plan, "frozen": frozen}, open(a.out, "w"), indent=1)
    for k, v in plan.items():
        print(k, {c: (x["profile"], round(x["ok"] / x["n"], 3), round(x["cost"])) for c, x in v["links"].items()})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    for x in ("v2", "v1", "extra", "out", "rec", "config", "system", "states", "cal", "final", "phys", "classes"):
        ap.add_argument("--" + x)
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--cap", type=int, default=12000)
    a = ap.parse_args()
    {"config": cmd_config, "train": cmd_train, "search": cmd_search, "budget": cmd_budget, "repair": cmd_repair, "plan": cmd_plan}[a.cmd](a)
