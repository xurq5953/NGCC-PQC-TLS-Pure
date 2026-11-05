# NGCC Reference C 非 ICCS 接入

> **当前策略已扩展（2026-10-23）**：按用户要求接入官方 ICCS 路径并标明，不以官方实现缺陷或运行失败作排除门槛。当前全部 34 项签名、41 项 KEM 均已构建并登记：51 项使用 ICCS，24 项使用此前的非 ICCS 路径。原语诊断为 66 项通过、9 项失败；失败不撤销实验接入。当前事实以 `registry.json`、[全量清单](../../ngcc-pilot/reports/full-reference-inventory.md) 和 [ICCS 适配说明](../../ngcc-pilot/adapters/iccs/README.md) 为准。下文的非 ICCS 排除统计保留为此前阶段记录。

当前清单覆盖[官方目录](https://www.niccs.org.cn/niccs/Round1Additional/pc/list.html)全部 **34 个签名、41 个 KEM**。另外 9 个独立密钥交换协议也已下载，单独列于 `ngcc-pilot/catalogue-key-exchange.json`，不混入 KEM。

84 份官方原始 ZIP 位于 `ngcc-pilot/downloads/`，清单锁定来源 URL、完整 SHA-256 和文件大小。`ngcc-pilot/registry.json` 是 75 项签名/KEM 的当前适配事实来源；`ngcc-pilot/reports/full-reference-inventory.md` 给出逐项结果。其他参数集不会自动获得可用状态。

已通过正常原语功能检查的 22 项：

- 签名 11 项：Aigis-Sig+、BiT、COMPASS-SIG、DARTS、GreatWall、Lynxer、Phoenix、ReSolveD-alpha、Rhyme、SHUTTLE、TRINE。
- KEM 11 项：Aigis-Enc+、FLIT、Lore、MAMBA-Frost、MAMBA-Viper、NEV、NSS-HQC、PolarLAC、QCTM、Scloud+、Weaver。QCTM 公钥为 167987 字节，超过 TLS 字段容量，保留原语结果但不注册为 TLS 可用。

其余 53 项保留在页面目录并给出简短中文原因：47 项没有可选的非 ICCS Reference 路径；BIKE 的 Reference 仅 ICCS；Mithril/Octarine 的非 ICCS 版本依赖优化/汇编；DKEM 缺少官方 SHA3 分支依赖；QIMEN-PIKE 和 SQIsign2D-push12 在官方 Reference 原语检查中触发断言。失败证据保留，不修改算法参数、采样、哈希、编码或拒绝语义，也不关闭断言。

Aigis-Sig+ 与 Aigis-Enc+ 使用原始 Reference I 参数的 `USE_SHA3` 分支，不应用历史 `local-fix1`。已知官方缺陷保存在 `upstream_known_issues` 和各自证据目录，不作为功能适配的排除条件；正常往返检查与安全诊断分别记录，失败的诊断不记为通过。对应桥接属性 `euf_cma` / `ind_cca` 为 false。

**原有 BIKE 优化产物和 7 组合历史验收已不符合 Reference-only 策略。** 入口已禁用该构建和注册；旧报告只作历史记录。当前实验仅研究 TLS，不执行业务消息签名。

## 构建与复现

C 构建及原语运行均在 WSL/Linux 中完成；使用明确的官方 Reference C 源码清单、基线 x86-64 编译参数和系统随机数桥，不使用 AVX2/NEON/算法汇编版本。需要大整数依赖的失败候选也使用 `--disable-assembly` 构建的 GMP。

在项目根目录执行：

```sh
.runtime/tools/just --justfile ngcc-pilot/Justfile catalogue fetch
.runtime/tools/just --justfile ngcc-pilot/Justfile catalogue key-exchange
.runtime/tools/just --justfile ngcc-pilot/Justfile reference-adapters
.runtime/tools/just --justfile ngcc-pilot/Justfile more-reference
.runtime/tools/just --justfile ngcc-pilot/adapters/more_signatures/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/more_signatures/Justfile finalize
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile claims
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile original
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile check
.runtime/tools/just --justfile ngcc-pilot/Justfile collect-reference --write
.runtime/tools/just ngcc status
```

`native/ngcc/manage.py collect()` 已统一调用全量 collector，不再退回各前 10 项。collector 在发布前核对所有通过项的模块 SHA-256；所有 Agent 停止修改模块后再发布注册表。

统一 Reference TLS 环境的入口：

```sh
.runtime/tools/just --justfile native/tls_reference/Justfile build
.runtime/tools/just --justfile native/tls_reference/Justfile provider
.runtime/tools/just --justfile native/tls_reference/Justfile handshake
.runtime/tools/just --justfile native/tls_reference/Justfile application
```

上述独立构建/验证不自动重启业务服务。重建 provider 前应先停止正在使用该前缀的实验服务，避免覆盖进程已加载的动态库。页面能力需以相同注册表与模块哈希对应的实际 TLS 验收为准，原语通过不代表握手通过。

## 中间层与来源

`ngcc-pilot/include/ngcc_adapter.h` 是字节 ABI；每个模块只导出 descriptor getter。适配层负责系统随机数、容量检查、长度和返回值转换、符号隔离及 detached signature 接口，不截断、补齐或额外散列 KEM 共享秘密。变长签名保留真实长度。

官方命名为 Reference 的 SHAKE 分支可能位于 `Additional_Implementation` 下，例如 DARTS 与 FLIT；判定基于实际官方实现及源码清单，不只依赖顶层目录名字。相反，仅包内存在 SHA3 文件不能证明运行路径可用。Rudraksh2 的附加 Cortex-M4 包仍直接调用 ICCS `pseudoXOF`。

登记中的 `claimed_security_bits` 是对应参数的官方声明，来源保存在 `security_claim_evidence`。TLS provider 的 `oqs_level` 按已证实的声明向下映射到 128/192/256 位桶；Lynxer 的 160 位声明映射至最低桶。`nist_level` 留空，避免把工程映射表述为 NIST 对 NGCC 的认证。

TLS 私用码点：KEM 为 `0xFE60 + 官网序号`，签名为 `0xFE80 + 官网序号`；二者是不同注册命名空间。OID 由稳定 UUIDv5 派生，不是正式分配值。超过 TLS 内部长度字段的配置不启用，不引入私有分片协议。

## 证据与扩展

- `full-catalogue.json`、`catalogue-key-exchange.json`：84 份原包来源及摘要。
- `reports/full-reference-inventory.json/.md`：全 75 项状态与简短原因。
- `reports/full-reference-assessment.json`、`reports/reference-audit.json`：源码调用路径及失败详情。
- `adapters/full_reference/`、`adapters/more_signatures/`：可复现构建、ABI 包装和原语证据。
- `reports/key-exchange-inventory.json`：9 个独立协议的会话接口审查；部分存在 SHAKE/SHA3 Reference 代码，但当前签名/KEM ABI 没有实现这些独立协议的 TLS 绑定，未把它们判定为算法缺陷。

新增算法沿用 `ngcc-pilot/agent-harness/algorithm-task-template.md`。每个 Agent 独占 adapter 目录，集成者串行合并结果并固定哈希，然后由统一 TLS 验收接力。历史 pilot 的算法修复补丁和优化构建不得重新进入当前路径。
