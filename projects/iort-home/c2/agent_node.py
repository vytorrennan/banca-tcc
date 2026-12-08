"""ROS 2 node for phase C2: the robot, arm and cameras of the IoRT home, physically simulated
in Gazebo Harmonic and exposed to the radio side over MQTT.

  c2/cmd/<dest>  <- command the agent's receiver accepted (dest: tb1, arm1, cam_<room>),
                    JSON {"payload": <decoded command>, "seq": n}
  c2/up/<kind>/<id> -> status report to be sent over the agent's radio uplink
  c2/done        -> {"seq": n} once the command has been fully handled
  c2/person      <- {"room": r} ground-truth room of the person (from the CASAS sensors)
  c2/clock       <- {"ts": "..."} replay clock for the report timestamps

ROS 2 / Gazebo interfaces (through ros_gz_bridge):
  /tb1/cmd_vel (Twist), /tb1/odom (Odometry), /tb1/arm/shoulder|elbow (Float64),
  /tb1/attach/<obj>, /tb1/detach/<obj> (Empty), /cam/<room> (LogicalCameraImage),
  /world/home/set_pose (SetEntityPose service)
"""

import json
import math
import queue
import sys
import threading
import time

import paho.mqtt.client as mqtt
import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from ros_gz_interfaces.msg import Entity, LogicalCameraImage
from ros_gz_interfaces.srv import SetEntityPose
from std_msgs.msg import Empty, Float64

sys.path.insert(0, "/iort/tools")
from layout import PICKUP, ROOMS, route  # noqa: E402

sys.path.insert(0, "/iort/c2")
from make_world import OBJECTS, shelf_pose  # noqa: E402

REACH = {"shoulder": 0.9, "elbow": 1.1}
FOLD = {"shoulder": 0.0, "elbow": 0.0}


