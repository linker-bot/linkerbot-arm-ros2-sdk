#!/usr/bin/env python3
"""Adapt linkerbot_arm to the ROS2 arm protocol.

SDK discovery is shared with standalone tools through sdk_loader.
"""

from collections.abc import Callable
from contextlib import nullcontext
from typing import Literal

from .arm_protocol import ArmProtocol, EnableRollbackUnconfirmed
from .sdk_loader import SDK_ENV_VAR as _SDK_ENV_VAR  # noqa: F401
from .sdk_loader import ensure_sdk_importable as _ensure_sdk_importable  # noqa: F401
from .sdk_loader import find_sdk_source as _find_sdk_source  # noqa: F401
from .sdk_loader import load_sdk

_sdk = load_sdk()
A7, A7lite, P7 = _sdk.A7, _sdk.A7lite, _sdk.P7
H75, H75Pro = _sdk.H75, _sdk.H75Pro
_SDK_ENABLE_ROLLBACK_UNCONFIRMED = _sdk.exceptions._EnableRollbackUnconfirmed

_ARM_CLASSES: dict[str, type] = {
    "a7": A7,
    "p7": P7,
    "a7lite": A7lite,
    "h75": H75,
    "h75_pro": H75Pro,
}


class LinkerBotSDKAdapter(ArmProtocol):
    """将 linkerbot_arm SDK (A7 / A7lite / P7 / H75 / H75 Pro) 适配为 ArmProtocol 统一接口。

    直接调用 SDK 创建实例，不做额外的 wake-up / verify / retry。
    SDK 创建失败则直接抛出异常，由 launch 的 respawn 机制处理重启。
    """

    def __init__(
        self,
        arm_type: str,
        side: Literal["left", "right"],
        interface_name: str,
        **kwargs,
    ) -> None:
        arm_type_lower = arm_type.lower()
        cls = _ARM_CLASSES.get(arm_type_lower)
        pro = arm_type_lower == "h75_pro"
        if pro and not all(
            callable(getattr(cls, method, None))
            for method in (
                "get_enable_state",
                "start_polling",
                "move_j",
                "wait_motion_done",
                "reset_error",
                "set_velocities",
                "calibrate_zero",
                "set_motion_queue_policy",
            )
        ):
            raise RuntimeError(
                "H75 Pro requires the matching Arm and Transport SDK 2.1.0 pair"
            )
        if arm_type_lower == "h75" and not callable(
            getattr(cls, "_read_feedback", None)
        ):
            raise RuntimeError(
                "H75 requires paired linkerbot-arm source with measured feedback "
                "support; see docs/INSTALLATION.md"
            )
        if cls is None:
            raise ValueError(
                f"不支持的 arm_type '{arm_type}'，可选：{list(_ARM_CLASSES)}"
            )
        if not pro and not callable(getattr(cls, "home_cancellable", None)):
            raise RuntimeError(
                "Install linkerbot-arm source with cancellable home support "
                "documented in docs/INSTALLATION.md before starting this node"
            )

        if not pro and not callable(getattr(cls, "_read_feedback", None)):
            raise RuntimeError(
                "Install linkerbot-arm source with feedback freshness support "
                "documented in docs/INSTALLATION.md before starting this node"
            )

        if not callable(getattr(cls, "resume", None)):
            raise RuntimeError(
                "Install paired local linkerbot-arm and transport sources with stop/resume support; see docs/INSTALLATION.md"
            )
        if any(
            not callable(getattr(cls, name, None))
            for name in ("get_snapshot", "wait_for_snapshot", "set_angles")
        ):
            raise RuntimeError(
                "Install paired linkerbot-arm with snapshots and set_angles(); see docs/INSTALLATION.md"
            )
        if not callable(getattr(_sdk, "PollingPlan", None)):
            raise RuntimeError(
                "Install linkerbot-arm with PollingPlan support; see docs/INSTALLATION.md"
            )
        self._arm = cls(side=side, interface_name=interface_name, **kwargs)
        self._arm_type = arm_type_lower

    # ── 生命周期 ─────────────────────────────────────────────────

    def enable(self) -> None:
        if self._arm_type == "h75_pro":
            # The SDK defaults to CSP; the ROS velocity ramp uses the drive's
            # PP profile just as on the standard H75.
            self._arm.enable(mode=_sdk.ControlMode.PP)
            return
        checked = self.checked_enable
        if checked is None:
            self._arm.enable()
        else:
            checked()

    @property
    def checked_enable(self) -> Callable[[], bool] | None:
        if self._arm_type in ("a7lite", "h75"):
            return self._enable_with_readback
        if self._arm_type in ("a7", "p7"):
            return self._enable_position
        return None

    def _enable_position(self) -> bool:
        # Current A7/P7 enable() already handles selective rollback; unlike
        # _enable_checked() on Lite/H75 it does not return a transition flag.
        try:
            self._arm.enable()
        except _SDK_ENABLE_ROLLBACK_UNCONFIRMED as error:
            raise EnableRollbackUnconfirmed(str(error)) from error
        return True

    def _require_checked_sdk(self) -> Callable[[], bool]:
        enable = getattr(self._arm, "_enable_checked", None)
        if not callable(enable):
            raise RuntimeError(
                f"{self._arm_type} requires the paired SDK with checked lifecycle "
                "support; see docs/INSTALLATION.md"
            )
        return enable

    def _enable_with_readback(self) -> bool:
        enable = self._require_checked_sdk()
        try:
            return enable()
        except _SDK_ENABLE_ROLLBACK_UNCONFIRMED as error:
            raise EnableRollbackUnconfirmed(str(error)) from error

    def require_enabled(self, *, allow_stopped: bool = False) -> None:
        """Require the SDK's measured seven-axis state, not just a completed call."""
        read = self._arm.get_enable_state
        # The older models use a per-axis timeout; keep a seven-axis refresh
        # within the SDK's 0.5 s enable-state freshness window.
        status = read() if self._arm_type == "h75_pro" else read(timeout=0.05)
        state = status.state
        blocked = [
            f"J{i}: {joint.motion_blocked_by or 'unconfirmed'}"
            for i, joint in enumerate(status.joints, 1)
            if not joint.motion_ready
            and not (allow_stopped and joint.motion_blocked_by == "software_stopped")
        ]
        if state != "enabled" or len(status.joints) != 7 or blocked:
            detail = ", ".join(blocked) or f"{len(status.joints)} axes"
            raise RuntimeError(f"Arm enable state {state} ({detail})")

    def disable(self) -> None:
        self._arm.disable()

    def reset_error(self) -> None:
        if self._arm_type == "a7lite":
            self._require_checked_sdk()
        self._arm.reset_error()

    # ── 运动控制 ─────────────────────────────────────────────────

    def set_target_age(self, seconds: float | None) -> None:
        self._arm.set_motion_queue_policy(max_target_age_s=seconds)

    def set_angles(self, target_joints: list[float]) -> None:
        self._arm.set_angles(target_joints)

    def move_j(
        self, target_joints: list[float], *, blocking: bool = True, max_velocity=None
    ) -> None:
        if max_velocity is not None:
            self._arm.move_j(
                target_joints, blocking=blocking, max_velocity=max_velocity
            )
        else:
            self._arm.move_j(target_joints, blocking=blocking)

    def home(self, *, blocking: bool = True) -> None:
        self._arm.home(blocking=blocking)

    def home_cancellable(self, cancel_event) -> None:
        method = getattr(self._arm, "home_cancellable", None)
        if method is None:
            raise RuntimeError(
                "Install linkerbot-arm source with cancellable home support"
            )
        method(cancel_event)

    def wait_motion_done(self) -> None:
        self._arm.wait_motion_done()

    def emergency_stop(self) -> None:
        self._arm.emergency_stop()

    def resume(self) -> None:
        self._arm.resume()

    # ── 参数配置 ─────────────────────────────────────────────────

    def set_velocities(self, velocities: list[float]) -> None:
        self._arm.set_velocities(velocities)

    def set_accelerations(self, accelerations: list[float]) -> None:
        self._arm.set_accelerations(accelerations)

    def _write_scope(self):
        # A7/P7 calibration and all enable calls already reserve this scope.
        # On Lite/H75, bind ordinary multi-axis parameter writes to the
        # same SDK stop signal checked by the native per-axis writer.
        if self._arm_type in ("a7lite", "h75"):
            return self._arm._enable_scope()
        return nullcontext()

    def set_position_kps(self, kps: list[float]) -> None:
        with self._write_scope():
            self._arm.set_position_kps(kps)

    # ── 状态读取 ─────────────────────────────────────────────────

    def set_feedback_rate(self, frequency_hz: float) -> None:
        temperature_hz = 0.5 if self._arm_type in ("h75", "h75_pro") else 1.0
        self._arm.start_polling(
            _sdk.PollingPlan(joint_state_hz=frequency_hz, temperature_hz=temperature_hz)
        )

    def read_feedback_health(self):
        if self._arm_type == "h75_pro":
            # Pro read_feedback() starts a motor transaction; the snapshot
            # already retains the oldest acquisition time of all seven axes.
            return self._arm.get_snapshot()
        return self._arm._read_feedback()

    def get_snapshot(self):
        return self._arm.get_snapshot()

    def wait_for_snapshot(self, previous, timeout):
        return self._arm.wait_for_snapshot(previous, timeout)

    def get_angles(self) -> list[float]:
        return self._arm.get_angles()

    def get_velocities(self) -> list[float]:
        return self._arm.get_velocities()

    def get_torques(self) -> list[float]:
        return self._arm.get_torques()

    # ── 标定 ─────────────────────────────────────────────────────

    def calibrate_zero(self, *, cancel_event=None) -> None:
        if self._arm_type == "h75_pro":
            self._arm.calibrate_zero(cancel_event=cancel_event)
            return
        if self._arm_type == "a7lite":
            self._require_checked_sdk()
        with self._write_scope():
            self._arm.calibrate_zero()

    # ── 资源释放 ─────────────────────────────────────────────────

    def close(self) -> None:
        if hasattr(self._arm, "close"):
            self._arm.close()

    # ── 扩展访问 ─────────────────────────────────────────────────

    @property
    def raw_sdk(self):
        """返回底层 SDK 实例（A7、A7lite、P7、H75 或 H75 Pro），供高级用户直接调用 SDK 特有方法。"""
        return self._arm
