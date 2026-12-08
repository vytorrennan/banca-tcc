"""Write the Home Assistant automations and helpers for the replayed CASAS home.

The automations follow common Home Assistant community patterns and depend only on
entity states and the order of events, never on the wall clock, so an accelerated
replay drives them exactly as the real day would (no `for:` delays, no time conditions):

  A1 presence lighting   per-room presence group (binary_sensor group of the room's sensors);
                         light on when the group turns on, off when it clears. 10 % brightness while sleep mode is on.
  A2 sleep mode          on when the bed sensor reports occupancy; off on kitchen motion.
  A3 door                door opening counted; while in sleep mode it also sounds the siren.
                         The siren stops when sleep mode ends.
  A4 kitchen fan         exhaust fan on with stove motion, off when the kitchen area clears.
  A5 thermostat          per-room heater with hysteresis: on below 19 C, off above 21 C.
  A6 fridge counter      every refrigerator-area motion onset is counted.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ha_setup import ROOMS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LIGHT = "light.atuadores_da_casa_luz_{}"
SW = "switch.atuadores_da_casa_{}"
OCC = "binary_sensor.{}_occupancy"


def y(s, n):
    return "\n".join((" " * n + line) if line else line for line in s.splitlines())


def room_automation(room, sensors):
    grp = f"binary_sensor.presenca_{room}"
    return f"""- id: a1_{room}
  alias: "A1 presenca {room}"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: {grp}
      to: ["on", "off"]
  action:
    - if:
        - condition: template
          value_template: "{{{{ trigger.to_state.state == 'on' }}}}"
      then:
        - service: light.turn_on
          target: {{entity_id: {LIGHT.format(room)}}}
          data:
            brightness_pct: "{{{{ 10 if is_state('input_boolean.sleep_mode', 'on') else 100 }}}}"
      else:
        - service: light.turn_off
          target: {{entity_id: {LIGHT.format(room)}}}
"""


def presence_groups():
    lines = ["", "binary_sensor:"]
    for room, sensors in ROOMS.items():
        lines += [f"  - platform: group", f"    name: presenca_{room}", f"    unique_id: presenca_{room}",
                  f"    device_class: occupancy", f"    entities:"]
        lines += [f"      - {OCC.format(s)}" for s in sensors]
    return "\n".join(lines) + "\n"


FIXED = f"""- id: a2_sleep_on
  alias: "A2 modo sono liga"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: [{OCC.format('bedroom_a_bed')}, {OCC.format('bedroom_a_bed_b')}]
      to: "on"
  action:
    - service: input_boolean.turn_on
      target: {{entity_id: input_boolean.sleep_mode}}
- id: a2_sleep_off
  alias: "A2 modo sono desliga"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: {OCC.format('kitchen_area')}
      to: "on"
  condition:
    - condition: state
      entity_id: input_boolean.sleep_mode
      state: "on"
  action:
    - service: input_boolean.turn_off
      target: {{entity_id: input_boolean.sleep_mode}}
    - service: switch.turn_off
      target: {{entity_id: {SW.format('siren')}}}
- id: a3_door
  alias: "A3 porta principal"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: binary_sensor.main_door_door
      to: "on"
  action:
    - service: counter.increment
      target: {{entity_id: counter.door_openings}}
    - if:
        - condition: state
          entity_id: input_boolean.sleep_mode
          state: "on"
      then:
        - service: switch.turn_on
          target: {{entity_id: {SW.format('siren')}}}
- id: a4_fan_on
  alias: "A4 exaustor liga"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: {OCC.format('kitchen_stove')}
      to: "on"
  action:
    - service: switch.turn_on
      target: {{entity_id: {SW.format('exhaust_fan')}}}
- id: a4_fan_off
  alias: "A4 exaustor desliga"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: {OCC.format('kitchen_area')}
      to: "off"
  condition:
    - condition: state
      entity_id: {OCC.format('kitchen_stove')}
      state: "off"
  action:
    - service: switch.turn_off
      target: {{entity_id: {SW.format('exhaust_fan')}}}
