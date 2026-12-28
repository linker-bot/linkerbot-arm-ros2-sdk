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
    "side,channel,rate", [("left", "can0", 0), ("right", "can1", 500)]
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


@pytest.mark.parametrize("model", ["a7", "a7lite", "p7", "h75"])
@pytest.mark.parametrize("missing", [False, True], ids=["refused", "unknown"])
def test_enable_requires_seven_measured_drives(monkeypatch, model, missing):
    sdk = sdk_adapter._sdk
    cls = create_autospec(sdk_adapter._ARM_CLASSES[model])
    arm = cls.return_value
    monkeypatch.setitem(sdk_adapter._ARM_CLASSES, model, cls)
    monkeypatch.setattr(arm_node.ArmNode, "_watch_snapshots", lambda self: None)
    monkeypatch.setattr(arm_node.time, "sleep", lambda _: None)
    rclpy.init(args=["--ros-args", "-p", f"arm_type:={model}"])
    node = arm_node.ArmNode()
    executor = SingleThreadedExecutor()
    executor.add_node(node)

    def enable(j3):
        joints = tuple(
            sdk.JointEnableState(mid, j3 if mid == 63 else True, time.monotonic())
            for mid in range(61, 68)
        )
        arm.get_enable_state.return_value = sdk.ArmEnableState(joints, True)
        task = executor.create_task(
            node._srv_enable(Trigger.Request(), Trigger.Response())
        )
        executor.spin_until_future_complete(task, timeout_sec=2)
        return task.result()

    try:
        response = enable(None if missing else False)
        assert not response.success
        assert ("unknown" if missing else "partial") in response.message
        assert "J3" in response.message
        assert not node.enabled and node._may_be_enabled and node.cmd_sub is None
        arm.disable.assert_not_called()
        if model == "a7lite":
            arm.set_position_kps.assert_not_called()
        assert enable(True).success
        assert node.enabled and node.cmd_sub is not None
        if model in ("a7lite", "h75"):
            arm._enable_checked.return_value = False
        assert not enable(
            False
        ).success  # stale "already enabled" must not bypass readback
        assert not node.enabled and node.cmd_sub is None
    finally:
        node.destroy_node()
        executor.shutdown()
        rclpy.shutdown()
    arm.disable.assert_called_once()


def test_explicit_pro_uses_native_snapshot_and_pp(monkeypatch, wait_for_tasks):
    from threading import Event

    sdk = sdk_adapter._sdk
    cls = create_autospec(sdk.H75Pro)
    arm = cls.return_value
    monkeypatch.setitem(sdk_adapter._ARM_CLASSES, "h75_pro", cls)
    monkeypatch.setattr(arm_node.ArmNode, "_watch_snapshots", lambda self: None)
    monkeypatch.setattr(arm_node.time, "sleep", lambda _: None)
    rclpy.init(args=["--ros-args", "-p", "arm_type:=h75_pro", "-p", "side:=right"])
    node = arm_node.ArmNode()
    try:
        arm.enable.assert_not_called()
        services = {s.srv_name.rsplit("/", 1)[-1] for s in node.services}
        assert {
            "enable",
            "disable",
            "home",
            "emergency_stop",
            "resume",
            "reset_error",
            "calibrate_zero",
        } <= services
        assert node.normal_max_velocity == 1.83
        now = time.monotonic()
        arm.get_snapshot.return_value = sdk.ArmSnapshot(
            1, 1, now, (0.2,) * 7, (0.0,) * 7, currents=(0.1,) * 7
        )
        assert node._check_feedback_health()
        arm.read_feedback.assert_not_called()
        # A drive already active before this session is not ours to disable.
        arm.enable.side_effect = RuntimeError("Disable H75 Pro before enabling")
        with pytest.raises(RuntimeError, match="before enabling"):
            node._enable(Event())
        arm.disable.assert_not_called()
        arm.close.assert_not_called()
        assert not node.enabled and not node._may_be_enabled
        arm.enable.side_effect = None
        arm.get_enable_state.return_value = sdk.ArmEnableState(
            tuple(sdk.JointEnableState(i, True, now) for i in range(51, 58)), True
        )
        node._enable(Event())
        arm.enable.assert_called_with(mode=sdk.ControlMode.PP)
        assert "already enabled" in node._enable(Event())
        assert arm.enable.call_count == 2  # one rejection and one successful attempt
        node._cmd_callback(JointState(position=[0.2] * 7))
        wait_for_tasks(node)
        arm.set_velocities.assert_called_once_with([0.5] * 7)
        arm.set_angles.assert_called_once_with([0.2] * 7)
        age = arm.set_motion_queue_policy.call_args.kwargs["max_target_age_s"]
        assert 0 < age <= node.cmd_timeout
        node._schedule_speed_mode(normal=True)
        wait_for_tasks(node)
        arm.set_velocities.assert_called_with([1.83] * 7)
        node._home(Event())
        arm.set_motion_queue_policy.assert_called_with(max_target_age_s=None)
        arm.set_velocities.assert_called_with([0.5] * 7)
        arm.move_j.assert_called_once_with([0.0] * 7, blocking=False, max_velocity=0.5)
        arm.wait_motion_done.assert_called_once()
    finally:
        node.destroy_node()
        rclpy.shutdown()
    arm.disable.assert_called_once()


@pytest.mark.parametrize("model", ["a7", "p7"])
@pytest.mark.parametrize("uncertain", [False, True])
def test_sdk_owns_selective_position_enable_rollback(monkeypatch, model, uncertain):
    from threading import Event

    cls = create_autospec(sdk_adapter._ARM_CLASSES[model])
    sdk = cls.return_value
    error = sdk_adapter._SDK_ENABLE_ROLLBACK_UNCONFIRMED if uncertain else RuntimeError
    sdk.enable.side_effect = error("rejected by SDK")
    monkeypatch.setitem(sdk_adapter._ARM_CLASSES, model, cls)
    monkeypatch.setattr(arm_node.ArmNode, "_watch_snapshots", lambda self: None)
    monkeypatch.setattr(arm_node.time, "sleep", lambda _: None)
    rclpy.init(args=["--ros-args", "-p", f"arm_type:={model}"])
    node = arm_node.ArmNode()
    try:
        with pytest.raises(RuntimeError, match="rejected by SDK"):
            node._enable(Event())
        assert not node.enabled and node._may_be_enabled == uncertain
        assert node._halted == uncertain
        sdk.disable.assert_not_called()
        sdk.close.assert_not_called()
    finally:
        node.destroy_node()
        rclpy.shutdown()
    if not uncertain:
        sdk.disable.assert_not_called()
