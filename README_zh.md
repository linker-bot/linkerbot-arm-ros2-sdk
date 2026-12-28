# LinkerBot Arm ROS2

[English](README.md) | 简体中文

通过 ROS2 话题和服务控制 LinkerBot A7、A7 Lite、P7、H75、H75 Pro 左右机械臂，基于独立 `linkerbot-arm` SDK。支持 Ubuntu 22.04 / Humble / Python 3.10 与 Ubuntu 24.04 / Jazzy / Python 3.12。

## 开始使用

1. [安装与构建](docs/INSTALLATION.md)：创建对应 ROS Python 环境并安装配套 SDK。
2. [连接与启动](docs/getting_started.md)：配置 CAN、选择型号、启动单臂或双臂。
3. [话题与关节控制](docs/topics.md)：读取状态、发送七关节目标。

完整说明见[开发者使用手册](docs/environment_setup.md)，包含配置、生命周期服务、反馈时间戳、标定、故障排查及[Docker 验证](docs/testing.md)。

ROS2 包和 Python 导入名保持 `linker_arm_ros2`。请[从 PyPI 安装](docs/INSTALLATION.md#paired-sdk) Arm 和 Transport 2.1.0，也可使用[本地 wheel](docs/INSTALLATION.md#sdk-2-wheels) 或[固定源码](docs/INSTALLATION.md#sdk-source)。

[H75 Pro](docs/configuration.md#h75-pro) 须手动指定，自动发现按 H75 处理。启动只开启反馈轮询。使能和回零通过独立服务调用。

## P7 控制与反馈

P7 的控制话题只接收七轴位置目标（`JointState.position`），忽略 `velocity` 和 `effort`。
状态话题的 `JointState.effort` 是驱动器回报的关节力矩（N·m），仅用于反馈。
ROS 2 接口不接收关节力矩或末端力控指令。

## 开发与验证

Humble/Jazzy 共用节点、launch 和配置。开发者检查入口见[测试与 Docker 验证](docs/testing.md)；无硬件测试不代表实机运动、停止或标定效果已验证。

源码：[linker-bot/linkerbot-arm-ros2-sdk](https://github.com/linker-bot/linkerbot-arm-ros2-sdk)。
