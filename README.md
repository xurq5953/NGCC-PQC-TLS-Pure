# NGCC-PQC-TLS

面向本地演示与实验的后量子 TLS 对比平台。项目将 NGCC、NIST 算法接入 OpenSSL + OQS、铜锁和 openHiTLS，通过真实 TLS 1.3 握手与应用报文传输，对比算法配置、密码运算 CPU 耗时和网络阶段耗时。

[English](README.en.md) · [跨电脑部署](docs/portable-deployment.md) · [金融业务设置](docs/financial-business/README.md) · [CPU 计量说明](docs/benchmark/tls-crypto-cpu-measurement.md)

## 主要功能

- **业务设置**：提供企业支付、清算数据交换、风控接口调用三类合成报文，可预览 JSON、调整业务粒度和报文大小、保存及复用数据集。
- **TLS 设置**：选择 TLS 库、纯 PQC / hybrid 模式、签名算法、KEM、参数和网络条件；按当前后端已验证的组合开放执行。
- **真实实验**：由串行 worker 执行，每轮建立新的 TLS 连接，保留协商参数、证书事实、应用确认和逐轮证据。
- **结果分析**：保留“图表比较 / 阶段分析 / 详细数据”三个标签，支持热力图、多配置 CDF、基线比较、P50/P95、CSV/JSON 导出。
- **独立 CPU 计时**：采集真实握手中的 KeyGen、Encaps、Decaps、CertificateVerify Sign / Verify，使用独立的 CPU 柱状图与网络柱状图展示。
- **状态切换**：进行中显示实时进度；实验结束后，原位置改为实验组合、成功 / 计划调用、失败 / 超时、已确认消息四项汇总。

本项目使用合成数据研究协议和实现行为，不连接真实资金系统，不执行实际支付、清算或风控决策。

## TLS 后端与算法

| 后端 | 当前工作台模式 | 当前开放的网络 |
| --- | --- | --- |
| OpenSSL + OQS | 纯 PQC、hybrid | 本地、附加延迟、受限网络 |
| Tongsuo TLS（铜锁） | 纯 PQC | 本地 |
| openHiTLS | 纯 PQC | 本地 |

项目 NIST 目录包含 ML-KEM、ML-DSA、SLH-DSA、Falcon、HQC 共 23 个参数集。已验证的原生运行时使用所选 TLS 库的 ML-KEM、ML-DSA、SLH-DSA 实现；Falcon、HQC 及 NGCC 算法复用已登记的共享参考模块。具体实现来源、版本和可用组合以选择页及构建 / 验证报告为准。

算法被登记、原语测试通过、TLS 握手通过、应用传输通过是不同状态，不能把整个注册目录视为已通过全部 TLS 组合验证。

构建与接入说明：[NGCC 模块](native/ngcc/README.md) · [NIST 模块](native/nist/README.md) · [OpenSSL + OQS](native/tls_reference/README.md) · [铜锁](native/tls_tongsuo/README.md) · [openHiTLS](native/tls_hitls/README.md)。

## 启动已配置的 WSL 实例

适用于已完成工具链、密码库、网络助手和运行目录准备的原有环境。C 代码的编译、运行和测试均在 **WSL Ubuntu 24.04** 中执行。

从仓库根目录运行：

```bash
./experiment.sh start
./experiment.sh status
./experiment.sh restart
./experiment.sh stop
```

Windows 侧使用 **PowerShell 7**，入口会转发到项目绑定的 WSL：

```powershell
./experiment.ps1 start
./experiment.ps1 status
./experiment.ps1 restart
./experiment.ps1 stop
```

浏览器入口为 **http://127.0.0.1:19528**。使用该实例生成的账号登录；`status` 会给出本机账号文件位置。`19527` 是原框架开发基线，不是本实验工作台。

