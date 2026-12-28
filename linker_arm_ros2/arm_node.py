#!/usr/bin/env python3
"""ROS 2 bridge with feedback-driven publication and explicit lifecycle services."""

from __future__ import annotations

import gc
import math
import os
import struct
import threading
import time

import rclpy
from rcl_interfaces.msg import ParameterDescriptor, SetParametersResult
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.clock import Clock, ClockType
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_srvs.srv import Trigger

from linker_arm_ros2.arm_factory import create_arm
from linker_arm_ros2.arm_protocol import ArmProtocol, EnableRollbackUnconfirmed
from linker_arm_ros2.lifecycle_tasks import LifecycleTasks, TaskCancelled

NUM_JOINTS = 7
_CONTROL_MAINTENANCE_PERIOD_S = 0.01
_MOTOR_IDS = {
    "left": list(range(61, 68)),
    "right": list(range(51, 58)),
}


class ArmNode(Node):
    def __init__(self):
        super().__init__("arm_node")

        self.arm = None
        self.enabled = False
        self._may_be_enabled = False
        self._enabling = False
        self._calibrating = False
        self._halted = False
        self._feedback_fault = None
        self._last_published_snapshot = None
        self._feedback_fault_lock = threading.Lock()
        self._feedback_fault_generation = 0
        self._feedback_fault_future = None
        self._connection_closed = False
        self._destroyed = False
        self._command_lock = threading.RLock()
        self._polling_lock = threading.Lock()
        self._snapshot_stop = threading.Event()
        self._snapshot_thread = None
        self._command_subscription_epoch = 0
        self.cmd_sub = None
        self._tasks = LifecycleTasks()
        self._service_group = ReentrantCallbackGroup()
        try:
            self._initialize()
        except BaseException:
            try:
                self.destroy_node()
            except BaseException as cleanup_error:
                self.get_logger().error(
                    f"Initialization cleanup failed: {cleanup_error}"
                )
            raise

    def _initialize(self):
        # ── 参数（由 arm_config.yaml 通过 launch 注入）──────────────
        self.declare_parameter("arm_type", "a7")
        self.arm_type = self.get_parameter("arm_type").value
        self._pro = (
            isinstance(self.arm_type, str) and self.arm_type.lower() == "h75_pro"
        )
        self._joint_speed_limit = 50.0
        if self._pro:
            # One ROS speed is applied to every axis; J3/J4 are the slowest.
            self._joint_speed_limit = 1.83
        elif isinstance(self.arm_type, str) and self.arm_type.lower() == "h75":
            from linkerbot_arm.arm.h75 import H75MotorConfig

            self._joint_speed_limit = H75MotorConfig().max_velocity
        self.declare_parameter("side", "left")
        self.declare_parameter("can_interface", "can0")
        self.declare_parameter(
            "joint_state_hz", 100.0, ParameterDescriptor(dynamic_typing=True)
        )
        self.declare_parameter("feedback_timeout", 0.5)
        self._feedback_stamp_clock = self.declare_parameter(
            "feedback_stamp_clock", "monotonic", ParameterDescriptor(read_only=True)
        ).value
        if self._feedback_stamp_clock not in ("monotonic", "system"):
            raise ValueError("feedback_stamp_clock must be monotonic or system")
        self.declare_parameter("cmd_timeout", 3.0)
        self.declare_parameter("world_frame", "urdf")
        self.declare_parameter("tcp_offset", [0.0, 0.0, 0.0])
        self.declare_parameter("slow_max_velocity", 0.5)
        self.declare_parameter("normal_max_velocity", min(3.0, self._joint_speed_limit))
        self.declare_parameter("startup_delay", 6.0)
        self.declare_parameter("filter_window", 5)
        self.declare_parameter("position_kp", 20.0)

        self.side = self.get_parameter("side").value
        self.can_interface = self.get_parameter("can_interface").value
        self.joint_state_hz = self.get_parameter("joint_state_hz").value
        self.feedback_timeout = float(self.get_parameter("feedback_timeout").value)
        if not math.isfinite(self.feedback_timeout) or self.feedback_timeout <= 0:
            raise ValueError("feedback_timeout must be finite and positive")
        self._feedback_problem = None
        self.cmd_timeout = self.get_parameter("cmd_timeout").value
        self.world_frame = self.get_parameter("world_frame").value
        self.tcp_offset = self.get_parameter("tcp_offset").value
        self.slow_max_velocity = self.get_parameter("slow_max_velocity").value
        self.normal_max_velocity = self.get_parameter("normal_max_velocity").value
        self.startup_delay = self.get_parameter("startup_delay").value
        self.filter_window = self.get_parameter("filter_window").value
        self.position_kp = self.get_parameter("position_kp").value
        self._validate_parameters()
        self.tcp_offset = list(self.tcp_offset)

        # ── 关节名称（与电机 CAN ID 一致）──────────────────────────
        self.joint_names = [str(mid) for mid in _MOTOR_IDS[self.side]]

        # ── 内部状态 ──────────────────────────────────────────────
        self.enabled = False
        self.has_first_cmd = False
        self.first_cmd_time = None
        self.last_cmd_time = None
        self.normal_speed_active = False
        self._speed_recovery_pending = False
        self._speed_retry_delay = 0.0
        self._speed_retry_at = 0
        self._slow_speed_ready = False
        self._pending_command = None

        self._filter_buffers: list[list[float]] = [[] for _ in range(NUM_JOINTS)]
        self._filter_sums: list[float] = [0.0] * NUM_JOINTS

        # ── Step 1: 创建 SDK 实例（自动检查电机通信）─────────────────
        self.arm: ArmProtocol = create_arm(
            arm_type=self.arm_type,
            side=self.side,
            interface_name=self.can_interface,
            world_frame=self.world_frame,
            tcp_offset=self.tcp_offset,
        )
        self.get_logger().info(
            f"SDK arm created: type={self.arm_type}, side={self.side}, "
            f"can={self.can_interface}"
        )

        # ── Publisher / Subscriber ─────────────────────────────────
        state_topic = f"{self.side}_arm_joint_state"
        control_topic = f"{self.side}_arm_joint_control"

        self.state_pub = self.create_publisher(JointState, state_topic, 10)
        self._command_topic = control_topic
        self._open_command_subscription()
        self._snapshot_guard = self.create_guard_condition(self._publish_state)

        # Control maintenance and loss detection do not drive publication.
        self._control_clock = Clock(clock_type=ClockType.STEADY_TIME)
        self.create_timer(
            _CONTROL_MAINTENANCE_PERIOD_S, self._control_loop, clock=self._control_clock
        )
        self.create_timer(
            min(0.1, self.feedback_timeout),
            self._check_feedback_health,
            clock=self._control_clock,
        )

        # ── Services ───────────────────────────────────────────────
        self.create_service(
            Trigger, "~/enable", self._srv_enable, callback_group=self._service_group
        )
        self.create_service(
            Trigger, "~/disable", self._srv_disable, callback_group=self._service_group
        )
        self.create_service(
            Trigger, "~/home", self._srv_home, callback_group=self._service_group
        )
        self.create_service(
            Trigger,
            "~/emergency_stop",
            self._srv_emergency_stop,
            callback_group=self._service_group,
        )
        self.create_service(
            Trigger, "~/resume", self._srv_resume, callback_group=self._service_group
        )
        self.create_service(
            Trigger,
            "~/reset_error",
            self._srv_reset_error,
            callback_group=self._service_group,
        )
        self.create_service(
            Trigger,
            "~/calibrate_zero",
            self._srv_calibrate_zero,
            callback_group=self._service_group,
        )

        self.get_logger().info(f"ArmNode ready: pub={state_topic}, sub={control_topic}")
        self.arm.set_feedback_rate(self.joint_state_hz)
        self.add_on_set_parameters_callback(self._set_live_parameters)
        self._snapshot_thread = threading.Thread(
            target=self._watch_snapshots, name=f"{self.get_name()}-snapshots"
        )
        self._snapshot_thread.start()

    def _validate_joint_state_hz(self, rate):
        maximum = 500
        try:
            valid = (
                not isinstance(rate, bool)
                and isinstance(rate, (int, float))
                and math.isfinite(rate)
                and 0 < rate <= maximum
                and math.isfinite(1.0 / rate)
                and 1e9 / rate <= 2**63 - 1
            )
        except (TypeError, OverflowError):
            valid = False
        if not valid:
            raise ValueError(
                f"joint_state_hz must be a supported positive rate up to {maximum} Hz"
            )

    def _set_live_parameters(self, parameters):
        updates = [p for p in parameters if p.name == "joint_state_hz"]
        if not updates:
            return SetParametersResult(successful=True)
        rate = updates[-1].value
        try:
            self._validate_joint_state_hz(rate)
            with self._polling_lock:
                if self._destroyed or self._connection_closed:
                    raise RuntimeError("SDK connection is closed")
                previous = self.joint_state_hz
                if rate != previous:
                    try:
                        self.arm.set_feedback_rate(rate)
                    except Exception:
                        # The SDK may have stopped the old schedule before the
                        # replacement failed. Keep the reported value and retry it.
                        try:
                            self.arm.set_feedback_rate(previous)
                        except Exception as error:
                            self.get_logger().error(
                                f"Restoring SDK polling failed: {error}"
                            )
                        raise
                    self.joint_state_hz = rate
        except Exception as error:
            return SetParametersResult(successful=False, reason=str(error))
        return SetParametersResult(successful=True)

    def _watch_snapshots(self):
        try:
            previous = self.arm.get_snapshot()
            self._snapshot_guard.trigger()
            while not self._snapshot_stop.is_set():
                snapshot = self.arm.wait_for_snapshot(previous, 0.05)
                if self._snapshot_stop.is_set():
                    return
                if self._snapshot_revision(snapshot) != self._snapshot_revision(
                    previous
                ):
                    self._snapshot_guard.trigger()
                    previous = snapshot
                if not snapshot.connected:
                    self._snapshot_guard.trigger()
                    return
        except Exception as error:
            if not self._snapshot_stop.is_set():
                self.get_logger().error(f"Joint snapshot waiter failed: {error}")

    @staticmethod
    def _snapshot_revision(snapshot):
        return snapshot.connection_generation, snapshot.snapshot_sequence

    def _open_command_subscription(self):
        if self.cmd_sub is None:
            epoch = self._command_subscription_epoch

            def command(msg):
                if epoch == self._command_subscription_epoch:
                    self._cmd_callback(msg, epoch=epoch)

            # A new volatile reader cannot replay the previous reader's queue.
            self.cmd_sub = self.create_subscription(
                JointState, self._command_topic, command, 1
            )

    def _discard_command_subscription(self):
        self._command_subscription_epoch += 1
        if self.cmd_sub is not None:
            self.destroy_subscription(self.cmd_sub)
            self.cmd_sub = None

    def _validate_parameters(self):
        """Reject unusable configuration before constructing the hardware SDK."""
        if not isinstance(self.side, str) or self.side not in _MOTOR_IDS:
            raise ValueError("side must be 'left' or 'right'")
        if not isinstance(self.arm_type, str) or self.arm_type.lower() not in (
            "a7",
            "a7lite",
            "p7",
            "h75",
            "h75_pro",
        ):
            raise ValueError("arm_type must be a7, a7lite, p7, h75 or h75_pro")
        if self.world_frame not in ("urdf", "maestro"):
            raise ValueError("world_frame must be 'urdf' or 'maestro'")
        if not isinstance(self.can_interface, str) or not self.can_interface.strip():
            raise ValueError("can_interface must be a non-empty interface name")
        if (
            isinstance(self.filter_window, bool)
            or not isinstance(self.filter_window, int)
            or self.filter_window < 1
        ):
            raise ValueError("filter_window must be a positive integer")

        def finite(name, value):
            try:
                valid = (
                    not isinstance(value, bool)
                    and isinstance(value, (int, float))
                    and math.isfinite(value)
                )
            except (TypeError, OverflowError):
                valid = False
            if not valid:
                raise ValueError(f"{name} must be a finite number")
            return value

        self._validate_joint_state_hz(self.joint_state_hz)
        if finite("cmd_timeout", self.cmd_timeout) <= 0:
            raise ValueError("cmd_timeout must be positive")
        if finite("startup_delay", self.startup_delay) < 0:
            raise ValueError("startup_delay must be non-negative")
        # Homing needs positive speed for a nonzero return distance.
        limit = self._joint_speed_limit
        if not 0 < finite("slow_max_velocity", self.slow_max_velocity) <= limit:
            raise ValueError(f"slow_max_velocity must be in (0, {limit:g}] rad/s")
        if not 0 <= finite("normal_max_velocity", self.normal_max_velocity) <= limit:
            raise ValueError(f"normal_max_velocity must be in [0, {limit:g}] rad/s")
        kp = finite("position_kp", self.position_kp)
        if kp < 0:
            raise ValueError("position_kp must be non-negative")
        try:
            struct.pack("<f", kp)
        except (OverflowError, struct.error) as error:
            raise ValueError("position_kp must be representable as float32") from error
        if isinstance(self.tcp_offset, (str, bytes)):
            raise ValueError("tcp_offset must contain three finite numbers")
        try:
            if len(self.tcp_offset) != 3:
                raise ValueError("tcp_offset must contain three finite numbers")
            for value in self.tcp_offset:
                finite("tcp_offset", value)
        except TypeError as error:
            raise ValueError("tcp_offset must contain three finite numbers") from error

    # ================================================================
    # 控制循环
    # ================================================================

    def _control_loop(self):
        if self._command_lock.acquire(blocking=False):
            try:
                if (
                    not self._tasks.busy
                    and not self._halted
                    and self._feedback_fault is None
                ):
                    if self.enabled:
                        if self._pending_command is not None:
                            self._accept_pending_command()
                        elif self.has_first_cmd:
                            self._update_speed_mode()
            finally:
                self._command_lock.release()

    def _publish_state(self):
        if self._destroyed or self._connection_closed:
            return
        try:
            snapshot = self.arm.get_snapshot()
            if not snapshot.connected:
                self._report_feedback_problem(
                    "SDK closed or CAN connection failed", fault=True
                )
                return
            captured_at = snapshot.captured_at
            if captured_at is None or not snapshot.is_fresh(
                self.feedback_timeout, now=time.monotonic()
            ):
                if self._check_feedback_health():
                    self._report_feedback_problem(
                        "waiting for a complete joint snapshot"
                    )
                return

            revision = self._snapshot_revision(snapshot)
            if revision == self._last_published_snapshot:
                return
            msg = JointState()
            stamp_ns = round(captured_at * 1_000_000_000)
            if self._feedback_stamp_clock == "system":
                # Project the receive instant, not publication time, into the
                # host clock used by Hand ROS 2 without simulation time.
                stamp_ns += time.time_ns() - time.monotonic_ns()
            msg.header.stamp.sec, msg.header.stamp.nanosec = divmod(
                stamp_ns, 1_000_000_000
            )
            msg.name = self.joint_names
            # Humble's generated float64 setters reject integer-valued numbers.
            # Freshness validation above still rejects non-finite snapshots.
            msg.position = [float(value) for value in snapshot.angles]
            msg.velocity = [float(value) for value in snapshot.measured_speeds]
            msg.effort = [float(value) for value in (snapshot.torques or ())]
        except Exception as error:
            self._report_feedback_problem(
                f"failed to read feedback: {error}", fault=True
            )
            return
        if self._connection_closed:
            return
        self.state_pub.publish(msg)
        self._last_published_snapshot = revision
        if self._feedback_problem is not None:
            self.get_logger().info(
                "Fresh joint feedback available; state publication resumed"
            )
            self._feedback_problem = None

    def _fresh_feedback(self, feedback, now=None):
        count = len(feedback.angles or ()) if self._pro else len(feedback.joints)
        return count == NUM_JOINTS and feedback.is_fresh(self.feedback_timeout, now=now)

    def _check_feedback_health(self):
        # A paused ROS simulation clock must not pause communication monitoring.
        if self._destroyed or self._connection_closed:
            return False
        try:
            feedback = self.arm.read_feedback_health()
            now = time.monotonic()
            if not feedback.connected:
                self._report_feedback_problem(
                    "SDK closed or CAN connection failed", fault=True
                )
            elif not self._fresh_feedback(feedback, now):
                self._report_feedback_problem(
                    self._feedback_details(feedback, now), fault=True
                )
            else:
                return True
        except Exception as error:
            self._report_feedback_problem(
                f"failed to read feedback: {error}", fault=True
            )
        return False

    def _feedback_details(self, feedback, now):
        if self._pro:
            return f"CAN={self.can_interface} incomplete or stale H75 Pro snapshot"
        failures = []
        if len(feedback.joints) != NUM_JOINTS:
            failures.append(f"expected 7 joints, got {len(feedback.joints)}")
        fields = getattr(feedback, "measured_fields", ("angle", "velocity", "torque"))
        for name, joint in zip(self.joint_names, feedback.joints):
            for field in fields:
                value = getattr(joint, field)
                received = getattr(joint, field + "_received_at")
                if received is None or not math.isfinite(received):
                    failures.append(f"joint={name} field={field} missing")
                elif not math.isfinite(value):
                    failures.append(f"joint={name} field={field} non-finite")
                elif not 0 <= now - received <= self.feedback_timeout:
                    failures.append(
                        f"joint={name} field={field} stale age={now - received:.6f}s"
                    )
        return f"CAN={self.can_interface} feedback invalid: " + "; ".join(failures)

    def _report_feedback_problem(self, problem, *, fault=False):
        # An unpowered arm can be observed, but cannot have motion to cancel.
        fault = fault and (self.enabled or self._may_be_enabled)
        with self._feedback_fault_lock:
            if fault:
                self._feedback_fault_generation += 1
            if fault and self._feedback_fault is not None:
                return
            if problem != self._feedback_problem:
                logger = self.get_logger()
                if fault:
                    logger.error(f"Joint feedback fault: {problem}")
                else:
                    logger.warn(f"Joint state publication paused: {problem}")
                self._feedback_problem = problem
            if fault:
                # Do not block the executor on a CAN stop or a busy command lock.
                # Latch immediately; a separate stop worker cancels any active task.
                self._halted = True
                if self._feedback_fault is None:
                    self._feedback_fault = problem
                if self._feedback_fault_future is None:
                    self._feedback_fault_future = self._tasks.submit(
                        lambda cancel: self._stop(cancel, disable=False), stop=True
                    )
                    self._feedback_fault_future.add_done_callback(
                        self._feedback_stop_done
                    )

    def _feedback_stop_done(self, future):
        success, message = future.result()
        if not success:
            self.get_logger().error(f"Feedback fault stop unconfirmed: {message}")

    def _speed_failed(self):
        # No sleeping worker: the regular maintenance tick retries only
        # while a command is still valid. New commands replace the slot.
        self._speed_recovery_pending = True
        self._slow_speed_ready = False
        self._speed_retry_delay = min(1.0, max(0.05, self._speed_retry_delay * 2))
        self._speed_retry_at = self._control_clock.now().nanoseconds + round(
            self._speed_retry_delay * 1e9
        )

    def _set_speed_mode(self, *, normal, raise_on_error=False, cancel=None):
        velocity = self.normal_max_velocity if normal else self.slow_max_velocity
        try:
            self.arm.set_velocities([velocity] * NUM_JOINTS)
        except BaseException as error:
            # A multi-joint speed write may have partially succeeded. Before
            # admitting another target, restore slow speed for every joint.
            with self._command_lock:
                if cancel is not None:
                    self._check_task(cancel)
                self._speed_failed()
                self.get_logger().error(
                    f"Speed update failed; target admission waits for slow-speed retry: {error}",
                    throttle_duration_sec=1.0,
                )
            if raise_on_error or not isinstance(error, Exception):
                raise
            return False
        with self._command_lock:
            if cancel is not None:
                self._check_task(cancel)
            self.normal_speed_active = normal
            self._slow_speed_ready = not normal
            self._speed_retry_at = 0
            self._speed_retry_delay = 0.0
        return True

    def _schedule_speed_mode(self, *, normal, reset_after=False):
        if (
            self._speed_retry_at
            and self._control_clock.now().nanoseconds < self._speed_retry_at
        ):
            return

        def configure(cancel):
            self._check_task(cancel)
            # Keep receipt waits out of both the executor and command lock:
            # newer targets can replace the pending one and stop can interrupt.
            self._set_speed_mode(normal=normal, raise_on_error=True, cancel=cancel)
            with self._command_lock:
                self._check_task(cancel)
                if normal:
                    self.get_logger().info(
                        f"Startup delay elapsed, switching to normal speed "
                        f"({self.normal_max_velocity} rad/s)"
                    )
                if reset_after:
                    pending = self._pending_command
                    self._reset_command_state()
                    self._slow_speed_ready = True
                    self._pending_command = pending
                if not self._pro and self._pending_command is not None:
                    # A normal-speed receipt can arrive after command timeout;
                    # defer its pending target until another slow-speed task.
                    if not normal or not self._command_restarting():
                        self._accept_pending_command()
            if self._pro:
                self._send_pro_target(cancel)
            return "Speed configured"

        try:
            self._tasks.submit(configure, kind="speed")
        except Exception as error:
            self._speed_failed()
            self.get_logger().error(
                f"Failed to start speed configuration: {error}",
                throttle_duration_sec=1.0,
            )

    def _command_restarting(self):
        return (
            not self.has_first_cmd
            or self._speed_recovery_pending
            or (self._control_clock.now() - self.last_cmd_time).nanoseconds / 1e9
            >= self.cmd_timeout
        )

    def _accept_pending_command(self):
        positions, received_at = self._pending_command
        self._pending_command = None
        if time.monotonic() - received_at < self.cmd_timeout:
            self._accept_positions(positions, received_at=received_at)

    def _update_speed_mode(self):
        now = self._control_clock.now()
        time_since_last_cmd = (now - self.last_cmd_time).nanoseconds / 1e9

        if self._speed_recovery_pending:
            if (
                time_since_last_cmd >= self.cmd_timeout
                and self._pending_command is None
            ):
                self._reset_command_state()
            else:
                self._schedule_speed_mode(normal=False, reset_after=True)
            return

        if time_since_last_cmd >= self.cmd_timeout:
            if self.normal_speed_active:
                self.get_logger().warn(
                    f"No accepted command for {time_since_last_cmd:.1f}s, configuring slow speed",
                    throttle_duration_sec=1.0,
                )
                self._schedule_speed_mode(normal=False, reset_after=True)
                return
            self._reset_command_state()
            return

        time_since_first_cmd = (now - self.first_cmd_time).nanoseconds / 1e9
        if not self.normal_speed_active and time_since_first_cmd >= self.startup_delay:
            self._schedule_speed_mode(normal=True)

    # ================================================================
    # 指令回调
    # ================================================================

    def _cmd_callback(self, msg: JointState, *, epoch=None):
        # Never wait behind a lifecycle SDK call on the ROS executor thread.
        if not self._command_lock.acquire(blocking=False):
            return
        try:
            if (
                (epoch is not None and epoch != self._command_subscription_epoch)
                or self._halted
                or self._connection_closed
                or self._feedback_fault is not None
            ):
                return
            if self._tasks.accepting_commands:
                positions = self._command_positions(msg)
                if positions is not None:
                    try:
                        self._prepare_filter(
                            positions, reset=self._command_restarting()
                        )
                    except ValueError as error:
                        self.get_logger().error(str(error), throttle_duration_sec=1.0)
                    else:
                        self._pending_command = (positions, time.monotonic())
                return
            if self._tasks.busy:
                return
            self._accept_command(msg)
        finally:
            self._command_lock.release()

    def _accept_command(self, msg: JointState):
        positions = self._command_positions(msg)
        if positions is not None:
            self._accept_positions(positions)

    def _command_positions(self, msg: JointState):
        if not self.enabled:
            self.get_logger().warn(
                "Received command but arm is not enabled, ignoring",
                throttle_duration_sec=5.0,
            )
            return

        positions = list(msg.position)
        if len(positions) != NUM_JOINTS:
            self.get_logger().error(
                f"Expected {NUM_JOINTS} joint positions, got {len(positions)}"
            )
            return

        # Legacy ROS contract: name is ignored; positions follow fixed axis order.
        for index, position in enumerate(positions, 1):
            if not math.isfinite(position):
                self.get_logger().error(
                    f"Joint {index} target must be finite, got {position}",
                    throttle_duration_sec=1.0,
                )
                return

        return positions

    def _accept_positions(self, positions, *, received_at=None):
        # Also handle a command arriving after timeout but before the timer.
        restarting = self._command_restarting()
        try:
            filtered, buffers, sums = self._prepare_filter(positions, reset=restarting)
        except ValueError as error:
            self.get_logger().error(str(error), throttle_duration_sec=1.0)
            return

        # Speed configuration waits for backend send receipts before the
        # first/recovery target. The calls are not atomic and neither confirms
        # motor execution; target success still means queue admission.
        need_slow = restarting and (
            not self._slow_speed_ready or self.normal_speed_active
        )
        if need_slow or self._pro:
            self._pending_command = (
                positions,
                time.monotonic() if received_at is None else received_at,
            )
            if need_slow:
                self._schedule_speed_mode(normal=False)
            elif (
                not restarting
                and not self.normal_speed_active
                and (self._control_clock.now() - self.first_cmd_time).nanoseconds / 1e9
                >= self.startup_delay
            ):
                # Even a continuously busy stream must yield to the ramp.
                self._schedule_speed_mode(normal=True)
            else:
                try:
                    self._tasks.submit(self._send_pro_target, kind="target")
                except Exception as error:
                    self._pending_command = None
                    self.get_logger().error(f"Target worker unavailable: {error}")
            return
        try:
            self.arm.set_angles(filtered)
        except Exception as error:
            self.get_logger().error(
                f"set_angles rejected command: {error}", throttle_duration_sec=1.0
            )
            return

        # Commit only a target accepted by the SDK. Rejected messages neither
        # enter filter history nor extend the valid-command timeout.
        # A speed worker may leave a pending target while its task finalizes.
        # Once a newer target is admitted, that older target must not be replayed.
        self._pending_command = None
        self._record_target(restarting, buffers, sums)

    def _send_pro_target(self, cancel):
        with self._command_lock:
            self._check_task(cancel)
            if (
                not self._pending_command
                or self._halted
                or not self.enabled
                or self._feedback_fault is not None
            ):
                return
            restarting = self._command_restarting()
            if restarting and (not self._slow_speed_ready or self.normal_speed_active):
                return  # wait for a fresh slow-speed transition
            positions, received_at = self._pending_command
            self._pending_command = None
            try:
                filtered, buffers, sums = self._prepare_filter(
                    positions, reset=restarting
                )
            except ValueError as error:
                self.get_logger().error(str(error), throttle_duration_sec=1.0)
                return
        try:
            remaining = self.cmd_timeout - (time.monotonic() - received_at)
            if remaining <= 0:
                return
            # Account for time spent in ROS even if the SDK must query the
            # drives. Native admission also checks its epoch against stop.
            self.arm.set_target_age(remaining)
            self._check_task(cancel)
            if time.monotonic() - received_at >= self.cmd_timeout:
                return
            self.arm.set_angles(filtered)
        except TaskCancelled:
            raise
        except Exception as error:
            self.get_logger().error(
                f"set_angles rejected command: {error}", throttle_duration_sec=1.0
            )
            return
        with self._command_lock:
            self._check_task(cancel)
            # A newer command may already be pending; do not clear its slot.
            self._record_target(restarting, buffers, sums)

    def _record_target(self, restarting, buffers, sums):
        self._filter_buffers, self._filter_sums = buffers, sums
        self._speed_recovery_pending = False
        now = self._control_clock.now()
        if restarting:
            self.has_first_cmd = True
            self.first_cmd_time = now
            self.get_logger().info(
                f"First command accepted, slow speed for {self.startup_delay}s"
            )
        self.last_cmd_time = now

    def _prepare_filter(self, positions, *, reset=False):
        buffers, sums, filtered = [], [], []
        for i, position in enumerate(positions):
            previous = self._filter_buffers[i]
            total = self._filter_sums[i]
            if (
                reset
                or not math.isfinite(total)
                or not all(map(math.isfinite, previous))
            ):
                previous, total = [], 0.0
            if len(previous) >= self.filter_window:
                total -= previous[0]
                previous = previous[1:]
            candidate = previous + [position]
            total += position
            value = total / len(candidate)
            if not math.isfinite(total) or not math.isfinite(value):
                raise ValueError(f"Joint {i + 1} filtered target must be finite")
            buffers.append(candidate)
            sums.append(total)
            filtered.append(value)
        return filtered, buffers, sums

    def _apply_filter(self, positions: list[float]) -> list[float]:
        """Preview filtered positions without committing a rejected command."""
        return self._prepare_filter(positions)[0]

    # ================================================================
    # Service 回调
    # ================================================================

    def _apply_position_kps(self) -> None:
        """A7 Lite: apply position-loop KP from config to all joints."""
        if self.arm_type.lower() != "a7lite":
            return
        self.arm.set_position_kps([self.position_kp] * NUM_JOINTS)
        self.get_logger().info(f"A7 Lite position KP set to {self.position_kp}")

    def _check_task(self, cancel):
        if cancel.is_set() or self._destroyed:
            raise TaskCancelled("Lifecycle operation cancelled")
        if self._connection_closed:
            raise RuntimeError("SDK connection is closed; restart the node")

    def _pause(self, cancel, duration):
        if cancel.wait(duration):
            raise TaskCancelled("Lifecycle operation cancelled")
        self._check_task(cancel)

    def _reset_command_state(self):
        self._pending_command = None
        self.has_first_cmd = False
        self.normal_speed_active = False
        self.first_cmd_time = None
        self.last_cmd_time = None
        self._speed_recovery_pending = False
        self._speed_retry_at = 0
        self._speed_retry_delay = 0.0
        self._filter_buffers = [[] for _ in range(NUM_JOINTS)]
        self._filter_sums = [0.0] * NUM_JOINTS
        self._slow_speed_ready = False

    def _home(self, cancel):
        with self._command_lock:
            self._check_task(cancel)
            if not self.enabled or self._halted or self._feedback_fault is not None:
                raise RuntimeError(
                    "Home requires an enabled arm without a software stop"
                )
        if self._pro:
            # Stream deadlines must not constrain the SDK's planned MoveJ.
            self.arm.set_target_age(None)
            self._check_task(cancel)
        self._set_speed_mode(normal=False, raise_on_error=True, cancel=cancel)
        with self._command_lock:
            self._check_task(cancel)
            if not self.enabled or self._halted or self._feedback_fault is not None:
                raise TaskCancelled("Home interrupted before motion")
            if self._pro:
                # Reserve the SDK motion under the same lock as stop. Release
                # it before waiting; disable/stop cancels the native stream.
                self.arm.move_j(
                    [0.0] * NUM_JOINTS,
                    blocking=False,
                    max_velocity=self.slow_max_velocity,
                )
        if self._pro:
            # Always reap the submitted stream, including after cancellation.
            self.arm.wait_motion_done()
        else:
            self._check_task(cancel)
            self.arm.home_cancellable(cancel)
        with self._command_lock:
            self._check_task(cancel)
            self._reset_command_state()
        return f"{self.side} arm homed"

    def _confirm_enabled(self, cancel, *, allow_stopped=False):
        # The service worker still owns lifecycle admission. Do not hold the
        # command lock during the potentially blocking drive status query:
        # disable and emergency stop must be able to interrupt it.
        confirm = getattr(self.arm, "require_enabled", None)
        if confirm is None:
            return
        try:
            confirm(allow_stopped=allow_stopped)
        except BaseException:
            with self._command_lock:
                self._check_task(cancel)
                self.enabled = False
                self._may_be_enabled = True
                self._discard_command_subscription()
                self._reset_command_state()
            raise

    def _cleanup_failed_enable(self, cancel):
        if not cancel.is_set():
            try:
                self._close_connection()
            except BaseException as cleanup_error:
                self.get_logger().error(f"Enable cleanup failed: {cleanup_error}")

    def _enable(self, cancel):
        with self._command_lock:
            self._check_task(cancel)
            checked = getattr(self.arm, "checked_enable", None)
            started = not self.enabled
            self._enabling = True
        # The SDK cancels its own in-flight transaction when stop enters.
        # Never serialize that stop behind the transaction or its readback.
        try:
            try:
                self._check_task(cancel)
                if checked is not None:
                    if started or self.arm_type.lower() in ("a7lite", "h75"):
                        started = checked()
                elif started:
                    self.arm.enable()
            except BaseException as error:
                with self._command_lock:
                    self._check_task(cancel)
                    if checked is not None or self._pro:
                        # The SDK owns selective rollback. Never disable drives
                        # that were already running before a rejected attempt.
                        uncertain = isinstance(error, EnableRollbackUnconfirmed)
                        self._may_be_enabled |= self.enabled or uncertain
                        self._halted |= uncertain
                        self.enabled = False
                        self._discard_command_subscription()
                        self._reset_command_state()
                    else:
                        self._may_be_enabled = True
                        self._cleanup_failed_enable(cancel)
                raise
            with self._command_lock:
                self._check_task(cancel)
                self._may_be_enabled = True
        finally:
            with self._command_lock:
                # A cancelled enable may have written before stop acquired
                # the lock. Only that stop can clear its ownership marker.
                if not cancel.is_set():
                    self._enabling = False

        self._check_task(cancel)
        self._confirm_enabled(cancel, allow_stopped=self._halted)
        with self._command_lock:
            self._check_task(cancel)
            if started or not self.enabled:
                self._discard_command_subscription()
                self._reset_command_state()
        try:
            if started:
                self._check_task(cancel)
                self._apply_position_kps()
            with self._command_lock:
                self._check_task(cancel)
                if not self._halted:
                    self._open_command_subscription()
                self.enabled = True
        except BaseException:
            self._cleanup_failed_enable(cancel)
            raise
        return f"{self.side} arm {'enabled' if started else 'already enabled'}"

    def _calibrate(self, cancel):
        with self._command_lock:
            self._check_task(cancel)
            if self.enabled or self._may_be_enabled:
                raise RuntimeError("Arm must be disabled before calibrating zero")
            self._calibrating = True
        try:
            self._check_task(cancel)
            if self._pro:
                # Pro also owns settling and readback in the native transaction.
                self.arm.calibrate_zero(cancel_event=cancel)
            else:
                self.arm.calibrate_zero()
        finally:
            with self._command_lock:
                self._calibrating = False
        self._check_task(cancel)
        if not self._pro:
            self._pause(cancel, 2.0)
        return f"{self.side} arm zero calibrated"

    async def _service_task(self, response, operation, *, stop=False):
        success, message = await self._tasks.submit(operation, stop=stop)
        response.success = success
        response.message = message
        if not success:
            self.get_logger().warn(message)
        return response

    async def _srv_enable(self, request, response):
        def enable(cancel):
            if self._feedback_fault is not None:
                if self.enabled or self._may_be_enabled:
                    raise RuntimeError(
                        "Feedback fault is latched; recover feedback and resume first"
                    )
                feedback = self.arm.read_feedback_health()
                if not self._fresh_feedback(feedback):
                    raise RuntimeError(
                        "Enabling after a feedback fault requires fresh complete feedback"
                    )
                # Explicit re-enable prepares a measured hold. Preserve the
                # ROS and SDK stop latches until a separate resume succeeds.
            return self._enable(cancel)

        return await self._service_task(response, enable)

    async def _srv_home(self, request, response):
        def home(cancel):
            if not self.enabled:
                raise RuntimeError("Arm is not enabled")
            return self._home(cancel)

        return await self._service_task(response, home)

    def _stop(self, cancel, *, disable):
        with self._command_lock:
            self._check_task(cancel)
            self._discard_command_subscription()
            self._reset_command_state()
            self._may_be_enabled |= self._enabling
            self._enabling = False
            if disable:
                try:
                    self.arm.disable()
                except BaseException:
                    self._halted = True
                    raise
                self.enabled = False
                self._may_be_enabled = False
                if not self._halted:
                    self._open_command_subscription()
            else:
                self._halted = True
                if (
                    self.enabled
                    or self._may_be_enabled
                    or self._calibrating
                    or self._pro
                ):
                    self.arm.emergency_stop()
        return f"{self.side} arm {'disabled' if disable else 'emergency stopped'}"

    async def _srv_disable(self, request, response):
        return await self._service_task(
            response, lambda cancel: self._stop(cancel, disable=True), stop=True
        )

    async def _srv_emergency_stop(self, request, response):
        return await self._service_task(
            response, lambda cancel: self._stop(cancel, disable=False), stop=True
        )

    async def _srv_resume(self, request, response):
        def resume(cancel):
            with self._command_lock:
                self._check_task(cancel)
                if not self.enabled:
                    raise RuntimeError(
                        "Arm is not enabled; resume does not enable motors"
                    )
                with self._feedback_fault_lock:
                    generation = self._feedback_fault_generation
            if not self._fresh_feedback(self.arm.read_feedback_health()):
                raise RuntimeError("Resume requires fresh complete feedback")
            # Pro resume queries the drives. SDK stop invalidates that
            # transition; the ROS command lock must not mask cancellation.
            self._check_task(cancel)
            self.arm.resume()
            try:
                self._check_task(cancel)
                self._confirm_enabled(cancel)
                self._check_task(cancel)
                feedback = self.arm.read_feedback_health()
                with self._command_lock, self._feedback_fault_lock:
                    self._check_task(cancel)
                    if (
                        generation != self._feedback_fault_generation
                        or not self._fresh_feedback(feedback)
                    ):
                        raise RuntimeError(
                            "Feedback changed during resume; stop remains latched"
                        )
                    self._reset_command_state()
                    self._open_command_subscription()
                    self._feedback_fault = None
                    self._feedback_fault_future = None
                    self._halted = False
            except BaseException:
                with self._command_lock:
                    # A superseding stop/disable owns the SDK transaction.
                    self._check_task(cancel)
                    self._halted = True
                    try:
                        self._discard_command_subscription()
                        self._reset_command_state()
                    finally:
                        self.arm.emergency_stop()
                raise
            return f"{self.side} arm resumed; waiting for a new target"

        return await self._service_task(response, resume)

    async def _srv_reset_error(self, request, response):
        def reset(cancel):
            with self._command_lock:
                self._check_task(cancel)
                self.arm.reset_error()
                if self.arm_type.lower() == "a7lite":
                    # The checked SDK only clears confirmed stopped drives.
                    self.enabled = self._may_be_enabled = False
                    self._discard_command_subscription()
                    self._reset_command_state()
            return f"{self.side} arm errors reset"

        return await self._service_task(response, reset)

    async def _srv_calibrate_zero(self, request, response):
        return await self._service_task(response, self._calibrate)

    def _close_connection(self):
        with self._command_lock:
            if self.arm is None or self._connection_closed:
                return
            self._halted = True
            self._snapshot_stop.set()
            try:
                if self.enabled or self._may_be_enabled:
                    self.arm.disable()
                    self.enabled = False
                    self._may_be_enabled = False
                    time.sleep(0.5)
            except BaseException as error:
                self.get_logger().error(f"Disable during cleanup failed: {error}")
            try:
                with self._polling_lock:
                    self.arm.close()
                    self._connection_closed = True
            except BaseException as error:
                self.get_logger().error(f"SDK close failed; cleanup can retry: {error}")
                raise

    def destroy_node(self):
        if self._destroyed:
            self._tasks.join(self._tasks.cancel_for_shutdown())
            self._close_connection()
            return
        self._destroyed = True
        tasks = self._tasks.cancel_for_shutdown()
        self._snapshot_stop.set()
        if (
            self._snapshot_thread is not None
            and self._snapshot_thread.ident is not None
        ):
            self._snapshot_thread.join(timeout=1.0)
            if self._snapshot_thread.is_alive():
                self.get_logger().error("Joint snapshot waiter did not stop")
        try:
            # Cancel the SDK motion wait/stream before joining the lifecycle task.
            with self._command_lock:
                if self.arm is not None and not self._connection_closed:
                    if self.enabled or self._may_be_enabled:
                        try:
                            self.arm.disable()
                            self.enabled = False
                            self._may_be_enabled = False
                            time.sleep(0.5)
                        except BaseException as error:
                            self.get_logger().error(f"Shutdown disable failed: {error}")
                    elif self._enabling or self._calibrating or (self._pro and tasks):
                        try:
                            self.arm.emergency_stop()
                        except BaseException as error:
                            self.get_logger().error(f"Shutdown stop failed: {error}")
            # A timeout leaves the connection available to the in-flight
            # call. A repeated destroy retries the join before closing it.
            self._tasks.join(tasks)
            self._close_connection()
        finally:
            super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = None
    frozen_here = False
    try:
        node = ArmNode()
        if (
            os.environ.get("LINKERBOT_ARM_FREEZE_GC") == "1"
            and gc.get_freeze_count() == 0
        ):
            # Explicit standalone-process policy. SDK imports and embedded
            # ArmNode users never change the application's collector settings.
            gc.collect()
            gc.freeze()
            frozen_here = True
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if node is not None:
                node.destroy_node()
        finally:
            if rclpy.ok():
                rclpy.shutdown()
            if frozen_here:
                gc.unfreeze()


if __name__ == "__main__":
    main()
