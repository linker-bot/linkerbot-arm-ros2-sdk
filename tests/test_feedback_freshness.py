"""Real ROS messages/node and SDK decoders with simulated feedback and clocks."""

import math
import struct
from dataclasses import replace
from unittest.mock import Mock

import can
import numpy as np
import pytest

pytest.importorskip("rclpy")
import rclpy
from linkerbot_arm import A7, P7, A7lite, ArmFeedback, JointFeedback
from linkerbot_arm.arm.a7.motor import A7Motor
from linkerbot_arm.arm.a7_lite.motor import A7liteMotor
from linkerbot_arm.arm.p7.motor_v2 import MotorV2
from rclpy.time import Time

from linker_arm_ros2 import arm_node


def sample(received, *, angle=1, **kwargs):
    return ArmFeedback(
        (JointFeedback(angle, 2, 3, received, received, received),) * 7,
        **({"connected": True} | kwargs),
    )


@pytest.fixture
def node(monkeypatch, snapshot_for):
    def forbidden(*args, **kwargs):
        pytest.fail("Freshness tests must not open physical CAN")

    monkeypatch.setattr(can, "Bus", forbidden)
    monkeypatch.setattr(can.interface, "Bus", forbidden)
    fake = Mock()
    fake.get_snapshot.side_effect = lambda: snapshot_for(fake.read_feedback_health())
    monkeypatch.setattr(arm_node, "create_arm", lambda **kwargs: fake)
    monkeypatch.setattr(arm_node.ArmNode, "_watch_snapshots", lambda self: None)
    rclpy.init(args=[])
    instance = arm_node.ArmNode()
    instance.state_pub.publish = Mock()
    instance.host_time = 100.0
    instance.ros_ns = 10_000_000_000
    clock = Mock(ros_time_is_active=False)
    clock.now.side_effect = lambda: Time(nanoseconds=instance.ros_ns)
    instance.test_clock = clock
    monkeypatch.setattr(instance, "get_clock", lambda: clock)
    monkeypatch.setattr(instance, "get_logger", lambda: Mock())
    monkeypatch.setattr(arm_node.time, "monotonic", lambda: instance.host_time)
    yield instance
    instance.destroy_node()
    rclpy.shutdown()


def advance(node, delta=0.01, ros_delta=None):
    node.host_time += delta
    node.ros_ns += round((delta if ros_delta is None else ros_delta) * 1e9)


def stamp(node):
    msg = node.state_pub.publish.call_args.args[0]
    return msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec


def test_repeated_snapshot_is_skipped_then_expires_and_recovers(node):
    node.arm.read_feedback_health.return_value = sample(100.005)
    advance(node)
    node._publish_state()
    assert node.state_pub.publish.call_count == 1, node._feedback_problem
    first_stamp = stamp(node)
    msg = node.state_pub.publish.call_args.args[0]
    assert list(msg.position) == [1.0] * 7
    assert list(msg.velocity) == [2.0] * 7
    assert list(msg.effort) == [3.0] * 7
    assert first_stamp == 100_005_000_000
    advance(node, 0.2)
    node._publish_state()
    assert stamp(node) == first_stamp
    assert node.state_pub.publish.call_count == 1
    advance(node, 0.31)
    node._publish_state()
    assert node.state_pub.publish.call_count == 1
    assert "stale" in node._feedback_problem
    node.arm.read_feedback_health.return_value = sample(node.host_time)
    advance(node)
    node._publish_state()
    assert node.state_pub.publish.call_count == 2
    assert stamp(node) > first_stamp
    assert node._feedback_problem is None
    node.arm.get_angles.assert_not_called()
    node.arm.get_state.assert_not_called()


@pytest.mark.parametrize("number", [int, float, np.float32])
def test_numeric_feedback_is_published_as_ros_float64(node, number):
    joint = JointFeedback(number(1), number(2), number(3), 100.005, 100.005, 100.005)
    node.arm.read_feedback_health.return_value = ArmFeedback((joint,) * 7, True)
    advance(node)
    node._publish_state()
    assert node.state_pub.publish.call_count == 1, node._feedback_problem
    message = node.state_pub.publish.call_args.args[0]
    for field, expected in (
        (message.position, 1.0),
        (message.velocity, 2.0),
        (message.effort, 3.0),
    ):
        assert list(field) == [expected] * 7
        assert all(isinstance(value, float) for value in field)


@pytest.mark.parametrize(
    "fault",
    [
        "closed",
        "short",
        "angle_stale",
        "velocity_stale",
        "torque_stale",
        "nan",
        "missing",
        "future",
        "error",
    ],
)
def test_invalid_feedback_suppresses_complete_message(node, fault):
    received = sample(100.005)
    joint = received.joints[-1]
    if fault == "closed":
        received = replace(received, connected=False)
    elif fault == "short":
        received = replace(received, joints=received.joints[:-1])
    elif fault.endswith("_stale"):
        joint = replace(joint, **{fault.removesuffix("_stale") + "_received_at": 99.0})
    elif fault == "nan":
        joint = replace(joint, torque=math.nan)
    elif fault == "missing":
        joint = replace(joint, velocity_received_at=None)
    elif fault == "future":
        joint = replace(joint, angle_received_at=101.0)
    elif fault == "error":
        node.arm.read_feedback_health.side_effect = RuntimeError("receive failure")
    if len(received.joints) == 7:
        received = replace(received, joints=received.joints[:-1] + (joint,))
    node.arm.read_feedback_health.return_value = received
    advance(node)
    node._publish_state()
    node.state_pub.publish.assert_not_called()
    assert node._feedback_problem


