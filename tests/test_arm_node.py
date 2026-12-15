"""Real rclpy, messages and adapter with fake SDK arms; never open a CAN bus."""

import time
from unittest.mock import create_autospec

import pytest
from linkerbot_arm import ArmFeedback, JointFeedback, PollingPlan

rclpy = pytest.importorskip("rclpy")
from rclpy.executors import SingleThreadedExecutor  # noqa: E402 - after importorskip
from sensor_msgs.msg import JointState  # noqa: E402
from std_srvs.srv import Trigger  # noqa: E402

from linker_arm_ros2 import arm_node, sdk_adapter  # noqa: E402


@pytest.mark.parametrize("arm_type", ["a7", "a7lite", "p7", "h75"])
@pytest.mark.parametrize(
    "side,channel,rate", [("left", "can0", 0), ("right", "can1", 400)]
)
def test_node_adapter_sdk_call_chain(
    monkeypatch, arm_type, side, channel, rate, wait_for_tasks, snapshot_for
):
    cls = create_autospec(sdk_adapter._ARM_CLASSES[arm_type])
    arm = cls.return_value
    arm.get_angles.return_value = [0.0] * 7
    arm.get_velocities.return_value = [0.0] * 7
    received = time.monotonic()
    h75 = arm_type == "h75"
    joint = JointFeedback(
        0,
        0,
        float("nan") if h75 else 0,
        received,
        received,
        None if h75 else received,
        current=0 if h75 else float("nan"),
        current_received_at=received if h75 else None,
    )
    arm._read_feedback.return_value = ArmFeedback(
        (joint,) * 7, True, ("angle", "velocity", "current" if h75 else "torque")
    )
    arm.get_snapshot.return_value = snapshot_for(arm._read_feedback.return_value)
    monkeypatch.setitem(sdk_adapter._ARM_CLASSES, arm_type, cls)
    monkeypatch.setattr(arm_node.ArmNode, "_watch_snapshots", lambda self: None)
    monkeypatch.setattr(arm_node.time, "sleep", lambda duration: None)
    rclpy.init(
        args=[
            "--ros-args",
            "-p",
            f"arm_type:={arm_type}",
            "-p",
            f"side:={side}",
            "-p",
            f"can_interface:={channel}",
            "-p",
            f"joint_state_hz:={float(rate or 100)}",
            "-p",
            "feedback_timeout:=5.0",
        ]
    )
    node = None
    try:
        node = arm_node.ArmNode()
        cls.assert_called_once_with(
            side=side,
            interface_name=channel,
            world_frame="urdf",
            tcp_offset=[0.0, 0.0, 0.0],
        )
        arm.start_polling.assert_called_once_with(
            PollingPlan(joint_state_hz=rate or 100, temperature_hz=0.5 if h75 else 1)
        )
        assert any(timer.timer_period_ns == 10_000_000 for timer in node.timers)
        arm.enable.assert_not_called()
        arm.home_cancellable.assert_not_called()
        assert node.arm.raw_sdk is arm
        assert node.state_pub.topic_name == f"/{side}_arm_joint_state"
        assert node.cmd_sub.topic_name == f"/{side}_arm_joint_control"
        node._publish_state()
        arm.get_snapshot.assert_called()
        arm._read_feedback.assert_not_called()
        arm.get_angles.assert_not_called()
        arm.get_velocities.assert_not_called()
        if not h75:
            arm.get_torques.assert_not_called()
        node.enabled = True
        message = JointState()
        message.position = [0.1] * 7
        node._cmd_callback(message)
        wait_for_tasks(node)
        target = arm.set_angles
        target.assert_called_once_with([0.1] * 7)
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        try:
            future = executor.create_task(
                node._srv_home(Trigger.Request(), Trigger.Response())
            )
            executor.spin_until_future_complete(future, timeout_sec=2.0)
            assert future.result().success
            arm.home_cancellable.assert_called_once()
            future = executor.create_task(
                node._srv_emergency_stop(Trigger.Request(), Trigger.Response())
            )
            executor.spin_until_future_complete(future, timeout_sec=2.0)
            assert future.result().success
            arm.emergency_stop.assert_called_once()
        finally:
            executor.shutdown()
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.shutdown()
    arm.disable.assert_called_once()
    arm.close.assert_called_once()


def test_polling_setup_failure_closes_sdk(monkeypatch):
    cls = create_autospec(sdk_adapter.A7)
    arm = cls.return_value
    arm.start_polling.side_effect = RuntimeError("polling setup failed")
    monkeypatch.setitem(sdk_adapter._ARM_CLASSES, "a7", cls)
    rclpy.init(args=["--ros-args", "-p", "arm_type:=a7"])
    try:
        with pytest.raises(RuntimeError, match="polling setup failed"):
            arm_node.ArmNode()
        arm.close.assert_called_once_with()
        arm.enable.assert_not_called()
    finally:
        rclpy.shutdown()
