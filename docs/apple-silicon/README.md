# Apple Silicon 原生迁移与测试清单

目标为 **macOS ARM64 直接运行**：Apple Clang、Mach-O 动态库、原生 Python/Node 和 PF/dummynet。算法与 TLS 不经过 Docker、Linux 虚拟机或 Rosetta。当前交付阶段为源码迁移和静态检查；本次未执行单元测试、算法测试、TLS 握手、业务实验、浏览器测试，也没有 Apple 硬件上的编译或运行通过记录。

## 迁移范围

- 原生 C 基础适配器、NGCC 基础及参数构建入口、NIST 参考模块、OpenSSL/OQS、铜锁、openHiTLS 的构建与加载路径。
- Clang 的 ARM64 标志、Mach-O 导出符号、`.dylib` 依赖、macOS 系统随机源、RNG 故障注入和 dyld 握手计量注入。项目插件可以继续使用 `.so` 文件名，其文件内容必须是 ARM64 Mach-O。
- `/proc` 进程识别迁移到 macOS 进程 API，保留 PID、进程组、启动时间、UID、命令摘要和受控子进程清理。
- 原来的 `local / delay20 / limited` 网络实验增加 macOS PF/dummynet 实现。双向分别配置 0ms、20ms、50ms/10Mbit/s/1% 丢包；Mac 使用内核支持的 100 包队列，Linux 保留 1000 包队列，保存实际内核配置与规则原文。
- 本机运行目录、独立源码锁和构建证明、服务启动与现有 CPU/API/浏览器验收脚本的平台路径。

注册表包含 75 条 NGCC 基础记录、376 条 NGCC 参数记录和 23 条 NIST 参数记录；不同注册表有默认参数与别名关系，不能直接相加作为独立算法数。原先存在的算法缺陷、TLS 字段大小限制和不可用状态继续保留。

逐记录及逐文件清单在 [test-inventory.json](test-inventory.json)：81 个 Python 测试文件、588 个静态声明的测试函数、6 个原生 C 测试文件、23 个前端测试文件、11 个浏览器脚本。函数数不包含 pytest 参数化展开，不能当作实际通过用例数。所有项目初始状态均为 `pending_on_mac`。

## 在新的 Mac 上准备

使用独立的新 Git checkout，路径尽量不含空格。不要从 Windows/WSL 复制 `.runtime/`、`ngcc-pilot/**/build/`、虚拟环境、数据库、私钥或旧 PID/socket 文件。注册表中的旧状态仅是待复验要求，构建结束会核对原先可用记录是否都有当前 Mac 的原生模块。

```bash
xcode-select --install
brew install uv just cmake ninja coreutils sevenzip autoconf automake libtool pkgconf redis node@24 pnpm
export PATH="/opt/homebrew/opt/node@24/bin:/opt/homebrew/opt/coreutils/libexec/gnubin:$PATH"
cd /你的项目目录/NGCC-PQC-TLS
uv sync --frozen
just install frontend
just --justfile scripts/macos/Justfile plan
just --justfile scripts/macos/Justfile prepare
just --justfile scripts/macos/Justfile build
```

`uname -m` 与 `uv run python -c 'import platform; print(platform.machine())'` 应输出 `arm64`。构建入口拒绝 x86 Python/Rosetta；本机二进制与算法模块另检查 Mach-O ARM64 标识。`build` 在目标机器会调用原有适配器的 ABI/原语自检，可能较耗时；这一步本次没有执行。

原始 `.plan/environment.lock.json` 保留为源码来源记录。新机器使用 `.runtime/macos/environment.lock.json` 和 `.runtime/macos/repo_binding.local.json`，重新记录本机产物摘要；不会把旧 WSL 产物摘要改写成本机证明。私有实例数据位于 `~/.ngcc-pqfin/75254d37-pure/`，短路径用于满足 macOS Unix socket 长度上限；原生构建缓存位于 `~/Library/Caches/ngcc-pqfin/<项目 UUID>/`。

如果构建或上游自检失败，保留失败日志并停止进入验收；不要把失败条目改成 pass。`.runtime/macos/inventory-coverage.json` 会列出没有覆盖的原可用算法记录，完整覆盖失败时构建入口返回非零。

## 自动验收入口

完成本机原生构建后执行：

```bash
just --justfile scripts/macos/Justfile verify
```

该入口执行五个原生 C 测试程序的普通/ASan 构建、P03 原生集成门禁（含 RNG 失败不发布部分结果）、两个 OpenSSL 兼容后端及 openHiTLS 的资格验证、三后端算法矩阵、现有 Python 测试，以及前端类型检查、单测和构建。逐命令退出状态写入 `.runtime/macos/test-results.json`。它不会自动运行下表中需要启动应用、root 网络助手或人工交互的项目。

