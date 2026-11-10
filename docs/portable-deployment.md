# 部署与运行（Windows、Mac、Linux）

需要在 Apple M 芯片上直接运行 macOS ARM64 时，使用单独的 [原生迁移与测试清单](apple-silicon/README.md)。该路径目前仅完成源码迁移和静态检查，需在目标 Mac 验收。本文继续描述现有 linux/amd64 运行包和虚拟机部署方式。

本入口用于本地演示与实验。代码通过 GitHub 迁移，已经适配的公开 NGCC / TLS 二进制通过同一个 Release 的运行包迁移；数据库、账号密码、证书私钥、历史实验和 PID / socket 记录均不随包分发。

## 支持方式

| 主机 | 运行方式 |
| --- | --- |
| Intel Mac | Lima 的 x86_64 Ubuntu 24.04 虚拟机，内部 Docker |
| Apple Silicon Mac（M 系列） | Lima / QEMU 的完整 x86_64 Ubuntu 虚拟机，内部 Docker；性能受模拟影响 |
| Ubuntu x86_64 | Docker Engine / Compose v2，宿主内核须支持 sch_netem 和网络命名空间 |
| Windows x86_64 | WSL2 Ubuntu 内的 Docker Engine / Compose v2，内核须支持 sch_netem；在 WSL 终端执行安装 |

当前算法运行包是 **linux/amd64**。Mac 支持通过 Linux 虚拟机实现，不是原生 macOS / ARM 加密库。Apple Silicon 上不使用“ARM 内核 + 单个 x86 程序翻译”的路径；完整 x86 内核保留 `/proc` 进程身份检查和现有网络命名空间行为。不同主机、虚拟化方式、CPU 和内核下的耗时不应当作同一硬件基线。不能以旧机器的构建/握手记录替代新机器的实际实验。

## 安装

Mac 先安装 Homebrew，再安装依赖：

```bash
brew install lima qemu lima-additional-guestagents uv gh
gh auth login
git clone <你的 GitHub 仓库地址>
cd NGCC-PQC-TLS
bash install.sh --repo <OWNER/REPO> --version <已发布的TAG>
```

Lima 会新建独立的 `ngcc-pqc` 虚拟机（4 CPU、8 GiB 内存、60 GiB 磁盘），安装 Docker 和与 guest 内核匹配的 netem。主机仓库不挂载给实验容器。虚拟机配置在 `deploy/portable/lima.yaml`，首次启动需要联网下载 Ubuntu 镜像和依赖。

Ubuntu / Windows WSL 安装 uv、Docker Engine 和 Compose v2 后，使用同样的 `git clone` 和 `bash install.sh` 命令；先在宿主 Linux 执行 `sudo modprobe sch_netem`。Windows 不使用旧的 `experiment.ps1` 启动这个新实例。如果 WSL 的内核没有 netem，应升级/安装匹配内核模块；安装器不会静默把 delay20 / limited 降级为 local。

也可以直接使用本地运行包：

```bash
bash install.sh --bundle /path/ngcc-portable-linux-amd64.tar.gz
```

### 使用本地运行包安装（无需 GitHub）

将 `ngcc-portable-linux-amd64.tar.gz` 放入任意目录。Mac 安装 Homebrew 后，在该目录打开终端执行：

```bash
brew install lima qemu lima-additional-guestagents uv
mkdir ngcc-runtime
tar -xzf ngcc-portable-linux-amd64.tar.gz -C ngcc-runtime
cd ngcc-runtime/app
bash install.sh --bundle ../../ngcc-portable-linux-amd64.tar.gz
bash experiment-portable.sh login
```

然后打开 `http://127.0.0.1:19528`。上述两个入口脚本随当前版本运行包一起打包，无需再克隆仓库。首次安装仍需联网下载 Linux 镜像、容器基础镜像和 Python / Node 依赖，因此当前运行包不属于完整离线安装镜像。M 系列 Mac 通过 x86_64 Linux 模拟运行，首次构建可能明显较慢。

仅想验证包而不安装：

```bash
uv run --no-project --python 3.12 python -m deploy.portable.bundle extract /path/ngcc-portable-linux-amd64.tar.gz /tmp/ngcc-review
```

页面：`http://127.0.0.1:19528`。首次启动随机生成本机登录密码，使用以下命令读取；请勿将输出提交到 Git：

```bash
bash experiment-portable.sh login
bash experiment-portable.sh status
bash experiment-portable.sh logs
bash experiment-portable.sh stop
bash experiment-portable.sh start
```

