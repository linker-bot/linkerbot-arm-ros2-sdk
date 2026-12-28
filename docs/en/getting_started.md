# Connecting and Starting

## 1. Prepare the CAN Interface

A7, A7 Lite, P7, H75, and H75 Pro use classic CAN at 1 Mbit/s. On Linux, install the adapter driver and confirm that a SocketCAN interface such as `can0` exists before configuring it:

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000
sudo ip link set can0 up
ip -details link show can0
```

Replace `can0` with the actual interface. Configure each arm's interface for dual-arm operation. For automatic interface detection, see the [CAN detection tool](tools.md#can-detection).

<a id="configure"></a>

## 2. Check the Configuration

Edit `~/linkerbot_ws/src/linkerbot-arm-ros2/config/arm_config.yaml`. Example for a first single-arm session:

```yaml
arm_type: "a7lite"  # a7 | a7lite | p7 | h75 | h75_pro
calibrate_zero: false
left_arm: "can0"
right_arm: "can1"
```

Set the fields to match the device. H75 Pro requires [manual selection and the matching PP build](configuration.md#h75-pro). Startup opens polling. Call `enable` explicitly and use `home` separately when needed.

Launch reads the installed configuration. Rebuild after editing so the next launch uses the updated file:

```bash
cd ~/linkerbot_ws
python /usr/bin/colcon build --packages-select linker_arm_ros2 --symlink-install
source install/setup.bash
cat install/linker_arm_ros2/share/linker_arm_ros2/config/arm_config.yaml
```

## 3. Start One or Both Arms

In a terminal with [ROS and the venv activated](INSTALLATION.md#using-a-new-terminal), run `ros2` with the venv's `python`. The system `ros2` launcher uses system Python and may miss the SDK installed in the venv during discovery.

```bash
# Left arm
python "$(command -v ros2)" launch linker_arm_ros2 single_arm.launch.py
# Right arm: use in a separate session
python "$(command -v ros2)" launch linker_arm_ros2 single_arm.launch.py side:=right
# Both arms: use instead of the single-arm commands above
python "$(command -v ros2)" launch linker_arm_ros2 dual_arm.launch.py
# Automatic discovery: requires a compatible Arm SDK and replaces manual launch
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py
```

Choose one launch mode and run only one controller process for each arm. Manual launch reads the model and interface from YAML. [Automatic discovery](configuration.md#can-discovery) scans active CAN interfaces and can start a single arm or multiple arms of different models.

## 4. Read State

In another terminal with the same environment activated:

```bash
ros2 node list
ros2 topic echo /left_arm_joint_state --once
```

Left-arm names are `"61"` through `"67"`; right-arm names are `"51"` through `"57"`. `position` uses rad, `velocity` uses rad/s, and `effort` uses N·m. Only complete, fresh feedback is published. If no message arrives, see [Feedback Validity](feedback.md).

## 5. Enable

Ensure that the arm has room to home, then call:

```bash
ros2 service call /left_arm_node/enable std_srvs/srv/Trigger '{}'
```

Wait for the enable service to succeed before commanding the arm. Use the separate `home` service only when you intend to move to zero.

## 6. Stop and Exit

```bash
# Software stop: keep the node running and pause subsequent targets
ros2 service call /left_arm_node/emergency_stop std_srvs/srv/Trigger '{}'
# Disable
ros2 service call /left_arm_node/disable std_srvs/srv/Trigger '{}'
```

After stopping, explicitly call `resume` to resume control. Press Ctrl+C in the launch terminal to exit. The node cancels tasks, attempts to disable the arm, and closes the SDK; handle any cleanup error reported in the logs. See [Lifecycle Services](services.md) for response semantics and limits.

[Back to overview](environment_setup.md)
