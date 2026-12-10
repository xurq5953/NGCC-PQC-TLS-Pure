# NGCC-PQC-TLS Pure

后量子 TLS 1.3 实验工作台。使用真实 TLS 握手和测试数据传输，对比 NGCC、NIST 算法在 OpenSSL + OQS、铜锁和 openHiTLS 上的表现。

[English](README.en.md) · [WSL 原生部署](docs/wsl-native.md) · [CPU 计量说明](docs/benchmark/tls-crypto-cpu-measurement.md) · [Apple Silicon](docs/apple-silicon/README.md)

## 运行实验

1. 打开网站直接进入 **TLS 实验**，自由组合已登记的 TLS 后端、纯 PQC 或 hybrid、签名、KEM、测试方法和网络条件。工作进程按组合准备并执行，在结果页记录实际运行情况和失败原因。
2. **协议与阶段计时**沿用现有 TLS 握手、应用传输和 CPU／网络阶段测量，可自动生成或选用已有测试数据。
3. **通用传输**提供单次批量传输、单连接连续传输和连接池并发传输，也可自行设置每条消息字节数、请求数、批大小和连接池规模。测试字节由服务端按种子生成，参数、种子和数据摘要写入该实验组。网络预设的执行取决于系统网络助手和所选客户端。
4. 点击 **开始实验**。通用传输也可用 **验证传输**为每个选定组合运行一个真实周期。完整确认后的验证记录绑定当次 TLS 运行时、配置和连接证据。
5. 在 **实验结果**查看进度、P50/P95、逐轮记录、基线比较及 CSV／JSON 导出。持久客户端当前无法采集逐握手 CPU trace，结果会标出缺测原因。

| 传输预设 | 每条消息 | 每周期请求 | 每请求消息 | 连接数 |
| --- | ---: | ---: | ---: | ---: |
| 单次批量传输 | 1,024 B | 1 | 100 | 1 |
| 单连接连续传输 | 2,048 B | 10 | 100 | 1 |
| 连接池并发传输 | 512 B | 2,000 | 1 | 8 |

## 启动工作台

先按 [WSL 原生部署](docs/wsl-native.md) 准备独立运行绑定。Windows PowerShell 使用 `./experiment.ps1 start`，WSL 使用 `./experiment.sh start`。打开 [TLS 实验工作台](http://127.0.0.1:19538/pqc/benchmark) 即可运行实验。访客记录与当前浏览器绑定。账户登录页面仍可通过 `/login` 访问，登录凭据保存在 `~/.local/state/ngcc-pure/instance/login.json`。日常管理使用同一脚本的 `status`、`restart` 和 `stop`。

WSL 原生部署使用独立的 SQLite、Redis、实验目录和端口，无需 Docker。Git 仓库、Python 环境和 TLS 运行产物均位于 pure 仓库或其专用状态目录。

## 开发检查

```bash
just --justfile tests/benchmark/Justfile transfer-check
```

便携容器包的检查另见 [便携部署说明](docs/portable-deployment.md)。原语测试及 TLS 构建需要相应的 Linux 工具链和公开原生产物。构建入口见 [NGCC](native/ngcc/README.md)、[NIST](native/nist/README.md) 及 [TLS 后端](profiles/tls/README.md)。

## 许可与来源

项目应用框架基于 [FastSoyAdmin](https://github.com/sleep1223/fast-soy-admin) 和 [SoybeanAdmin](https://github.com/soybeanjs/soybean-admin)，保留原有来源与许可。仓库许可见 [LICENSE](LICENSE)；TLS 库、NGCC / NIST 算法模块及其依赖遵循各自的原始许可证，运行包同时保留对应声明。
