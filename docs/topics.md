# 话题与关节控制

## 话题列表

| 话题 | 方向 | 消息类型 |
| --- | --- | --- |
| `/left_arm_joint_state` | 节点发布左臂状态 | `sensor_msgs/msg/JointState` |
| `/right_arm_joint_state` | 节点发布右臂状态 | `sensor_msgs/msg/JointState` |
| `/left_arm_joint_control` | 节点接收左臂目标 | `sensor_msgs/msg/JointState` |
| `/right_arm_joint_control` | 节点接收右臂目标 | `sensor_msgs/msg/JointState` |

以上为默认无 namespace 的完整路径。话题为相对名称，使用 namespace 或 remap 时相应变化。均使用可靠、易失 QoS。状态发布深度为 10，目标订阅只保留最新一条（深度 1）。

## 关节顺序与单位

| 臂侧 | `name`，按 J1 到 J7 顺序 |
| --- | --- |
| 左臂 | `["61", "62", "63", "64", "65", "66", "67"]` |
| 右臂 | `["51", "52", "53", "54", "55", "56", "57"]` |

状态字段为：`position`（rad）、`velocity`（rad/s）、`effort`（N·m）。关节名称采用 CAN ID，不是 URDF 关节名。SDK 根据型号和左右臂检查限位，不应把一款型号的范围套用于另一款。

## 发送目标

先调用[使能服务](services.md)，再发布七个有限角度。下面示例保持全部关节在已确认的零位，并以 100 Hz 发布；实际运动时替换为经过限位与路径检查的目标。

```bash
ros2 topic pub --rate 100 /left_arm_joint_control sensor_msgs/msg/JointState \
  '{name: ["61", "62", "63", "64", "65", "66", "67"], position: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]}'
```

输入保持旧版固定顺序：七个 `position` 始终解释为 J1 到 J7；忽略 `name`，不按名称校验或重排。旧调用方可继续只传七个角度，不必新增字段。

长度错误、NaN/Inf 或滤波结果非有限时拒绝整条消息，不改变滤波历史与有效命令时间。目标仍要通过 SDK 校验，发送话题不会得到单条目标的服务回执；查看节点日志和实际反馈确认效果。

控制只使用固定顺序的 `position`；`header.stamp`、`velocity`、`effort` 不用于目标调度或速度配置。消息没有轨迹时标，也不能替代轨迹规划和碰撞检测。

<a id="speed-management"></a>

## 速度与滤波

H75 与 H75 Pro 都使用 PP，速度设置由 SDK 下发给驱动器。Pro 七轴的统一速度不超过 J3、J4 的 1.83 rad/s。直接使用 SDK 的 Pro 使能仍默认 CSP，ROS 节点显式选择 PP。

控制超时、调速和维护定时器均使用单调时钟，暂停或回拨 `/clock` 不会延长有效期。首次目标前先完成全臂慢速配置。首条目标被 SDK 接受后开始 `startup_delay` 计时，随后切到正常速度。达到 `cmd_timeout` 未接受新目标时回退慢速并重置滤波，下次目标重新进入启动阶段。

命令超时是速度模式回退，**不会自动发送急停或失能**。需要停止时调用[停止服务](services.md#stop-and-resume)。

速度配置在后台等待物理发送回执，执行器继续处理反馈和服务。此期间仅保留最新合法目标；被替换目标不进入滤波历史，待发年龄达到 `cmd_timeout` 时按主机单调时钟丢弃。新目标成功提交后不会重放旧待发目标。其他生命周期任务忙碌时，目标暂不接收。

H75 Pro 的目标提交可能触发驱动状态补读。节点在后台提交，期间仅保留一个最新有效目标；SDK 按剩余的 `cmd_timeout` 限制提交和排队时间。回零不沿用流式目标的期限。

速度配置部分失败后，须先恢复所有关节慢速，再接受目标。重试间隔从 50 ms 逐步增至 1 s。没有新指令且目标超时后停止重试；下一条有效目标仍须先通过慢速配置。滤波只提交 SDK 接受的目标；停止、成功回零及超时恢复会清空窗口。P7 的流式输入还受 SDK 速度/加速度限幅，首帧保持测量位置，须持续输入才能推进后续目标。

## 接收状态

```bash
ros2 topic echo /left_arm_joint_state --once
ros2 topic hz /left_arm_joint_state
```

SDK 按 `joint_state_hz` 轮询。每次产生完整且新鲜的七轴快照就唤醒发布，同一份只发布一次，无新快照就跳过。H75 和 H75 Pro 的电流保留在 SDK 中，ROS `effort` 留空。

[返回总览](environment_setup.md)
