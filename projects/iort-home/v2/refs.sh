cd /content; bash iort/v2/vm.sh 7; cd iort/v2; rm -rf /content/o; bash par.sh development /content/o/dev1 7; bash par.sh development /content/o/dev2 5; bash par.sh calibration /content/o/cal 7; bash par.sh train /content/o/train 7
python3 - <<P
import json
a={json.loads(l)["id"]:json.loads(l) for l in open("/content/o/dev1/all.jsonl")}; b={json.loads(l)["id"]:json.loads(l) for l in open("/content/o/dev2/all.jsonl")}
for k in a:
    x,y=dict(a[k]),dict(b[k]); x.pop("wall_s"),y.pop("wall_s"); print("same" if x==y else "DIFF "+k+str([q for q in x if x[q]!=y[q]]),end=" ")
from collections import Counter
for s in ("cal","train"):
    R=[json.loads(l) for l in open("/content/o/%s/all.jsonl"%s)]
    print(s,Counter((r["activity"],r["result"]) for r in R),[ (r["id"],r["result"],r["unsafe"],r["sim_s"]) for r in R if r["result"]!="correct"][:30])
P
python3 calib.py config --phys /content/phys --v2 /content/sys/cfg/official-iort-telemetry.json --v1 /content/sys/cfg/casas-v1.json --extra /content/sys/cfg/casas-v2-baselines.json --out /content/config.json
