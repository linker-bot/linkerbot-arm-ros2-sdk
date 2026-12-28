# 测试与 Docker 验证

## 环境检查

在已安装 SDK 的 ROS venv 中执行：

```bash
ARM_ROS_SOURCE="$HOME/linkerbot_ws/src/linkerbot-arm-ros2"
python "$ARM_ROS_SOURCE/scripts/check_ros_environment.py"
python -m pip check
```

检查真实 ROS 导入、数值库与 SDK 来源、回零和反馈能力，并用 A7 / A7 Lite / P7 / H75 的左右臂八个 URDF 计算有限值 FK。配套 SDK 2.1.0 还会检查 H75 Pro 的原生控制能力及两侧 URDF，共十个。预检也会调用 A7 Lite 的逐轴 MIT 编码器，核对七组量程；即使版本号相同，缺少该能力的旧 2.1.0 配对也会失败。不创建机械臂实例，不打开 CAN。

## 本机回归

```bash
cd "$ARM_ROS_SOURCE"
ARM_CONSTRAINTS=$(python scripts/check_ros_environment.py --print-constraints)
python -m pip install -c "$ARM_CONSTRAINTS" -e '.[test]'
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p pytest_timeout tests
```

默认只收集 `tests/`，不会执行实机生命周期工具。缺少 ROS2 时部分测试会跳过，不能将这种结果当作 ROS2 集成通过。显式启用超时插件，避免系统第三方 pytest 插件干扰。

## Docker 验证

宿主机须可访问 Docker daemon，构建需要 APT/PyPI 网络。按[源码安装说明](INSTALLATION.md#sdk-source)准备两个 Python 仓库和三个 C++ 仓库；不要复制仓库密钥到构建目录。

```bash
cd "$ARM_ROS_SOURCE"
deps="$HOME/linkerbot-deps"
bash docker/verify.sh humble "$deps/linkerbot-arm-python-sdk" "$deps/linkerbot-transport"
bash docker/verify.sh jazzy "$deps/linkerbot-arm-python-sdk" "$deps/linkerbot-transport"
```

测试容器无网络、设备透传或端口映射。默认结果位于 `docker/results/<发行版>/`；第四个参数可指定目录。记录源码提交和修改、构建/测试日志、JUnit XML 与 colcon 结果。失败返回非零退出码；临时容器和构建目录自动清理，镜像保留。

需要重新获取 APT 层时，在命令前设置 `ARM_DOCKER_NO_CACHE=1`。SDK 和 Transport 使用清单中锁定的源码提交。

## GitHub Actions

GitHub Actions 检查格式和脚本，按[源码清单](../requirements/source-versions.txt)中的 GitHub 提交编译完整 Transport 与 Arm SDK，并在两个 ROS 发行版运行测试。结果包含 ROS 覆盖率和 SDK 测试报告。

## 验证范围

覆盖 Python/ROS 环境、依赖、各机型 FK、colcon 构建、节点解释器、包发现、三个 launch 的参数和 ROS 2 无硬件测试。集成回归使用真实 ROS 2 → adapter → SDK → Transport，仅替换 CAN 驱动，检查使能回读、发送失败、反馈年龄、异步配置、停止取消及目标顺序。源码路径另跑 SDK 测试。

APT 与镜像标签可能变化，复跑以实际日志为准。

真实 CAN、运动、停止距离和标定需单独实机验证，其他 CPU 架构需在对应平台验证。

[返回总览](environment_setup.md)
