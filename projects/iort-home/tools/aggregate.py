"""Aggregate the Home Assistant campaign: per scenario and system, summed over days.

  sensor delivery   accepted / sent and exact / sent on the sensor link; silent = accepted wrong
  ha_actions        1 - edit distance / reference actions (lights, switches, helpers, counters)
  tasks             correct / wrong / not completed, against the reference outcome of each task
  uses_per_msg      mean channel uses per message, per link class
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from score import compare  # noqa: E402


def main(base):
    base = Path(base)
    refs = {p.stem: json.load(open(p)) for p in (base / "ref").glob("*.json")}
    out = {}
    for scdir in sorted(p for p in base.iterdir() if p.is_dir() and p.name != "ref"):
        for sydir in sorted(p for p in scdir.iterdir() if p.is_dir()):
            agg = defaultdict(float)
            links = defaultdict(lambda: defaultdict(float))
            days = []
            for f in sorted(sydir.glob("*.json")):
                run = json.load(open(f))
                ref = refs[f.stem]
                days.append(f.stem)
                c = compare(ref, run)
                agg["ref_actions"] += c["reference_actions"]
                agg["edits"] += c["edits"]
                for k, t in run["tasks"].items():
                    rt = ref["tasks"].get(k)
                    if rt is None or rt["done"] is None:
                        continue  # only tasks the reference completed
                    agg["tasks"] += 1
                    d = t["done"]
                    if d is None:
                        agg["not_completed"] += 1
                    elif d == rt["done"]:
                        agg["correct"] += 1
                    else:
                        agg["wrong"] += 1
                agg["spurious"] += run["score"]["spurious_notifications"]
                for link, st in run["links"].items():
                    for k in ("sent", "accepted", "exact", "silent", "silent_wrong", "uses"):
                        links[link][k] += st.get(k, float("nan") if k == "silent_wrong" else 0)
                    links[link]["profile"] = st["profile"]
            res = {
                "days": days,
                "ha_action_accuracy": 1 - agg["edits"] / max(1, agg["ref_actions"]),
                "ha_reference_actions": int(agg["ref_actions"]),
                "tasks": int(agg["tasks"]), "correct": int(agg["correct"]), "wrong": int(agg["wrong"]),
                "not_completed": int(agg["not_completed"]), "spurious": int(agg["spurious"]),
                "links": {},
            }
            for link, st in links.items():
                n = max(1, st["sent"])
                res["links"][link] = {"profile": st["profile"], "sent": int(st["sent"]),
                                      "delivered": st["accepted"] / n, "exact": st["exact"] / n,
                                      "silent": int(st["silent"]),
                                      "silent_wrong": st["silent_wrong"], "uses_per_msg": st["uses"] / n}
            out[f"{scdir.name}/{sydir.name}"] = res
    (base / "summary.json").write_text(json.dumps(out, indent=1))
    for k, r in out.items():
        s = r["links"].get("sensor", {})
        ag = {l: round(v["delivered"] * 100, 1) for l, v in r["links"].items() if l != "sensor"}
        print(f"{k:24s} HA {100*r['ha_action_accuracy']:6.2f}% | tarefas {r['correct']}/{r['tasks']} "
              f"errada {r['wrong']} nao {r['not_completed']} | sensor entrega {100*s.get('delivered',0):5.1f}% "
              f"exata {100*s.get('exact',0):5.1f}% silenc {s.get('silent',0)} (conteudo errado {s.get('silent_wrong')}) usos {s.get('uses_per_msg',0):8.0f} | agentes {ag}")


if __name__ == "__main__":
    main(sys.argv[1])
