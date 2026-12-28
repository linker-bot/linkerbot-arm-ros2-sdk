#!/usr/bin/env python3
"""
单臂启动文件。

从 config/arm_config.yaml 读取配置，启动单个 ArmNode 节点。
默认按手动配置连接。discover:=true 启用 SocketCAN 自动发现。

用法：
  # 启动左臂（默认）
  python "$(command -v ros2)" launch linker_arm_ros2 single_arm.launch.py

  # 启动右臂
  python "$(command -v ros2)" launch linker_arm_ros2 single_arm.launch.py side:=right
"""

from ament_index_python.packages import get_package_share_directory
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration

from launch import LaunchDescription
from linker_arm_ros2.discovery_launch import (
    configured_arm_nodes,
    discovered_arm_nodes,
    discovery_channels_argument,
    load_arm_config,
)


def _launch_setup(context):
    config = load_arm_config(get_package_share_directory("linker_arm_ros2"))
    side = LaunchConfiguration("side").perform(context)
    if LaunchConfiguration("discover").perform(context) == "true":
        return discovered_arm_nodes(context, config, side=side)
    return configured_arm_nodes(config, ((side, "can0"),))


def generate_launch_description():
    side_arg = DeclareLaunchArgument(
        "side",
        default_value="left",
        description="Arm side: left or right",
    )

    return LaunchDescription(
        [
            side_arg,
            DeclareLaunchArgument(
                "discover",
                default_value="false",
                choices=["true", "false"],
                description="Discover the selected side on active SocketCAN interfaces.",
            ),
            discovery_channels_argument(),
            OpaqueFunction(function=_launch_setup),
        ]
    )
