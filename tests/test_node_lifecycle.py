"""Real ROS services and executor, using fake SDKs without opening hardware."""

import threading
import time
from unittest.mock import Mock

import pytest

pytest.importorskip("rclpy")
import rclpy
from linkerbot_arm import ArmFeedback, JointFeedback
from rclpy.executors import SingleThreadedExecutor
from sensor_msgs.msg import JointState
from std_srvs.srv import Trigger

from linker_arm_ros2 import arm_node
from linker_arm_ros2.arm_protocol import EnableRollbackUnconfirmed


class FakeArm:
    def __init__(self, snapshot_for):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.fail = None
        self.targets = 0
        self.snapshot_for = snapshot_for

    def _call(self, name):
        self.calls.append(name)
        if self.fail == name:
            raise RuntimeError(f"injected {name} failure")

    def set_feedback_rate(self, frequency_hz):
        assert frequency_hz == 100.0

    def enable(self):
        self._call("enable")

    def disable(self):
        self._call("disable")

    def emergency_stop(self):
        self._call("emergency_stop")

    def close(self):
        self._call("close")

    def set_velocities(self, values):
        self._call("velocity")

    def set_position_kps(self, values):
        self._call("kp")

    def calibrate_zero(self):
        self._call("calibrate")

    def set_target_age(self, age):
        self.target_age = age

    def set_angles(self, values):
        self._call("target")

    def read_feedback_health(self):
        received = time.monotonic()
        return ArmFeedback(
            (JointFeedback(0, 0, 0, received, received, received),) * 7, True
        )

    def get_snapshot(self):
        return self.snapshot_for(self.read_feedback_health())

    def wait_for_snapshot(self, previous, timeout):
        threading.Event().wait(0.01)
        return self.get_snapshot()

    def get_angles(self):
        return [0.0] * 7

    get_velocities = get_angles
    get_torques = get_angles

    def home_cancellable(self, cancel):
        self._call("home")
        self.started.set()
        while not cancel.is_set() and not self.release.wait(0.005):
            self.targets += 1


@pytest.fixture
def context(monkeypatch, snapshot_for):
    import can

    def forbid_can(*args, **kwargs):
        pytest.fail("Lifecycle tests must not open a physical CAN bus")

    monkeypatch.setattr(can, "Bus", forbid_can)
    monkeypatch.setattr(can.interface, "Bus", forbid_can)
    sdk = FakeArm(snapshot_for)
    monkeypatch.setattr(arm_node, "create_arm", lambda **kwargs: sdk)
    monkeypatch.setattr(arm_node.time, "sleep", lambda duration: None)
    monkeypatch.setattr(
        arm_node.ArmNode,
        "_pause",
        lambda self, cancel, duration: self._check_task(cancel),
    )
    rclpy.init(args=["--ros-args", "-p", "arm_type:=a7lite"])
    yield sdk
    sdk.release.set()
    if rclpy.ok():
        rclpy.shutdown()


def spin_until(executor, predicate):
    deadline = time.monotonic() + 2
    while not predicate() and time.monotonic() < deadline:
        executor.spin_once(timeout_sec=0.01)
    assert predicate()


@pytest.mark.parametrize("stop_name", ["emergency_stop", "disable"])
def test_home_can_be_stopped_while_state_publication_continues(context, stop_name):
    sdk = context
    node = arm_node.ArmNode()
    node.enabled = True
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    published = Mock()
    node.state_pub.publish = published
    home = node.create_client(Trigger, "/arm_node/home")
    stop = node.create_client(Trigger, "/arm_node/" + stop_name)
    try:
        assert home.wait_for_service(timeout_sec=1)
        assert stop.wait_for_service(timeout_sec=1)
        homing = home.call_async(Trigger.Request())
        spin_until(executor, sdk.started.is_set)
        spin_until(executor, lambda: published.call_count >= 2)
        assert not homing.done()
        duplicate = home.call_async(Trigger.Request())
        spin_until(executor, duplicate.done)
        assert not duplicate.result().success
        message = JointState()
        message.position = [0.1] * 7
        node._cmd_callback(message)
        assert "target" not in sdk.calls
        stopping = stop.call_async(Trigger.Request())
        spin_until(executor, stopping.done)
        spin_until(executor, homing.done)
        assert stopping.result().success
        assert not homing.result().success
        assert stop_name in sdk.calls
        assert not sdk.release.is_set()  # cancellation, not simulated completion
        assert not node._tasks.busy
        node._cmd_callback(message)
        assert "target" not in sdk.calls  # stop remains latched for streaming
    finally:
        sdk.release.set()
        node.destroy_node()
        executor.shutdown()
    assert sdk.calls.count("close") == 1


def test_startup_passive_enable_and_home_are_separate(context):
    sdk = context
    node = arm_node.ArmNode()
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        assert not sdk.calls and not node.enabled
        enable = node.create_client(Trigger, "/arm_node/enable")
        future = enable.call_async(Trigger.Request())
        spin_until(executor, future.done)
        assert future.result().success and node.enabled
        assert sdk.calls == ["enable", "kp"]
    finally:
        node.destroy_node()
        executor.shutdown()


