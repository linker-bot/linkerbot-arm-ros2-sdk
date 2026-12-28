"""Faults retain enable, cancel movement and require an explicit healthy resume."""

import time
from dataclasses import replace
from unittest.mock import Mock

import pytest

pytest.importorskip("rclpy")
import rclpy
from linkerbot_arm import ArmFeedback, JointFeedback
from rclpy.executors import SingleThreadedExecutor
from sensor_msgs.msg import JointState
from std_srvs.srv import Trigger

from linker_arm_ros2 import arm_node


@pytest.fixture
def setup(monkeypatch, wait_for_tasks, snapshot_for):
    fake = Mock()
    fake.get_snapshot.side_effect = lambda: snapshot_for(fake.read_feedback_health())
    stamp = time.monotonic()
    fake.read_feedback_health.return_value = ArmFeedback(
        (JointFeedback(0.0, 0.0, 0.0, stamp, stamp, stamp),) * 7, True
    )
    monkeypatch.setattr(arm_node, "create_arm", lambda **_: fake)
    monkeypatch.setattr(arm_node.ArmNode, "_watch_snapshots", lambda self: None)
    rclpy.init(args=[])
    node = arm_node.ArmNode()
    node.enabled = True
    logger = Mock()
    monkeypatch.setattr(node, "get_logger", lambda: logger)
    node.state_pub.publish = Mock()
    yield node, fake, logger
    wait_for_tasks(node)
    node.destroy_node()
    rclpy.shutdown()


def service(node, method):
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        future = executor.create_task(method(Trigger.Request(), Trigger.Response()))
        executor.spin_until_future_complete(future, timeout_sec=2)
        assert future.done()
        return future.result()
    finally:
        executor.remove_node(node)
        executor.shutdown()


def test_one_stale_field_reports_error_retains_enable_and_requires_resume(
    setup, wait_for_tasks
):
    node, sdk, logger = setup
    good = sdk.read_feedback_health.return_value
    stale = replace(good.joints[-1], velocity_received_at=time.monotonic() - 1)
    sdk.read_feedback_health.return_value = replace(
        good, joints=good.joints[:-1] + (stale,)
    )
    node._pending_command = ([0.2] * 7, time.monotonic())
    node._publish_state()
    wait_for_tasks(node)
    assert node.enabled and node._halted and node._pending_command is None
    sdk.emergency_stop.assert_called_once()
    sdk.disable.assert_not_called()
    text = logger.error.call_args_list[0].args[0]
    assert all(x in text for x in ["can0", "67", "velocity", "age="])
    count = logger.error.call_count
    for _ in range(5):
        node._publish_state()
    assert logger.error.call_count == count
    command = JointState()
    command.position = [0.2] * 7
    node._cmd_callback(command)
    sdk.set_angles.assert_not_called()
    sdk.read_feedback_health.return_value = good
    node._publish_state()
    assert node._halted
    response = service(node, node._srv_resume)
    assert response.success, response.message
    assert not node._halted and node._feedback_fault is None
    sdk.resume.assert_called_once()
    sdk.home_cancellable.assert_not_called()
    sdk.enable.assert_not_called()
    assert not node.has_first_cmd and node._pending_command is None


@pytest.mark.parametrize("reason", ["disabled", "stale", "sdk_fault"])
def test_resume_failure_keeps_latch(setup, reason):
    node, sdk, _ = setup
    node._halted = True
    if reason == "disabled":
        node.enabled = False
    elif reason == "stale":
        sdk.read_feedback_health.return_value = ArmFeedback(
            (JointFeedback(),) * 7, True
        )
    else:
        sdk.resume.side_effect = RuntimeError("drive fault")
    response = service(node, node._srv_resume)
    assert not response.success and node._halted
    sdk.enable.assert_not_called()
    sdk.home_cancellable.assert_not_called()


def test_clock_epoch_wait_is_not_a_communications_fault(setup):
    node, sdk, _ = setup
    node._publish_state()
    assert node._feedback_fault is None
    sdk.emergency_stop.assert_not_called()


def test_steady_monitor_detects_fault_while_ros_clock_is_paused(setup, wait_for_tasks):
    from rclpy.parameter import Parameter

    node, sdk, _ = setup
    node.set_parameters([Parameter("use_sim_time", value=True)])
    sdk.read_feedback_health.return_value = ArmFeedback((JointFeedback(),) * 7, True)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        deadline = time.monotonic() + 1
        while node._feedback_fault is None and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.05)
        assert node.get_clock().now().nanoseconds == 0
        assert node._feedback_fault is not None and node._halted
        wait_for_tasks(node)
        sdk.emergency_stop.assert_called_once()
        sdk.disable.assert_not_called()
        node.state_pub.publish.assert_not_called()
    finally:
        executor.remove_node(node)
        executor.shutdown()


