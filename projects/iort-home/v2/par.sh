#!/bin/bash
# par.sh <episodes> <outdir> <workers> <extra run.py args...>: one worker per Home Assistant instance
ep=$1; out=$2; w=$3; shift 3
mkdir -p $out; cd /content/iort/v2; export PYTHONPATH=/content/phys OMP_NUM_THREADS=1
for i in $(seq 0 $((w-1))); do
  python3 run.py --episodes ../data/iort2/$ep.jsonl --broker $((1900+i)) --part $i/$w --output $out/$i.jsonl --record $out/rec-$i.jsonl "$@" > $out/err-$i 2>&1 &
done
wait; tail -qn 3 $out/err-*; cat $out/[0-9].jsonl > $out/all.jsonl; cat $out/rec-*.jsonl > $out/rec.jsonl; wc -l $out/all.jsonl $out/rec.jsonl
