"""Gazebo Harmonic world of one home: the same floor plan as world.py (walls with door gaps,
furniture), a differential-drive robot with a rimmed tray, a 6-joint arm with the same UR5e DH
kinematics and a two-finger gripper, and free rigid objects on the counter. Objects are held by
friction between the fingers; nothing is attached, teleported or weightless."""

import math

import numpy as np
from iort import arm as K
from iort.sim import OBJECTS

WALL_H = 1.2
REST = K.HOME + np.array([math.pi, 0, 0, 0, 0, 0])  # facing the room; the original rest pose points into the wall behind the counter


def rpy(R):
    return math.atan2(R[2, 1], R[2, 2]), -math.asin(max(-1, min(1, R[2, 0]))), math.atan2(R[1, 0], R[0, 0])


def pose(T):
    return " ".join(f"{v:.6f}" for v in (*T[:3, 3], *rpy(T[:3, :3])))


def inertia(m, k=0.05):
    i = m * k * k
    return f"<inertial><mass>{m}</mass><inertia><ixx>{i:.2e}</ixx><iyy>{i:.2e}</iyy><izz>{i:.2e}</izz></inertia></inertial>"


def geom(size=None, cyl=None):
    return f"<geometry><box><size>{' '.join(f'{s:.4f}' for s in size)}</size></box></geometry>" if size else f"<geometry><cylinder><radius>{cyl[0]:.4f}</radius><length>{cyl[1]:.4f}</length></cylinder></geometry>"


def mu(v):
    return f"<surface><friction><ode><mu>{v}</mu><mu2>{v}</mu2></ode></friction></surface>"


def part(g, p="0 0 0 0 0 0", f=0.8, col=True, color="0.6 0.6 0.6", n="p"):
    v = f"<visual name='v{n}'><pose>{p}</pose>{g}<material><diffuse>{color} 1</diffuse><ambient>{color} 1</ambient></material></visual>"
    return (f"<collision name='c{n}'><pose>{p}</pose>{g}{mu(f)}</collision>" if col else "") + v


def static_box(name, x0, y0, x1, y1, z0, z1, color="0.75 0.72 0.68"):
    return f"<model name='{name}'><static>true</static><pose>{(x0 + x1) / 2:.4f} {(y0 + y1) / 2:.4f} {(z0 + z1) / 2:.4f} 0 0 0</pose><link name='l'>{part(geom((x1 - x0, y1 - y0, z1 - z0)), color=color)}</link></model>"


def ctrl(joint, kind):
    if kind == "arm":  # joint velocity servo; node.py closes the position loop on the measured joint angles
        return f"<plugin filename='gz-sim-joint-controller-system' name='gz::sim::systems::JointController'><joint_name>{joint}</joint_name><topic>/arm/{joint}</topic></plugin>"
    x = "<p_gain>6000</p_gain><d_gain>40</d_gain><cmd_max>80</cmd_max><cmd_min>-80</cmd_min>"
    return f"<plugin filename='gz-sim-joint-position-controller-system' name='gz::sim::systems::JointPositionController'><joint_name>{joint}</joint_name><topic>/arm/{joint}</topic>{x}</plugin>"


POSE = ("<plugin filename='gz-sim-pose-publisher-system' name='gz::sim::systems::PosePublisher'><publish_model_pose>true</publish_model_pose><publish_link_pose>false</publish_link_pose>"
        "<publish_nested_model_pose>true</publish_nested_model_pose><use_pose_vector_msg>true</use_pose_vector_msg><update_frequency>50</update_frequency></plugin>")


