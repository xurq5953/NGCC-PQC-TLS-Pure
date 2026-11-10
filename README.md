# NGCC-PQC-TLS

面向本地演示与实验的后量子 TLS 对比平台。项目将 NGCC、NIST 算法接入 OpenSSL + OQS、铜锁和 openHiTLS，通过真实 TLS 1.3 握手与应用报文传输，对比算法配置、密码运算 CPU 耗时和网络阶段耗时。

[English](README.en.md) · [部署指南](docs/portable-deployment.md) · [金融业务设置](docs/financial-business/README.md) · [CPU 计量说明](docs/benchmark/tls-crypto-cpu-measurement.md)

Apple M 芯片直接运行 macOS ARM64 的源码迁移入口与逐项测试清单见 [Apple Silicon 原生迁移](docs/apple-silicon/README.md)。该路径目前完成迁移与静态检查，Apple 硬件上的构建和运行验收仍待执行；下述 linux/amd64 运行包入口继续保留。

## 主要功能

- **业务设置**：提供企业支付、清算数据交换、风控接口调用三类固定合成负载，可预览 JSON、查看精确字节数、保存及复用不可变数据集。
- **TLS 设置**：选择 TLS 库、纯 PQC / hybrid 模式、签名算法、KEM、参数和网络条件；按当前后端已验证的组合开放执行。
- **真实实验**：单个 worker 顺序执行算法组合；业务周期按场景使用 1 条新连接、1 条长连接或固定 8 连接池，保留真实协商、连接 ID 和逐请求确认。
- **结果分析**：按契约展示完整业务周期或旧阶段分析，支持基线比较、P50/P95 与 CSV/JSON 导出；旧实验的热力图、CDF 和阶段数据继续保留。
- **独立 CPU 计时**：采集真实握手中的 KeyGen、Encaps、Decaps、CertificateVerify Sign / Verify，使用独立的 CPU 柱状图与网络柱状图展示。
- **状态切换**：进行中显示实时进度；实验结束后，原位置改为实验组合、成功 / 计划调用、失败 / 超时、已确认消息四项汇总。

本项目使用合成数据研究协议和实现行为，不连接真实资金系统，不执行实际支付、清算或风控决策。

## TLS 后端与算法

| 后端 | 当前工作台模式 | 当前开放的网络 |
| --- | --- | --- |
| OpenSSL + OQS | 纯 PQC、hybrid | 本地、附加延迟、受限网络 |
| Tongsuo TLS（铜锁） | 纯 PQC | 本地 |
| openHiTLS | 纯 PQC | 本地 |

新的三类固定金融场景目前仅开放本地网络；附加延迟与受限网络保留在旧协议实验中。新持久客户端的逐握手 CPU 追踪尚未采集，结果保留缺测原因，原有旧实验的 CPU 追踪不变。

项目 NIST 目录包含 ML-KEM、ML-DSA、SLH-DSA、Falcon、HQC 共 23 个参数集。已验证的原生运行时使用所选 TLS 库的 ML-KEM、ML-DSA、SLH-DSA 实现；Falcon、HQC 及 NGCC 算法复用已登记的共享参考模块。具体实现来源、版本和可用组合以选择页及构建 / 验证报告为准。

算法被登记、原语测试通过、TLS 握手通过、应用传输通过是不同状态，不能把整个注册目录视为已通过全部 TLS 组合验证。

构建与接入说明：[NGCC 模块](native/ngcc/README.md) · [NIST 模块](native/nist/README.md) · [OpenSSL + OQS](native/tls_reference/README.md) · [铜锁](native/tls_tongsuo/README.md) · [openHiTLS](native/tls_hitls/README.md)。

## 安装与运行

### 环境要求

运行包使用 **linux/amd64** 架构。按所用操作系统准备运行环境：

| 操作系统 | 需要的环境 |
| --- | --- |
| Linux x86_64 | uv、Docker Engine、Compose v2，内核支持网络命名空间和 netem |
| Windows x86_64 | WSL2 Ubuntu，在 WSL 终端中准备上述 Linux / Docker 环境并执行命令 |
| Intel / Apple Silicon Mac | uv、Lima、QEMU、lima-additional-guestagents；使用项目提供的 x86_64 Linux 虚拟机配置 |

首次安装需要联网下载基础镜像和锁定的 Python / Node 依赖。Apple Silicon 使用 x86_64 模拟，性能不能与原生 x86 机器直接比较。系统依赖的准备方法见 [部署指南](docs/portable-deployment.md)。

### 安装

获取项目运行包 `ngcc-portable-linux-amd64.tar.gz`，在运行包所在目录执行：

```bash
mkdir ngcc-runtime
tar -xzf ngcc-portable-linux-amd64.tar.gz -C ngcc-runtime
cd ngcc-runtime/app
bash install.sh --bundle ../../ngcc-portable-linux-amd64.tar.gz
bash experiment-portable.sh login
```

安装完成后，打开 **http://127.0.0.1:19528**，使用 `login` 命令显示的实例账号登录。账号、数据库和私钥在本机首次运行时生成。

### 日常运行

在安装时使用的 `app` 目录执行：

