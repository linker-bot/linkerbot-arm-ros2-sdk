"""Resolve configured or discovered endpoints before starting ArmNode."""

import re
from collections import Counter
from pathlib import Path

import yaml
from launch.actions import DeclareLaunchArgument
from launch.logging import get_logger
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

from .sdk_loader import load_sdk


def load_arm_config(package_share):
    with (Path(package_share) / "config" / "arm_config.yaml").open() as config:
        return yaml.safe_load(config)


def discovery_channels_argument():
    return DeclareLaunchArgument(
        "channels",
        default_value="",
        description="Comma-separated active SocketCAN interfaces to scan; "
        "omit to scan all active interfaces.",
    )


def _channel_namespace(channel):
    # Preserve ordinary CAN names. Encode other names without collapsing
    # distinct interface names onto a single ROS namespace.
    if (
        re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", channel)
        and "__" not in channel
        and not channel.startswith("canx_")
    ):
        return channel
    return "canx_" + channel.encode("utf-8", errors="surrogateescape").hex()


def _discover(context, side):
    try:
        sdk = load_sdk()
    except ImportError as error:
        raise RuntimeError(
            f"Automatic arm discovery could not load the Arm SDK: {error}. "
            'Activate the SDK virtual environment and run python "$(command -v ros2)" launch.'
        ) from error
    try:
        config_type = sdk.DiscoveryConfig
        discovery_error = sdk.DiscoveryError
        discover_arms = sdk.discover_arms
    except AttributeError as error:
        raise RuntimeError(
            "Automatic arm discovery requires an Arm SDK that provides discover_arms()."
        ) from error

    selection = LaunchConfiguration("channels").perform(context)
    channels = (
        tuple(name.strip() for name in selection.split(","))
        if selection.strip()
        else None
    )
    report = discover_arms(config_type(channels=channels))
    logger = get_logger("linker_arm_ros2.discovery")
    for failure in report.failures:
        logger.warning(
            f"{failure.channel or 'scan'}: {failure.code}: {failure.message}"
        )
    for candidate in report.candidates:
        if not candidate.verified:
            logger.warning(
                f"Skipping {candidate.side} {candidate.model or 'unknown'} on "
                f"{candidate.channel}: {', '.join(candidate.problems)}"
            )
    if side is None:
        if not report.complete:
            raise RuntimeError(
                "Automatic arm discovery did not complete; see scan diagnostics"
            )
        endpoints = report.verified_candidates
        if not endpoints:
            raise RuntimeError(
                "Automatic arm discovery found no verified arms; see scan diagnostics"
            )
    else:
        try:
            endpoints = (report.require_one(side=side),)
        except discovery_error as error:
            raise RuntimeError(
                f"Automatic arm discovery cannot start: {error}"
            ) from error

    per_side = Counter(endpoint.side for endpoint in endpoints)
    bindings = []
    for endpoint in endpoints:
        namespace = (
            _channel_namespace(endpoint.channel)
            if per_side[endpoint.side] > 1
            else None
        )
        suffix = f" (namespace {namespace})" if namespace is not None else ""
        logger.info(
            f"Selected {endpoint.side} {endpoint.model} on {endpoint.channel}{suffix}"
        )
        bindings.append((endpoint.side, endpoint.model, endpoint.channel, namespace))
    return bindings


def configured_arm_nodes(config, endpoints):
    bindings = [
        (side, config["arm_type"], config.get(f"{side}_arm", fallback), None)
        for side, fallback in endpoints
    ]
    return _arm_nodes(config, bindings, single=len(bindings) == 1)


def discovered_arm_nodes(context, config, *, side=None):
    return _arm_nodes(config, _discover(context, side), single=side is not None)


def _arm_nodes(config, bindings, *, single):
    params = {
        "joint_state_hz": float(config.get("joint_state_hz", 100.0)),
        "feedback_timeout": float(config.get("feedback_timeout", 0.5)),
        "cmd_timeout": float(config.get("cmd_timeout", 6.0 if single else 3.0)),
        "slow_max_velocity": float(config.get("slow_max_velocity", 0.5)),
        "startup_delay": float(config.get("startup_delay", 2.0 if single else 6.0)),
        "filter_window": int(config.get("filter_window", 1 if single else 5)),
        "position_kp": float(config.get("position_kp", 20.0)),
    }
    if "feedback_stamp_clock" in config:
        params["feedback_stamp_clock"] = config["feedback_stamp_clock"]
    if "normal_max_velocity" in config:
        params["normal_max_velocity"] = float(config["normal_max_velocity"])
    return [
        Node(
            package="linker_arm_ros2",
            executable="arm_node",
            name=f"{side}_arm_node",
            namespace=namespace,
            output="screen",
            respawn=True,
            respawn_delay=3.0,
            parameters=[
                {
                    **params,
                    "arm_type": model,
                    "side": side,
                    "can_interface": channel,
                }
            ],
        )
        for side, model, channel, namespace in bindings
    ]