安装器默认直接解包并构建容器，不要求 `SHA256SUMS` 文件，也不执行强制 SHA-256 比对。需要主动校验时，可显式指定 `--sha256 HASH`。解包仍检查文件路径、包格式和平台。端口 19528 已被占用时会报告冲突；同时运行多个实例需要配置独立端口并对应调整 Lima 转发。

## 在维护电脑准备 Release

在完成算法构建和验证的 **WSL Ubuntu 24.04 x86_64** 工作区执行。先提交需要交付的代码（包括适配器、注册表、金融设置页面与本部署代码），按项目规定先通过 `just check`；导出器默认拒绝脏工作区。

```bash
just --justfile deploy/portable/Justfile check
just --justfile deploy/portable/Justfile export .runtime/portable/v1.1.0
```

若需要携带预构建前端，先执行 `bash tests/portable/build-frontend.sh`，再运行 `just --justfile deploy/portable/Justfile export-complete <输出目录> "$(cat .runtime/portable/frontend-stage)"`。

产物：

- `ngcc-portable-linux-amd64.tar.gz`：当前源代码、文档、测试、OpenSSL/OQS 与铜锁的原有/原生 NIST 安装前缀、openHiTLS、注册 NGCC 模块、原始构建/验证报告及 native runner。`export-complete` 另含生产前端。
- `SHA256SUMS`：可选的运行包摘要记录，安装不依赖此文件。
- `context/manifest.json`：源提交、源文件摘要、平台、逐文件摘要以及脏工作区标识。

本地审查可以显式传入 `--allow-dirty`：

```bash
just --justfile deploy/portable/Justfile export .runtime/portable/review --allow-dirty
```

这种包可以本地安装，但自动发布工作流会拒绝。不可把缺失或失败的算法自动标记为可用；目标机器继续使用原注册表与验证状态，真正的实验仍由原 worker 执行。

维护者把干净版本的两个产物上传到对应 GitHub Release；本次改造不会自动提交、推送或上传。随后在 GitHub Actions 手动运行 **Portable deployment** 并填写 Release tag。工作流核对包中的提交与 tag 一致，构建容器，运行一次真实实验并检查重启复用，然后发布 `ghcr.io/<owner>/<repo>:<tag>`。私有仓库通过 `gh auth login` 下载 Release。

源码适配代码保留在 Git 中，编译缓存、上游下载包和大型原始构建日志不进入普通 Git 提交。运行包中的第三方模块沿用各自原始许可，不因本仓库的 MIT 许可变为 MIT。

## 数据与兼容性

新实例的数据位于独立 Docker volume `ngcc-portable_experiment-data`，停止容器保留数据。支付、清算、风控分别固定 100 / 1,000 / 2,000 个业务项，对应 1 / 10 / 2,000 次 POST 和 1 条新连接 / 1 条持久连接 / 8 条持久连接。风控固定 8 并发持续发送直至完成，没有 QPS 节流。重复采样重放同一不可变数据集。新固定场景目前仅支持 local，旧实验保留原 local / delay20 / limited 路径。

数据详情分页使用独立的每 IP 每分钟 600 次读取额度，跨数据集 ID 共享该额度；大数据集的 50 / 100 页读取不消耗写接口的通用额度。上传、创建和取消等写接口保留原有限额及权限校验。

Receiver 仅在网关身份校验通过后，使用 Guard 原生路由级设置豁免管理 API 的通用限流和重复的报文攻击特征扫描；其余 Guard 检查保留。报文内容由实验协议精确校验摘要，流量仍受固定 8 连接、逐请求身份、2,000 项周期、请求超时和总预算约束，未认证请求在边界直接拒绝。

新实例首次启动会实际执行三后端纯 PQC 与 OpenSSL/OQS Hybrid 共 12 个固定场景资格周期；通过后才开放工作台。期间会生成本机合成测试数据和真实 TLS 证据，安装等待上限为 15 分钟。代表组合为 ML-DSA-65 / ML-KEM-768，Hybrid 使用 X25519MLKEM768。其他组合保持未验证状态；不导入旧电脑的资格文件冒充新机结果。正常重启会复用与源码和运行时摘要一致的本机资格。新客户端逐握手 CPU 数据缺测，保持 null；旧实验的既有 CPU 追踪仍保留。

风控执行快照为 `financial-execution-3`：保留固定 8 并发和 2,000 个查询，将周期截止上限设为 120 秒，适应完整框架链路中较慢的 openHiTLS 后端。原 60 秒快照按历史配置读取，业务数据摘要保持不变。

首次生成新库只使用当前 ORM 模型；普通启动不运行迁移，不重置账号或数据。源版本不同则拒绝复用旧卷，要求备份并显式处理迁移。不要执行 `docker compose down --volumes` 来更新版本。