- id: a6_fridge
  alias: "A6 geladeira"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: {OCC.format('kitchen_refrigerator')}
      to: "on"
  action:
    - service: counter.increment
      target: {{entity_id: counter.fridge_openings}}
"""


def thermostat(room, sensor):
    t = f"sensor.{sensor}_temperature"
    return f"""- id: a5_heat_{room}
  alias: "A5 termostato {room}"
  mode: queued
  max: 10000
  trigger:
    - platform: state
      entity_id: {t}
  action:
    - choose:
        - conditions:
            - condition: numeric_state
              entity_id: {t}
              below: 19
          sequence:
            - service: switch.turn_on
              target: {{entity_id: {SW.format('heater_' + room)}}}
        - conditions:
            - condition: numeric_state
              entity_id: {t}
              above: 21
          sequence:
            - service: switch.turn_off
              target: {{entity_id: {SW.format('heater_' + room)}}}
"""


HELPERS = """
input_boolean:
  sleep_mode:
    name: Modo sono

counter:
  door_openings:
    name: Aberturas da porta
    step: 1
  fridge_openings:
    name: Geladeira
    step: 1
"""


def main():
    parts = [room_automation(r, s) for r, s in ROOMS.items()]
    parts.append(FIXED)
    parts.append(thermostat("bathroom", "bathroom_a_temperature"))
    parts.append(thermostat("kitchen", "kitchen_temperature"))
    (ROOT / "stack" / "ha" / "automations.yaml").write_text("".join(parts))
    cfg = ROOT / "stack" / "ha" / "configuration.yaml"
    text = cfg.read_text()
    if "input_boolean:" not in text:
        text = text.rstrip() + "\n" + HELPERS
    if "platform: group" not in text:
        text = text.rstrip() + "\n" + presence_groups()
    cfg.write_text(text)
    print("automations:", sum(p.count("- id:") for p in parts))


if __name__ == "__main__" and "--iort" not in sys.argv:
    main()


# ---------------------------------------------------------------- phase C1: IoRT orchestration
PICKUP_MAP = "{'ingredients': 'kitchen', 'medicine': 'kitchen', 'water': 'kitchen', 'glasses': 'bedroom', 'charger': 'office_a'}"


def mqtt_auto(aid, alias, topic, cond, actions):
    return f"""- id: {aid}
  alias: "{alias}"
  mode: queued
  max: 10000
  trigger:
    - platform: mqtt
      topic: {topic}
  condition:
    - condition: template
      value_template: "{{{{ {cond} }}}}"
  action:
{actions}"""


def publish(topic, payload_tmpl):
    return f"""    - service: mqtt.publish
      data:
        topic: {topic}
        payload: >-
          {payload_tmpl}
"""


SAME_TASK = "trigger.payload_json.task_id is defined and trigger.payload_json.task_id | int(-1) == states('input_number.task_id') | int(-2)"

IORT = "".join([
    mqtt_auto("c1_request", "C1 pedido do relogio", "iort/up/watch/watch_a",
              "trigger.payload_json.event is defined and trigger.payload_json.event == 'request'",
              f"""    - service: input_text.set_value
      target: {{entity_id: input_text.task_object}}
      data: {{value: "{{{{ trigger.payload_json.object }}}}"}}
    - service: input_text.set_value
      target: {{entity_id: input_text.task_room}}
      data: {{value: "{{{{ trigger.payload_json.to }}}}"}}
    - service: input_number.set_value
      target: {{entity_id: input_number.task_id}}
      data: {{value: "{{{{ trigger.payload_json.task_id | int(0) }}}}"}}
