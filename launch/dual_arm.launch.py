#!/usr/bin/env python3
"""
双臂启动文件。

从 config/arm_config.yaml 读取全部配置（机型、CAN 接口、运动参数等），
按 YAML 启动配置中的左右臂。

用法：
  python "$(command -v ros2)" launch linker_arm_ros2 dual_arm.launch.py
"""

from ament_index_python.packages import get_package_share_directory

from launch import LaunchDescription
from linker_arm_ros2.discovery_launch import configured_arm_nodes, load_arm_config


def generate_launch_description():
    config = load_arm_config(get_package_share_directory("linker_arm_ros2"))
    return LaunchDescription(
        configured_arm_nodes(config, (("left", "can0"), ("right", "can1")))
    )
