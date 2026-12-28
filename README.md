# LinkerBot Arm ROS2

English | [简体中文](README_zh.md)

Control left and right LinkerBot A7, A7 Lite, P7, H75, and H75 Pro arms through ROS2 topics and services, using the standalone `linkerbot-arm` SDK. Supports Ubuntu 22.04 / Humble / Python 3.10 and Ubuntu 24.04 / Jazzy / Python 3.12.

## Getting Started

1. [Installation and Build](docs/en/INSTALLATION.md): create the matching ROS Python environment and install the paired SDK.
2. [Connecting and Starting](docs/en/getting_started.md): configure CAN, choose a model, and launch one or both arms.
3. [Topics and Joint Control](docs/en/topics.md): read state and publish seven-joint targets.

The [Developer User Manual](docs/en/environment_setup.md) covers configuration, lifecycle services, feedback timestamps, calibration, troubleshooting, and [Docker validation](docs/en/testing.md).

The ROS2 package and Python import remain `linker_arm_ros2`. Install Arm and Transport 2.1.0 [from PyPI](docs/en/INSTALLATION.md#paired-sdk), [local wheels](docs/en/INSTALLATION.md#sdk-2-wheels) or [pinned sources](docs/en/INSTALLATION.md#sdk-source).

Select [H75 Pro](docs/en/configuration.md#h75-pro) explicitly; discovery reports H75. Startup opens feedback polling without enabling or homing. Use the separate `enable` and `home` services.

## P7 Control and Feedback

The P7 control topic accepts seven joint positions (`JointState.position`) and ignores `velocity` and `effort`.
On the state topic, `JointState.effort` reports joint torque from the drives in N·m.
The ROS 2 interface does not accept joint torque or end-effector force commands.

## Development and Validation

Humble/Jazzy share the node, launch files, and configuration. See [Testing and Docker Validation](docs/en/testing.md) for checks. Tests without hardware do not validate physical motion, stopping, or calibration.

Source: [linker-bot/linkerbot-arm-ros2-sdk](https://github.com/linker-bot/linkerbot-arm-ros2-sdk).