def arm_model(a):
    """Links at the DH frames for q = REST, which is joint position 0 in Gazebo; joint i turns about z of frame i-1."""
    B = np.eye(4)
    B[:3, :3] = [[math.cos(a.yaw), -math.sin(a.yaw), 0], [math.sin(a.yaw), math.cos(a.yaw), 0], [0, 0, 1]]
    B[:3, 3] = a.base
    F = K.frames(REST)
    out = [f"<model name='arm'><pose>{pose(B)}</pose><link name='b0'>{inertia(5)}{part(geom(cyl=(0.075, 0.06)), '0 0 0.03 0 0 0', col=False)}</link>",
           "<joint name='fix' type='fixed'><parent>world</parent><child>b0</child></joint>"]
    for i in range(1, 7):
        P, T = F[i - 1], F[i]
        Ti = np.linalg.inv(T)
        prev = Ti @ P  # joint frame and previous origin, seen from link i
        mid = prev[:3, 3] / 2
        L = np.linalg.norm(prev[:3, 3])
        z = prev[:3, 3] / L if L > 1e-6 else np.array([0, 0, 1.0])
        x = np.cross([0, 1, 0] if abs(z[1]) < 0.9 else [1, 0, 0], z)
        x /= np.linalg.norm(x)
        M = np.eye(4)
        M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = x, np.cross(z, x), z, mid
        body = part(geom(cyl=(0.045, max(L, 0.05))), pose(M), col=False, color="0.5 0.6 0.75")
        if i == 6:
            body += part(geom((0.13, 0.04, 0.03)), "0 0 0.085 0 0 0", f=0.5, color="0.2 0.2 0.2", n="palm")
        out.append(f"<link name='l{i}'><gravity>false</gravity><pose>{pose(T)}</pose>{inertia([3, 4, 2, 1, 1, .6][i - 1])}{body}</link>")
        out.append(f"<joint name='j{i}' type='revolute'><parent>{'b0' if i == 1 else f'l{i - 1}'}</parent><child>l{i}</child><pose>{pose(prev)}</pose>"
                   "<axis><xyz>0 0 1</xyz><limit><lower>-1e9</lower><upper>1e9</upper><effort>400</effort><velocity>3.2</velocity></limit></axis></joint>" + ctrl(f"j{i}", "arm"))
    for s, n in ((1, "fl"), (-1, "fr")):  # fingers slide along the tool x axis; 0 = closed on the centre line, 0.06 = open
        T = F[6].copy()
        T[:3, 3] += T[:3, :3] @ np.array([s * 0.007, 0, K.TOOL])
        out.append(f"<link name='link_{n}'><gravity>false</gravity><pose>{pose(T)}</pose>{inertia(0.1, 0.02)}{part(geom((0.014, 0.04, 0.05)), f=1.5, color='0.1 0.1 0.1')}</link>"
                   f"<joint name='{n}' type='prismatic'><parent>l6</parent><child>link_{n}</child><axis><xyz>{s} 0 0</xyz><limit><lower>0</lower><upper>0.06</upper><effort>100</effort></limit><dynamics><damping>5</damping></dynamics></axis></joint>" + ctrl(n, "finger"))
    out.append("<plugin filename='gz-sim-joint-state-publisher-system' name='gz::sim::systems::JointStatePublisher'><topic>/arm/states</topic></plugin>")
    return "".join(out) + POSE.replace("<publish_link_pose>false", "<publish_link_pose>true") + "</model>"