@pytest.mark.parametrize(
    "simulated,ros_step", [(False, 0.001), (True, 0.0), (True, 5.0), (True, -5.0)]
)
def test_consecutive_snapshots_preserve_subperiod_receive_times(
    node, simulated, ros_step
):
    node.test_clock.ros_time_is_active = simulated
    node.arm.read_feedback_health.return_value = sample(100.001_000_123, angle=0.1)
    advance(node, 0.005)
    node._publish_state()
    # Both SDK samples were received before the first publication callback.
    node.arm.read_feedback_health.return_value = sample(100.004_000_123, angle=0.2)
    advance(node, 0.001, ros_step)
    node._publish_state()
    published = [call.args[0] for call in node.state_pub.publish.call_args_list]
    assert [
        (msg.header.stamp.sec, msg.header.stamp.nanosec, msg.position[0])
        for msg in published
    ] == [(100, 1_000_123, 0.1), (100, 4_000_123, 0.2)]
    assert node._feedback_problem is None


def test_paused_sim_time_does_not_pause_feedback_expiry(node):
    node.test_clock.ros_time_is_active = True
    node.arm.read_feedback_health.return_value = sample(node.host_time + 0.005)
    advance(node, ros_delta=0.0)
    node._publish_state()
    assert stamp(node) == 100_005_000_000
    advance(node, 0.6, 0.0)
    node._publish_state()
    assert node.state_pub.publish.call_count == 1
    assert "stale" in node._feedback_problem
    node.arm.read_feedback_health.return_value = sample(node.host_time)
    advance(node, 0.01, 0.0)
    node._publish_state()
    assert node.state_pub.publish.call_count == 2
    assert stamp(node) == 100_610_000_000


def test_connection_closed_while_reading_does_not_publish(node):
    def read_then_close():
        node._connection_closed = True
        return sample(100.005)

    node.arm.read_feedback_health.side_effect = read_then_close
    advance(node)
    node._publish_state()
    node.state_pub.publish.assert_not_called()


@pytest.mark.parametrize("cls", [A7, A7lite, P7])
def test_real_sdk_decoder_to_ros_chain_and_bus_fault(node, cls):
    sdk = cls.__new__(cls)
    sdk._closed = False
    sdk._bus_error = None
    kinds = [A7liteMotor] * 7 if cls is A7lite else [A7Motor] * 7
    if cls is P7:
        kinds[-2:] = [MotorV2] * 2
    sdk._motors = [kind(mid, Mock()) for kind, mid in zip(kinds, range(61, 68))]
    advance(node, 0.005)
    for motor in sdk._motors:
        if isinstance(motor, A7Motor):
            for field in [0x06, 0x05, 0x03]:
                motor._on_message(
                    can.Message(
                        arbitration_id=motor._id,
                        is_extended_id=False,
                        data=bytes([field]) + struct.pack("<f", 0.5),
                    )
                )
        elif isinstance(motor, A7liteMotor):
            motor._on_message(
                can.Message(
                    arbitration_id=0x020000FD | (motor._id << 8),
                    is_extended_id=True,
                    data=bytes.fromhex("ffffffffffff012c"),
                )
            )
        else:
            motor._on_message(
                can.Message(
                    arbitration_id=motor._id,
                    is_extended_id=False,
                    data=bytes.fromhex("01ffffffff00071e"),
                )
            )
        advance(node, 0.001)
    node.arm.read_feedback_health.side_effect = sdk._read_feedback
    node.arm.get_snapshot.side_effect = sdk.get_snapshot
    advance(node, 0.005)
    node._publish_state()
    assert node.state_pub.publish.call_count == 1
    assert stamp(node) == 100_005_000_000
    sdk._on_bus_error(RuntimeError("lost bus"))
    advance(node)
    node._publish_state()
    assert node.state_pub.publish.call_count == 1
    assert "connection failed" in node._feedback_problem


def test_faster_fields_do_not_advance_the_oldest_sample_stamp(node):
    node.arm.read_feedback_health.return_value = sample(100.005)
    advance(node)
    node._publish_state()
    first = stamp(node)
    advance(node, 0.1)
    updated = sample(node.host_time)
    last = replace(updated.joints[-1], torque_received_at=100.005)
    node.arm.read_feedback_health.return_value = replace(
        updated, joints=updated.joints[:-1] + (last,)
    )
    node._publish_state()
    assert stamp(node) == first
    assert node.state_pub.publish.call_count == 1


@pytest.mark.parametrize("timeout", ["0.0", "-0.5", ".nan", ".inf"])
def test_invalid_timeout_is_rejected_before_opening_sdk(monkeypatch, timeout):
    constructor = Mock(side_effect=AssertionError("Unexpected SDK construction"))
    monkeypatch.setattr(arm_node, "create_arm", constructor)
    rclpy.init(
        args=[
            "--ros-args",
            "-p",
            "feedback_timeout:=" + timeout,
        ]
    )
    try:
        with pytest.raises(ValueError, match="feedback_timeout"):
            arm_node.ArmNode()
        constructor.assert_not_called()
    finally:
        rclpy.shutdown()