""" + publish("iort/down/tb1", "{{ {'cmd': 'fetch', 'object': trigger.payload_json.object, 'pickup': "
              + PICKUP_MAP + ".get(trigger.payload_json.object, 'kitchen'), 'task_id': trigger.payload_json.task_id | int(0)} | tojson }}")),
    mqtt_auto("c1_pick", "C1 robo na coleta", "iort/up/robot/tb1",
              f"trigger.payload_json.state is defined and trigger.payload_json.state == 'at_pickup' and {SAME_TASK}",
              publish("iort/down/arm1", "{{ {'cmd': 'pick', 'object': states('input_text.task_object'), "
                      "'task_id': states('input_number.task_id') | int} | tojson }}")),
    mqtt_auto("c1_deliver", "C1 braco pegou", "iort/up/arm/arm1",
              f"trigger.payload_json.state is defined and trigger.payload_json.state == 'grasped' and {SAME_TASK}",
              publish("iort/down/tb1", "{{ {'cmd': 'deliver', 'room': states('input_text.task_room'), "
                      "'task_id': states('input_number.task_id') | int} | tojson }}")),
    mqtt_auto("c1_arm_failed", "C1 braco falhou", "iort/up/arm/arm1",
              f"trigger.payload_json.state is defined and trigger.payload_json.state == 'failed' and {SAME_TASK}",
              publish("iort/down/tb1", "{{ {'cmd': 'abort', 'task_id': states('input_number.task_id') | int} | tojson }}")),
    mqtt_auto("c1_camera", "C1 robo chegou", "iort/up/robot/tb1",
              f"trigger.payload_json.state is defined and trigger.payload_json.state == 'arrived' and {SAME_TASK}",
              publish("iort/down/cam_{{ states('input_text.task_room') }}",
                      "{{ {'cmd': 'check_person', 'task_id': states('input_number.task_id') | int} | tojson }}")),
    mqtt_auto("c1_handover", "C1 pessoa confirmada", "iort/up/camera/+",
              f"trigger.payload_json.person is defined and trigger.payload_json.person == true and {SAME_TASK}",
              publish("iort/down/tb1", "{{ {'cmd': 'handover', 'task_id': states('input_number.task_id') | int} | tojson }}")),
    mqtt_auto("c1_no_person", "C1 pessoa ausente", "iort/up/camera/+",
              f"trigger.payload_json.person is defined and trigger.payload_json.person == false and {SAME_TASK}",
              publish("iort/down/tb1", "{{ {'cmd': 'abort', 'task_id': states('input_number.task_id') | int} | tojson }}")),
    mqtt_auto("c1_done", "C1 entrega concluida", "iort/up/robot/tb1",
              f"trigger.payload_json.state is defined and trigger.payload_json.state == 'handed_over' and {SAME_TASK}",
              """    - service: counter.increment
      target: {entity_id: counter.tasks_done}
""" + publish("iort/down/watch_a", "{{ {'notify': 'done', 'object': trigger.payload_json.object, 'room': trigger.payload_json.room, "
                      "'task_id': trigger.payload_json.task_id | int(0)} | tojson }}")),
])

IORT_HELPERS = """
input_text:
  task_object:
    name: Tarefa objeto
  task_room:
    name: Tarefa comodo

input_number:
  task_id:
    name: Tarefa id
    min: 0
    max: 1000000
    step: 1
    mode: box
"""


def add_iort():
    auto = ROOT / "stack" / "ha" / "automations.yaml"
    text = auto.read_text()
    if "c1_request" in text:
        text = text[:text.index("- id: c1_request")]
    auto.write_text(text + IORT)
    cfg = ROOT / "stack" / "ha" / "configuration.yaml"
    t = cfg.read_text()
    if "input_text:" not in t:
        t = t.rstrip() + "\n" + IORT_HELPERS
    if "tasks_done:" not in t:
        t = t.replace("  fridge_openings:\n    name: Geladeira\n    step: 1\n",
                      "  fridge_openings:\n    name: Geladeira\n    step: 1\n  tasks_done:\n    name: Tarefas concluidas\n    step: 1\n")
    cfg.write_text(t)
    print("iort automations added")


if __name__ == "__main__" and "--iort" in sys.argv:
    add_iort()
