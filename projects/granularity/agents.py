"""Redundancy between heterogeneous agents of the IoRT home, at three granularities.

Measured on the agent messages of the Home Assistant campaign (development day 2015-01-04,
reference run) with the v2 coder and the profiles the campaign used:

  campo     fields that the orchestrator already holds from another agent are omitted
            (task object and room come from the watch request; agent identity and camera
            room come from the topic): source bits and channel uses saved per message.
  evento    the person's presence in the delivery room is observed both by the room
            camera (Wi-Fi, request + report) and by the room's motion sensors (IoT link,
            already transmitted for the lighting automations): confirmation probability
            and channel uses of camera only, sensor only and either one, with the
            per-link delivery measured in the campaign.
  atividade the activity outcome depends only on milestone reports; intermediate
            'navigating' reports are telemetry: share of messages and channel uses.

Output: results/agents.json
"""

import json
from pathlib import Path

import numpy as np
from sembench.channel import Channel

from semcom.phy import PolarPhy
from semcom.sources import StructuredSource

ROOT = Path(__file__).resolve().parent
IORT = ROOT.parent / "iort-home"
WIFI = {"id": "wifi-5", "link": "wifi", "esn0_db": 5}
IOT = {"id": "iot-5", "link": "iot", "esn0_db": 5}
# v2 profiles of the campaign (severo/extremo): agents p2000 r0.5 m1 on Wi-Fi; watch p0 r0.05 m1 on IoT
PROFILES = {"wifi": ({"prior": 2000}, 0.5, WIFI), "iot": ({"prior": 0, "skeletons": 0}, 0.05, IOT)}


def kind(v):
    t = v["topic"].split("/")
    return t[1] + "/" + (t[2] if t[1] == "up" else t[2].split("_")[0])


def reduce_fields(v):
    """Drop fields the receiver already knows from another agent or from the topic."""
    v = json.loads(json.dumps(v))
    p, k = v["payload"], kind(v)
    drop = {
        "up/robot": ("robot", "object"),       # identity in topic; object set by the watch request
        "up/arm": ("arm", "object"),
        "up/camera": ("camera", "room"),       # camera id and room in topic
        "down/watch": ("object", "room"),      # the watch issued the request it is notified about
    }.get(k, ())
    for f in drop:
        p.pop(f, None)
    return v


def uses_of(src, phy, cfg, v):
    bits = src.encode(v)
    blocks = phy.encode(bits)
    ch = Channel(dict(cfg), np.random.default_rng(0))
    from sembench.core import TxBlock
    return len(bits), sum(ch.transmit(TxBlock(b, kind="bits", bits_per_symbol=1))[1]["uses"] for b in blocks)


def link_of(v):
    return "iot" if kind(v) in ("up/watch", "down/watch") else "wifi"


def main():
    data = json.loads((ROOT / "data" / "agentes.json").read_text())
    train, msgs = data["train"], data["eval"]
    out = {"messages": len(msgs)}

    # ---------------------------------------------------------------- campo + atividade
    rows = {}
    for variant, f in (("completo", lambda v: v), ("campo", reduce_fields)):
        for link, (settings, rate, cfg) in PROFILES.items():
            src = StructuredSource(settings)
            state = src.train([f(v) for v in train if link_of(v) == link])
            src = StructuredSource(settings, state)
            phy = PolarPhy(rate, 1, 1)
            for i, v in enumerate(msgs):
                if link_of(v) != link:
                    continue
                b, u = uses_of(src, phy, cfg, f(v))
                rows.setdefault(i, {"kind": kind(v), "link": link,
                                    "state": v["payload"].get("state") or v["payload"].get("cmd")
                                    or v["payload"].get("event") or v["payload"].get("notify") or "report"})
                rows[i][variant] = {"bits": b, "uses": u}
    by = {}
    for r in rows.values():
        k = r["kind"]
        a = by.setdefault(k, {"n": 0, "bits": 0, "bits_campo": 0, "uses": 0, "uses_campo": 0})
        a["n"] += 1
        a["bits"] += r["completo"]["bits"]
        a["bits_campo"] += r["campo"]["bits"]
        a["uses"] += r["completo"]["uses"]
        a["uses_campo"] += r["campo"]["uses"]
    tot = {k: sum(a[k] for a in by.values()) for k in ("n", "bits", "bits_campo", "uses", "uses_campo")}
    out["campo"] = {"por_tipo": by, "total": tot}
    nav = [r for r in rows.values() if r["state"] == "navigating"]
    out["atividade"] = {
        "navigating": len(nav), "mensagens": len(rows),
        "uses_navigating": sum(r["completo"]["uses"] for r in nav),
        "uses_total": tot["uses"],
    }

    # ---------------------------------------------------------------- evento
    summary = json.loads((IORT / "runs" / "campaign" / "sim" / "summary.json").read_text())
    ev = {}
    for key, r in summary.items():
        sc, sy = key.split("/")
        if sy == "v1":
            continue
        L = r["links"]
        p_cam = L["camera"]["delivered"] * L["camera"]["delivered"]  # request down + report up
        p_sen = L["sensor"]["delivered"]
        ev[key] = {
            "p_camera": p_cam, "p_sensor": p_sen, "p_either": 1 - (1 - p_cam) * (1 - p_sen),
            "uses_camera": 2 * L["camera"]["uses_per_msg"],
            "checks": L["camera"]["sent"],
        }
    out["evento"] = ev
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "agents.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
