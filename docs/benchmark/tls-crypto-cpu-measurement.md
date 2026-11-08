# TLS 握手内密码 CPU 计量

最初实现基线：`03445ce9fd5668542188ec34515dfb6059e5d42f`；默认实验链路修复基线：`6dd10f1`。验收日期：2026-11-08。

## 计量范围与调用路径

`benchmark/engine.py → benchmark/transport.py → 私有 curl / Nginx → 私有 libssl / libcrypto → 当前 backend 指定的 native 或共享模块实现`。
实验网关启动时用所选 backend 的头文件与 ABI 构建 `stage-timing.so`，仅对该实验私有进程使用 `LD_PRELOAD`。不替换算法实现，不修改系统 TLS 安装。当前默认后端可能根据本地策略使用 OpenSSL 原生 NIST 实现；必须以 trace 中的 `implementations` 与 profile 元数据为准，不能统称为 Reference C。

默认实验路径已接通：已安装的 `network-lab-3` helper 本身会在降权后给服务端、客户端加载组内 `stage-timing.so`；原有 `transport.py` 主动跳过 namespace 采集的条件已移除，未修改 setuid launcher、内核模块或 helper。新 `NGCC_CPU1` trace 与已有 `NGCC_STAGE1` trace 并存。后者是 `CLOCK_MONOTONIC` 壁钟计时，仍保留在 `curl.operations_ns`，不能转成新的 CPU 指标。

| 指标 | 角色 | 测量入口 |
| --- | --- | --- |
| `kem_keygen_cpu_ns` | client | 握手临时密钥的 `EVP_PKEY_keygen` / `CRYPT_EAL_PkeyGen` |
| `kem_encaps_cpu_ns` | server | `EVP_PKEY_encapsulate` / `CRYPT_EAL_PkeyEncaps` |
| `kem_decaps_cpu_ns` | client | `EVP_PKEY_decapsulate` / `CRYPT_EAL_PkeyDecaps` |
| `tls_certverify_sign_cpu_ns` | server | `EVP_DigestSign` / `CRYPT_EAL_PkeySign`，且输入符合服务端 CertificateVerify 域 |
| `tls_certverify_verify_cpu_ns` | client | `EVP_DigestVerify` / `CRYPT_EAL_PkeyVerify`，且输入符合相同域 |

CPU 时钟为 `CLOCK_THREAD_CPUTIME_ID`，OpenSSL/Tongsuo 使用 `evp_operation_boundary`，openHiTLS 使用 `eal_operation_boundary`：包含相应算法接口和 provider 调度开销，不声称是去除接口开销后的底层数学内核耗时。计时覆盖实际 TLS 调用，不用 curl 时间差、离线算法 microbenchmark 或业务消息签名替代。

CertificateVerify 通过 64 个空格、`TLS 1.3, server CertificateVerify`（含结尾 NUL）与 transcript hash 输入识别；证书链验签和证书长期密钥生成不进入这两项签名 CPU 指标。输出长度查询不计数，嵌套 EVP 调用只计最外层。

## 双端连接关联

每次进入 `SSL_connect` / `SSL_accept` / `SSL_do_handshake` 使用栈上独立计时对象，由线程局部指针限定有效范围；返回后清空指针。非阻塞握手的多次进入各自产生增量记录，以同一个 32 字节 ClientHello random（十六进制 64 字符）关联双端。已完成握手的后续调用不会重新记一次完成事件。

客户端是单次请求的独立 curl 进程，现有 transport 继续要求 `num_connects == 1`、注册的组参数及可信 HTTP 确认证据。采集器要求客户端只有一个连接身份、两端各且仅一个完成标记、角色正确、CPU 时钟无错误；使用准确身份匹配，不使用时间邻近或跨连接全局累加器。

经确认的观测携带 group / case / repeat / request 身份、握手 trace ID、backend、算法与实现元数据。统计前再次逐字段核对 sample 身份。重试必须使用新进程、新连接和新 request；失败、超时和业务确认失败的 sample 即使有部分 trace 也不进入 CPU 分位数。

服务器日志只读取尾部 256 KiB；日志轮转、截断或无法读取导致缺失，不进行猜测匹配。每项必须恰好观测到一次成功运算。HelloRetryRequest 等造成多次候选操作时，该项标为 `multiple_operations_not_isolated`，不把多次操作误标为一次 KEM。

## 数据与统计

每轮新增 `tls_crypto_cpu`，schema 为 `tls-crypto-cpu-v1`。五项 CPU ns 使用十进制字符串，缺失是 `null` 加 `missing_reasons`；缺失不填 0。完整元数据及原始 ns 可在原有“详细数据 → 完整证据”中查看，详情布局没有重排。

`results.summarize` 只纳入成功、trace 已验真、scope/clock 正确、身份一致且操作计数为 1 的观测。每项独立计算 nearest-rank `count / p50 / p95 / small_sample`，ns 分位数保留字符串。网络分位数继续来自各自 curl 原始样本；不再使用“总耗时位于该分位的同一轮”冒充每个操作自身的 P50/P95，也不相加为总 P50。

CSV 增加五项纯 PQC / 签名 `*_cpu_ns`、三项 hybrid 组合 CPU、各自 reason 和采集 source / clock / scope / kem scope / trace status / trace ID；JSON 保留完整对象。旧实验的 CPU 指标为空，reason 为 `historical_not_collected`，旧网络、导出和逐轮详情仍可使用。已有 `tls_*_ns` 列保持原有壁钟语义。

