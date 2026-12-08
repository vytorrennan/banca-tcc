"""House layout shared by the C1 simulator and the C2 Gazebo world/agents."""

# House layout (metres) used for the robot's reported position and route.
ROOMS = {
    "kitchen": (2.0, 8.0), "dining_room": (5.0, 8.0), "living_room": (8.5, 7.5),
    "hallway": (5.0, 5.0), "entryway": (8.5, 2.0), "bedroom": (2.0, 2.0),
    "bathroom_a": (2.0, 5.0), "bathroom_b": (8.5, 4.5), "office_a": (5.0, 2.0),
    "office_b": (11.0, 2.0),
}
ADJ = {
    "kitchen": ["dining_room", "hallway"], "dining_room": ["kitchen", "living_room", "hallway"],
    "living_room": ["dining_room", "hallway", "bathroom_b"], "hallway": ["kitchen", "dining_room",
    "living_room", "bedroom", "bathroom_a", "office_a", "entryway"], "entryway": ["hallway", "office_b"],
    "bedroom": ["hallway"], "bathroom_a": ["hallway"], "bathroom_b": ["living_room"],
    "office_a": ["hallway"], "office_b": ["entryway"],
}
SENSOR_ROOM = {
    "kitchen_area": "kitchen", "kitchen_stove": "kitchen", "kitchen_sink": "kitchen",
    "kitchen_refrigerator": "kitchen", "dining_room_area": "dining_room",
    "kitchen_dining_chair": "dining_room", "living_room_area": "living_room",
    "living_room_chair": "living_room", "bedroom_a_area": "bedroom", "bedroom_a_door": "bedroom",
    "bedroom_a_bed": "bedroom", "bedroom_a_bed_b": "bedroom", "bathroom_a_area": "bathroom_a",
    "bathroom_b_area": "bathroom_b", "office_a_area": "office_a", "office_b_area": "office_b",
    "hallway_a": "hallway", "hallway_b": "hallway", "main_entryway": "entryway",
    "entryway_b": "entryway", "entryway_c": "entryway",
}
TRIGGERS = {  # activity label prefix -> object requested
    "Cook": "ingredients", "Eat": "medicine", "Relax": "water", "Watch_TV": "water",
    "Read": "glasses", "Work": "charger",
}
PICKUP = {"ingredients": "kitchen", "medicine": "kitchen", "water": "kitchen",
          "glasses": "bedroom", "charger": "office_a"}
LINKS = {"sensor": "zigbee", "watch": "ble", "robot": "wifi", "arm": "wifi", "camera": "wifi"}


def route(a, b):
    prev, q = {a: None}, [a]
    while q:
        n = q.pop(0)
        if n == b:
            break
        for m in ADJ[n]:
            if m not in prev:
                prev[m] = n
                q.append(m)
    path, n = [], b
    while n is not None:
        path.append(n)
        n = prev[n]
    return path[::-1]


