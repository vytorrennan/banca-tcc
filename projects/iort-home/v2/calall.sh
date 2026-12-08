export PYTHONWARNINGS=ignore; cd /content/iort/v2; export OMP_NUM_THREADS=1 TF_CPP_MIN_LOG_LEVEL=3; B=/content/phys:/content/sys/bench
for s in ${1:-v2 v1 conv}; do
  export PYTHONPATH=$B:/content/sys/$([ $s = v1 ] && echo v1 || echo v2)
  rm -f /content/states/*$([ $s = conv ] && echo structured-cbor || echo $([ $s = v1 ] && echo semlink || echo semcom))*; date; echo == $s
  python3 calib.py train --rec /content/o/train/rec.jsonl --config /content/config.json --system $s --states /content/states --workers 8 2>&1
  date
  python3 calib.py search --rec /content/o/cal/rec.jsonl --config /content/config.json --system $s --states /content/states --out /content/cal/$s.json --workers 8 2>&1
done
date
[ "$2" = nobudget ] && exit
export PYTHONPATH=$B:/content/sys/v2
python3 calib.py budget --rec /content/o/cal/rec.jsonl --config /content/config.json --system v2 --states /content/states --cal /content/cal --out /content/cal/v2b.json --workers 8 2>&1