def robot_model(rb):
    wheel = lambda n, y: (f"<link name='link_{n}'><pose>0 {y} 0.05 -1.5708 0 0</pose>{inertia(0.4, 0.03)}{part(geom(cyl=(0.05, 0.03)), f=1.2, color='0.1 0.1 0.1')}</link>"  # noqa: E731
                          f"<joint name='{n}' type='revolute'><parent>base</parent><child>link_{n}</child><axis><xyz>0 0 1</xyz><limit><effort>20</effort></limit></axis></joint>")
    caster = lambda n, x: f"<collision name='{n}'><pose>{x} 0 0.02 0 0 0</pose><geometry><sphere><radius>0.02</radius></sphere></geometry>{mu(0)}</collision>"  # noqa: E731
    tray = part(geom((0.22, 0.22, 0.01)), "-0.15 0 0.365 0 0 0", f=1.0, n="t", color="0.8 0.6 0.3")
    for k, (x, y, sx, sy) in enumerate(((-0.255, 0, 0.01, 0.22), (-0.045, 0, 0.01, 0.22), (-0.15, 0.105, 0.22, 0.01), (-0.15, -0.105, 0.22, 0.01))):
        tray += part(geom((sx, sy, 0.03)), f"{x} {y} 0.385 0 0 0", n=f"r{k}", color="0.8 0.6 0.3")
    body = part(geom((0.28, 0.24, 0.08)), "0 0 0.09 0 0 0", n="b", color="0.2 0.2 0.25") + part(geom((0.04, 0.04, 0.24)), "-0.12 0 0.24 0 0 0", n="m")
    return (f"<model name='tb'><pose>{rb.x:.4f} {rb.y:.4f} 0.002 0 0 {rb.th:.5f}</pose><link name='base'><inertial><pose>0 0 0.07 0 0 0</pose><mass>9</mass><inertia><ixx>0.08</ixx><iyy>0.1</iyy><izz>0.12</izz></inertia></inertial>"
            f"{body}{tray}{caster('castf', 0.12)}{caster('castb', -0.12)}</link>{wheel('wl', 0.14)}{wheel('wr', -0.14)}"
            "<plugin filename='gz-sim-diff-drive-system' name='gz::sim::systems::DiffDrive'><left_joint>wl</left_joint><right_joint>wr</right_joint><wheel_separation>0.28</wheel_separation><wheel_radius>0.05</wheel_radius>"
            "<topic>/tb/cmd_vel</topic><odom_topic>/tb/odom</odom_topic><max_linear_acceleration>1.0</max_linear_acceleration><max_angular_acceleration>4</max_angular_acceleration></plugin>" + POSE + "</model>")


CAM = "<sensor name='{n}' type='camera'><pose>{p}</pose><always_on>1</always_on><update_rate>{r}</update_rate><topic>/shot/{n}</topic><camera><horizontal_fov>{fov}</horizontal_fov><image><width>{w}</width><height>{h}</height></image><clip><near>0.05</near><far>60</far></clip></camera></sensor>"


def look(eye, at):
    """Pose string of a camera at eye looking at at (camera x forward)."""
    d = np.asarray(at, float) - np.asarray(eye, float)
    return f"{eye[0]:.3f} {eye[1]:.3f} {eye[2]:.3f} 0 {math.atan2(-d[2], math.hypot(d[0], d[1])):.4f} {math.atan2(d[1], d[0]):.4f}"


