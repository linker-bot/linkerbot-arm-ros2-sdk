# Installation and Build

## 1. Choose a ROS2 Distribution

Use **Humble / Python 3.10** on Ubuntu 22.04, or **Jazzy / Python 3.12** on Ubuntu 24.04. Install ROS2 and configure its APT repository using the official [Humble](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html) or [Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html) instructions. The commands below use Bash.

Use a separate terminal, venv, and workspace for each distribution. Do not source both distributions together or reuse another distribution's `build/`, `install/`, or `log/` directories.

## 2. Get the Source

```bash
mkdir -p ~/linkerbot_ws/src
git clone --branch main https://github.com/linker-bot/linkerbot-arm-ros2-sdk.git ~/linkerbot_ws/src/linkerbot-arm-ros2
```

The following commands assume this workspace. For an existing checkout, set `ARM_ROS_SOURCE` to its actual path.

## 3. Create the Python Environment

```bash
ARM_ROS_DISTRO=humble  # Use jazzy on Ubuntu 24.04
sudo apt update
sudo apt install python3-venv python3-pip python3-colcon-common-extensions "ros-${ARM_ROS_DISTRO}-pinocchio"
source "/opt/ros/${ARM_ROS_DISTRO}/setup.bash"
/usr/bin/python3 -m venv --system-site-packages "$HOME/.venvs/linkerbot-arm-${ROS_DISTRO}"
source "$HOME/.venvs/linkerbot-arm-${ROS_DISTRO}/bin/activate"

ARM_ROS_SOURCE="$HOME/linkerbot_ws/src/linkerbot-arm-ros2"
ARM_CONSTRAINTS=$(python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py" --print-constraints)
python -m pip install --upgrade -c "$ARM_CONSTRAINTS" 'pip<26' setuptools wheel 'packaging>=24.2'
```

The environment check validates Ubuntu, ROS, Python, the venv, and real ROS imports. If it fails, correct the environment before continuing.

Both profiles use NumPy 1.26.4, SciPy 1.13.1, and setuptools `>=77,<80`. Pinocchio/eigenpy come from the matching ROS APT packages. Humble's system NumPy is below the SDK requirement; install the profile's version.

The SDK requires Pinocchio when constructing an arm, including for joint-only control. Install the base SDK **without `[kinetix]`** in this setup to avoid mixing PyPI `pin` with the APT numerical libraries.

<a id="paired-sdk"></a>

## 4. Install the Paired SDK

Choose one method: PyPI, local wheels or pinned sources. For PyPI, run the following in the activated venv:

```bash
python -m pip install --upgrade -c "$ARM_CONSTRAINTS" 'linkerbot-transport[can]==2.1.0' 'linkerbot-arm==2.1.0'
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

If you also run Hand ROS 2 or its Web console, add `'linkerbot-hand==2.1.0'` to the pip command. Both drivers share one full Transport wheel.

<a id="sdk-2-wheels"></a>

### Install the paired local wheels

Use the Arm SDK and the full Transport wheel with **Arm C++ bindings** from the same build. Match the Transport wheel to the CPU architecture and Python ABI of the ROS environment: `cp310` for Humble or `cp312` for Jazzy. Keep the ROS APT Pinocchio installation and omit the `[kinetix]` extra. Substitute the paths to your wheel files:

```bash
ARM_SDK_WHEEL=/path/to/linkerbot_arm-2.1.0-py3-none-any.whl
TRANSPORT_WHEEL=/path/to/linkerbot_transport-2.1.0-cp312-cp312-linux_x86_64.whl  # Jazzy x86_64
python -m pip install -c "$ARM_CONSTRAINTS" "$ARM_SDK_WHEEL" "$TRANSPORT_WHEEL"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

The offline check covers the A7 Lite per-axis MIT codec, H75 Pro control and all ten URDFs. Select Pro explicitly with `arm_type: h75_pro`. Discovery reports the H75 family as `h75`.

