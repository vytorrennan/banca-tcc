# gztest.sh <workers>: Gazebo runs of the first development episodes, in parallel
W=$1; cd /content/iort/v2; export PYTHONPATH=/content/phys OMP_NUM_THREADS=1; rm -f /tmp/g1-*.jsonl
for i in $(seq 0 $((W-1))); do timeout 1500 python3 run.py --episodes /tmp/gzdev.jsonl --broker $((1900+i)) --part $i/$W --output /tmp/g1-$i.jsonl --gz $((7101+i)) 2>&1 | tail -12 & done; wait
cat /tmp/g1-?.jsonl > /tmp/g1.jsonl; python3 - <<P
import json
for l in open("/tmp/g1.jsonl"):
    r=json.loads(l); print(r["activity"],r["id"],r["result"],r["unsafe"],r["closed"],r["sim_s"],r["messages"],r["wall_s"],r["grasp"])
P
