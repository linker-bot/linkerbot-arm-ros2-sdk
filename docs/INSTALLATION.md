# 安装与构建

## 1. 选择 ROS2 发行版

Ubuntu 22.04 使用 **Humble / Python 3.10**；Ubuntu 24.04 使用 **Jazzy / Python 3.12**。先按 [Humble](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html) 或 [Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html) 官方教程安装 ROS2 并配置 APT 源。以下命令使用 Bash。

每个发行版使用独立终端、venv 和工作空间，不叠加 source 两个发行版，也不复用另一发行版的 `build/`、`install/`、`log/`。

## 2. 获取源码

```bash
mkdir -p ~/linkerbot_ws/src
git clone --branch main https://github.com/linker-bot/linkerbot-arm-ros2-sdk.git ~/linkerbot_ws/src/linkerbot-arm-ros2
```

后续命令假定这个工作空间路径。已有 checkout 可保留原目录名，将 `ARM_ROS_SOURCE` 改为实际路径。

## 3. 创建 Python 环境

```bash
ARM_ROS_DISTRO=humble  # Ubuntu 24.04 改为 jazzy
sudo apt update
sudo apt install python3-venv python3-pip python3-colcon-common-extensions "ros-${ARM_ROS_DISTRO}-pinocchio"
source "/opt/ros/${ARM_ROS_DISTRO}/setup.bash"
/usr/bin/python3 -m venv --system-site-packages "$HOME/.venvs/linkerbot-arm-${ROS_DISTRO}"
source "$HOME/.venvs/linkerbot-arm-${ROS_DISTRO}/bin/activate"

ARM_ROS_SOURCE="$HOME/linkerbot_ws/src/linkerbot-arm-ros2"
ARM_CONSTRAINTS=$(python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py" --print-constraints)
python -m pip install --upgrade -c "$ARM_CONSTRAINTS" 'pip<26' setuptools wheel 'packaging>=24.2'
```

环境检查会核对 Ubuntu、ROS、Python、venv 和真实 ROS 模块。返回错误时先修正环境，再继续安装。

两个发行版 profile 均使用 NumPy 1.26.4、SciPy 1.13.1、setuptools `>=77,<80`，Pinocchio/eigenpy 由对应 ROS APT 包提供。Humble 的系统 NumPy 低于 SDK 要求，须安装 profile 中的版本。

SDK 构造机械臂时需要 Pinocchio，即使只做关节控制也不能省略。此方案安装基础 SDK，**不加 `[kinetix]`**，避免 PyPI `pin` 与 APT 的数值库混用。

<a id="paired-sdk"></a>

## 4. 安装配套 SDK

从 PyPI、本地 wheel、固定源码中选择一种安装方式。推荐在已激活的虚拟环境中从 PyPI 安装：

```bash
python -m pip install --upgrade -c "$ARM_CONSTRAINTS" 'linkerbot-transport[can]==2.1.0' 'linkerbot-arm==2.1.0'
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

同一环境还运行 Hand ROS 2 或 Web 时，在 pip 安装命令中追加 `'linkerbot-hand==2.1.0'`，两套驱动共用一份完整 Transport wheel。

<a id="sdk-2-wheels"></a>

### 安装配套的本地 wheel

使用同一批构建的 Arm SDK 与含 **Arm C++ 绑定**的完整 Transport wheel。Transport wheel 的 Python ABI 和 CPU 架构必须与当前 ROS 环境一致；Humble 用 `cp310`，Jazzy 用 `cp312`。继续使用 ROS APT 的 Pinocchio，不额外安装 `[kinetix]`。把下面两个路径换成实际文件：

```bash
ARM_SDK_WHEEL=/path/to/linkerbot_arm-2.1.0-py3-none-any.whl
TRANSPORT_WHEEL=/path/to/linkerbot_transport-2.1.0-cp312-cp312-linux_x86_64.whl  # Jazzy x86_64
python -m pip install -c "$ARM_CONSTRAINTS" "$ARM_SDK_WHEEL" "$TRANSPORT_WHEEL"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

预检在不打开 CAN 的情况下检查 A7 Lite 七轴 MIT 编解码、H75 Pro 控制能力和十个 URDF。H75 Pro 须显式指定 `arm_type: h75_pro`，自动发现将 H75 系列识别为 `h75`。

Pro 需要同时包含 PP、速度曲线、清错和驱动标零的配套包。同版本旧 wheel 已安装时，可在上面的安装命令中加 `--force-reinstall`。以环境检查结果为准，仅比较版本号不足以确认原生功能。

同一环境还运行 Hand ROS 2 或 Web 时，在上面的同一条 pip 命令中加上同批构建的 Hand SDK wheel，并选用同时含 Arm 和 Hand 绑定的完整 Transport wheel。

<a id="sdk-source"></a>

### 从固定源码构建（可选）

完整 Transport 扩展需要三套 C++ 源码，包含共用的 Hand 绑定。以下命令使用[源码清单](../requirements/source-versions.txt)中的 GitHub 提交；示例目录须尚不存在。已安装配套 wheel 时跳过本节。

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

使用清单安装两个 Python 包。修改 C++ 后需重新构建 Transport。

```bash
python -m pip install --no-cache-dir --force-reinstall -c "$ARM_CONSTRAINTS" -r "$manifest"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

也可改用 HTTPS 可编辑安装（与上一条安装命令二选一）：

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

## 5. 构建 ROS2 包

```bash
cd ~/linkerbot_ws
python /usr/bin/colcon build --packages-select linker_arm_ros2 --symlink-install
head -n 1 install/linker_arm_ros2/lib/linker_arm_ros2/arm_node
python -c "import sys; print(sys.executable)"
source install/setup.bash
python "$(command -v ros2)" pkg prefix linker_arm_ros2
python "$(command -v ros2)" launch linker_arm_ros2 discover_arms.launch.py --show-args
```

生成节点首行应指向当前 venv。激活 venv 不会改变系统 `colcon` 和 `ros2` 命令自带的解释器路径，所以上述命令显式使用当前 `python`。`--show-args` 只读取启动参数，不打开 CAN。构建不会替你安装配套 SDK。

## 新终端使用

```bash
ARM_ROS_DISTRO=humble  # 与安装时相同
source "/opt/ros/${ARM_ROS_DISTRO}/setup.bash"
source "$HOME/.venvs/linkerbot-arm-${ROS_DISTRO}/bin/activate"
source ~/linkerbot_ws/install/setup.bash
```

继续[连接与启动](getting_started.md)。加载到错误 SDK 时，见[故障排查](troubleshooting.md#sdk-source)。

[返回总览](environment_setup.md)
