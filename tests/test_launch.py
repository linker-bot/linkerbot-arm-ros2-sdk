"""Parse the actual launch descriptions with ROS2, without starting devices."""

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

pytest.importorskip("launch_ros")
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch_ros.actions import Node

from launch import LaunchContext

ROOT = Path(__file__).resolve().parents[1]


def load_launch(name, monkeypatch, tmp_path, config):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/arm_config.yaml").write_text(yaml.safe_dump(config))
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "launch" / f"{name}.launch.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        module, "get_package_share_directory", lambda package: str(tmp_path)
    )
    return module


def launch_nodes(description, context):
    nodes = []
    for action in description.entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
        elif isinstance(action, OpaqueFunction):
            nodes.extend(action.execute(context))
        elif isinstance(action, Node):
            nodes.append(action)
    return nodes


def evaluated_node(node, context):
    assert isinstance(node, Node)
    # Use launch_ros's real parameter evaluation and serialization. We stop
    # before ExecuteProcess, so no SDK constructor or CAN connection runs.
    node._perform_substitutions(context)
    arguments = node._Node__expanded_parameter_arguments
    assert len(arguments) == 1
    path, is_file = arguments[0]
    assert is_file
    try:
        content = yaml.safe_load(Path(path).read_text())
        params = next(iter(content.values()))["ros__parameters"]
    finally:
        Path(path).unlink()
    return node.node_name, params


@pytest.mark.parametrize("arm_type", ["a7", "a7lite", "p7", "h75"])
@pytest.mark.parametrize("side", [None, "right"])
def test_single_arm_launch_selects_side_and_parameters(
    monkeypatch, tmp_path, arm_type, side
):
    config = {
        "arm_type": arm_type,
        "left_arm": "can4",
        "right_arm": "can2",
        "joint_state_hz": "80",
        "feedback_timeout": "0.7",
        "cmd_timeout": "6",
        "slow_max_velocity": "0.4",
        "normal_max_velocity": "2",
        "startup_delay": "1.5",
        "filter_window": "3",
        "position_kp": "25",
    }
    module = load_launch("single_arm", monkeypatch, tmp_path, config)
    description = module.generate_launch_description()
    context = LaunchContext()
    context.launch_configurations["ros_namespace"] = "/"
    if side is not None:
        context.launch_configurations["side"] = side
    nodes = launch_nodes(description, context)
    assert len(nodes) == 1
    selected = side or "left"
    name, params = evaluated_node(nodes[0], context)
    assert name == f"/{selected}_arm_node"
    assert params == {
        "arm_type": arm_type,
        "side": selected,
        "can_interface": config[f"{selected}_arm"],
        "joint_state_hz": 80.0,
        "feedback_timeout": 0.7,
        "cmd_timeout": 6.0,
        "slow_max_velocity": 0.4,
        "normal_max_velocity": 2.0,
        "startup_delay": 1.5,
        "filter_window": 3,
        "position_kp": 25.0,
    }


@pytest.mark.parametrize("arm_type", ["a7", "a7lite", "p7", "h75", "h75_pro"])
def test_dual_arm_launch_preserves_defaults_and_separate_channels(
    monkeypatch, tmp_path, arm_type
):
    module = load_launch("dual_arm", monkeypatch, tmp_path, {"arm_type": arm_type})
    description = module.generate_launch_description()
    context = LaunchContext()
    context.launch_configurations["ros_namespace"] = "/"
    nodes = launch_nodes(description, context)
    assert len(nodes) == 2
    for node, side, channel in zip(nodes, ("left", "right"), ("can0", "can1")):
        name, params = evaluated_node(node, context)
        assert name == f"/{side}_arm_node"
        assert params == {
            "arm_type": arm_type,
            "side": side,
            "can_interface": channel,
            "joint_state_hz": 100.0,
            "feedback_timeout": 0.5,
            "cmd_timeout": 3.0,
            "slow_max_velocity": 0.5,
            "startup_delay": 6.0,
            "filter_window": 5,
            "position_kp": 20.0,
        }