当前 provider、runner 和原有完整性检查包含构建时绝对路径，因此容器内部保留原构建 ABI 目录：`/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS` 和 `/home/xurq/...`。它们只是容器内部兼容目录，不要求新电脑存在 Windows 用户 59531 或 Linux 用户 xurq，也不会访问宿主同名目录。旧 WSL environment.lock 作为原产物来源保留，不将其改写成目标机器的验收证明。

原 native runner 会检查整个 native C 源码目录。未编入这些 runner 的 NIST / 构建探针及持久客户端源码保存在运行包 `development-sources/`，镜像将其放在应用根目录的 `development-sources/`；运行目录保留其已记录的 C 源码集合。持久客户端和资格检查读取该补充目录中的相同源码字节，链接随包提供的锁定 libcurl/TLS 静态库与头文件。它们的代码与摘要仍随包保留，不通过修改来源校验或改写算法实现来适配部署。NGCC 模块、Reference provider 及其注册表保持原产物内容。

容器授予 NET_ADMIN / SYS_ADMIN 并关闭该容器的 AppArmor profile，用于现有网络命名空间实验；服务以 UID 1000 运行，受限网络 helper 仍由 root 持有。仅供本地专用实验环境，端口默认只绑定 127.0.0.1。Mac 通过专用 Lima VM 隔离这些能力。

备份应单独保存整个数据卷和本机 `portable/settings.json`、`portable/login.json`，不得把旧机器私钥或数据库放进公开运行包。恢复备份前先停止该实例，使用同一源版本；安装器没有清库、覆盖密钥或导入旧 PID 的行为。

## 检查入口

```bash
just --justfile deploy/portable/Justfile check
docker compose --project-directory <已校验context目录> exec -T --user 1000 experiment /opt/venv/bin/python -m deploy.portable.smoke
```

`smoke` 会在当前部署实例创建合成数据和一轮实验，属于显式验证操作；只应对新建的演示实例执行。原有 TLS 页面、算法实现、执行引擎及后端契约无需为 Mac 修改。

Lima 跨架构依据：[官方说明](https://lima-vm.io/docs/config/multi-arch/)；uv 容器依赖管理依据：[官方文档](https://docs.astral.sh/uv/guides/integration/docker/)。

## 本次改造的实测记录

维护环境：Windows + WSL Ubuntu 24.04 x86_64。以下为首次本地审查包的验证记录；后续交付版本的提交号和工作区状态以包内 manifest 为准，GitHub Release 不会自动发布。

| 验证 | 实际命令 / 结果 |
| --- | --- |
| 部署代码 Lint、格式、单测、Bash 语法 | `just --justfile deploy/portable/Justfile check`；30 项测试通过，Lint / 格式 / 语法通过 |
| 现有网络与选择菜单回归 | `uv run python -m pytest -q tests/benchmark/test_network_commands.py tests/benchmark/test_reference_selection.py tests/benchmark/test_workflow_menus.py`；26 项测试和 7 个子测试通过 |
| 生产前端资源 | `bash tests/portable/build-frontend.sh`；Vite prod 构建成功，使用临时副本与原锁定依赖 |
| Mac 虚拟机配置 | 经官方 SHA256SUMS 校验的 Lima 2.2.1 执行 `limactl validate deploy/portable/lima.yaml`；通过 |
| 从空目录实际运行 | `bash tests/portable/isolation.sh /tmp/ngcc-portable-final-review-03/context`（WSL root、独立挂载/PID/网络命名空间）；baseline / aigis / kem 共 4 个 manifest 通过原 runner 初始化；登录、真实 Dataset API、三个网络预设共确认 300 条报文 |
| 重启 | 正常停止后重启同一隔离实例；settings / login 摘要一致，已有数据集与实验记录可读 |
| 迁移包 | 导出 376 个注册模块；约 101 MiB；整体 SHA-256、解包与内部逐文件摘要校验通过 |

该电脑没有 Docker daemon，也没有实体 Mac。因此尚未完成 Docker 镜像实际构建、Lima 虚拟机实际启动及 Intel / Apple Silicon Mac 硬件验证；上述 Linux 隔离实测不能替代这些验证。新增 GitHub Actions 手动发布流程配置为在镜像构建、真实实验与重启检查通过后才推送镜像。

提交前再次通过了完整 `just check`：后端 735 项测试、49 个子测试通过，1 项跳过；前端类型检查及 106 项测试通过。Lint 无错误，保留 8 条既有前端警告。补齐了 OQS 生成器测试所需的 PyYAML、Jinja2、Tabulate 开发依赖；独立部署检查包含 32 项通过的测试。
