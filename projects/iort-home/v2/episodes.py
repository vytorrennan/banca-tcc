"""Episodes of the second IoRT campaign: real homes, real moments, real falls, real speech.

One episode is one real home (CASAS) at one real moment: a resident-annotated activity that
plausibly starts a shared task. It holds the last CONTEXT real sensor events before that
moment (to bring Home Assistant to the state the house was in) and the real events of the
following WINDOW seconds, which keep arriving while robots, watch and devices work.

Trigger (CASAS label -> shared activity):
  Morning_Meds, Evening_Meds, Take_Medicine            medication
  Watch_TV, Relax, Read                                 fetch
  Drink                                                 coffee (utterance: MASSIVE pt-PT iot_coffee)
  Entertain_Guests                                      visitor
  Bed_Toilet_Transition                                 fall   (acceleration: BITS-2 wrist falls)
  Leave_Home                                            find
That the activity is asked of the robots is the scenario's assumption; moment, home, person's
room and every sensor message are real.

Homes are split by a hash of their name, never by content: no home is in two splits.
"""

import csv
import glob
import gzip
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SALT = "iort2-homes-1"
SPLITS = [("train", 26), ("calibration", 15), ("development", 8), ("final", 32)]
PER_HOME = {"train": 2, "calibration": 2, "development": 1, "final": 2}  # per home and activity
CONTEXT, WINDOW, MAX_WINDOW_EVENTS = 60, 420, 120
TRIGGER = {"Morning_Meds": "medication", "Evening_Meds": "medication", "Take_Medicine": "medication",
           "Watch_TV": "fetch", "Relax": "fetch", "Read": "fetch", "Drink": "coffee",
           "Entertain_Guests": "visitor", "Bed_Toilet_Transition": "fall", "Leave_Home": "find"}
ACTIVITIES = ["fetch", "medication", "coffee", "visitor", "fall", "find"]
FETCH = ["traz-me {o}", "podes trazer {o} por favor", "robô vai buscar {o} à cozinha", "preciso de {o}", "quero {o} aqui"]
FIND = ["onde está {o}", "não encontro {o}", "procura {o} por favor", "viste {o}"]
PT = {"cup": "a chávena", "bottle": "a garrafa de água", "mug": "a caneca", "keys": "as chaves", "glasses": "os óculos",
      "phone": "o telemóvel", "remote": "o comando", "book": "o livro"}


def h(*p):
    return int(hashlib.sha256("|".join(map(str, p)).encode()).hexdigest()[:15], 16)


def room(name):
    """Canonical room of a CASAS sensor name."""
    n = name.replace("_", "")
    for keys, r in ((("bath", "toilet", "shower"), "bathroom"), (("kitchen", "dining", "laundry"), "kitchen"),
                    (("bed", "office", "work", "sewing"), "bedroom"), (("living", "lounge"), "living"),
                    (("hall", "entry", "door"), "hall")):
        if any(k in n for k in keys):
            return r
    return "living"


def split_of(homes):
    order = sorted(homes, key=lambda x: h(SALT, x))
    out, i = {}, 0
    for s, n in SPLITS:
        for x in order[i:i + n]:
            out[x] = s
        i += n
    return out


def load(home):
    with gzip.open(ROOT / "data" / "z2m" / "events" / f"{home}.jsonl.gz", "rt") as f:
        return [json.loads(l) for l in f]


def ts(s):
    return datetime.fromisoformat(s.replace("Z", ""))


def falls():
    """25 consecutive linear-acceleration samples (g) around each recorded fall's peak, per volunteer."""
    out = defaultdict(list)
    for p in sorted(glob.glob(str(ROOT / "data/raw/bits2/x/Dataset/fall/*/*.csv"))):
        a = []
        for r in csv.reader(open(p)):
            if len(r) >= 6 and r[5] == "acc":
                try:
                    v = [float(x) / 9.81 for x in r[1:4]]
                except ValueError:
                    continue
                if all(math.isfinite(x) for x in v):
                    a.append(v)
        if len(a) < 30:
            continue
        m = [math.hypot(*v) for v in a]
        k = max(range(len(m)), key=m.__getitem__)
        if not 1.0 <= m[k] <= 16:  # keep a visible impact, drop sensor glitches
            continue
        i = min(max(0, k - 10), len(a) - 25)
        out[Path(p).parent.name].append([[round(x, 3) for x in v] for v in a[i:i + 25]])
    return out


