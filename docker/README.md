# Humble / Jazzy 无硬件 Docker 验证

获取配套的 SDK 和 Transport 源码、运行验证、查看结果及验证边界见[测试与 Docker 验证](../docs/testing.md)。

English: [Testing and Docker Validation](../docs/en/testing.md).

从 ROS2 仓库根目录运行，按[源码安装说明](../docs/INSTALLATION.md#sdk-source)准备五个固定版本的 checkout。将三个 C++ 仓库放在 Transport 隔壁，或用 `LINKERBOT_{TRANSPORT,HAND,ARM}_CPP` 指定其绝对路径：

```bash
bash docker/verify.sh humble "$HOME/linkerbot-deps/linkerbot-arm-python-sdk" "$HOME/linkerbot-deps/linkerbot-transport"
bash docker/verify.sh jazzy "$HOME/linkerbot-deps/linkerbot-arm-python-sdk" "$HOME/linkerbot-deps/linkerbot-transport"
```

第四个参数可指定结果目录，默认 `docker/results/<发行版>/`。镜像构建使用 APT/PyPI 网络；测试容器无网络、设备透传或端口映射，结束时自动清理。
