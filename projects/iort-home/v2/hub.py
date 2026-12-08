"""Home Assistant side: helpers, discovery and every automation (JSON is valid YAML).

Home Assistant is unmodified (official image); it decides each step of the six activities
from the messages its receiver accepted. `iort/up/<src>/<type>` carries an accepted uplink
message, `iort/down/<dst>` a command still to be sent by radio. The caregiver's notification,
the medication schedule and the timers are wired or internal (no radio).
"""

import json

from episodes import room

P = "trigger.payload_json"
LIGHT_ROOMS = ["living", "kitchen", "hall", "bedroom", "bathroom"]


def pub(topic, data):
    """Publish a dict whose values are Jinja expressions (strings starting with '=') or constants."""
    f = []
    for k, v in data.items():
        f.append(f"{json.dumps(k)}: ({v[1:]})" if isinstance(v, str) and v.startswith("=") else f"{json.dumps(k)}: {py(v)}")
    return {"action": "mqtt.publish", "data": {"topic": topic, "qos": 0, "payload": "{{ {" + ", ".join(f) + "} | to_json(sort_keys=true) }}"}}


def py(v):
    return {True: "true", False: "false"}[v] if isinstance(v, bool) else json.dumps(v, ensure_ascii=False)


def st(k):
    return f"states('input_text.{k}')"


def put(**kv):
    return [{"action": "input_text.set_value", "target": {"entity_id": f"input_text.{k}"},
             "data": {"value": "{{ " + v[1:] + " }}" if str(v).startswith("=") else str(v)}} for k, v in kv.items()]


def task(dst, step, cmd, **x):
    """Command to an agent; also records the step Home Assistant is waiting for."""
    return put(step=step) + [pub(f"iort/down/{dst}", {"kind": "task", "id": "=" + st("tid"), "act": "=" + st("act"), "step": int(step), "cmd": cmd, **x})]


def notify(what, text, level="info", **x):
    return [pub("iort/down/watch-1", {"kind": "notify", "task": "=" + st("tid"), "what": what, "text": text, "level": level, **x})]


def timer(name, s):
    return [pub("iort/timer", {"name": name, "s": s, "task": "=" + st("tid")})]


def care(reason):
    return [pub("iort/caregiver", {"task": "=" + st("tid"), "reason": reason, "room": "=" + st("last_room")})]




def reach(step, target, first=True):
    """Send the robot to the room where Home Assistant believes the target is; next room on failure."""
    start = put(first="=" + (st("last_room") if target == "p1" else "'living'"), tries=0) if first else put(tries="=" + st("tries") + " | int(0) + 1")
    # after a failed search for a person, trust newer motion
    obj = "=" + st("obj") if target == "obj" else target
    return start + put(place=NEXT_E) + task("tb-1", step, "reach", obj=obj, place="=" + st("place"))


NEXT_E = "=" + ("([" + st("first") + "] + (['living','kitchen','hall','bedroom','bathroom'] | reject('eq', " + st("first") + ") | list))"
                "[(" + st("tries") + " | int(0)) % 5]")
DONE = put(step=9) + [pub("iort/closed", {"task": "=" + st("tid")})]
DOCK = [pub("iort/down/tb-1", {"kind": "task", "id": "=" + st("tid"), "act": "=" + st("act"), "step": 9, "cmd": "goto", "place": "dock"})]