def home_episodes(args):
    home, split, fall_bank, coffee = args
    ev = load(home)
    cand = defaultdict(list)
    for i, e in enumerate(ev):
        lab = e.get("activity") or ""
        if lab.endswith('="begin"') and lab.split("=")[0] in TRIGGER and i >= CONTEXT:
            cand[TRIGGER[lab.split("=")[0]]].append(i)
    out = []
    for act in ACTIVITIES:
        chosen = sorted(cand[act], key=lambda i: h(SALT, home, act, ev[i]["ts"]))[:PER_HOME[split]]
        for i in sorted(chosen):
            t0 = ts(ev[i]["ts"])
            eid = f"{home}-{act}-{ev[i]['ts'][:19]}"
            ctx = ev[i - CONTEXT:i + 1]
            win = []
            for e in ev[i + 1:i + 1 + MAX_WINDOW_EVENTS]:
                dt = (ts(e["ts"]) - t0).total_seconds()
                if dt > WINDOW:
                    break
                win.append([round(max(0.0, dt), 3), {"topic": e["topic"], "payload": e["payload"]}])
            rm = None
            for e in reversed(ctx):
                if e["payload"].get("occupancy"):
                    rm = room(e["topic"].split("/", 1)[1])
                    break
            s = h(SALT, eid)
            u = lambda k, n: h(SALT, eid, k) % n  # noqa: E731
            spec = {"id": eid, "home": home, "split": split, "activity": act, "label": ev[i]["activity"].split("=")[0],
                    "t0": ev[i]["ts"], "room": rm or "living", "seed": s % 2**31,
                    "context": [{"topic": e["topic"], "payload": e["payload"]} for e in ctx], "events": win}
            if act == "fetch":
                spec["obj"] = ["cup", "bottle", "mug"][u("obj", 3)]
                spec["utter"] = FETCH[u("ut", len(FETCH))].format(o=PT[spec["obj"]])
            elif act == "find":
                spec["obj"] = ["keys", "glasses", "phone", "remote", "book"][u("obj", 5)]
                spec["utter"] = FIND[u("ut", len(FIND))].format(o=PT[spec["obj"]])
            elif act == "coffee":
                spec["utter"] = coffee[split][u("ut", len(coffee[split]))]
            elif act == "visitor":
                spec["admit"] = u("admit", 10) < 7
                spec["utter"] = "podes abrir a porta" if spec["admit"] else "agora não posso volte mais tarde"
            elif act == "fall":
                spec["cancel"] = u("cancel", 2) == 0
                spec["acc"] = fall_bank[split][u("acc", len(fall_bank[split]))]
                spec["utter"] = "estou bem foi só um susto"
            out.append(spec)
    return out


def main():
    homes = sorted(p.name[:-9] for p in (ROOT / "data/z2m/events").glob("*.jsonl.gz"))
    sp = split_of(homes)
    names = [s for s, _ in SPLITS]
    fb = defaultdict(list)  # volunteers are split too
    for user, xs in falls().items():
        fb[names[h(SALT, user) % 4]].extend(xs)
    utt = sorted({json.loads(l)["utt"] for l in open(next((ROOT / "data/raw/massive/x").rglob("pt-PT.jsonl")))
                  if json.loads(l)["intent"] == "iot_coffee"})
    cf = defaultdict(list)
    for x in utt:
        cf[names[h(SALT, x) % 4]].append(x)
    with get_context("fork").Pool(6) as pool:
        eps = [e for r in pool.imap(home_episodes, [(x, sp[x], fb, cf) for x in homes]) for e in r]
    out = ROOT / "data" / "iort2"
    out.mkdir(exist_ok=True)
    rep = {"homes": sp, "falls": {k: len(v) for k, v in fb.items()}, "coffee": {k: len(v) for k, v in cf.items()}, "splits": {}}
    for s in names:
        rows = [e for e in eps if e["split"] == s]
        p = out / f"{s}.jsonl"
        p.write_text("".join(json.dumps(e, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n" for e in rows))
        rep["splits"][s] = {"episodes": len(rows), "homes": len({e["home"] for e in rows}),
                            "by_activity": {a: sum(e["activity"] == a for e in rows) for a in ACTIVITIES},
                            "real_events": sum(len(e["context"]) + len(e["events"]) for e in rows),
                            "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    (out / "report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: v for k, v in rep.items() if k != "homes"}, indent=1))


if __name__ == "__main__":
    main()
