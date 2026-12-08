#!/bin/bash
# worker.sh <local instance> <global index> <global workers> <episodes> <out> <config list file> [gazebo: 1]
i=$1; k=$2; K=$3; ep=$4; out=$5; list=$6; gz=$7
cd /content/iort/v2; export OMP_NUM_THREADS=1 PYTHONWARNINGS=ignore TF_CPP_MIN_LOG_LEVEL=3
while read -r sc g s; do
  d=$out/$sc-$g-$s; mkdir -p $d
  export PYTHONPATH=/content/phys:/content/sys/bench:/content/sys/$([ "$s" = v1 ] && echo v1 || echo v2)
  extra=(); [ "$s" != ref ] && extra=(--plan /content/plan.json --states /content/states)
  [ -n "$gz" ] && extra+=(--gz $((7101+i)))
  for try in 1 2 3; do  # resumable: finished episodes are skipped
    python3 run.py --episodes $ep --config /content/config.json --broker $((1900+i)) --part $k/$K --system $s --scenario $sc --regime $g --output $d/$k.jsonl "${extra[@]}" >> $d/err-$k 2>&1 && break
    sleep 3
  done
done < $list
