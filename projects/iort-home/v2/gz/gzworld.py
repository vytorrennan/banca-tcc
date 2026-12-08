"""World whose robot, arm and objects are simulated by Gazebo through ROS 2, in lock step.

Control laws and messages are those of world.py; positions, contacts and grasps come from Gazebo.
The arm picks the object up by closing two fingers on it. Whether the object ended up on the tray
or next to the kettle is read from its simulated pose, so a dropped object is a failed task."""

import json
import math
import os
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
from iort import arm as K
from iort.sim import OBJECTS

from gz import sdf
from world import Bot, Hand, World

HERE = Path(__file__).resolve().parent
OPEN = 0.055


class Gz:
    def __init__(self, text, port, models):
        self.dir = tempfile.mkdtemp()
        p = Path(self.dir) / "home.sdf"
        p.write_text(text)
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "LD_LIBRARY_PATH")}
        env.update(GZ_PARTITION=f"iort{port}", ROS_DOMAIN_ID=str(port % 100), GZ_IP="127.0.0.1", ROS_AUTOMATIC_DISCOVERY_RANGE="LOCALHOST", OMP_NUM_THREADS="1")
        args = ["/tb/cmd_vel@geometry_msgs/msg/Twist]gz.msgs.Twist", "/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock",
                "/arm/states@sensor_msgs/msg/JointState[gz.msgs.Model", "/world/home/control@ros_gz_interfaces/srv/ControlWorld"]
        args += [f"/arm/{j}@std_msgs/msg/Float64]gz.msgs.Double" for j in [f"j{i}" for i in range(1, 7)] + ["fl", "fr"]]
        args += [f"/model/{m}/pose@tf2_msgs/msg/TFMessage[gz.msgs.Pose_V" for m in models]
        self.shots = os.environ.get("IORT_SHOTS")
        if self.shots:  # rendering for figures only
            args += [f"/shot/{c}@sensor_msgs/msg/Image[gz.msgs.Image" for c in ("top", "arm", "chase")] + ["/world/home/set_pose@ros_gz_interfaces/srv/SetEntityPose"]
        src = "source /opt/ros/jazzy/setup.bash; "
        self.ps, self.env = [], env
        for n, c in (("gz", f"gz sim -s {'--headless-rendering ' if self.shots else ''}{p}"), ("bridge", "/opt/ros/jazzy/lib/ros_gz_bridge/parameter_bridge " + " ".join(f"'{x}'" for x in args)), ("node", f"/usr/bin/python3.12 {HERE}/node.py {port} {','.join(models)}")):
            self.ps.append(subprocess.Popen(["bash", "-c", src + "exec " + c], env=env, stdout=open(f"{self.dir}/{n}.log", "w"), stderr=subprocess.STDOUT, start_new_session=True))
        end = time.time() + (300 if self.shots else 90)
        while "ready" not in open(f"{self.dir}/node.log").read():
            if time.time() > end:
                raise RuntimeError("Gazebo did not start: " + self.dir)
            time.sleep(0.3)
        self.s = socket.create_connection(("127.0.0.1", port))
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.f = self.s.makefile("rw")

    def step(self, **m):
        self.f.write(json.dumps(m) + "\n")
        self.f.flush()
        line = self.f.readline()
        if not line:
            raise RuntimeError("Gazebo bridge ended: " + self.dir)
        return json.loads(line)

    def close(self):
        for p in self.ps:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        # gz sim forks its server out of the process group: also kill whatever runs in this partition
        tag = f"GZ_PARTITION={self.env['GZ_PARTITION']}".encode()
        for d in Path("/proc").iterdir():
            try:
                if d.name.isdigit() and int(d.name) != os.getpid() and tag in (d / "environ").read_bytes().split(b"\0"):
                    os.kill(int(d.name), signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass


class GzHand(Hand):
    target = OPEN

    def solve(self, p, yaw=0.0, seed=None):
        """Best of several IK seeds: the arm turned towards the target, at rest, and the given one."""
        b = self.to_base(p)
        turn = sdf.REST.copy()
        turn[0] += math.atan2(b[1], b[0]) - math.atan2(0.133, 0.492)
        out = [super(GzHand, self).solve(p, yaw, s) for s in ([] if seed is None else [seed]) + [turn, sdf.REST, self.q]]
        near = lambda q: float(np.abs((q - self.q + math.pi) % (2 * math.pi) - math.pi).max())  # noqa: E731
        good = [x for x in out if x[1] < 2e-3]
        return min(good, key=lambda x: near(x[0])) if good else min(out, key=lambda x: x[1])

    def move(self, q):
        """Shortest way round for every joint (the IK wraps angles to +-pi)."""
        q0 = self.plan[-1][0] if self.plan else self.q
        q1 = q0 + (np.asarray(q) - q0 + math.pi) % (2 * math.pi) - math.pi
        self.plan.append((q1, K.move_time(q0, q1, 0.6 if self.held else 1.0)))  # slower with a load

    def work(self, sim, b):
        obj, place = b.get("obj"), b.get("place")
        o = sim.objects.get(obj)
        dst = sim.robot.tray() if place == "tray" else sim.kettle_spot
        if o is None or place not in ("tray", "kettle") or o["on"] != "counter" or np.linalg.norm(self.to_base(dst)) > 1.1 or sim.robot.load and place == "tray":
            self.job = None
            return sim.report(self.id, b, "failed")
        src, dst = np.array(o["pos"]), np.array(dst)
        rng = sim.rng
        phase = lambda n: sim.publish(self.id, "phase", {"task": b.get("id"), "phase": n, "obj": obj})  # noqa: E731

        def pause(s):
            t = sim.t
            while sim.t < t + s:
                yield

        def settle():
            while self.busy:
                yield
            yield from pause(0.3)
        yaw = math.pi / 2  # fingers open along the counter, square to the object
        phase("approach")
        qa, _ = self.solve(src + [0, 0, 0.14], yaw)
        qg, _ = self.solve(src, yaw, seed=qa)
        self.move(qa), self.move(qg)
        yield from settle()
        phase("grasp")
        self.gripper(sim, True, obj)
        self.target = max(0.0, OBJECTS[o["cls"]][1] / 2 - 0.011)  # about 65 N, and stiff sideways like a coupled gripper
        yield from pause(0.8)
        self.payload, self.held, o["on"] = OBJECTS[o["cls"]][0], obj, "gripper"
        phase("lift")
        self.move(qa)
        yield from settle()
        held = np.linalg.norm(np.array(o["pos"]) - (src + [0, 0, 0.14])) < 0.05
        if not held:
            print("slip", obj, np.round(np.array(o["pos"]) - src, 3), "ik", np.round(K.fk(self.q)[:3, 3] - self.to_base(src + [0, 0, 0.14]), 4), flush=True)
        sim.grasp["held"] += int(held)
        sim.grasp["tried"] += 1
        qp, _ = self.solve(dst + [0, 0, 0.15], yaw, seed=qa)
        qd, _ = self.solve(dst + [0, 0, 0.015], yaw, seed=qp)
        self.move(qp), self.move(qd)
        yield from settle()
        phase("place")
        self.gripper(sim, False)
        self.target = OPEN
        yield from pause(0.6)
        self.payload, self.held = 0.0, None
        self.move(qp)
        yield from settle()
        ok = math.dist(o["pos"], dst) < (0.12 if place == "tray" else 0.08)
        sim.grasp["placed"] += int(ok)
        if not ok:
            print("placed", obj, place, np.round(np.array(o["pos"]) - dst, 3), flush=True)
        o["on"] = place if ok else "floor"
        if ok and place == "tray":
            sim.robot.load = obj
        self.move(sdf.REST)
        yield from settle()
        phase("done")
        self.job = None
        sim.report(self.id, b, "done" if ok else "failed")


class GzWorld(World):
    def __init__(self, spec, home_seed, net, port):
        super().__init__(spec, home_seed, net)
        self.arm.__class__ = GzHand
        self.arm.q = sdf.REST.copy()
        self.grasp = {"tried": 0, "held": 0, "placed": 0}
        self.gz = Gz(sdf.world(self), port, ["tb", "arm"] + [k for k, o in self.objects.items() if o["on"] == "counter"])
        self.bumps = 0
        for _ in range(10):  # let everything settle
            self.sync()

    def sync(self):
        rb = self.robot
        extra = {}
        if self.gz.shots:  # figures: move the person marker and keep a trace for the floor-plan drawing
            pp = self.person
            extra["person"] = [float(pp.pos[0]), float(pp.pos[1]), pp.posture == "fallen"]
        p = self.gz.step(v=rb.v, w=rb.w, q=[float(x) for x in self.arm.q - sdf.REST], grip=self.arm.target, steps=50, **extra)
        if self.gz.shots:
            with open(Path(self.gz.shots) / "trace.jsonl", "a") as f:
                f.write(json.dumps({"t": round(self.t, 2), "tb": p["tb"], "person": extra["person"],
                                    "obj": {k: [*o["pos"][:3], o["on"]] for k, o in self.objects.items()}, "phase": getattr(self, "last_phase", None)}) + "\n")
        rb.x, rb.y, rb.th = p["tb"][0], p["tb"][1], p["tb"][3]
        for k, o in self.objects.items():
            if k in p and o["on"] != "person":
                o["pos"] = tuple(p[k][:3])
        self.raw = p

    def publish(self, src, kind, body, dst=None):
        if kind == "phase":
            self.last_phase = body.get("phase")
        return super().publish(src, kind, body, dst)

    def step(self):
        super().step()
        self.sync()
        rb = self.robot
        if rb.load and math.dist(self.objects[rb.load]["pos"][:2], rb.tray()[:2]) > 0.2:
            self.objects[rb.load]["on"], rb.load = "floor", None  # it fell off the tray

    def run(self):
        try:
            return {**super().run(), "grasp": self.grasp}
        finally:
            self.gz.close()
