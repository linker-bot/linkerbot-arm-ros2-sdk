"""Exercise the real ROS timer and snapshot publication without hardware."""

import threading
import time
from unittest.mock import Mock

import pytest

rclpy = pytest.importorskip("rclpy")
from rclpy.executors import SingleThreadedExecutor  # noqa: E402

SDK = pytest.importorskip("linkerbot_arm")
from linker_arm_ros2 import arm_node  # noqa: E402
from linker_arm_ros2.arm_factory import create_arm  # noqa: E402


class SnapshotFeed:
    def __init__(self, h75):
        self.snapshot = SDK.ArmSnapshot(0, 1)
        self.h75 = h75
        self.changed = threading.Condition()

    def get_snapshot(self):
        return self.snapshot

    def wait_for_snapshot(self, previous, timeout):
        with self.changed:
            self.changed.wait_for(lambda: self.snapshot != previous, timeout)
            return self.snapshot

    def push(self, *, captured_at=None, angle=0.25):
        captured_at = time.monotonic() if captured_at is None else captured_at
        self.snapshot = SDK.ArmSnapshot(
            snapshot_sequence=self.snapshot.snapshot_sequence + 1,
            connection_generation=1,
            captured_at=captured_at,
            angles=(angle,) * 7,
            measured_speeds=(0.125,) * 7,
            torques=None if self.h75 else (1.25,) * 7,
            currents=(2.0,) * 7 if self.h75 else None,
        )
        with self.changed:
            self.changed.notify_all()


@pytest.mark.parametrize(
    "model, use_sim_time, clock",
    [
        ("a7", False, "monotonic"),
        ("p7", False, "monotonic"),
        ("a7lite", False, "monotonic"),
        ("h75", False, "monotonic"),
        ("a7lite", True, "monotonic"),
        ("a7", False, "system"),
    ],
)
def test_snapshot_events_publish_fresh_revisions_and_rate_is_mutable(
    monkeypatch, model, use_sim_time, clock
):
    feed = SnapshotFeed(h75=model == "h75")
    fake = Mock(wraps=feed)
    fake.set_feedback_rate = Mock()
    fake.close = Mock()
    # Preserve the independent status monitor and its usual valid input.
    received = time.monotonic()
    fake.read_feedback_health = Mock(
        return_value=SDK.ArmFeedback(
            (SDK.JointFeedback(0.25, 0.125, 1.25, received, received, received),) * 7,
            True,
        )
    )
    factory = Mock(return_value=fake)
    monkeypatch.setattr(arm_node, "create_arm", factory)
    rclpy.init(
        args=[
            "--ros-args",
            "-p",
            f"arm_type:={model}",
            "-p",
            "joint_state_hz:=10.0",
            "-p",
            f"use_sim_time:={str(use_sim_time).lower()}",
            "-p",
            f"feedback_stamp_clock:={clock}",
        ]
    )
    node = None
    executor = SingleThreadedExecutor()
    try:
        node = arm_node.ArmNode()
        executor.add_node(node)
        publisher = Mock()
        monkeypatch.setattr(node.state_pub, "publish", publisher)
        if use_sim_time:
            assert node.get_clock().now().nanoseconds == 0  # no /clock messages
        fake.set_feedback_rate.assert_called_once_with(10.0)
        feed.push(captured_at=received - 10)
        node._control_loop()
        publisher.assert_not_called()

        wall_ns = time.time_ns()
        feed.push(captured_at=time.monotonic() - 0.1)
        # The watcher only wakes the executor; it never publishes directly.
        publisher.assert_not_called()
        deadline = time.monotonic() + 1.0
        while not publisher.called and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.05)
        publisher.assert_called_once()
        msg = publisher.call_args.args[0]
        assert list(msg.position) == [0.25] * 7
        assert list(msg.velocity) == [0.125] * 7
        assert list(msg.effort) == ([] if model == "h75" else [1.25] * 7)
        stamp_ns = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
        if clock == "system":
            assert wall_ns - 110_000_000 <= stamp_ns <= wall_ns - 90_000_000
        else:
            assert stamp_ns == round(feed.snapshot.captured_at * 10**9)
        from rclpy.parameter import Parameter

        result = node.set_parameters([Parameter("joint_state_hz", value=200.0)])[0]
        assert result.successful, result.reason
        fake.set_feedback_rate.assert_called_with(200.0)
        result = node.set_parameters([Parameter("joint_state_hz", value=600.0)])[0]
        assert not result.successful
        assert node.joint_state_hz == 200.0
        for _ in range(5):
            executor.spin_once(timeout_sec=0.02)
        publisher.assert_called_once()
    finally:
        if node is not None:
            executor.remove_node(node)
            node.destroy_node()
        executor.shutdown()
        rclpy.shutdown()


def test_snapshot_requires_sdk_support_before_open(monkeypatch):
    from linker_arm_ros2.sdk_adapter import _ARM_CLASSES

    sdk = Mock(spec=["home_cancellable", "_read_feedback", "resume"])
    monkeypatch.setitem(_ARM_CLASSES, "a7", sdk)
    with pytest.raises(RuntimeError, match="with snapshots and set_angles"):
        create_arm("a7", "left", "can0")
    sdk.assert_not_called()