@pytest.mark.parametrize("stage", ["enable", "kp"])
def test_enable_failure_after_partial_enable_disables_and_closes(context, stage):
    sdk = context
    sdk.fail = stage
    node = arm_node.ArmNode()
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        enable = node.create_client(Trigger, "/arm_node/enable")
        future = enable.call_async(Trigger.Request())
        spin_until(executor, future.done)
        assert not future.result().success
        assert sdk.calls[-2:] == ["disable", "close"]
        assert node._connection_closed and not node.enabled
    finally:
        node.destroy_node()
        executor.shutdown()
    assert sdk.calls.count("close") == 1


@pytest.mark.parametrize("uncertain", [False, True])
def test_checked_enable_failure_does_not_disable_or_close(context, uncertain):
    sdk = context
    failure = EnableRollbackUnconfirmed if uncertain else RuntimeError
    sdk.checked_enable = Mock(side_effect=failure("joint state not confirmed"))
    node = arm_node.ArmNode()
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        enable = node.create_client(Trigger, "/arm_node/enable")
        future = enable.call_async(Trigger.Request())
        spin_until(executor, future.done)
        assert not future.result().success
        assert "joint state not confirmed" in future.result().message
        assert not node.enabled and node._may_be_enabled is uncertain
        assert not node._connection_closed and not sdk.calls
        if not uncertain:
            # Feedback/state rejection is retryable on the same connection.
            sdk.checked_enable.side_effect = None
            sdk.checked_enable.return_value = False
            future = enable.call_async(Trigger.Request())
            spin_until(executor, future.done)
            assert future.result().success and node.enabled
            assert not sdk.calls  # no gain changes, home, or additional enable
    finally:
        node.destroy_node()
        executor.shutdown()
    assert sdk.calls == ["disable", "close"]


def test_lite_reset_then_enable_does_not_trust_stale_node_state(context):
    sdk = context
    sdk.reset_error = Mock(side_effect=RuntimeError("disable before reset"))
    sdk.checked_enable = Mock(return_value=True)
    node = arm_node.ArmNode()
    node.enabled = node._may_be_enabled = True
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        reset = node.create_client(Trigger, "/arm_node/reset_error")
        future = reset.call_async(Trigger.Request())
        spin_until(executor, future.done)
        assert not future.result().success and node.enabled and not sdk.calls

        sdk.reset_error.side_effect = None  # drives are now confirmed stopped
        future = reset.call_async(Trigger.Request())
        spin_until(executor, future.done)
        assert future.result().success and not node.enabled and not node._may_be_enabled
        assert node.cmd_sub is None
        enable = node.create_client(Trigger, "/arm_node/enable")
        future = enable.call_async(Trigger.Request())
        spin_until(executor, future.done)
        assert future.result().success and node.enabled and node.cmd_sub is not None
        sdk.checked_enable.assert_called_once_with()
        assert sdk.calls == ["kp"]
    finally:
        node.destroy_node()
        executor.shutdown()


def _wait_future(future):
    deadline = time.monotonic() + 2
    event = threading.Event()
    while not future.done() and time.monotonic() < deadline:
        event.wait(0.005)
    return future.done()


def test_constructor_entity_failure_closes_sdk(context, monkeypatch):
    sdk = context
    original = RuntimeError("service creation failed")
    create_service = arm_node.ArmNode.create_service

    def fail(self, service_type, name, *args, **kwargs):
        if name == "~/home":
            raise original
        return create_service(self, service_type, name, *args, **kwargs)

    monkeypatch.setattr(arm_node.ArmNode, "create_service", fail)
    with pytest.raises(RuntimeError) as exc:
        arm_node.ArmNode()
    assert exc.value is original
    assert sdk.calls == ["close"]


def test_main_shuts_context_down_if_constructor_fails(context, monkeypatch):
    rclpy.shutdown()

    def fail():
        raise RuntimeError("constructor failed")

    monkeypatch.setattr(arm_node, "ArmNode", fail)
    with pytest.raises(RuntimeError, match="constructor failed"):
        arm_node.main(args=[])
    assert not rclpy.ok()


def test_destroy_cancels_running_home_before_closing(context):
    sdk = context
    node = arm_node.ArmNode()
    node.enabled = True
    future = node._tasks.submit(node._home)
    assert sdk.started.wait(1)
    node.destroy_node()
    assert _wait_future(future)
    assert not future.result()[0]
    assert sdk.calls[-2:] == ["disable", "close"]
    assert not any(t.name.startswith("ArmLifecycle.") for t in threading.enumerate())
    node.destroy_node()
    assert sdk.calls.count("close") == 1


def test_disable_failure_does_not_skip_close(context):
    sdk = context
    node = arm_node.ArmNode()
    node.enabled = True
    sdk.fail = "disable"
    node.destroy_node()
    assert sdk.calls[-1] == "close"