| 编号 | 待测项目 | 执行方式与通过条件 |
| --- | --- | --- |
| M01 | 本机架构与依赖 | `uname -m`、Python/Node 架构均为 ARM64；`file`/`otool -L` 显示 Mach-O ARM64 和项目私有 TLS 库；没有 x86 回退 |
| M02 | 原生基础 C 测试 | `verify` 中的 parser、OpenSSL、liboqs、Aigis、KEM 程序均退出 0，报告没有 skipped；RNG 故障注入仍失败即拒绝产物 |
| M03 | 原生 ASan/UBSan | `verify` 包含 `native-asan/` 中相同五个测试程序和 P03 集成门禁；没有 sanitizer 报错，批处理中 RNG 失败后不发布部分签名。Apple 路径关闭不支持的 LeakSanitizer，保留 ASan/UBSan |
| M04 | NGCC 全目录 | 对照 `test-inventory.json` 的 75 条记录和 376 条参数记录；原先可用的每条记录重新构建并取得自己的描述符/原语结果，不能仅检查代表算法 |
| M05 | NIST 全参数 | ML-KEM、ML-DSA、SLH-DSA、Falcon、HQC 共 23 条记录全部复验；模块导出仅允许对应 getter，参考模块没有其他密码库回退 |
| M06 | TLS 三后端 | `verify` 的三个后端验证和 `tests.benchmark.tls_backend_matrix`；核对本机 provider、版本、参数和共享模块摘要；纯 PQC 与已有 hybrid 组合分别测试 |
| M07 | Python/前端自动测试 | `verify` 中所有命令退出 0；实际用例数与 skip 原因单独记录，不能把未运行条目计为通过 |
| M08 | CPU 独立 PoC | `uv run python -m tests.benchmark.crypto_cpu_poc`；NIST、NGCC 两组真实握手取得五项 CPU，错误组、握手失败及超时不产生有效样本 |
| M09 | 网络与 CPU 同时采集 | 启动下述网络助手后，`uv run python -m tests.benchmark.crypto_cpu_namespaces`；同一测试入口在 Mac 使用 dummynet，三种网络均有完整 trace 和两条内核 pipe |
| M10 | 固定业务周期 | `uv run python -m tests.benchmark.fixed_workload_live --backend all`，另跑 `--backend oqs-reference --mode hybrid`；支付 100 项/1 请求，清算 1000 项/10 请求，风控 2000 项/2000 请求且固定 8 连接，确认计数与连接复用正确 |
| M11 | 真实 API 全链路 | 应用启动后 `uv run python -m tests.benchmark.run_cpu_live`；三后端、纯 PQC/hybrid、所有既有网络采集口径和 CSV/JSON 传播正常 |
| M12 | 网络实际效果 | 保存 `pfctl -a com.apple/ngcc-pqc-$(id -u) -v -s dummynet` 与指定 `dnctl pipe show <ID>` 输出；确认实际数据包计数增加、两方向延迟和带宽生效、丢包不是应用层随机失败 |
| M13 | 指标及统计 | 按下方指标表逐项核对原始样本、P50/P95、图表和导出；不能用 0 替换缺失数据 |
| M14 | 取消、重启与恢复 | 分别在准备、TLS 超时、受限网络及业务周期中取消；子进程退出、记录保留、没有部分重放；正常关闭网络助手后项目 anchor/pipe 清理，其他 PF 规则保持 |
| M15 | 浏览器 | 安装原生 Chromium 后执行下述浏览器脚本；图表、完整证据、导出、状态切换、桌面和窄屏均正常，无控制台错误 |

## 原生网络助手

在独立终端执行，保持运行：

```bash
just --justfile scripts/macos/Justfile network
```

该命令在这台 Mac 上显式使用 sudo，前台 broker 仅接受当前用户发来的固定网络操作。它使用项目专属 PF anchor `com.apple/ngcc-pqc-<UID>`、动态分配的两条 pipe 和当前实验的 TLS 端口。正常 Ctrl+C 只清理所持有的资源，并释放自己的 PF enable token。它不会载入/覆盖主 PF 配置，也不会 flush 全部 PF/dummynet 状态。

已生效的主规则必须含 `dummynet-anchor "com.apple/*"`，且 PF 不能跳过 lo0。缺少条件时入口报错，需要在目标 Mac 上人工核对系统 PF 配置；不要通过全局 flush 或重载防火墙绕过错误。异常强杀 broker 后应先检查残留规则/pipe，再处理其 socket，不能盲目删记录后重跑。

Mac 网络记录使用 `dummynet-loopback-v1`；Linux 仍使用 `namespaces-v1`。Mac 保存 lo0 的真实 MTU 和 100 槽队列，不修改整个主机的 loopback MTU，不声称与 Linux 的 1500 MTU / 1000 槽拓扑等价。Apple 的 dnctl 和 XNU 对包队列有 100 槽限制，不能直接传入 1000。比较同一 Mac 上同一拓扑内的配置；跨操作系统的性能结果应分组展示。