## 已验证与限制

2026-11-08 在 WSL 的独立本地 Nginx 端口验证了两组真实 TLS：

- NIST：`auth-nist-mldsa44 / ke-nist-mlkem512`，本机配置为 OpenSSL native 实现。
- NGCC：`auth-ngcc-aigis-sig-plus-i-sha3 / ke-ngcc-aigis-enc-plus-i-sha3`，本机配置为 shared-module 实现。

每组 4 个并发 curl 连接，加 1 个握手失败之后的新连接重试，共 10 个成功连接均取得五项独立 CPU 指标，trace ID 无重复。额外验证了错误组协商失败以及接受 TCP 后不完成 TLS 的真实超时；都没有生成有效 CPU 样本。PoC 不调用业务 API，不创建真实实验记录；统计与 API 传播另由隔离单测覆盖。

空计时括号的 C 校准使用同一 WSL `CLOCK_THREAD_CPUTIME_ID`，10,000 次观测 P50/P95 均为 100 ns。本结果只适用于当前运行环境；不进行逐次扣除，不把计时器分辨率当作算法本身精度。校准源码与重跑命令随测试提供。

| 场景 | 当前行为 |
| --- | --- |
| OpenSSL/OQS，纯 PQC | 本机与 namespace 均采集五项 CPU；NIST/NGCC 已实测 |
| Tongsuo | 本机实际 TLS EVP 入口采集五项 CPU |
| hybrid KEM | 三项 `hybrid_*_cpu_ns` 记录 PQC + 经典的组合 CPU，页面明确显示混合口径；纯 `kem_*` 仍为空以避免误标 |
| openHiTLS | 本机实际 TLS EAL 入口采集五项 CPU；CertificateVerify 与链验签分离 |
| namespace / netem helper 路径 | 本地、每方向 20ms、50ms/10Mbit/1% 丢包三种网络均已验证 CPU trace |
| 显式 SSL async 模式、握手中创建工作线程 | `async_execution_not_supported`，不计入 CPU 统计 |
| provider 内部使用预先创建的线程池 | 当前无法检测或归集，未验证这种实现；当前证据只覆盖上述同步 native/shared-module 实现 |
| 缺少编译器/头文件、静态绑定或后端不暴露相应 EVP 入口 | `not_instrumented` / `operation_not_observed`，不影响 TLS 成功或业务确认 |

仍不声称覆盖：hybrid 内部纯 PQC 子操作细分、所有参数组合穷举，以及 provider 预先创建的后台线程池。当前 hybrid 绘制和导出组合 CPU，不会再因纯 PQC 子操作尚未隔离而让整个 KEM 图为空。OpenSSL 原生 hybrid 的内部 EVP 调用在本构建中为库内直接绑定，不能用外层 interposition 冒充独立 PQC 计时。

## 复现

在仓库根目录的 WSL 环境运行，使用现有 `.runtime/tools` 工具链：

```sh
just --justfile tests/benchmark/Justfile results-cpu-format
just --justfile tests/benchmark/Justfile results-check
just --justfile tests/benchmark/Justfile results-cpu-poc
just --justfile tests/benchmark/Justfile results-cpu-runtime-check
just --justfile tests/benchmark/Justfile results-cpu-namespaces
just --justfile tests/benchmark/Justfile results-backend-check
just --justfile tests/benchmark/Justfile ui-check
PQC_UI_TLS_RESULTS_ONLY=1 just --justfile tests/benchmark/Justfile ui-review
PQC_UI_TLS_RESULTS_ONLY=1 PQC_UI_BASELINE=1 just --justfile tests/benchmark/Justfile ui-review
```

CPU 证据输出 `.runtime/results-cpu-poc/result.json`；完整长页对照在 `.runtime/results-review-before/` 与 `.runtime/results-review-after/`，各含三标签的 1440、768、375px 截图。浏览器同时覆盖 1366、1024px，测试数据均为隔离合成数据，不能作为 TLS 实测报告。独立测试不需要迁移或修改权限种子。本次经用户确认，已通过现有 main 生命周期更新前端并安全重启 API/worker，然后使用真实 API 创建新的合成测试实验验证完整流程。

首次交付的证据快照保存于 `docs/benchmark/results-stage-columns/`，当前真实运行服务证据在 `docs/benchmark/cpu-runtime/`。全量后端门禁原始 venv 缺少 NGCC 测试使用的 PyYAML；`results-backend-check` 在 WSL 开发测试 venv 补齐仓库已有 NGCC recipe 的四项固定工具依赖，然后运行原有 `just check backend`；依赖清单不变，不升级已有应用依赖。

## 实际实验链路验收

运行服务更新后，用 `just --justfile tests/benchmark/Justfile results-cpu-live` 创建全新合成数据实验，只读取这些新测试组：真实 API → 已注册 worker → TLS 网关 → 双端 CPU → 持久化样本 → case/group 独立分位数 → CSV/JSON。随后用 `results-cpu-live-browser` 登录实际发布页面验证五项 CPU 数值与柱图。

运行证据：`.runtime/results-cpu-live.json`、`.runtime/results-cpu-live-browser/`；归档说明见 [实际采集验收](cpu-runtime/README.md)。历史实验不做追填，需要重新运行才会有真实 CPU 样本。
