"""Generate the Gazebo (Harmonic) world for phase C2: the replayed home with a mobile
manipulator, graspable objects, a person model and one logical camera per room.

Layout: the room centres of tools/iort_sim.py ROOMS on a 13 x 10 m floor with outer walls.
Internal walls are omitted; the robot follows the room-adjacency graph between room centres,
so its paths are the same as in phase C1.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from layout import PICKUP, ROOMS  # noqa: E402

OBJECTS = {"ingredients": (0.9, 0.6, 0.1), "medicine": (0.8, 0.1, 0.1), "water": (0.1, 0.3, 0.9),
           "glasses": (0.1, 0.1, 0.1), "charger": (0.9, 0.9, 0.9)}


def shelf_pose(obj, i):
    x, y = ROOMS[PICKUP[obj]]
    return x - 0.9, y + 0.5 - 0.25 * i


def box(name, pose, size, color, static=True, mass=0.1, collide=True, gravity=True):
    sx, sy, sz = size
    col = f"""<collision name="c"><geometry><box><size>{sx} {sy} {sz}</size></box></geometry></collision>""" if collide else ""
    inertial = "" if static else f"""<inertial><mass>{mass}</mass><inertia><ixx>1e-4</ixx><iyy>1e-4</iyy><izz>1e-4</izz></inertia></inertial>"""
    r, g, b = color
    return f"""
    <model name="{name}">
      <static>{str(static).lower()}</static>
      <pose>{pose}</pose>
      <link name="link">{"" if gravity else "<gravity>false</gravity>"}{inertial}{col}
        <visual name="v"><geometry><box><size>{sx} {sy} {sz}</size></box></geometry>
          <material><ambient>{r} {g} {b} 1</ambient><diffuse>{r} {g} {b} 1</diffuse></material></visual>
      </link>
    </model>"""


def robot():
    joints = "".join(f"""
        <plugin filename="gz-sim-detachable-joint-system" name="gz::sim::systems::DetachableJoint">
          <parent_link>gripper</parent_link>
          <child_model>obj_{o}</child_model>
          <child_link>link</child_link>
          <attach_topic>/tb1/attach/{o}</attach_topic>
          <detach_topic>/tb1/detach/{o}</detach_topic>
          <suppress_child_warning>true</suppress_child_warning>
          <topic>/tb1/attach_state/{o}</topic>
        </plugin>""" for o in OBJECTS)
    x, y = ROOMS["living_room"]
    return f"""
    <model name="tb1">
      <pose>{x} {y} 0.05 0 0 0</pose>
      <link name="base">
        <inertial><mass>8</mass><inertia><ixx>0.1</ixx><iyy>0.1</iyy><izz>0.1</izz></inertia></inertial>
        <collision name="c"><geometry><box><size>0.45 0.35 0.12</size></box></geometry></collision>
        <visual name="v"><geometry><box><size>0.45 0.35 0.12</size></box></geometry>
          <material><diffuse>0.2 0.2 0.25 1</diffuse></material></visual>
      </link>
      <link name="caster"><pose>-0.18 0 -0.03 0 0 0</pose>
        <inertial><mass>0.2</mass><inertia><ixx>1e-4</ixx><iyy>1e-4</iyy><izz>1e-4</izz></inertia></inertial>
        <collision name="c"><geometry><sphere><radius>0.03</radius></sphere></geometry>
          <surface><friction><ode><mu>0</mu><mu2>0</mu2></ode></friction></surface></collision>
      </link>
      <joint name="caster_j" type="fixed"><parent>base</parent><child>caster</child></joint>
      <link name="left_wheel"><pose>0.08 0.2 -0.01 -1.5707 0 0</pose>
        <inertial><mass>0.5</mass><inertia><ixx>1e-3</ixx><iyy>1e-3</iyy><izz>1e-3</izz></inertia></inertial>
        <collision name="c"><geometry><cylinder><radius>0.05</radius><length>0.04</length></cylinder></geometry></collision>
        <visual name="v"><geometry><cylinder><radius>0.05</radius><length>0.04</length></cylinder></geometry></visual>
      </link>
      <link name="right_wheel"><pose>0.08 -0.2 -0.01 -1.5707 0 0</pose>
        <inertial><mass>0.5</mass><inertia><ixx>1e-3</ixx><iyy>1e-3</iyy><izz>1e-3</izz></inertia></inertial>
        <collision name="c"><geometry><cylinder><radius>0.05</radius><length>0.04</length></cylinder></geometry></collision>
        <visual name="v"><geometry><cylinder><radius>0.05</radius><length>0.04</length></cylinder></geometry></visual>
      </link>
      <joint name="left_j" type="revolute"><parent>base</parent><child>left_wheel</child><axis><xyz>0 0 1</xyz></axis></joint>
      <joint name="right_j" type="revolute"><parent>base</parent><child>right_wheel</child><axis><xyz>0 0 1</xyz></axis></joint>
      <link name="arm_upper"><pose>0.1 0 0.25 0 0 0</pose>
        <inertial><mass>0.3</mass><inertia><ixx>1e-3</ixx><iyy>1e-3</iyy><izz>1e-3</izz></inertia></inertial>
        <visual name="v"><geometry><box><size>0.04 0.04 0.3</size></box></geometry>
          <material><diffuse>0.9 0.5 0.1 1</diffuse></material></visual>
      </link>
      <link name="arm_fore"><pose>0.1 0 0.45 0 0 0</pose>
        <inertial><mass>0.2</mass><inertia><ixx>1e-3</ixx><iyy>1e-3</iyy><izz>1e-3</izz></inertia></inertial>
        <visual name="v"><geometry><box><size>0.03 0.03 0.25</size></box></geometry>
          <material><diffuse>0.9 0.6 0.2 1</diffuse></material></visual>
      </link>
      <link name="gripper"><pose>0.1 0 0.6 0 0 0</pose>
        <inertial><mass>0.05</mass><inertia><ixx>1e-5</ixx><iyy>1e-5</iyy><izz>1e-5</izz></inertia></inertial>
        <visual name="v"><geometry><box><size>0.06 0.08 0.03</size></box></geometry></visual>
      </link>
      <joint name="shoulder" type="revolute"><parent>base</parent><child>arm_upper</child>
        <pose>0 0 -0.15 0 0 0</pose><axis><xyz>0 1 0</xyz><limit><lower>-1.6</lower><upper>1.6</upper></limit></axis></joint>
      <joint name="elbow" type="revolute"><parent>arm_upper</parent><child>arm_fore</child>
        <pose>0 0 -0.12 0 0 0</pose><axis><xyz>0 1 0</xyz><limit><lower>-2.4</lower><upper>2.4</upper></limit></axis></joint>
      <joint name="wrist" type="fixed"><parent>arm_fore</parent><child>gripper</child></joint>
      <plugin filename="gz-sim-diff-drive-system" name="gz::sim::systems::DiffDrive">
        <left_joint>left_j</left_joint><right_joint>right_j</right_joint>
        <wheel_separation>0.4</wheel_separation><wheel_radius>0.05</wheel_radius>
        <topic>/tb1/cmd_vel</topic><odom_topic>/tb1/odom</odom_topic><odom_publish_frequency>20</odom_publish_frequency>
        <max_linear_velocity>0.8</max_linear_velocity><max_angular_velocity>2.5</max_angular_velocity>
      </plugin>
      <plugin filename="gz-sim-joint-position-controller-system" name="gz::sim::systems::JointPositionController">
        <joint_name>shoulder</joint_name><topic>/tb1/arm/shoulder</topic><p_gain>40</p_gain><d_gain>2</d_gain></plugin>
      <plugin filename="gz-sim-joint-position-controller-system" name="gz::sim::systems::JointPositionController">
        <joint_name>elbow</joint_name><topic>/tb1/arm/elbow</topic><p_gain>30</p_gain><d_gain>1.5</d_gain></plugin>
      <plugin filename="gz-sim-joint-state-publisher-system" name="gz::sim::systems::JointStatePublisher">
        <topic>/tb1/joint_states</topic></plugin>
      {joints}
    </model>"""


def cameras():
    out = []
    for room, (x, y) in ROOMS.items():
        out.append(f"""
    <model name="cam_{room}">
      <static>true</static>
      <pose>{x} {y} 2.6 0 1.5707 0</pose>
      <link name="link">
        <sensor name="logical" type="logical_camera">
          <logical_camera><near>0.05</near><far>3.0</far><horizontal_fov>1.9</horizontal_fov><aspect_ratio>1.0</aspect_ratio></logical_camera>
          <update_rate>5</update_rate><always_on>true</always_on>
          <topic>/cam/{room}</topic>
        </sensor>
      </link>
    </model>""")
    return "".join(out)


def world():
    walls = [box("wall_s", "6.5 -0.5 0.5 0 0 0", (13.2, 0.1, 1.0), (0.7, 0.7, 0.7)),
             box("wall_n", "6.5 10 0.5 0 0 0", (13.2, 0.1, 1.0), (0.7, 0.7, 0.7)),
             box("wall_w", "-0.1 4.75 0.5 0 0 0", (0.1, 10.6, 1.0), (0.7, 0.7, 0.7)),
             box("wall_e", "13.1 4.75 0.5 0 0 0", (0.1, 10.6, 1.0), (0.7, 0.7, 0.7))]
    objs = []
    for i, (o, col) in enumerate(OBJECTS.items()):
        x, y = shelf_pose(o, i)
        # Props without collision or gravity: carried by the detachable joint, never in contact
        # with the robot body (contacts between a teleported prop and the base made ODE diverge).
        objs.append(box(f"obj_{o}", f"{x:.2f} {y:.2f} 0.05 0 0 0", (0.08, 0.08, 0.1), col,
                        static=False, mass=0.05, collide=False, gravity=False))
    px, py = ROOMS["living_room"]
    person = box("person", f"{px} {py + 0.6} 0.85 0 0 0", (0.35, 0.25, 1.7), (0.95, 0.75, 0.6),
                 static=True, collide=False)
    return f"""<?xml version="1.0"?>
<sdf version="1.9">
  <world name="home">
    <physics name="fast" type="ignored">
      <max_step_size>0.002</max_step_size>
      <real_time_factor>0</real_time_factor>
      <real_time_update_rate>0</real_time_update_rate>
    </physics>
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <plugin filename="gz-sim-logical-camera-system" name="gz::sim::systems::LogicalCamera"/>
    <light name="sun" type="directional"><pose>0 0 10 0 0 0</pose><direction>-0.5 0.1 -0.9</direction></light>
    <model name="ground"><static>true</static><link name="link">
      <collision name="c"><geometry><plane><normal>0 0 1</normal><size>40 40</size></plane></geometry></collision>
      <visual name="v"><geometry><plane><normal>0 0 1</normal><size>40 40</size></plane></geometry></visual>
    </link></model>
    {''.join(walls)}
    {''.join(objs)}
    {person}
    {cameras()}
    {robot()}
  </world>
</sdf>
"""


if __name__ == "__main__":
    out = Path(__file__).with_name("home.sdf")
    out.write_text(world())
    print(out)
