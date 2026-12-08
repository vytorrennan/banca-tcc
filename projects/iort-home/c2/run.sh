#!/bin/bash
# Inside the container: Gazebo server (headless), ROS<->Gazebo bridge, IoRT agent node.
set -e
source /opt/ros/jazzy/setup.bash
cd /iort/c2
RTF=${RTF:-4}
sed "s#<real_time_factor>0</real_time_factor>#<real_time_factor>${RTF}</real_time_factor>#; s#<real_time_update_rate>0</real_time_update_rate>#<real_time_update_rate>$((RTF*500))</real_time_update_rate>#" home.sdf > /tmp/home.sdf
gz sim -s -r /tmp/home.sdf > /tmp/gz.log 2>&1 &
sleep 5
ARGS=(/tb1/cmd_vel@geometry_msgs/msg/Twist]gz.msgs.Twist
      /tb1/odom@nav_msgs/msg/Odometry[gz.msgs.Odometry
      /tb1/arm/shoulder@std_msgs/msg/Float64]gz.msgs.Double
      /tb1/arm/elbow@std_msgs/msg/Float64]gz.msgs.Double
      /world/home/set_pose@ros_gz_interfaces/srv/SetEntityPose)
for o in ingredients medicine water glasses charger; do
  ARGS+=(/tb1/attach/$o@std_msgs/msg/Empty]gz.msgs.Empty /tb1/detach/$o@std_msgs/msg/Empty]gz.msgs.Empty)
done
for r in kitchen dining_room living_room hallway entryway bedroom bathroom_a bathroom_b office_a office_b; do
  ARGS+=(/cam/$r@ros_gz_interfaces/msg/LogicalCameraImage[gz.msgs.LogicalCameraImage)
done
ros2 run ros_gz_bridge parameter_bridge "${ARGS[@]}" > /tmp/bridge.log 2>&1 &
sleep 3
exec python3 /iort/c2/agent_node.py