class Agent(Node):
    def __init__(self):
        super().__init__("iort_agents")
        self.cmd_vel = self.create_publisher(Twist, "/tb1/cmd_vel", 10)
        self.joint = {j: self.create_publisher(Float64, f"/tb1/arm/{j}", 10) for j in REACH}
        self.attach = {o: self.create_publisher(Empty, f"/tb1/attach/{o}", 10) for o in OBJECTS}
        self.detach = {o: self.create_publisher(Empty, f"/tb1/detach/{o}", 10) for o in OBJECTS}
        self.create_subscription(Odometry, "/tb1/odom", self.on_odom, 50)
        self.seen = {}
        for room in ROOMS:
            self.create_subscription(LogicalCameraImage, f"/cam/{room}",
                                     lambda m, r=room: self.on_cam(r, m), 10)
        self.set_pose = self.create_client(SetEntityPose, "/world/home/set_pose")
        self.pose = None
        self.odom_lock = threading.Lock()
        self.room = "living_room"
        self.battery = 100
        self.carrying = None
        self.ts = None
        self.q = queue.Queue()
        self.m = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="iort-c2-agents")
        self.m.on_message = lambda c, u, msg: self.q.put((msg.topic, msg.payload))
        self.m.connect("127.0.0.1", 1883)
        for t in ("c2/cmd/#", "c2/person", "c2/clock"):
            self.m.subscribe(t, qos=1)
        self.m.loop_start()

    # ------------------------------------------------------------ ROS callbacks
    def on_odom(self, msg):
        p = msg.pose.pose
        yaw = 2 * math.atan2(p.orientation.z, p.orientation.w)
        with self.odom_lock:
            self.pose = (p.position.x, p.position.y, yaw)

    def on_cam(self, room, msg):
        self.seen[room] = (time.time(), [m.name for m in msg.model])

    # ------------------------------------------------------------ helpers
    def spin_for(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            rclpy.spin_once(self, timeout_sec=0.01)

    def place(self, name, x, y, z):
        req = SetEntityPose.Request()
        req.entity.name = name
        req.entity.type = Entity.MODEL
        req.pose.position.x, req.pose.position.y, req.pose.position.z = float(x), float(y), float(z)
        req.pose.orientation.w = 1.0
        fut = self.set_pose.call_async(req)
        end = time.time() + 5
        while not fut.done() and time.time() < end:
            rclpy.spin_once(self, timeout_sec=0.01)

    def report(self, kind, ident, msg):
        msg["ts"] = self.ts
        self.m.publish(f"c2/up/{kind}/{ident}", json.dumps(msg), qos=1).wait_for_publish()

    def robot_report(self, state, tid, extra=None):
        with self.odom_lock:
            x, y, _ = self.pose or (0.0, 0.0, 0.0)
        msg = {"robot": "tb1", "state": state, "room": self.room, "x": round(x, 2), "y": round(y, 2),
               "battery": self.battery, "task_id": tid}
        if extra:
            msg.update(extra)
        self.report("robot", "tb1", msg)

    def go_to(self, tx, ty, tol=0.15, timeout=60.0):
        """Closed-loop drive to (tx, ty) on odometry; True if reached."""
        end = time.time() + timeout
        while time.time() < end:
            rclpy.spin_once(self, timeout_sec=0.01)
            with self.odom_lock:
                pose = self.pose
            if pose is None:
                continue
            x, y, yaw = pose
            dx, dy = tx - x, ty - y
            dist = math.hypot(dx, dy)
            tw = Twist()
            if dist < tol:
                self.cmd_vel.publish(tw)
                return True
            err = math.atan2(math.sin(math.atan2(dy, dx) - yaw), math.cos(math.atan2(dy, dx) - yaw))
            tw.angular.z = max(-2.0, min(2.0, 3.0 * err))
            tw.linear.x = 0.0 if abs(err) > 0.6 else min(0.6, 0.8 * dist)
            self.cmd_vel.publish(tw)
        self.cmd_vel.publish(Twist())
        return False

    def drive(self, to, tid):
        for r in route(self.room, to)[1:]:
            ok = self.go_to(*ROOMS[r])
            if not ok:
                self.robot_report("error", tid, {"reason": "stuck"})
                return False
            self.room = r
            self.battery = max(5, self.battery - 1)
            self.robot_report("navigating", tid)
        return True

    def arm(self, pose):
        for j, v in pose.items():
            self.joint[j].publish(Float64(data=v))
        self.spin_for(1.0)

    # ------------------------------------------------------------ commands
    def handle_cmd(self, dest, cmd):
        if not isinstance(cmd, dict):
            return
        tid = cmd.get("task_id")
        c = cmd.get("cmd")
        if dest == "tb1":
            if c == "fetch":
                pickup = cmd.get("pickup")
                if pickup not in ROOMS:
                    return self.robot_report("error", tid, {"reason": "bad_room"})
                if self.drive(pickup, tid):
                    obj = cmd.get("object")
                    if obj in OBJECTS:  # line up with the object's shelf
                        sx, sy = shelf_pose(obj, list(OBJECTS).index(obj))
                        self.go_to(sx + 0.45, sy, tol=0.1)
                    self.robot_report("at_pickup", tid, {"object": obj})
            elif c == "deliver":
                room = cmd.get("room")
                if room not in ROOMS:
                    return self.robot_report("error", tid, {"reason": "bad_room"})
                if self.drive(room, tid):
                    self.robot_report("arrived", tid, {"object": self.carrying})
            elif c == "handover":
                obj = self.carrying
                if obj:
                    self.arm(REACH)
                    self.detach[obj].publish(Empty())
                    self.spin_for(0.3)
                    self.arm(FOLD)
                    sx, sy = shelf_pose(obj, list(OBJECTS).index(obj))
                    self.place(f"obj_{obj}", sx, sy, 0.05)  # restocked for the next request
                self.carrying = None
                self.robot_report("handed_over", tid, {"object": obj})
            elif c == "abort":
                if self.carrying:
                    self.detach[self.carrying].publish(Empty())
                    sx, sy = shelf_pose(self.carrying, list(OBJECTS).index(self.carrying))
                    self.place(f"obj_{self.carrying}", sx, sy, 0.05)
                self.carrying = None
                self.robot_report("idle", tid)
        elif dest == "arm1" and c == "pick":
            obj = cmd.get("object")
            ok = False
            if obj in OBJECTS:
                sx, sy = shelf_pose(obj, list(OBJECTS).index(obj))
                with self.odom_lock:
                    x, y, _ = self.pose or (99, 99, 0)
                if math.hypot(sx - x, sy - y) < 0.8:
                    self.arm(REACH)
                    self.place(f"obj_{obj}", x + 0.1 * math.cos(0), y, 0.62)
                    self.attach[obj].publish(Empty())
                    self.spin_for(0.3)
                    self.arm(FOLD)
                    self.carrying = obj
                    ok = True
            self.report("arm", "arm1", {"arm": "arm1", "state": "grasped" if ok else "failed",
                                        "object": obj, "gripper": 0.42 if ok else 0.0, "task_id": tid})
        elif dest.startswith("cam_") and c == "check_person":
            room = dest[4:]
            self.seen.pop(room, None)
            self.spin_for(0.5)  # a fresh logical-camera frame
            names = self.seen.get(room, (0, []))[1]
            present = "person" in names
            self.report("camera", dest, {"camera": dest, "room": room, "person": present,
                                         "confidence": 0.91 if present else 0.07, "task_id": tid})

    def loop(self):
        while rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.005)
            try:
                topic, payload = self.q.get_nowait()
            except queue.Empty:
                continue
            try:
                body = json.loads(payload)
            except Exception:
                continue
            if topic == "c2/person":
                r = body.get("room")
                if r in ROOMS:
                    x, y = ROOMS[r]
                    self.place("person", x, y + 0.6, 0.85)
                    self.spin_for(0.4)  # fresh logical-camera frames after the move
                    self.m.publish("c2/person_ack", json.dumps({"room": r, "nonce": body.get("nonce")}), qos=1)
            elif topic == "c2/clock":
                self.ts = body.get("ts")
            else:
                self.handle_cmd(topic.split("/", 2)[2], body.get("payload"))
                self.m.publish("c2/done", json.dumps({"seq": body.get("seq")}), qos=1).wait_for_publish()


def main():
    rclpy.init()
    node = Agent()
    node.get_logger().info("IoRT agents ready")
    node.loop()


if __name__ == "__main__":
    main()
