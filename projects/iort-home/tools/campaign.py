"""Home Assistant campaign (phases B + C1, and C2 with --agents gazebo).

For each scenario (a pair of home links: Zigbee/BLE-like for sensors and the watch,
Wi-Fi for robot, arm and cameras), each system uses the profile sembench's calibration
rule picks for that channel on the CASAS development results: the cheapest profile with
>= 99 % delivery at session 10 000 (a permanently installed home), or the most reliable one
if none reaches it. Conventional = the cheapest conventional family meeting the target.

Runs are sequential (one Home Assistant), resumable, one output file per run:
  runs/campaign/<agents>/<scenario>/<system>/<day>.json
The reference (ideal links) for each day is runs/campaign/<agents>/ref/<day>.json.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJ = ROOT.parent
PY = str(PROJ / "semantic-communication-evaluation" / ".venv" / "bin" / "python")
SCENARIOS = {
    "moderado": {"sensor": "iot-20", "watch": "iot-20", "robot": "wifi-10", "arm": "wifi-10", "camera": "wifi-10"},
    "severo": {"sensor": "iot-10", "watch": "iot-10", "robot": "wifi-5", "arm": "wifi-5", "camera": "wifi-5"},
    "extremo": {"sensor": "iot-5", "watch": "iot-5", "robot": "wifi-5", "arm": "wifi-5", "camera": "wifi-5"},
}
SYSTEMS = {
    "convencional": {"families": ["rs", "conv", "ldpc5g", "polar5g"], "config": "runs/casas-v2-baselines.json",
                     "path": PROJ / "semantic-communication-v2"},
    "v1": {"families": ["semlink"], "config": "runs/casas-v1.json", "path": PROJ / "semantic-communication"},
    "v2": {"families": ["semcom"], "config": "runs/casas-v2-baselines.json", "path": PROJ / "semantic-communication-v2"},
}
TARGET, SESSION = 0.99, 10000


def pick(rows, families, channel):
    cand = [r for r in rows if r["family"] in families and r["condition"] == channel and r["clean_failures"] == 0]
    if not cand:
        return None
    cost = lambda r: r["uses_mean"] + r["state_bits"] / SESSION
    ok = [r for r in cand if r["success"] >= TARGET]
    w = min(ok, key=cost) if ok else max(cand, key=lambda r: (r["success"], -cost(r)))
    return {"profile": w["profile"], "family": w["family"], "dev_success": w["success"], "dev_cost": cost(w)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", required=True, help="CASAS development summary (sembench rows)")
    ap.add_argument("--days", default="2015-01-04,2015-01-09,2015-01-13")
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    ap.add_argument("--systems", default=",".join(SYSTEMS))
    ap.add_argument("--agents", choices=["sim", "gazebo"], default="sim")
    ap.add_argument("--plan-only", action="store_true")
    a = ap.parse_args()
    rows = json.load(open(a.summary))
    base = ROOT / "runs" / "campaign" / a.agents
    plan = {}
    for sc in a.scenarios.split(","):
        for sy in a.systems.split(","):
            prof = {link: pick(rows, SYSTEMS[sy]["families"], ch) for link, ch in SCENARIOS[sc].items()}
            plan[f"{sc}/{sy}"] = prof
    base.mkdir(parents=True, exist_ok=True)
    (base / "plan.json").write_text(json.dumps({"scenarios": SCENARIOS, "plan": plan}, indent=1))
    for k, v in plan.items():
        print(k, {l: (p["profile"], round(p["dev_success"], 3)) if p else None for l, p in v.items()})
    if a.plan_only:
        return
    env = dict(os.environ, OMP_NUM_THREADS="1", TF_CPP_MIN_LOG_LEVEL="3")
    for day in a.days.split(","):
        ref = base / "ref" / f"{day}.json"
        if not ref.exists():
            env["PYTHONPATH"] = str(ROOT / ".pylib")
            subprocess.run([PY, str(ROOT / "tools" / "iort_sim.py"), "--agents", a.agents, "--days", day,
                            "--output", str(ref)], env=env, check=True)
        for k, prof in plan.items():
            sc, sy = k.split("/")
            out = base / sc / sy / f"{day}.json"
            if out.exists() or any(p is None for p in prof.values()):
                continue
            env["PYTHONPATH"] = f"{ROOT / '.pylib'}:{SYSTEMS[sy]['path']}"
            cmd = [PY, str(ROOT / "tools" / "iort_sim.py"), "--agents", a.agents, "--days", day,
                   "--config", str(ROOT / SYSTEMS[sy]["config"]),
                   "--profiles", json.dumps({l: p["profile"] for l, p in prof.items()}),
                   "--channels", json.dumps(SCENARIOS[sc]), "--output", str(out)]
            if sy == "convencional":
                # each conventional family may be best on a different link: one config holds all
                pass
            print(">>", k, day, flush=True)
            subprocess.run(cmd, env=env, check=True)


if __name__ == "__main__":
    sys.exit(main())