```bash
bash experiment-portable.sh start
bash experiment-portable.sh status
bash experiment-portable.sh stop
bash experiment-portable.sh logs
bash experiment-portable.sh login
```

停止服务后，数据集和实验结果保留。具体安装参数、数据位置与故障排查见 [部署指南](docs/portable-deployment.md)。

## 实验流程

1. **准备业务数据**：支付固定 100 笔、清算固定 1,000 条、风控固定 2,000 个独立查询；原始 JSON 分别为每项 1,024 / 2,048 / 512 B。保存不可变数据集后，在 TLS 测试方法中设置完整周期重复采样，默认 5 次。这些数量是项目实验规格。
2. **配置 TLS**：选择后端、模式、签名和 KEM 参数，再选择可用的网络条件。纯 PQC 与 hybrid 的证书、组和实现来源分别留痕。
3. **执行实验**：提交后由 worker 串行处理，进行中查看进度；离开页面后可通过实验组链接重新打开结果。
4. **分析结果**：在三个标签中查看配置对比、CPU / 网络分组柱状图和逐轮数据，按需筛选、选择基线或导出 CSV/JSON。

| 网络预设 | 每方向附加延迟 | 每方向速率 | 随机丢包 |
| --- | ---: | --- | ---: |
| 本地 `local` | 0 ms | 不限速 | 0% |
| 附加延迟 `delay20` | 20 ms | 不限速 | 0% |
| 受限网络 `limited` | 50 ms | 10 Mbit/s | 1% |

网络是否可用取决于所选后端与已安装的网络助手；受限网络需要内核 netem 支持。

## CPU 与网络计量

| CPU 指标 | 执行端 | 范围 |
| --- | --- | --- |
| KeyGen | 客户端 | 握手临时密钥生成 |
| Encaps | 服务端 | 密钥封装 |
| Decaps | 客户端 | 密钥解封装 |
| Sign | 服务端 | TLS CertificateVerify 签名 |
| Verify | 客户端 | TLS CertificateVerify 验证 |

CPU 采用线程 CPU 时钟，在实际密码接口调用处计时，包含算法计算和接口调度开销。证书签发、长期密钥生成、证书链验签不计入上述握手认证 CPU 指标。hybrid 的三项密钥建立指标明确采用 **PQC + 经典部分的组合 CPU** 口径。

CPU 与 TCP 建连、TLS 阶段、请求确认等实际经过时间分别统计，不能相加成统一总耗时。各指标独立计算 P50/P95；原始 CPU 纳秒值和采集来源可在详细数据及 JSON 中查看。历史实验没有 CPU trace 时保持缺失，重新运行后才会产生新的真实观测。

详细方法、支持范围和证据见 [计量说明](docs/benchmark/tls-crypto-cpu-measurement.md) 与 [真实 API / worker 验收](docs/benchmark/cpu-runtime/README.md)。

## 开发与检查

后端为 FastAPI / Python，前端为 Vue 3 / TypeScript / Vite / Naive UI / ECharts；应用使用 Tortoise ORM 和 Redis，密码适配及网络实验使用 Linux 工具链。

Python 依赖和脚本统一通过 **uv** 管理，前端使用 **pnpm**，常用命令通过 **just** 执行。准备好开发依赖后，在 Linux 开发环境运行以下命令（Windows 使用 WSL）：

```bash
just --list
just install
just fmt
just check
```

按改动范围使用项目检查入口：

```bash
just --justfile tests/benchmark/Justfile results-check
just --justfile tests/benchmark/Justfile ui-check
just --justfile deploy/portable/Justfile check
```

真实 CPU 验收命令 `just --justfile tests/benchmark/Justfile results-cpu-live` 会在运行中的绑定实例创建新的合成测试实验，适合维护者按 [验收说明](docs/benchmark/cpu-runtime/README.md) 执行。

贡献前阅读 [AGENTS.md](AGENTS.md) 和 [工程约定](docs/standard/index.md)。框架文档位于 [docs/](docs/)，其中保留的模板教程和旧实验记录应结合当前代码及专题文档使用。

## 目录

```text
app/business/pqc/                    实验 API、应用接入与领域服务
benchmark/                           实验执行、传输、CPU 采集、统计与导出
profiles/tls/                        TLS 后端、配置、证书材料与网关
native/                              C 适配、NIST 模块与密码库构建
ngcc-pilot/                          NGCC 注册表、模块 ABI 和参考实现接入
web/src/features/benchmark/          TLS 设置、结果分析与通用数据设置
web/src/features/financial-business/ 金融合成报文与数据集界面
worker/                              后台工作进程
tools/                               契约与通用工具
deploy/phase1/                       WSL 服务生命周期
deploy/portable/                     跨电脑安装与容器 / 虚拟机配置
tests/                               单元、集成和浏览器检查
docs/                                项目方法、开发说明与验收记录
```

## 许可与来源

项目应用框架基于 [FastSoyAdmin](https://github.com/sleep1223/fast-soy-admin) 和 [SoybeanAdmin](https://github.com/soybeanjs/soybean-admin)，保留原有来源与许可。仓库许可见 [LICENSE](LICENSE)；TLS 库、NGCC / NIST 算法模块及其依赖遵循各自的原始许可证，运行包同时保留对应声明。
