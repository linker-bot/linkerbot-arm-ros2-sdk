# 测试与 Docker 验证

## 环境检查

在已安装 SDK 的 ROS venv 中执行：

```bash
ARM_ROS_SOURCE="$HOME/linkerbot_ws/src/linkerbot-arm-ros2"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

检查真实 ROS 导入、数值库与 SDK 来源、可取消回零和反馈能力，并用 A7 / A7 Lite / P7 / H75 的左右臂八个真实 URDF 计算有限值 FK。不创建机械臂实例，不打开 CAN。

## 本机回归

```bash
cd "$ARM_ROS_SOURCE"
ARM_CONSTRAINTS=$(python scripts/check_ros_environment.py --print-constraints)
python -m pip install -c "$ARM_CONSTRAINTS" -e '.[test]'
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p pytest_timeout tests
```

默认只收集 `tests/`，不会执行实机生命周期工具。缺少 ROS2 时部分测试会跳过，不能将这种结果当作 ROS2 集成通过。显式启用超时插件，避免系统第三方 pytest 插件干扰。

## Docker 验证

宿主机须可访问 Docker daemon；镜像构建需要 APT/PyPI 网络，仓库凭据不进入镜像。以下命令从 ROS2 仓库根目录执行，示例依赖目录须尚不存在：

```bash
cd ~/linkerbot_ws/src/linkerbot-arm-ros2
mkdir -p ../arm-docker-deps
git clone https://github.com/linker-bot/linkerbot-arm-python-sdk.git ../arm-docker-deps/sdk
ARM_SDK_REVISION=$(sed -n 's/^linkerbot-arm @ .*@//p' requirements/source-versions.txt)
git -C ../arm-docker-deps/sdk checkout --detach "$ARM_SDK_REVISION"
git clone --branch 1.0.1 https://github.com/linker-bot/linkerbot-transport.git ../arm-docker-deps/transport
bash docker/verify.sh humble ../arm-docker-deps/sdk ../arm-docker-deps/transport
bash docker/verify.sh jazzy ../arm-docker-deps/sdk ../arm-docker-deps/transport
```

测试容器无网络、设备透传或端口映射。默认结果位于 `docker/results/<发行版>/`；第四个参数可指定目录。记录源码提交和修改、构建/测试日志、JUnit XML 与 colcon 结果。失败返回非零退出码；临时容器和构建目录自动清理，镜像保留。

需要重新获取 APT 层时，在命令前设置 `ARM_DOCKER_NO_CACHE=1`。SDK 使用清单锁定的公开提交，Transport 使用清单指定的正式标签。

## 验证范围

覆盖 Python/ROS 环境、依赖、八个 URDF FK、colcon 构建、节点解释器、包发现、两个 launch 参数和 ROS2/SDK 无硬件测试。集成回归使用真实 ROS2 → adapter → A7 SDK → transport，仅替换 CAN 驱动，检查发送失败、反馈年龄、异步配置、停止取消及目标顺序。

APT 与镜像标签可能变化，复跑以实际日志为准。

真实 CAN、运动、停止距离和标定需单独实机验证，其他 CPU 架构需在对应平台验证。

[返回总览](environment_setup.md)
