# 配置参数

launch 从安装空间的 `config/arm_config.yaml` 读取配置。修改源码配置后[重新构建并启动](getting_started.md#configure)。仅 `joint_state_hz` 可在线调整，其他配置在启动时生效。

## YAML 配置

下表为仓库当前 YAML 值，**不是全部节点默认值**。

| 配置键 | 当前值 | 含义 |
| --- | --- | --- |
| `arm_type` | `"a7lite"` | `a7`、`a7lite`、`p7`、`h75`、`h75_pro` |
| `left_arm` | `"can4"` | 左臂 SocketCAN 接口 |
| `right_arm` | `"can2"` | 右臂 SocketCAN 接口 |
| `position_kp` | `25.0` | A7 Lite 位置环 KP，仅该型号生效 |
| `joint_state_hz` | `100.0` | SDK 联合反馈目标（Hz），可在线修改；含 A7 Lite 在内上限 500，实际受 SDK 版本限制 |
| `feedback_timeout` | `0.5` | 反馈最大主机接收年龄，秒 |
| `feedback_stamp_clock` | `monotonic` | 启动时选择 SDK 单调时钟或主机系统时间 `system`，详见[反馈时间戳](feedback.md)。 |
| `cmd_timeout` | `6.0` | 无有效目标后的慢速回退时间，秒 |
| `slow_max_velocity` | `0.5` | 启动、回零与恢复速度，rad/s |
| `normal_max_velocity` | 未设置 | 正常速度，rad/s；H75 Pro 默认 1.83；H75 默认 2.0，其他默认 3.0 |
| `startup_delay` | `2.0` | 首次有效目标后切正常速度的延时，秒 |
| `filter_window` | `1` | 滑动平均窗口；1 表示不平滑 |

`calibrate_zero: true` 会把当前位置写成零位，不是运动到已有零位。使用前阅读[标定说明](tools.md#zero-calibration)。

运行中可执行 `ros2 param set /left_arm_node joint_state_hz 300.0`，右臂替换为对应节点名。修改的是 SDK 轮询目标，ROS 会在收到新完整快照时发布。

<a id="h75-pro"></a>

## H75 Pro

使用配套的 Arm 和 Transport SDK 2.1.0 开发包。单臂或双臂手动启动时在 YAML 指定 `arm_type: h75_pro`。H75 与 Pro 的协议相同，自动发现会按 `h75` 处理并覆盖 YAML；Pro 请勿开启自动发现。

H75 和 Pro 的 ROS 节点都使用 [PP 速度管理](topics.md#speed-management)。Pro 需要包含 PP 使能、速度设置、清错和驱动标零功能的配套构建。七轴默认软件零偏均为 0，按驱动零位换算。此前基于现场两台设备的 J2 偏移不再自动应用，升级旧工作空间时须重新核对机械零位。

## CAN 自动发现

安装提供 `discover_arms()` 的 Arm SDK 后，推荐使用专用入口自动发现：

```bash
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py
# 仅扫描指定接口
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py channels:=can0,can1
```

省略 `channels` 会扫描所有已启用的 Linux SocketCAN 接口。未启用的接口只报告 `interface_down`，不会改动系统接口配置。
开启后，机型和接口来自 SDK 的发现结果，覆盖本次启动的 `arm_type`、`left_arm`、`right_arm`；其他 YAML 参数照常使用。
`discover_arms.launch.py` 只扫描一次，启动所有七轴均已验证的机械臂：可以只接一台，也可以接不同型号。
同侧只有一台时保留原有节点和话题名称；同侧有多台时按 CAN 口分命名空间，例如 `/can0/left_arm_joint_state` 和 `/can1/left_arm_joint_state`。
缺轴或身份未确认的候选会跳过并记录原因；扫描未完成或没有可用候选时不启动节点。

节点运行期间不会重扫或自动换绑。`dual_arm.launch.py` 仍按 YAML 手动启动双臂。
如果只想从现场设备中选择指定侧的一台，可用 `single_arm.launch.py discover:=true side:=right channels:=can2`。单臂入口默认仍按 YAML 启动。

## 节点参数与默认值

直接运行节点时，默认 `arm_type=a7`、`can_interface=can0`、`cmd_timeout=3.0`、`startup_delay=6.0`、`filter_window=5`、`position_kp=20.0`，与 YAML 不同。其余上表的运动及发布参数默认值相同。

launch 将 `left_arm` / `right_arm` 转为每个节点的 `can_interface`。直接运行节点须使用节点参数名：

```bash
ros2 run linker_arm_ros2 arm_node --ros-args \
  -r __node:=left_arm_node \
  -p side:=left -p arm_type:=a7lite -p can_interface:=can0 \
  -p filter_window:=1
```

| 仅节点参数 | 默认值 | 说明 |
| --- | --- | --- |
| `side` | `"left"` | `left` 或 `right`；单臂 launch 的 `side` 参数控制它 |
| `world_frame` | `"urdf"` | SDK 坐标系：`urdf` 或 `maestro` |
| `tcp_offset` | `[0.0, 0.0, 0.0]` | SDK 的三维 TCP 偏移，米 |

当前 launch 不转发 YAML 中的 `world_frame`、`tcp_offset`；需要自定义时用节点参数或自行编写 launch。它们不会改变 JointState 的关节名称和顺序。

## 参数边界

- `joint_state_hz`、`feedback_timeout`、`cmd_timeout` 必须为有限正数。
- `startup_delay` 为有限非负数，`filter_window` 为正整数。
- H75 使用 SDK 默认关节速度上限（当前 2.0 rad/s）；H75 Pro 采用 J3/J4 的共同上限 1.83 rad/s；其他型号的 ROS 参数上限仍为 50 rad/s。`slow_max_velocity` 必须为正，`normal_max_velocity` 可以为零。旧 H75 配置若显式填了 `normal_max_velocity: 3.0`，请改为不超过 2.0 或删除该项。选用自动发现时，节点分别按实际发现的机型校验。
- `position_kp` 为可编码为 float32 的有限非负数；`tcp_offset` 必须包含三个有限数值。
- 型号、侧别、坐标系必须合法，接口名不得为空，启动开关须为布尔值。

节点在创建 SDK、打开 CAN 前校验参数；实际运动仍须通过 SDK 的型号与关节限位校验。速度与滤波行为见[话题与关节控制](topics.md#speed-management)。

[返回总览](environment_setup.md)