def shots(w):
    """Rendering only (IORT_SHOTS): light, a visible floor, a person marker moved by set_pose and three cameras.
    Nothing here collides or publishes over the radio."""
    xs = [v for x0, y0, x1, y1 in w.home.walls for v in (x0, x1)]
    ys = [v for x0, y0, x1, y1 in w.home.walls for v in (y0, y1)]
    cx, cy, span = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(max(xs) - min(xs), (max(ys) - min(ys)) * 4 / 3)
    top = CAM.format(n="top", p=f"{cx:.3f} {cy:.3f} {span / 2 / math.tan(0.55) + 1.4:.3f} 0 1.5707 0", r=1, fov=1.1, w=1024, h=768)
    b = np.asarray(w.arm.base, float)
    d = np.array([cx, cy]) - b[:2]
    d /= np.linalg.norm(d) or 1
    eye = (b[0] + 1.7 * d[0] + 1.1 * d[1], b[1] + 1.7 * d[1] - 1.1 * d[0], 2.0)  # from the room, to one side of the robot's loading spot
    arm = CAM.format(n="arm", p=look(eye, (b[0] + 0.45 * d[0], b[1] + 0.45 * d[1], 0.75)), r=2, fov=1.05, w=800, h=600)
    px, py = w.person.pos[:2]
    person = (f"<model name='person'><pose>{px:.3f} {py:.3f} 0 0 0 0</pose><link name='l'><gravity>false</gravity>{inertia(60)}"
              f"{part(geom(cyl=(0.18, 1.2)), '0 0 0.6 0 0 0', col=False, color='0.2 0.45 0.85', n='body')}"
              f"<visual name='head'><pose>0 0 1.32 0 0 0</pose><geometry><sphere><radius>0.12</radius></sphere></geometry><material><diffuse>0.95 0.8 0.65 1</diffuse><ambient>0.95 0.8 0.65 1</ambient></material></visual></link></model>")
    return ("<light type='directional' name='sun'><cast_shadows>true</cast_shadows><pose>0 0 10 0 0 0</pose><diffuse>0.9 0.9 0.9 1</diffuse><specular>0.2 0.2 0.2 1</specular><direction>-0.4 0.2 -0.9</direction></light>"
            "<scene><ambient>0.55 0.55 0.55 1</ambient><background>0.85 0.88 0.92 1</background><shadows>true</shadows></scene>"
            "<plugin filename='gz-sim-sensors-system' name='gz::sim::systems::Sensors'><render_engine>ogre2</render_engine></plugin>"
            f"<model name='floor'><static>true</static><link name='l'><visual name='v'><pose>{cx:.3f} {cy:.3f} -0.001 0 0 0</pose><geometry><plane><normal>0 0 1</normal><size>{span + 4:.1f} {span + 4:.1f}</size></plane></geometry>"
            "<material><diffuse>0.92 0.9 0.85 1</diffuse><ambient>0.92 0.9 0.85 1</ambient></material></visual></link></model>"
            f"<model name='cams'><static>true</static><link name='l'>{top}{arm}</link></model>{person}"), CAM.format(n="chase", p=look((-1.1, 0.0, 1.05), (0.6, 0, 0.2)), r=2, fov=1.2, w=800, h=600)


def world(w):
    h = w.home
    out = []
    extra, chase = shots(w) if __import__("os").environ.get("IORT_SHOTS") else ("", "")
    for i, (x0, y0, x1, y1) in enumerate(h.walls):
        out.append(static_box(f"wall{i}", min(x0, x1) - 0.05, min(y0, y1) - 0.05, max(x0, x1) + 0.05, max(y0, y1) + 0.05, 0, WALL_H))
    for k, (x0, y0, x1, y1) in h.furniture.items():
        out.append(static_box(k, x0, y0, x1, y1, 0, 0.9 if k == "counter" else 0.45, "0.55 0.4 0.3"))
    for k, o in w.objects.items():
        if o["on"] == "counter":
            m, wd = OBJECTS[o["cls"]]
            out.append(f"<model name='{k}'><pose>{o['pos'][0]:.4f} {o['pos'][1]:.4f} 0.951 0 0 0</pose><link name='l'>"
                       f"<inertial><mass>{m}</mass><inertia><ixx>{m / 12 * (.1 ** 2 + wd ** 2):.2e}</ixx><iyy>{m / 12 * (.1 ** 2 + wd ** 2):.2e}</iyy><izz>{m * wd * wd / 6:.2e}</izz></inertia></inertial>"
                       f"{part(geom((wd, wd, 0.1)), f=1.0, color='0.9 0.3 0.2')}</link>{POSE}</model>")
    P = lambda f, n: f"<plugin filename='gz-sim-{f}-system' name='gz::sim::systems::{n}'/>"  # noqa: E731
    return ("<?xml version='1.0'?><sdf version='1.9'><world name='home'><physics name='p' type='ignored'><max_step_size>0.002</max_step_size><real_time_factor>0</real_time_factor>" + __import__('os').environ.get('DART', '') + "</physics>"
            + P("physics", "Physics") + P("user-commands", "UserCommands") + P("scene-broadcaster", "SceneBroadcaster")
            + "<model name='ground'><static>true</static><link name='l'><collision name='c'><geometry><plane><normal>0 0 1</normal><size>60 60</size></plane></geometry>" + mu(1) + "</collision></link></model>"
            + "".join(out) + arm_model(w.arm) + robot_model(w.robot).replace("</link>", chase + "</link>", 1) + extra + "</world></sdf>")
