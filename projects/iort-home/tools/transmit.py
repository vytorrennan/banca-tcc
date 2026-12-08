"""Gateway, offline half: push a home's real Zigbee2MQTT messages through codec + channel.

For every event of the selected days, the sender of one registered sembench profile
(conventional baseline, v1 semlink or v2 semcom) encodes the message, sembench's own
Channel transmits each block, and an independent receiver rebuilt from the exported state
decodes it. The result is the stream Home Assistant would actually receive:

    {"i": index, "accepted": bool, "value": decoded message or null, "uses": channel uses,
     "exact": decoded == sent}

Only accepted messages are later published to MQTT; a confident wrong decode is delivered
as received (that is what a real receiver does).

Training follows sembench.experiment.run_profile: same settings, contract, training seed
and training split, so the state equals the one measured in the sembench runs.

Run v1 and v2 in separate processes: both ship a top-level package named `semcom`.
"""

import argparse
import copy
import gzip
import json
import random
import time
from pathlib import Path

import numpy as np
from sembench.channel import Channel
from sembench.core import TxBlock, resolve, seed
from sembench.data import PayloadView, read_manifest

ROOT = Path(__file__).resolve().parents[1]


def load_events(home, days):
    out = []
    with gzip.open(ROOT / "data" / "z2m" / "events" / f"{home}.jsonl.gz", "rt") as f:
        for line in f:
            e = json.loads(line)
            if e["ts"][:10] in days:
                out.append(e)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--channel", required=True, help="channel id from the config")
    ap.add_argument("--train", required=True)
    ap.add_argument("--home", default="rw110")
    ap.add_argument("--days", required=True, help="comma-separated YYYY-MM-DD")
    ap.add_argument("--output", required=True)
    ap.add_argument("--state-cache", default=str(ROOT / "runs" / "states"))
    a = ap.parse_args()

    cfg = json.loads(Path(a.config).read_text())
    prof = next(p for p in cfg["profiles"] if p["id"] == a.profile)
    chan = next(c for c in cfg["channels"] if c["id"] == a.channel)
    modality = "structured"
    settings = copy.deepcopy(prof.get("settings", {}))
    settings["contract"] = cfg["contracts"][modality]
    factory = resolve(prof["factory"])()

    cache = Path(a.state_cache) / f"{cfg['campaign']}--{prof['id']}.bin"
    t0 = time.time()
    if cache.exists():
        state = cache.read_bytes()
        sender = factory.sender_from_state(state, settings, modality)
    else:
        ts = seed(cfg["campaign"], "training", prof["id"], modality) % 2**32
        random.seed(ts)
        np.random.seed(ts)
        train = read_manifest(a.train, (modality,), load=False, verify=False)
        sender, state = factory.fit(PayloadView(train, Path(a.train).parent), settings, modality)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(state)
    receiver = factory.restore(bytes(state), copy.deepcopy(settings), modality)
    fit_s = time.time() - t0

    days = set(a.days.split(","))
    events = load_events(a.home, days)
    rng = np.random.default_rng(seed(cfg["campaign"], "replay", a.home, a.days, prof["id"], a.channel) % 2**63)
    channel = Channel(chan, rng)
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    n_acc = n_exact = n_silent = uses = 0
    t1 = time.time()
    with open(out, "w") as f:
        for i, e in enumerate(events):
            value = {"topic": e["topic"], "payload": e["payload"]}
            blocks = sender.encode(copy.deepcopy(value))
            blocks = [b if isinstance(b, TxBlock) else TxBlock(np.asarray(b)) for b in blocks]
            obs = []
            u = 0
            for b in blocks:
                o, cost = channel.transmit(b)
                u += cost["uses"]
                if o is not None:
                    obs.append(o)
            try:
                d = receiver.decode(obs)
                acc, val = bool(d.accepted), d.value
            except Exception:
                acc, val = False, None
            exact = acc and val == value
            n_acc += acc
            n_exact += exact
            n_silent += acc and not exact
            uses += u
            f.write(json.dumps({"i": i, "accepted": acc, "exact": exact, "uses": u,
                                "value": val if acc else None}, separators=(",", ":"),
                               default=str) + "\n")
    meta = {"config": a.config, "campaign": cfg["campaign"], "profile": prof["id"],
            "family": prof["family"], "channel": chan, "home": a.home, "days": sorted(days),
            "events": len(events), "accepted": n_acc, "exact": n_exact, "silent": n_silent,
            "mean_uses": uses / max(1, len(events)), "state_bytes": len(state),
            "fit_s": round(fit_s, 1), "run_s": round(time.time() - t1, 1)}
    Path(str(out) + ".meta.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