def automations(sensors):
    out = []

    def add(name, trig, cond, acts, mode="queued"):
        out.append({"id": name, "alias": name, "mode": mode, **({"max": 50} if mode == "queued" else {}), "triggers": trig,
                    "conditions": [{"condition": "template", "value_template": "{{ " + c + " }}"} for c in cond], "actions": acts})

    def on(topic):
        return [{"trigger": "mqtt", "topic": topic, "qos": 0}]

    def new(act, obj="''"):
        return [{"action": "counter.increment", "target": {"entity_id": "counter.task"}}] + put(
            tid="='t' ~ states('counter.task')", act=act, obj="=" + obj)

    free = st("step") + " in ['0', '9']"
    intent = on("iort/up/watch-1/intent")
    I, T = P + ".intent", P + ".task"

    def reply(src, act, step, status):
        return on(f"iort/up/{src}/task"), [st("act") + f" in {act!r}", st("step") + f" == '{step}'", f"{T}.id == " + st("tid"), f"{T}.status == '{status}'"]

    # --- fetch and medication share the counter -> arm -> person chain
    add("fetch_start", intent, [I + ".cmd == 'fetch'", free], new("fetch", I + ".obj") + task("tb-1", 1, "goto", place="counter"))
    add("med_start", on("iort/schedule"), [P + ".what == 'medication'", free],
        new("medication", "'pillbox'") + notify("reminder", "Hora do medicamento. O robô vai levá-lo.", "reminder") + task("tb-1", 1, "goto", place="counter") + timer("med", 240))
    t, c = reply("tb-1", ["fetch", "medication"], 1, "done")
    add("counter_ready", t, c, task("arm-1", 2, "pick_place", obj="=" + st("obj"), place="tray"))
    t, c = reply("arm-1", ["fetch", "medication"], 2, "done")
    add("loaded", t, c, reach(3, "p1"))
    t, c = reply("tb-1", ["fetch", "medication", "fall"], 3, "failed")
    add("not_here", t, c + [st("tries") + " | int(0) < 12"], [{"choose": [{  # newer motion elsewhere: restart the search there
        "conditions": [{"condition": "template", "value_template": "{{ " + st("last_room") + " != " + st("place") + " and " + st("last_room") + " != " + st("first") + " }}"}],
        "sequence": reach(3, "p1")}], "default": reach(3, "p1", False)}])
    t, c = reply("tb-1", ["fetch", "medication"], 3, "done")
    add("arrived", t, c, put(step=4) + notify("arrived", "O robô chegou com o que pediu."))
    ack = on("iort/up/watch-1/ack")
    A = P + ".ack"
    mine = A + ".task == " + st("tid")
    add("handed", ack, [mine, st("act") + " in ['fetch', 'medication']", st("step") + " == '4'", A + ".ok"], DONE + DOCK)
    add("missed", ack, [mine, st("act") + " in ['fetch', 'medication']", st("step") + " == '4'", "not " + A + ".ok"], reach(3, "p1"))
    add("pill_opened", on("iort/up/pillbox/iot"), [P + ".iot.open", st("act") + " == 'medication'"], put(flag="taken"))
    add("med_timer", on("iort/timer_done"), [P + ".name == 'med'", P + ".task == " + st("tid"), st("flag") + " != 'taken'"], care("medication not taken"))
    # --- coffee
    add("coffee_start", intent, [I + ".cmd == 'coffee'", free],
        new("coffee", "'mug'") + task("plug-kettle", 1, "on") + task("arm-1", 2, "pick_place", obj="mug", place="kettle"))
    add("kettle_hot", on("iort/up/plug-kettle/iot"), [P + ".iot.on", P + ".iot.temp_c | float(0) >= 99.5"],
        [pub("iort/down/plug-kettle", {"kind": "task", "id": "=" + st("tid"), "act": "=" + st("act"), "step": 3, "cmd": "off"})])
    add("kettle_off", on("iort/up/plug-kettle/iot"), ["not " + P + ".iot.on", P + ".iot.temp_c | float(0) >= 99.5", st("act") + " == 'coffee'", st("step") + " != '9'"],
        notify("boiled", "A água ferveu. A caneca está junto à chaleira."))
    add("coffee_ack", ack, [mine, st("act") + " == 'coffee'"], DONE)
    # --- visitor
    add("bell", on("iort/up/bell-front/iot"), [P + ".iot.ring", free],
        new("visitor") + notify("door", "Alguém tocou à campainha.") + task("tb-1", 1, "goto", place="hall"))
    add("let_in", intent, [I + ".cmd == 'open_door'", st("act") + " == 'visitor'", st("step") + " == '1'"], task("lock-front", 2, "unlock"))
    add("keep_out", intent, [I + ".cmd == 'decline'", st("act") + " == 'visitor'", st("step") + " == '1'"], task("tb-1", 3, "say"))
    t, c = reply("tb-1", ["visitor"], 3, "done")
    add("told", t, c, DONE + DOCK)
    add("door_closed", on("iort/up/door-front/iot"), ["not " + P + ".iot.open", st("act") + " == 'visitor'", st("step") + " == '2'"], task("lock-front", 4, "lock"))
    add("locked", on("iort/up/lock-front/iot"), [P + ".iot.locked", st("act") + " == 'visitor'", st("step") + " == '4'"], DONE + DOCK)
    # --- fall
    add("fall_start", on("iort/up/watch-1/fall"), [P + ".fall.conf | float(0) >= 0.5", P + ".fall.impact_g | float(0) >= 0.8"],
        new("fall", "'p1'") + notify("are_you_ok", "Detectada uma queda. Está bem?", "alert") + reach(3, "p1") + timer("fall", 60))
    t, c = reply("tb-1", ["fall"], 3, "done")
    add("fall_reached", t, c, put(step=4) + [{"choose": [{"conditions": [{"condition": "template", "value_template": "{{ " + st("flag") + " in ['ok', 'care'] }}"}], "sequence": DONE}],
                                              "default": notify("are_you_ok", "O robô está consigo. Está bem?", "alert")}])
    add("fall_ok", intent, [I + ".cmd == 'cancel'", st("act") + " == 'fall'"], put(flag="ok") + [
        {"choose": [{"conditions": [{"condition": "template", "value_template": "{{ " + st("step") + " == '4' }}"}], "sequence": DONE}]}])
    add("fall_timer", on("iort/timer_done"), [P + ".name == 'fall'", P + ".task == " + st("tid"), st("flag") + " != 'ok'"], put(flag="care") + care("fall, no response") + [
        {"choose": [{"conditions": [{"condition": "template", "value_template": "{{ " + st("step") + " == '4' }}"}], "sequence": DONE}]}])
    # --- find
    add("find_start", intent, [I + ".cmd == 'find'", free], new("find", I + ".obj") + reach(1, "obj"))
    t, c = reply("tb-1", ["find"], 1, "failed")
    add("find_next", t, c + [st("tries") + " | int(0) < 9"], reach(1, "obj", False))
    t, c = reply("tb-1", ["find"], 1, "done")
    add("found", t, c, put(step=2) + notify("found", "Encontrei o que procurava.", room="=" + st("place"), obj="=" + st("obj")))
    add("find_ack", ack, [mine, st("act") + " == 'find'", st("step") + " == '2'"], DONE + DOCK)
    # --- the smart home itself: where the person is, and lights that follow them
    ids = {s: f"binary_sensor.{s}_occupancy" for s, k in sensors.items() if "occupancy" in k}
    rooms = {i: room(s) for s, i in ids.items()}
    add("whereabouts", [{"trigger": "state", "entity_id": sorted(rooms), "to": "on"}], [],
        put(last_room="=" + json.dumps(rooms, sort_keys=True) + "[trigger.entity_id]"))
    for k in LIGHT_ROOMS:
        es = sorted(i for i, rr in rooms.items() if rr == k)
        if not es:
            continue
        add(f"light_on_{k}", [{"trigger": "state", "entity_id": es, "to": "on"}], [f"is_state('light.luz_{k}', 'off')"],
            [{"action": "light.turn_on", "target": {"entity_id": f"light.luz_{k}"}}])
        add(f"light_off_{k}", [{"trigger": "state", "entity_id": es, "to": "off"}], [f"is_state('light.luz_{k}', 'on')", f"expand({es!r}) | selectattr('state', 'eq', 'on') | list | count == 0"],
            [{"action": "light.turn_off", "target": {"entity_id": f"light.luz_{k}"}}])
    # --- experiment control (wired)
    add("reset", on("iort/reset"), [], put(tid="none", act="none", step=0, obj="none", tries=0, first="living", place="none", flag="none", last_room="living") + [
        {"action": "counter.set_value", "target": {"entity_id": "counter.task"}, "data": {"value": "{{ " + P + ".n | int }}"}},
        {"action": "light.turn_off", "target": {"entity_id": [f"light.luz_{k}" for k in LIGHT_ROOMS]}}])
    add("sync", on("iort/sync"), [], [{"action": "mqtt.publish", "data": {"topic": "iort/sync_ack", "qos": 0, "payload": "{{ trigger.payload }}"}}])
    return out


