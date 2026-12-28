# Configuration

Launch reads `config/arm_config.yaml` from the install space. After editing the source configuration, [rebuild and restart](getting_started.md#configure). Only `joint_state_hz` can be updated at runtime. Other settings take effect on startup.

## YAML Settings

These are the repository's current YAML values, **not all node defaults**.

| Key | Current value | Meaning |
| --- | --- | --- |
| `arm_type` | `"a7lite"` | `a7`, `a7lite`, `p7`, `h75`, or `h75_pro` |
| `left_arm` | `"can4"` | Left-arm SocketCAN interface |
| `right_arm` | `"can2"` | Right-arm SocketCAN interface |
| `position_kp` | `25.0` | A7 Lite position-loop KP; applies only to that model |
| `joint_state_hz` | `100.0` | SDK joint feedback target in Hz; adjustable at runtime, up to 500 including A7 Lite, subject to SDK support |
| `feedback_timeout` | `0.5` | Maximum host reception age of feedback, seconds |
| `feedback_stamp_clock` | `monotonic` | Startup only: SDK monotonic time or host `system` time. See [timestamps](feedback.md). |
| `cmd_timeout` | `6.0` | Time without accepted targets before slow-speed fallback, seconds |
| `slow_max_velocity` | `0.5` | Startup, homing, and recovery speed, rad/s |
| `normal_max_velocity` | Unset | Normal speed in rad/s; H75 Pro defaults to 1.83; H75 defaults to 2.0, others to 3.0 |
| `startup_delay` | `2.0` | Delay from the first accepted target to normal speed, seconds |
| `filter_window` | `1` | Moving-average window; 1 disables smoothing |

`calibrate_zero: true` stores the current pose as zero; it does not move to an existing zero pose. Read [Zero Calibration](tools.md#zero-calibration) before using it.

Run `ros2 param set /left_arm_node joint_state_hz 300.0` to change the SDK polling target without restarting. ROS publishes when a new complete snapshot arrives.

<a id="h75-pro"></a>

## H75 Pro

Use matching Arm and Transport SDK 2.1.0 development packages. Set `arm_type: h75_pro` in the YAML for manual single- or dual-arm launch. H75 and Pro share the same protocol. Discovery reports `h75` and overrides YAML; do not enable discovery for Pro.

Both H75 models use [PP speed management](topics.md#speed-management) in ROS. Pro requires a matching build with PP enable, drive profile, fault reset and drive zero calibration support. All seven software offsets default to zero. The former fixture-specific J2 offset is no longer applied: check the mechanical reference when upgrading existing workspaces.

## CAN Discovery

With an Arm SDK that provides `discover_arms()`, use the dedicated launch file for automatic discovery:

```bash
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py
# Scan only the specified interfaces
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py channels:=can0,can1
```

Omit `channels` to scan all active Linux SocketCAN interfaces. Down links are reported as `interface_down` and left untouched.
The detected model and interfaces override `arm_type`, `left_arm`, and `right_arm` for that launch. All other YAML parameters still apply.
`discover_arms.launch.py` scans once and starts all verified seven-joint arms. A single arm and mixed models are supported.
A unique side keeps its usual node and topic names. When several arms have the same side, their CAN interfaces form separate namespaces, such as `/can0/left_arm_joint_state` and `/can1/left_arm_joint_state`.
Incomplete candidates are skipped with diagnostics. No nodes start if the scan fails to finish or verifies no arms.

Nodes do not rescan or change their binding while running. `dual_arm.launch.py` continues to start both arms from manual YAML configuration.
To discover exactly one arm on a given side, use `single_arm.launch.py discover:=true side:=right channels:=can2`. The single-arm launch uses manual YAML configuration by default.

## Node Parameters and Defaults

Direct node execution defaults to `arm_type=a7`, `can_interface=can0`, `cmd_timeout=3.0`, `startup_delay=6.0`, `filter_window=5`, and `position_kp=20.0`, which differ from YAML. The other motion and publication defaults in the table match.

Launch maps `left_arm` / `right_arm` to each node's `can_interface`. Use node parameter names when running the node directly:

```bash
ros2 run linker_arm_ros2 arm_node --ros-args \
  -r __node:=left_arm_node \
  -p side:=left -p arm_type:=a7lite -p can_interface:=can0 \
  -p filter_window:=1
```

| Node-only parameter | Default | Meaning |
| --- | --- | --- |
| `side` | `"left"` | `left` or `right`; set by the single-arm launch's `side` argument |
| `world_frame` | `"urdf"` | SDK frame convention: `urdf` or `maestro` |
| `tcp_offset` | `[0.0, 0.0, 0.0]` | Three-dimensional SDK TCP offset, meters |

Current launch files do not forward `world_frame` or `tcp_offset` from YAML. Set node parameters directly or write a custom launch file. These settings do not change JointState joint names or ordering.

## Valid Values

- `joint_state_hz`, `feedback_timeout`, and `cmd_timeout` must be finite and positive.
- `startup_delay` must be finite and nonnegative; `filter_window` must be a positive integer.
- H75 uses the SDK's default joint speed cap (currently 2.0 rad/s); H75 Pro uses the J3/J4 common limit of 1.83 rad/s; other models retain the 50 rad/s ROS parameter bound. `slow_max_velocity` must be positive and `normal_max_velocity` may be zero. For H75, remove an existing `normal_max_velocity: 3.0` setting or set it to at most 2.0. With auto-discovery, each node validates against its detected model.
- `position_kp` must be finite, nonnegative, and representable as float32. `tcp_offset` must contain three finite numbers.
- Model, side, and frame must be valid; the interface name must be nonempty; startup switches must be booleans.

The node validates parameters before constructing the SDK or opening CAN. Motion remains subject to the SDK's model and joint-limit checks. See [Topics and Joint Control](topics.md#speed-management) for speed and filtering behavior.

[Back to overview](environment_setup.md)