## 启动本机应用

```bash
just --justfile scripts/macos/Justfile init
just --justfile scripts/macos/Justfile serve
```

访问 `http://127.0.0.1:19538`。首次 serve 启动本机 Redis，使用 ORM 创建全新的独立数据库。通用传输验证可在工作台发起。已有数据库不会被删除、降级或覆盖；登录信息保存在上述私有数据目录的 `portable/login.json`，不要提交或发送该文件。

本机运行沿用现有应用、worker 和资格检查。日常业务仍沿用当前工作台的模式限制：新固定业务场景只支持 local；三网络模式用于既有阶段实验。新增 macOS 网络实现没有把原先受限的工作台模式擅自扩展为新的产品能力。

## 指标核对表

| 指标组 | 待核对字段与条件 |
| --- | --- |
| 算法原语 | KeyGen、Sign、Verify、Encaps、Decaps 的计时/长度/正确性，以及原来支持的批量签名、验签与 KEM 回环 |
| 网络壁钟 | `dns_observed_ms`、`tcp_connect_observed_ms`、`tls_phase_observed_ms`、`post_tls_exchange_ms`、`request_total_ms`、`online_elapsed_ms` |
| 握手 CPU | `kem_keygen_cpu_ns`、`kem_encaps_cpu_ns`、`kem_decaps_cpu_ns`、`tls_certverify_sign_cpu_ns`、`tls_certverify_verify_cpu_ns`；clock 仍是 `CLOCK_THREAD_CPUTIME_ID`，不能换成壁钟 |
| hybrid CPU | `hybrid_keygen_cpu_ns`、`hybrid_encaps_cpu_ns`、`hybrid_decaps_cpu_ns` 为组合运算 CPU，不能冒充纯 PQC 子操作 |
| 统计 | 原始 ns 字符串、count、P50/P95、小样本标志、成功率及其分母；不同分位的阶段值不能相加冒充总分位 |
| 业务 | 已确认/未知项数、请求成功/失败/超时/未开始数、业务确认吞吐、请求速率、有效请求速率、有效字节数 |
| 连接 | 初始连接数、重连数、connection ID、每连接请求数、风控固定 8 连接与无自动重放 |
| TLS 证据 | TLS 1.3、组、签名方案、cipher、CA/主机名、证书摘要、会话复用及 early data 状态、trace 身份关联 |
| 展示与导出 | CPU/网络柱状图、阶段图、CDF/热力图、明细、JSON/CSV 和缺失原因一致 |

新固定周期原本没有逐握手 CPU 和可比较的旧 curl 分阶段指标，仍保留 null 与缺失原因；旧数据也不会补造 CPU。复验这些缺失语义本身也是验收项。

浏览器环境与常用入口：

```bash
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.runtime/macos/browsers"
pnpm --dir web exec playwright install chromium
node tests/financial-business/fixed-browser.mjs
node tests/benchmark/cpu-live-browser.mjs  # 先完成 M11
```

其余脚本逐项见 `test-inventory.json`。历史 F01/F02、P01–P10 的 WSL 安装/namespace 环境门禁仍用于其原平台；其中依赖旧页面或历史实例的检查不代表新的 Mac 本机验收，Mac 应按上表验证对应业务行为。不要将这些历史门禁的 PASS 文件作为本机结果。

## 当前静态检查记录

开发环境为 Windows + WSL x86_64。已执行的检查：151 个 Python 文件的 AST 解析、修改文件的 Ruff 名称/语法检查、新增迁移代码完整 Ruff/格式检查、项目 `just typecheck backend` 及新增模块的 Darwin 类型检查（均为 0 errors / 0 warnings）、Bash/JavaScript 语法检查，以及 WSL 中 13 个 C 翻译单元的 `-fsyntax-only`。这些检查不生成或运行 C 测试程序，不验证 Apple SDK、dyld 拦截效果或 PF 内核行为。

检查摘要另存于 [static-checks.json](static-checks.json)。目标平台所有运行项仍待测。将失败日志与 `.runtime/macos/build-results.json`、`inventory-coverage.json`、`test-results.json`、各后端新生成的报告一起保存，可继续定位具体构建或指标缺口。

实现依据：[Apple dyld interpose 定义](https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/dyld-interposing.h)、[Apple dnctl 手册及双向 pipe 示例](https://github.com/apple-oss-distributions/network_cmds/blob/main/dnctl/dnctl.8)、[Apple dnctl 输出格式和队列校验](https://github.com/apple-oss-distributions/network_cmds/blob/main/dnctl/dnctl.c)、[XNU 队列上限](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/netinet/ip_dummynet.c)。