Pro requires a paired build with PP, drive profile, fault reset and zero calibration support. If replacing an earlier build with the same version, use `--force-reinstall` on the install command above. Check capabilities with the environment script rather than relying on the version alone.

When running Hand ROS 2 or its Web console in the same environment, add the Hand SDK wheel from the same build to the pip command above. Use one full Transport wheel with both Arm and Hand bindings.

<a id="sdk-source"></a>

### Build from pinned sources (optional)

Full Transport includes the shared Hand bindings and needs three C++ checkouts. The following commands use GitHub revisions from the [manifest](../../requirements/source-versions.txt) and require fresh directories. Skip this section if you installed the paired wheels.

```bash
sudo apt install git g++ make python3-dev
deps="$HOME/linkerbot-deps"
manifest="$ARM_ROS_SOURCE/requirements/source-versions.txt"
mkdir -p "$deps"
for repo in linkerbot-transport-cpp linkerbot-hand-cpp-sdk linkerbot-arm-cpp-sdk; do
  revision=$(sed -n "s/^# LINKERBOT_.*=$repo@//p" "$manifest")
  git clone "https://github.com/linker-bot/$repo.git" "$deps/$repo"
  git -C "$deps/$repo" checkout --detach "$revision"
done
export LINKERBOT_TRANSPORT_CPP="$deps/linkerbot-transport-cpp"
export LINKERBOT_HAND_CPP="$deps/linkerbot-hand-cpp-sdk"
export LINKERBOT_ARM_CPP="$deps/linkerbot-arm-cpp-sdk"
```

Install both Python packages from the manifest. Rebuild Transport whenever the C++ sources change.

```bash
python -m pip install --no-cache-dir --force-reinstall -c "$ARM_CONSTRAINTS" -r "$manifest"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

Alternatively, for editable HTTPS checkouts, replace the manifest install with:

```bash
git clone https://github.com/linker-bot/linkerbot-transport.git "$deps/linkerbot-transport"
git clone https://github.com/linker-bot/linkerbot-arm-python-sdk.git "$deps/linkerbot-arm-python-sdk"
TRANSPORT_SOURCE_COMMIT=$(sed -n 's/^linkerbot-transport\[can\] @ .*@//p' "$manifest")
ARM_SOURCE_COMMIT=$(sed -n 's/^linkerbot-arm @ .*@//p' "$manifest")
git -C "$deps/linkerbot-transport" checkout --detach "$TRANSPORT_SOURCE_COMMIT"
git -C "$deps/linkerbot-arm-python-sdk" checkout --detach "$ARM_SOURCE_COMMIT"
python -m pip install -c "$ARM_CONSTRAINTS" -e "$deps/linkerbot-transport[can]" -e "$deps/linkerbot-arm-python-sdk"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

## 5. Build the ROS2 Package

```bash
cd ~/linkerbot_ws
python /usr/bin/colcon build --packages-select linker_arm_ros2 --symlink-install
head -n 1 install/linker_arm_ros2/lib/linker_arm_ros2/arm_node
python -c "import sys; print(sys.executable)"
source install/setup.bash
python "$(command -v ros2)" pkg prefix linker_arm_ros2
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py --show-args
```

The generated node's first line should point to the current venv. Activating a venv does not change the interpreters in the system `colcon` and `ros2` entry points, so the commands above invoke them with the current `python`. `--show-args` reads the launch arguments without opening CAN. Building does not install the paired SDK for you.

## Using a New Terminal

```bash
ARM_ROS_DISTRO=humble  # Same distribution as during installation
source "/opt/ros/${ARM_ROS_DISTRO}/setup.bash"
source "$HOME/.venvs/linkerbot-arm-${ROS_DISTRO}/bin/activate"
source ~/linkerbot_ws/install/setup.bash
```

Continue with [Connecting and Starting](getting_started.md). If the wrong SDK loads, see [Troubleshooting](troubleshooting.md#sdk-source).

[Back to overview](environment_setup.md)