def test_new_fault_during_resume_relocks_motion(setup):
    node, sdk, _ = setup
    node._halted = True
    node._feedback_fault = "previous fault"

    def concurrent_fault():
        node._feedback_fault_generation += 1

    sdk.resume.side_effect = concurrent_fault
    response = service(node, node._srv_resume)
    assert not response.success and node._halted
    assert node._feedback_fault == "previous fault"
    sdk.emergency_stop.assert_called_once()
    sdk.enable.assert_not_called()


def test_enable_rejected_by_fault_does_not_close_or_disable(setup):
    node, sdk, _ = setup
    node._feedback_fault = "stale velocity"
    node._halted = True
    response = service(node, node._srv_enable)
    assert not response.success and node.enabled and node._halted
    sdk.disable.assert_not_called()
    sdk.close.assert_not_called()
    sdk.enable.assert_not_called()


def test_resume_replaces_reader_and_rejects_old_callbacks(setup, wait_for_tasks):
    node, sdk, _ = setup
    old_callback = node.cmd_sub.callback
    assert service(node, node._srv_emergency_stop).success
    assert node.cmd_sub is None
    command = JointState()
    command.position = [0.25] * 7
    old_callback(command)
    sdk.set_angles.assert_not_called()
    assert service(node, node._srv_resume).success
    assert node.cmd_sub.callback is not old_callback
    old_callback(command)
    sdk.set_angles.assert_not_called()
    node.cmd_sub.callback(command)
    wait_for_tasks(node)
    sdk.set_angles.assert_called_once_with([0.25] * 7)
    sdk.emergency_stop.assert_called_once()
    sdk.enable.assert_not_called()
    sdk.home_cancellable.assert_not_called()


def test_disabled_arm_can_reenable_after_feedback_recovers_without_unlocking(setup):
    node, sdk, _ = setup
    node._feedback_fault = "earlier feedback fault"
    node._halted = True
    good = sdk.read_feedback_health.return_value
    assert service(node, node._srv_disable).success
    assert not node.enabled and node.cmd_sub is None

    sdk.read_feedback_health.return_value = ArmFeedback((JointFeedback(),) * 7, True)
    assert not service(node, node._srv_enable).success
    sdk.enable.assert_not_called()
    sdk.close.assert_not_called()

    stamp = time.monotonic()
    sdk.read_feedback_health.return_value = replace(
        good,
        joints=(JointFeedback(0.0, 0.0, 0.0, stamp, stamp, stamp),) * 7,
    )
    assert service(node, node._srv_enable).success
    assert node.enabled and node._halted and node.cmd_sub is None
    sdk.resume.assert_not_called()
    assert service(node, node._srv_resume).success
    assert not node._halted and node.cmd_sub is not None
    sdk.home_cancellable.assert_not_called()


def test_resume_relocks_if_readback_is_partial(setup):
    node, sdk, _ = setup
    node._halted = True
    sdk.require_enabled.side_effect = RuntimeError("partial: J3 disabled")
    response = service(node, node._srv_resume)
    assert not response.success and "J3" in response.message
    assert node._halted and not node.enabled and node._may_be_enabled
    assert node.cmd_sub is None
    sdk.emergency_stop.assert_called_once()


@pytest.mark.parametrize("stage", ["feedback", "subscription"])
def test_failure_after_sdk_resume_relocks_and_discards_reader(
    setup, stage, monkeypatch
):
    node, sdk, _ = setup
    node._halted = True
    node._feedback_fault = "latched"
    node._discard_command_subscription()
    if stage == "feedback":
        sdk.read_feedback_health.side_effect = [
            sdk.read_feedback_health.return_value,
            RuntimeError("injected read error"),
        ]
    else:

        def failed_subscription():
            raise RuntimeError("injected subscription error")

        monkeypatch.setattr(node, "_open_command_subscription", failed_subscription)
    response = service(node, node._srv_resume)
    assert not response.success and "injected" in response.message
    assert node._feedback_fault == "latched" and node._halted and node.cmd_sub is None
    sdk.resume.assert_called_once()
    sdk.emergency_stop.assert_called_once()


def test_paused_simulation_time_does_not_retain_fast_filter(setup, wait_for_tasks):
    from rclpy.parameter import Parameter

    node, sdk, _ = setup
    node.set_parameters([Parameter("use_sim_time", value=True)])
    node.cmd_timeout = 0.03
    node._cmd_callback(JointState(position=[0.1] * 7))
    wait_for_tasks(node)
    assert node._set_speed_mode(normal=True)
    sdk.reset_mock()
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        deadline = time.monotonic() + 1
        while node.has_first_cmd and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.02)
        wait_for_tasks(node)
        assert node.get_clock().now().nanoseconds == 0
        assert not node.has_first_cmd and not node.normal_speed_active
        sdk.set_velocities.assert_called_once_with([node.slow_max_velocity] * 7)
        node._cmd_callback(JointState(position=[0.6] * 7))
        wait_for_tasks(node)
        sdk.set_angles.assert_called_once_with([0.6] * 7)
    finally:
        executor.remove_node(node)
        executor.shutdown()