def _test_candidate(channel, side, model="p7"):
    from linkerbot_arm import DiscoveryCandidate

    ids = tuple(range(61, 68) if side == "left" else range(51, 58))
    return DiscoveryCandidate(channel, side, model, ids)


def _mock_scan(monkeypatch, *candidates, complete=True):
    import linkerbot_arm

    calls = []

    def scan(config):
        from linkerbot_arm import DiscoveryReport

        calls.append(config)
        return DiscoveryReport(
            tuple(dict.fromkeys(candidate.channel for candidate in candidates)),
            candidates,
            (),
            0.0,
            complete,
        )

    monkeypatch.setattr(linkerbot_arm, "discover_arms", scan)
    return calls


def test_discovery_uses_the_configured_arm_sdk_source(monkeypatch, tmp_path):
    from linker_arm_ros2 import sdk_loader

    calls = _mock_scan(monkeypatch, _test_candidate("can3", "right"))
    source = tmp_path / "sdk" / "src"
    (source / "linkerbot_arm").mkdir(parents=True)
    (source / "linkerbot_arm" / "__init__.py").touch()
    monkeypatch.setenv("LINKERBOT_ARM_SRC", str(source))
    monkeypatch.setattr(sys, "path", sys.path.copy())
    original_import = importlib.import_module

    def import_from_checkout(name, *args, **kwargs):
        if name == "linkerbot_arm" and str(source) not in sys.path:
            raise ModuleNotFoundError(name=name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(sdk_loader.importlib, "import_module", import_from_checkout)
    module = load_launch("discover_arms", monkeypatch, tmp_path, {})
    context = LaunchContext()
    nodes = launch_nodes(module.generate_launch_description(), context)
    assert str(source) in sys.path
    assert len(calls) == len(nodes) == 1


@pytest.mark.parametrize(
    ("launch", "sides"),
    [
        ("single_arm", ("right",)),
        ("discover_arms", ("left", "right")),
    ],
)
def test_discovery_scans_once_before_passing_resolved_endpoints(
    monkeypatch, tmp_path, launch, sides
):
    calls = _mock_scan(
        monkeypatch,
        _test_candidate("can5", "left"),
        _test_candidate("can3", "right"),
    )
    module = load_launch(
        launch,
        monkeypatch,
        tmp_path,
        {
            "arm_type": "a7lite",
            "left_arm": "can0",
            "right_arm": "can1",
            "joint_state_hz": 200.0,
        },
    )
    context = LaunchContext()
    context.launch_configurations.update(
        {
            "ros_namespace": "/",
            "channels": "can3, can5",
            "side": "right",
        }
    )
    if launch == "single_arm":
        context.launch_configurations["discover"] = "true"
    nodes = launch_nodes(module.generate_launch_description(), context)
    assert len(calls) == 1
    assert calls[0].channels == ("can3", "can5")
    assert len(nodes) == len(sides)
    for node, side in zip(nodes, sides):
        name, params = evaluated_node(node, context)
        assert name == f"/{side}_arm_node"
        assert params["side"] == side
        assert params["arm_type"] == "p7"
        assert params["can_interface"] == {"left": "can5", "right": "can3"}[side]
        assert params["joint_state_hz"] == 200


@pytest.mark.parametrize(
    ("identities", "expected"),
    [
        ([("can1", "right", "p7")], [("/right_arm_node", "can1", "p7")]),
        (
            [("can0", "left", "p7"), ("can1", "right", "h75")],
            [("/left_arm_node", "can0", "p7"), ("/right_arm_node", "can1", "h75")],
        ),
        (
            [("can0", "left", "a7lite"), ("can1", "left", "h75")],
            [
                ("/can0/left_arm_node", "can0", "a7lite"),
                ("/can1/left_arm_node", "can1", "h75"),
            ],
        ),
        (
            [("can-a", "right", "a7"), ("can_a", "right", "a7")],
            [
                ("/canx_63616e2d61/right_arm_node", "can-a", "a7"),
                ("/can_a/right_arm_node", "can_a", "a7"),
            ],
        ),
    ],
)
def test_multi_discovery_starts_single_mixed_and_same_side_arms(
    monkeypatch, tmp_path, identities, expected
):
    calls = _mock_scan(
        monkeypatch, *(_test_candidate(*identity) for identity in identities)
    )
    module = load_launch("discover_arms", monkeypatch, tmp_path, {"arm_type": "a7lite"})
    context = LaunchContext()
    context.launch_configurations["ros_namespace"] = "/"
    nodes = launch_nodes(module.generate_launch_description(), context)
    assert len(calls) == 1
    assert calls[0].channels is None
    params_by_node = [evaluated_node(node, context) for node in nodes]
    assert [
        (name, params["can_interface"], params["arm_type"])
        for name, params in params_by_node
    ] == expected
    assert [params["side"] for _, params in params_by_node] == [
        side for _, side, _ in identities
    ]


def test_multi_discovery_skips_incomplete_arm_without_blocking_verified_arm(
    monkeypatch, tmp_path
):
    from linkerbot_arm import DiscoveryCandidate

    _mock_scan(
        monkeypatch,
        DiscoveryCandidate("can0", "left", "a7", (61,), ("missing responses",)),
        _test_candidate("can1", "right", "h75"),
    )
    module = load_launch("discover_arms", monkeypatch, tmp_path, {})
    context = LaunchContext()
    context.launch_configurations["ros_namespace"] = "/"
    nodes = launch_nodes(module.generate_launch_description(), context)
    assert len(nodes) == 1
    name, params = evaluated_node(nodes[0], context)
    assert (name, params["arm_type"], params["can_interface"]) == (
        "/right_arm_node",
        "h75",
        "can1",
    )


@pytest.mark.parametrize("complete", [True, False])
def test_multi_discovery_without_verified_results_or_completed_scan_never_starts_nodes(
    monkeypatch, tmp_path, complete
):
    from linker_arm_ros2 import discovery_launch

    candidates = () if complete else (_test_candidate("can0", "left"),)
    calls = _mock_scan(monkeypatch, *candidates, complete=complete)
    created = []
    monkeypatch.setattr(
        discovery_launch, "Node", lambda **kwargs: created.append(kwargs)
    )
    module = load_launch("discover_arms", monkeypatch, tmp_path, {"arm_type": "a7lite"})
    context = LaunchContext()
    with pytest.raises(RuntimeError, match="no verified arms|did not complete"):
        launch_nodes(module.generate_launch_description(), context)
    assert len(calls) == 1 and not created


def test_single_discovery_requires_a_unique_arm_on_requested_side(
    monkeypatch, tmp_path
):
    _mock_scan(
        monkeypatch, _test_candidate("can0", "left"), _test_candidate("can1", "left")
    )
    module = load_launch("single_arm", monkeypatch, tmp_path, {})
    context = LaunchContext()
    context.launch_configurations["discover"] = "true"
    with pytest.raises(RuntimeError, match="found 2"):
        launch_nodes(module.generate_launch_description(), context)


def test_dual_arm_uses_yaml_even_with_inherited_discovery_arguments(
    monkeypatch, tmp_path
):
    calls = _mock_scan(monkeypatch)
    module = load_launch(
        "dual_arm",
        monkeypatch,
        tmp_path,
        {"arm_type": "h75", "left_arm": "can4", "right_arm": "can2"},
    )
    context = LaunchContext()
    context.launch_configurations.update(
        {"discover": "true", "channels": "can0", "ros_namespace": "/"}
    )
    description = module.generate_launch_description()
    assert all(isinstance(action, Node) for action in description.entities)
    nodes = [
        evaluated_node(node, context) for node in launch_nodes(description, context)
    ]
    assert [(name, p["arm_type"], p["can_interface"]) for name, p in nodes] == [
        ("/left_arm_node", "h75", "can4"),
        ("/right_arm_node", "h75", "can2"),
    ]
    assert calls == []
