"""ROS 2 (Jazzy) node: lock-step bridge between the closed-loop home and Gazebo Harmonic.

One TCP line in  {"v","w","q":[6],"grip","steps"}  -> publishes /tb/cmd_vel, /arm/j*, /arm/f*,
advances the paused world by `steps` physics steps (ControlWorld service) and answers with the
poses Gazebo reports: {"tb":[x,y,yaw,z], "<object>":[x,y,z], ...}."""

import json
import math
import os
import socket
import sys
import time

import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from ros_gz_interfaces.srv import ControlWorld
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64
from tf2_msgs.msg import TFMessage

JOINTS = [f"j{i}" for i in range(1, 7)] + ["fl", "fr"]


class Bridge(Node):
    def __init__(self):
        super().__init__("iort_gz")
        self.vel = self.create_publisher(Twist, "/tb/cmd_vel", 10)
        self.j = {j: self.create_publisher(Float64, f"/arm/{j}", 10) for j in JOINTS}
        self.t, self.poses = 0.0, {}
        self.create_subscription(Clock, "/clock", self.on_clock, 100)
        self.q = {}
        self.create_subscription(JointState, "/arm/states", lambda m: self.q.update(zip(m.name, m.position)), 10)
        self.models = sys.argv[2].split(",")
        self.stamp = {m: -1.0 for m in self.models}
        for m in self.models:
            self.create_subscription(TFMessage, f"/model/{m}/pose", lambda x, m=m: self.on_pose(m, x), 100)
        self.ctl = self.create_client(ControlWorld, "/world/home/control")
        self.shots = os.environ.get("IORT_SHOTS")
        if self.shots:  # figures only: save every rendered frame (PPM) and move the person marker
            from ros_gz_interfaces.srv import SetEntityPose
            from sensor_msgs.msg import Image
            self.SetEntityPose = SetEntityPose
            self.setp = self.create_client(SetEntityPose, "/world/home/set_pose")
            self.last_person = None
            for c in ("top", "arm", "chase"):
                self.create_subscription(Image, f"/shot/{c}", lambda m, c=c: self.on_image(c, m), 10)

    def on_image(self, cam, m):
        if m.encoding not in ("rgb8", "bgr8"):
            return
        t = m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
        data = bytes(m.data)
        if m.encoding == "bgr8":
            data = bytes(b for i in range(0, len(data), 3) for b in data[i:i + 3][::-1])
        with open(f"{self.shots}/{cam}-{t:09.2f}.ppm", "wb") as f:
            f.write(f"P6 {m.width} {m.height} 255\n".encode() + data)

    def person(self, p):
        if p == self.last_person or not self.setp.service_is_ready():
            return
        self.last_person = p
        r = self.SetEntityPose.Request()
        r.entity.name = "person"
        r.entity.type = 2  # MODEL
        r.pose.position.x, r.pose.position.y = float(p[0]), float(p[1])
        if p[2]:  # fallen: lying on the floor
            r.pose.position.z = 0.2
            r.pose.orientation.y, r.pose.orientation.w = math.sin(math.pi / 4), math.cos(math.pi / 4)
        else:
            r.pose.orientation.w = 1.0
        self.setp.call_async(r)

    def on_clock(self, m):
        self.t = m.clock.sec + m.clock.nanosec * 1e-9

    def on_pose(self, name, m):
        if name == "arm":  # link poses in the arm's base frame
            for tr in m.transforms:
                p = tr.transform.translation
                self.poses["arm/" + tr.child_frame_id.replace("::", "/").split("/")[-1]] = [p.x, p.y, p.z]
            self.stamp[name] = m.transforms[0].header.stamp.sec + m.transforms[0].header.stamp.nanosec * 1e-9
            return
        for tr in m.transforms[:1]:
            p, q = tr.transform.translation, tr.transform.rotation
            self.stamp[name] = tr.header.stamp.sec + tr.header.stamp.nanosec * 1e-9
            self.poses[name] = [p.x, p.y, p.z, math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y ** 2 + q.z ** 2))]

    def advance(self, n, warm=False):
        goal = self.t + n * 0.002
        r = ControlWorld.Request()
        r.world_control.pause = True
        r.world_control.multi_step = n
        f = self.ctl.call_async(r)
        end = time.time() + (3 if warm else 20)
        while time.time() < end and (self.t < goal - 1e-6 or not f.done() or not warm and min(self.stamp.values()) < goal - 0.0205):
            rclpy.spin_once(self, timeout_sec=0.02)
        if not warm and (self.t < goal - 1e-6 or min(self.stamp.values()) < goal - 0.0205):
            raise RuntimeError(f"Gazebo did not advance ({self.t} < {goal}; {self.stamp})")


def main():
    rclpy.init()
    n = Bridge()
    if not n.ctl.wait_for_service(timeout_sec=60):
        sys.exit("no world control service")
    end = time.time() + 60  # until every pose topic has been discovered
    while min(n.stamp.values()) < 0:
        if time.time() > end:
            sys.exit(f"no poses: {n.stamp}")
        n.advance(50, warm=True)
        for _ in range(20):
            rclpy.spin_once(n, timeout_sec=0.01)
    s = socket.create_server(("127.0.0.1", int(sys.argv[1])))
    print("ready", flush=True)
    c, _ = s.accept()
    c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    f = c.makefile("rw")
    for line in f:
        m = json.loads(line)
        tw = Twist()
        tw.linear.x, tw.angular.z = float(m["v"]), float(m["w"])
        n.vel.publish(tw)
        for j, v in zip(JOINTS, m["q"] + [m["grip"]] * 2):
            if j in JOINTS[:6]:  # reach the target angle at the end of this step
                v = max(-3.14, min(3.14, (v - n.q.get(j, 0.0)) / (m["steps"] * 0.002)))
            n.j[j].publish(Float64(data=float(v)))
        if n.shots and "person" in m:
            n.person(m["person"])
        for _ in range(3):
            rclpy.spin_once(n, timeout_sec=0.001)
        n.advance(m["steps"])
        if n.shots:  # let the frames rendered in this step arrive
            for _ in range(5):
                rclpy.spin_once(n, timeout_sec=0.01)
        f.write(json.dumps({**n.poses, "q": [n.q.get(j, 0.0) for j in JOINTS]}) + "\n")
        f.flush()


if __name__ == "__main__":
    main()
