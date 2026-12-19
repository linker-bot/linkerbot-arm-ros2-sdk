"""Discover arms on active SocketCAN interfaces, then start the verified arms."""

from ament_index_python.packages import get_package_share_directory
from launch.actions import OpaqueFunction

from launch import LaunchDescription
from linker_arm_ros2.discovery_launch import (
    discovered_arm_nodes,
    discovery_channels_argument,
    load_arm_config,
)


def _launch_setup(context):
    config = load_arm_config(get_package_share_directory("linker_arm_ros2"))
    return discovered_arm_nodes(context, config)


def generate_launch_description():
    return LaunchDescription(
        [discovery_channels_argument(), OpaqueFunction(function=_launch_setup)]
    )