def test_task_thread_start_failure_releases_admission(context, monkeypatch):
    node = arm_node.ArmNode()

    def fail(thread):
        raise RuntimeError("worker start failed")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", fail)
            with pytest.raises(RuntimeError, match="worker start failed"):
                node._tasks.submit(lambda cancel: "done")
        assert not node._tasks.busy
        future = node._tasks.submit(lambda cancel: "done")
        assert _wait_future(future)
        assert future.result() == (True, "done")
    finally:
        node.destroy_node()


def test_failed_node_close_can_be_retried(context):
    sdk = context
    node = arm_node.ArmNode()
    sdk.fail = "close"
    try:
        with pytest.raises(RuntimeError, match="close failure"):
            node.destroy_node()
        assert not node._connection_closed
    finally:
        sdk.fail = None
        node.destroy_node()
    assert node._connection_closed
    assert sdk.calls.count("close") == 2


def test_stop_interrupts_pro_calibration_while_disabled(context):
    sdk = context
    stopped = threading.Event()

    def calibrate(*, cancel_event):
        sdk.started.set()
        assert stopped.wait(1) and cancel_event.is_set()
        sdk._call("interrupted")

    sdk.calibrate_zero = calibrate
    sdk.emergency_stop = stopped.set
    node = arm_node.ArmNode()
    node._pro = True
    try:
        calibration = node._tasks.submit(node._calibrate)
        assert sdk.started.wait(1)
        stop = node._tasks.submit(
            lambda cancel: node._stop(cancel, disable=False), stop=True
        )
        assert _wait_future(stop) and stop.result()[0]
        assert _wait_future(calibration) and not calibration.result()[0]
        assert sdk.calls == ["interrupted"]
    finally:
        stopped.set()
        node.destroy_node()


def test_disable_preempts_enable_readback_and_no_late_reopen(context):
    sdk = context
    checking = threading.Event()
    disabled = threading.Event()
    original_disable = sdk.disable

    def readback(**kwargs):
        checking.set()
        assert disabled.wait(1)

    def disable():
        original_disable()
        disabled.set()

    sdk.require_enabled = readback
    sdk.disable = disable
    node = arm_node.ArmNode()
    try:
        activation = node._tasks.submit(node._enable)
        assert checking.wait(1)
        stop = node._tasks.submit(
            lambda cancel: node._stop(cancel, disable=True), stop=True
        )
        assert _wait_future(stop) and stop.result()[0]
        assert _wait_future(activation) and not activation.result()[0]
        assert sdk.calls == ["enable", "disable"]
        assert not node.enabled and not node._may_be_enabled
    finally:
        disabled.set()
        node.destroy_node()


@pytest.mark.parametrize(
    "operation", ["enable", "pro_enable", "kp", "calibrate", "pro_home"]
)
@pytest.mark.parametrize("stop_name", ["emergency_stop", "disable"])
def test_stop_reaches_sdk_before_blocked_drive_operation_returns(
    context, operation, stop_name
):
    sdk = context
    node = arm_node.ArmNode()
    node._pro = operation.startswith("pro_")
    node.enabled = operation == "pro_home"
    stopped = threading.Event()
    sdk.require_enabled = Mock()
    sdk.move_j = Mock()

    def blocked(*args):
        sdk.started.set()
        if not sdk.release.wait(2):
            raise TimeoutError("test did not release drive operation")

    setattr(sdk, stop_name, stopped.set)
    if operation == "pro_home":
        sdk.set_velocities = blocked
        action = node._home
    elif operation == "calibrate":
        sdk.calibrate_zero = blocked
        action = node._calibrate
    else:
        setattr(sdk, "set_position_kps" if operation == "kp" else "enable", blocked)
        action = node._enable

    try:
        future = node._tasks.submit(action)
        assert sdk.started.wait(1)
        stop = node._tasks.submit(
            lambda cancel: node._stop(cancel, disable=stop_name == "disable"), stop=True
        )
        assert stopped.wait(1)
        sdk.release.set()
        assert _wait_future(stop) and stop.result()[0]
        assert _wait_future(future) and not future.result()[0]
        sdk.move_j.assert_not_called()
        if operation != "kp":
            sdk.require_enabled.assert_not_called()
        assert "kp" not in sdk.calls
        if stop_name == "emergency_stop":
            assert node._halted and node.cmd_sub is None
        else:
            assert not node.enabled and not node._may_be_enabled
    finally:
        sdk.release.set()
        node.destroy_node()


def test_pro_shutdown_while_setting_home_speed_does_not_start_motion(context):
    sdk = context
    node = arm_node.ArmNode()
    node._pro = node.enabled = True
    sdk.move_j = Mock()

    def blocked(values):
        sdk.started.set()
        assert sdk.release.wait(1)

    sdk.set_velocities = blocked
    sdk.disable = sdk.release.set
    try:
        future = node._tasks.submit(node._home)
        assert sdk.started.wait(1)
        node.destroy_node()
        assert _wait_future(future) and not future.result()[0]
        sdk.move_j.assert_not_called()
    finally:
        sdk.release.set()
        node.destroy_node()