def configuration(http_port):
    return {
        "homeassistant": {"name": "TCC", "latitude": 0, "longitude": 0, "elevation": 0, "time_zone": "UTC", "unit_system": "metric"},
        "http": {"server_port": http_port}, "api": {}, "config": {}, "onboarding": {}, "automation": "!include automations.yaml",
        "input_text": {k: {"max": 100, "initial": "0" if k in ("step", "tries") else "none"} for k in
                       ("tid", "act", "step", "obj", "tries", "first", "place", "flag", "last_room")},
        "counter": {"task": {"initial": 1000}}, "logger": {"default": "warning"},
        "mqtt": {"light": [{"name": f"luz {k}", "unique_id": f"luz_{k}", "default_entity_id": f"light.luz_{k}", "command_topic": f"home/light/{k}/set", "optimistic": True} for k in LIGHT_ROOMS]},
    }


def discovery(sensors):
    """Zigbee2MQTT-style discovery for the union of every real home's sensors."""
    out = []
    for s, kind in sorted((s, k) for s, ks in sensors.items() for k in ks):
        comp = "binary_sensor" if kind in ("occupancy", "contact") else "sensor"
        base = {"state_topic": f"zigbee2mqtt/{s}", "unique_id": f"{s}_{kind}", "default_entity_id": f"{comp}.{s}_{kind}", "name": f"{s} {kind}", "qos": 0,
                "value_template": "{{ value_json." + kind + " if value_json." + kind + " is defined else '' }}"}
        if comp == "binary_sensor":
            base.update(device_class="occupancy" if kind == "occupancy" else "door", payload_on=str(kind == "occupancy"), payload_off=str(kind != "occupancy"))
        else:
            base.update(device_class="temperature", unit_of_measurement="°C")
        out.append((f"homeassistant/{comp}/{s}_{kind}/config", base))
    return out
