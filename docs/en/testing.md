# Testing and Docker Validation

## Environment Check

Run inside the ROS venv after installing the SDK:

```bash
ARM_ROS_SOURCE="$HOME/linkerbot_ws/src/linkerbot-arm-ros2"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

The check imports real ROS modules, reports numerical-library and SDK origins, verifies homing and feedback capabilities, and computes finite FK with all eight left/right A7, A7 Lite, P7 and H75 URDFs. The paired 2.1.0 SDK adds native H75 Pro control checks and two more URDFs, for ten in total. It also exercises all seven A7 Lite MIT ranges. Older 2.1.0 wheel pairs without the per-axis codec fail this check even if version numbers match. It does not construct arm instances or open CAN.

## Local Regression Tests

```bash
cd "$ARM_ROS_SOURCE"
ARM_CONSTRAINTS=$(python scripts/check_ros_environment.py --print-constraints)
python -m pip install -c "$ARM_CONSTRAINTS" -e '.[test]'
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p pytest_timeout tests
```

Only `tests/` is collected by default; the physical lifecycle tool is not run. Some tests skip when ROS2 is missing, which is not a passing ROS2 integration result. The timeout plugin is explicitly enabled to avoid interference from unrelated system pytest plugins.

## Docker Validation

The host needs Docker daemon access and APT/PyPI connectivity during the build. Prepare both Python and all three C++ repositories as in [source installation](INSTALLATION.md#sdk-source); keep credentials out of the build context.

```bash
cd "$ARM_ROS_SOURCE"
deps="$HOME/linkerbot-deps"
bash docker/verify.sh humble "$deps/linkerbot-arm-python-sdk" "$deps/linkerbot-transport"
bash docker/verify.sh jazzy "$deps/linkerbot-arm-python-sdk" "$deps/linkerbot-transport"
```

Test containers use no network, device passthrough, or published ports. Results default to `docker/results/<distribution>/`; the fourth argument selects another directory. They include source commits and changes, build/test logs, JUnit XML, and colcon results. Failures return a nonzero exit code. Temporary containers and build contexts are removed automatically; images are retained.

Set `ARM_DOCKER_NO_CACHE=1` before the command when APT layers need refreshing. Use the SDK and Transport source commits pinned in the manifest.

## GitHub Actions

GitHub Actions checks formatting and shell scripts, builds the full Transport and Arm SDK from the [pinned GitHub commits](../../requirements/source-versions.txt), and tests both ROS distributions. The artifacts include ROS coverage and SDK test results.

## Scope of Validation

Checks cover Python/ROS compatibility, dependencies, FK for each model, colcon build, node interpreter, package discovery, three launch descriptions, and ROS 2 tests without hardware. Integration regressions use real ROS 2 → adapter → SDK → Transport, replacing only the CAN driver, to check enable readback, send failures, feedback age, asynchronous configuration, stop cancellation, and target ordering. Source-based runs also execute SDK tests.

APT packages and image tags may change. Use the actual logs when rerunning.

Real CAN communication, motion, stopping distance, and calibration require separate physical-device validation. Other CPU architectures require validation on that platform.

[Back to overview](environment_setup.md)
