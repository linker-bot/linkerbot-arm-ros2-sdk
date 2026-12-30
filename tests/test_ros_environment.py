"""Installation must reject a profile for a different ROS Python/OS ABI."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "check_ros_environment",
    Path(__file__).parents[1] / "scripts/check_ros_environment.py",
)
environment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(environment)


@pytest.mark.parametrize(
    "distro,ubuntu,python",
    [
        ("humble", "22.04", (3, 10, 12)),
        ("jazzy", "24.04", (3, 12, 3)),
    ],
)
def test_supported_profiles_exist(distro, ubuntu, python):
    profile = environment.select_profile(distro, "ubuntu", ubuntu, python)
    assert profile.name == f"ros-{distro}.txt"
    assert profile.is_file()


@pytest.mark.parametrize(
    "distro,os_id,ubuntu,python",
    [
        (None, "ubuntu", "22.04", (3, 10)),
        ("rolling", "ubuntu", "24.04", (3, 12)),
        ("humble", "ubuntu", "22.04", (3, 12)),
        ("jazzy", "ubuntu", "24.04", (3, 10)),
        ("humble", "ubuntu", "24.04", (3, 10)),
        ("jazzy", "ubuntu", "22.04", (3, 12)),
        ("humble", "debian", "22.04", (3, 10)),
    ],
)
def test_mixed_profiles_are_rejected(distro, os_id, ubuntu, python):
    with pytest.raises(ValueError):
        environment.select_profile(distro, os_id, ubuntu, python)


@pytest.mark.parametrize("arm,transport", [("2.1.0", "2.0.0"), ("2.0.0", "2.1.0")])
def test_version_mismatch_is_rejected_before_importing_native(arm, transport):
    with pytest.raises(ValueError, match="Install paired"):
        environment.check_native_arm_transport(arm, transport)


def test_source_check_requires_the_exact_wheels_and_native_features(monkeypatch):
    pair = ("2.1.0", "2.1.1")
    with pytest.raises(ValueError, match="Install paired"):
        environment.check_native_arm_transport(*pair)
    with pytest.raises(ValueError, match="Install paired"):
        environment.check_native_arm_transport("2.1.0", "2.1.0", expected=pair)
    monkeypatch.setattr(
        environment.importlib, "import_module", lambda _: SimpleNamespace()
    )
    with pytest.raises(ValueError, match="ArmCycle"):
        environment.check_native_arm_transport(*pair, expected=pair)


def test_sdk_2_rejects_transport_only_wheel(monkeypatch):
    def import_transport(name):
        assert name == "linkerbot_transport._native"
        return SimpleNamespace()

    monkeypatch.setattr(environment.importlib, "import_module", import_transport)
    with pytest.raises(ValueError, match=r"full Transport wheel.*ArmCycle"):
        environment.check_native_arm_transport("2.1.0", "2.1.0")


@pytest.mark.parametrize(
    "revision,models,pp,zero",
    [
        (1, ["h75_pro"], True, True),
        (2, ["h75"], True, True),
        (2, ["h75_pro"], False, True),
        (2, ["h75_pro"], True, False),
    ],
)
def test_new_sdk_rejects_transport_without_pro_control(
    monkeypatch, revision, models, pp, zero
):
    native = SimpleNamespace(
        ArmState=object,
        ArmCycle=object,
        ArmKinematics=object,
        ArmPath=object,
        arm_pro_control_revision=revision,
        arm_protocol=SimpleNamespace(models=lambda: models),
        ArmDevice=SimpleNamespace(
            enable_pp=object if pp else None,
            reset_error=object,
            set_profile=object,
            calibrate_zero=object if zero else None,
        ),
    )
    monkeypatch.setattr(environment.importlib, "import_module", lambda name: native)
    with pytest.raises(ValueError, match="H75 Pro"):
        environment.check_native_arm_transport("2.1.0", "2.1.0")


@pytest.mark.parametrize("problem", ["old_sdk", "old_transport", "ignores_axis", None])
def test_same_version_pro_wheel_must_also_support_lite_codec(monkeypatch, problem):
    wire = SimpleNamespace(
        models=lambda: ["h75_pro"],
        mit_axis_limits=[[(0, joint + 1)] * 5 for joint in range(7)],
    )

    def encode(motor_id, axis, fields):
        assert motor_id == 61
        if problem == "ignores_axis":
            axis = 0
        return motor_id, bytes([fields[0] - axis] * 8)

    wire.mit_axis = encode
    native = SimpleNamespace(
        ArmState=object,
        ArmCycle=object,
        ArmKinematics=object,
        ArmPath=object,
        arm_pro_control_revision=2,
        arm_protocol=wire,
        ArmDevice=SimpleNamespace(
            enable_pp=object,
            reset_error=object,
            set_profile=object,
            calibrate_zero=object,
        ),
    )

    def require_lite_codec():
        if problem == "old_transport":
            raise RuntimeError("missing mit_axis")

    sdk = SimpleNamespace()
    if problem != "old_sdk":
        sdk.require_lite_codec = require_lite_codec
    modules = {
        "linkerbot_transport._native": native,
        "linkerbot_arm._transport.protocol": sdk,
    }
    monkeypatch.setattr(environment.importlib, "import_module", modules.__getitem__)
    if problem:
        with pytest.raises(ValueError, match="A7 Lite per-axis MIT"):
            environment.check_native_arm_transport("2.1.0", "2.1.0")
    else:
        environment.check_native_arm_transport("2.1.0", "2.1.0")
