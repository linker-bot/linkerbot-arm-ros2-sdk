#!/usr/bin/env python3
"""Check a ROS Python environment and kinematics without opening CAN devices."""

import argparse
import importlib
import math
import os
import sys
from importlib.metadata import version
from pathlib import Path

PROFILES = {
    "humble": ("22.04", (3, 10)),
    "jazzy": ("24.04", (3, 12)),
}
RELEASE_PAIR = ("2.1.0", "2.1.0")


def select_profile(distro, os_id, os_version, python_version):
    """Reject mixed OS/ROS/Python combinations before installing dependencies."""
    if distro not in PROFILES:
        raise ValueError("Source ROS 2 Humble or Jazzy before selecting a profile")
    ubuntu_version, expected_python = PROFILES[distro]
    if (os_id, os_version) != ("ubuntu", ubuntu_version):
        raise ValueError(
            f"ROS 2 {distro} requires Ubuntu {ubuntu_version} for this profile"
        )
    if tuple(python_version[:2]) != expected_python:
        raise ValueError(
            f"ROS 2 {distro} requires Python {expected_python[0]}.{expected_python[1]}"
        )
    return Path(__file__).resolve().parents[1] / "constraints" / f"ros-{distro}.txt"


def check_native_arm_transport(
    arm_version, transport_version=None, *, expected=RELEASE_PAIR
):
    """Check both version and native features of the current development pair."""
    if transport_version is None:
        transport_version = version("linkerbot-transport")
    if (arm_version, transport_version) != tuple(expected):
        raise ValueError(
            f"Install paired linkerbot-arm {expected[0]} and linkerbot-transport {expected[1]}; "
            f"found {arm_version} and {transport_version}"
        )
    message = f"SDK {arm_version} requires the matching full Transport wheel with Arm C++ bindings"
    try:
        native = importlib.import_module("linkerbot_transport._native")
    except ImportError as error:
        raise ValueError(f"{message}: {error}") from error
    missing = [
        name
        for name in ("ArmState", "ArmCycle", "ArmKinematics", "ArmPath")
        if not callable(getattr(native, name, None))
    ]
    if missing:
        raise ValueError(f"{message}; missing {', '.join(missing)}")
    models = getattr(getattr(native, "arm_protocol", None), "models", None)
    if (
        getattr(native, "arm_pro_control_revision", 0) < 2
        or not callable(models)
        or "h75_pro" not in models()
        or not all(
            callable(getattr(getattr(native, "ArmDevice", None), name, None))
            for name in ("enable_pp", "reset_error", "set_profile", "calibrate_zero")
        )
    ):
        raise ValueError(
            f"{message}; H75 Pro PP, profile, reset and calibration required"
        )
    try:
        protocol = importlib.import_module("linkerbot_arm._transport.protocol")
        protocol.require_lite_codec()
        # Keep the CAN ID fixed: the explicit joint index, not the ID,
        # must choose each range. Full-scale fields encode identically.
        wire = native.arm_protocol
        payloads = {
            wire.mit_axis(61, axis, [upper for _, upper in limits])[1]
            for axis, limits in enumerate(wire.mit_axis_limits)
        }
        if (
            len(wire.mit_axis_limits) != 7
            or len(payloads) != 1
            or len(next(iter(payloads))) != 8
        ):
            raise ValueError("inconsistent seven-axis codec")
    except Exception as error:
        raise ValueError(
            f"{message}; A7 Lite per-axis MIT required: {error}"
        ) from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--expected-sdk-versions",
        nargs=2,
        metavar=("ARM", "TRANSPORT"),
        default=RELEASE_PAIR,
        help="validate Docker source builds against their exact wheel versions",
    )
    parser.add_argument(
        "--print-constraints",
        action="store_true",
        help="validate OS, ROS and venv, then print the matching pip constraints path",
    )
    args = parser.parse_args()
    try:
        os_release = {}
        for line in Path("/etc/os-release").read_text().splitlines():
            key, separator, value = line.partition("=")
            if separator:
                os_release[key] = value.strip('"')
        profile = select_profile(
            os.environ.get("ROS_DISTRO"),
            os_release.get("ID"),
            os_release.get("VERSION_ID"),
            sys.version_info,
        )
        if sys.prefix == sys.base_prefix:
            raise ValueError(
                "Activate a venv created with /usr/bin/python3 -m venv --system-site-packages"
            )
        # Require real ROS imports even when tests would otherwise skip them.
        for name in (
            "rclpy",
            "sensor_msgs.msg",
            "std_srvs.srv",
            "launch",
            "launch_ros",
        ):
            importlib.import_module(name)
        if args.print_constraints:
            print(profile)
            return 0

        print(f"ROS_DISTRO: {os.environ['ROS_DISTRO']}")
        print(f"Python: {sys.version.split()[0]} ({sys.executable})")
        for name in ("numpy", "scipy", "pinocchio", "eigenpy"):
            module = importlib.import_module(name)
            print(f"{name}: {module.__version__} ({module.__file__})")
        check_native_arm_transport(
            version("linkerbot-arm"), expected=args.expected_sdk_versions
        )
        for distribution, name in (
            ("linkerbot-arm", "linkerbot_arm"),
            ("linkerbot-transport", "linkerbot_transport"),
        ):
            module = importlib.import_module(name)
            print(f"{distribution}: {version(distribution)} ({module.__file__})")

        import linkerbot_arm as sdk
        from linkerbot_arm.arm.kinetix import ArmKinetix

        models = ["a7", "a7_lite", "p7", "h75", "h75_pro"]
        for cls in (sdk.A7, sdk.A7lite, sdk.P7, sdk.H75):
            for capability in (
                "home_cancellable",
                "get_snapshot",
                "wait_for_snapshot",
                "set_angles",
            ):
                if not callable(getattr(cls, capability, None)):
                    raise ValueError(
                        f"{cls.__name__} lacks {capability}; install the paired SDK"
                    )
        if not hasattr(sdk, "H75Pro"):
            raise ValueError("Install the current SDK 2.1.0 with H75 Pro support")
        for capability in (
            "move_j",
            "wait_motion_done",
            "start_polling",
            "get_enable_state",
            "get_snapshot",
            "wait_for_snapshot",
            "set_angles",
            "emergency_stop",
            "resume",
            "reset_error",
            "set_velocities",
            "calibrate_zero",
            "set_motion_queue_policy",
        ):
            if not callable(getattr(sdk.H75Pro, capability, None)):
                raise ValueError(f"H75Pro lacks {capability}; install the paired SDK")
        for model in models:
            for side in ("left", "right"):
                pose = ArmKinetix.from_builtin(model, side).forward_kinematics(
                    [0.0] * 7
                )
                if not all(math.isfinite(value) for value in pose.to_list()):
                    raise ValueError(f"Non-finite FK for {model}/{side}")
                print(f"FK {model}/{side}: {pose.to_list()}")
        print(
            f"ROS imports, paired SDK capabilities and {2 * len(models)} URDFs passed (no CAN opened)"
        )
        return 0
    except (ValueError, ImportError) as error:
        print(f"Environment check failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