`restart` 按“安全停止 → 更新资源 → 启动”的顺序执行；有活动实验时会请求取消并等待明确终态。`stop` 保留账号、数据集和实验结果。仅执行 `just install` 或复制源码不能替代密码运行时与网络环境准备。生命周期和故障恢复见 [WSL 实例使用说明](docs/phase1/USAGE.md)，其中旧版实验界面章节属于历史说明。

## 在新电脑部署

使用与源码版本对应的 `ngcc-portable-linux-amd64.tar.gz` 和相邻的 `SHA256SUMS`。运行包包含应用源码、公共密码运行文件、构建 / 验证记录和第三方许可，新实例自行生成账号、数据库和私钥。

| 目标环境 | 运行方式 |
| --- | --- |
| Linux x86_64 | Docker Engine / Compose v2，内核支持网络命名空间和 netem |
| Windows x86_64 | 在 WSL2 Ubuntu 中使用上述 Linux / Docker 环境 |
| Intel / Apple Silicon Mac | 使用项目提供的 Lima / QEMU x86_64 Linux 虚拟机配置 |

Linux / WSL 需先准备 uv、Docker Engine 和 Compose v2；Mac 的依赖准备见 [部署指南](docs/portable-deployment.md)。在放有运行包和校验文件的目录执行：

```bash
sha256sum -c SHA256SUMS
mkdir ngcc-runtime
tar -xzf ngcc-portable-linux-amd64.tar.gz -C ngcc-runtime
cd ngcc-runtime/app
bash install.sh --bundle ../../ngcc-portable-linux-amd64.tar.gz
bash experiment-portable.sh login
```

Mac 将校验命令替换为 `shasum -a 256 -c SHA256SUMS`。安装完成后访问同一入口 `http://127.0.0.1:19528`。

```bash
bash experiment-portable.sh status
bash experiment-portable.sh start
bash experiment-portable.sh stop
bash experiment-portable.sh logs
```

首次安装需要联网下载基础镜像和锁定的 Python / Node 依赖。当前运行包平台为 **linux/amd64**；Apple Silicon 使用 x86_64 模拟，性能不能与原生 x86 机器直接比较。已有 Linux 隔离实例的启动、真实实验和重启验证；Docker 镜像构建及实体 Mac 验证的状态见对应交付包说明。

### 本地交付包

2026-11-09 生成的完整运行包以代码提交 `708a52f` 为基线，位于本机：

```text
dist/ngcc-pqc-tls-master-708a52f-20261109/
```

目录包含运行包、源码快照、`DEPLOY.md`、`SHA256SUMS`、完整交付文件校验和及隔离验证报告。它是本地构建产物，不随 Git 克隆自动下载；后续版本以各自的 `manifest.json` 和部署说明为准。

仓库的基础导出入口见 [跨电脑部署指南](docs/portable-deployment.md)。基础导出器沿用旧 OpenSSL 物料范围；制作三后端完整包还需收录原生 OpenSSL、铜锁、openHiTLS、NIST 模块及其报告。上述完整交付目录提供了本次补齐运行文件的 `BUILD-PACKAGE.py`。

## 实验流程

1. **准备业务数据**：选择业务场景，保存或复用一份数据集。每份数据集固定 100 条报文，每条原文最多 3072 B；目标调用次数为 1–100。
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

Python 依赖和脚本统一通过 **uv** 管理，前端使用 **pnpm**，常用命令通过 **just** 执行。在已准备的 WSL 开发环境运行：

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
deploy/phase1/                       原有 WSL 实例生命周期
deploy/portable/                     跨电脑安装与容器 / 虚拟机配置
tests/                               单元、集成和浏览器检查
docs/                                项目方法、开发说明与验收记录
```

## 许可与来源

项目应用框架基于 [FastSoyAdmin](https://github.com/sleep1223/fast-soy-admin) 和 [SoybeanAdmin](https://github.com/soybeanjs/soybean-admin)，保留原有来源与许可。仓库许可见 [LICENSE](LICENSE)；TLS 库、NGCC / NIST 算法模块及其依赖遵循各自的原始许可证，运行包同时保留对应声明。
