# LinkerBot Arm ROS2

English | [简体中文](README_zh.md)

Control left and right LinkerBot A7, A7 Lite, P7, and H75 arms through ROS2 topics and services, using the standalone `linkerbot-arm` SDK. Supports Ubuntu 22.04 / Humble / Python 3.10 and Ubuntu 24.04 / Jazzy / Python 3.12.

## Getting Started

1. [Installation and Build](docs/en/INSTALLATION.md): create the matching ROS Python environment and install the paired SDK.
2. [Connecting and Starting](docs/en/getting_started.md): configure CAN, choose a model, and launch one or both arms.
3. [Topics and Joint Control](docs/en/topics.md): read state and publish seven-joint targets.

The [Developer User Manual](docs/en/environment_setup.md) covers configuration, lifecycle services, feedback timestamps, calibration, troubleshooting, and [Docker validation](docs/en/testing.md).

The ROS 2 Python module is `linker_arm_ros2`. Install the paired [dependencies](requirements/source-versions.txt): the pinned public Arm SDK commit and Transport 1.0.1. Start the node for feedback, and use separate `enable` and `home` services when needed.

## P7 Control and Feedback

The P7 control topic accepts seven joint positions (`JointState.position`) and ignores `velocity` and `effort`.
On the state topic, `JointState.effort` reports joint torque from the drives in N·m.
The ROS 2 interface does not accept joint torque or end-effector force commands.

## Development and Validation

Humble/Jazzy share the node, launch files, and configuration. See [Testing and Docker Validation](docs/en/testing.md) for checks. Tests without hardware do not validate physical motion, stopping, or calibration.

Source: [linker-bot/linkerbot-arm-ros2](https://github.com/linker-bot/linkerbot-arm-ros2-sdk). See [CONTRIBUTING.md](CONTRIBUTING.md) for the contribution workflow.
