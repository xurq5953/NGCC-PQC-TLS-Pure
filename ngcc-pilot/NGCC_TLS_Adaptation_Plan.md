# NGCC 多算法接入 NGCC-PQC-TLS：首批适配结果与实施方案

> 最新阶段已完成全部 75 项签名/KEM 的 Reference C 接口适配，其中 51 项使用官方 ICCS 路径并标注。
> 当前策略允许已构建算法进行实验接入，保留官方实现及失败诊断；此前关于 ICCS 排除和运行失败禁用的策略已被用户新要求取代。
> 当前构建与证据入口见 `adapters/iccs/README.md`、`registry.json` 与 `reports/adaptation-audit.json`。

> 后续实施已扩展为官网全部 34 项签名、41 项 KEM。当前入口为
> [`native/ngcc/README.md`](../native/ngcc/README.md)、`registry.json` 与
> `reports/reference-tls-integration.md`。下文保留为历史五算法方案。
> 两个 Aigis 现使用原始 Reference C / SHA3 实现完成接口适配，已知官方缺陷仅记录，
> 不据此排除，不使用历史 local-fix1；当前构建见 `adapters/aigis_reference_sig/` 与 `adapters/aigis_reference_kem/`。

日期：2026-10-22  
目标仓库：<https://github.com/xurq5953/NGCC-PQC-TLS>  
检查提交：`a75ee9dca830dfbfebb43af3b0a721ea4e6db493`（`master`）

## 1. 结论与本次交付范围

推荐采用 **NGCC 官方源码 → 独立构建适配器与统一 C ABI → 项目私有 liboqs 扩展 → 现有 oqs-provider → OpenSSL 3.5.9 → 现有 curl/Nginx TLS 链路**。同时让 native 原语测试调用同一份适配器，实现算法源码、构建参数、实现修复和运行身份的一致。

这个项目已经具备真实 TLS 基础，本轮应复用它。逐算法的工作主要是构建和原语接口适配；TLS 握手、证书、密钥编码等公共工作集中在一次 provider 集成中完成。后续新增算法由 Agent 处理自己的源码和适配目录，公共注册代码由集成 Agent 串行生成。

本次按“合计五个算法”选取 **两个签名 + 三个 KEM**。已经完成：

1. 从用户指定的 NGCC 官方目录取得五份原始 ZIP，保存下载地址、字节数和 SHA-256。
2. 每个算法选择一个 Reference 参数集，编译成隐藏内部符号的进程内共享库。
3. 实现统一的容量、长度、错误码、随机数与 detached signature 接口。
4. 完成五个适配器的原语功能验证；统一 harness 的 104 项检查通过。
5. 对实际发现的 Aigis 实现问题提供独立补丁，并完成针对这些问题的 AddressSanitizer 检查。
6. 提供可运行 harness、Agent 任务模板、目标仓库改造清单和真实 TLS 验收任务。

**尚未完成：liboqs/oqs-provider 的 NGCC 注册、EVP 联调、证书接入、五算法真实 TLS 握手，以及向目标仓库提交或推送。** 本次所有 NGCC TLS 注册建议均为 disabled，`evp_status` 和 `tls_status` 明确为 `not_run`。原语往返成功不是 TLS 接入成功，也不是完整的算法安全评估。

## 2. 首批算法与实际接口尺寸

以下数字来自下载源码的宏定义和实际共享库 descriptor，单位全部是字节。Aigis 使用本地明确标识的实现修复；原始 ZIP 和 upstream 源树保持不变。

| 算法 | 首批参数 / 分支 | 公钥 | 私钥 | 签名 / 密文 | 共享秘密 | 原语结果 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Aigis-Sig+ | I，Reference，SHA3，local-fix1 | 928 | 2800 | 签名最大 2015，实际变长 | — | 通过 |
| TRINE | TRINE-128-balanced，Reference，SHAKE256 | 16004 | 32 | 签名 3156 | — | 通过 |
| Aigis-Enc+ | I，Reference，SHA3，local-fix1 | 656 | 1456 | 密文 896 | 16 | 通过 |
| NEV | NEV-C1，`PARAMS=10`，Reference，SHA3 | 615 | 1246 | 密文 615 | 16 | 通过 |
| NSS-HQC | HQC-128，Reference，原始 SHAKE/SHA3 | 3713 | 3777 | 密文 5185 | 32 | 通过 |

选择理由：Aigis 与现有工作接近，能验证已有签名接入经验的复用；TRINE 提供较大公钥与 attached API 的适配样例；NEV 验证不同函数参数顺序和 16 字节共享秘密；NSS-HQC 验证另一类 KEM 代码组织、全局状态与解封装失败语义。算法选择服务于工程接口覆盖，不能理解为安全排名。

首批只实现上述五个**精确参数配置**。官网下载包里还包含其他参数集及优化实现，但不能因为已经下载就标为已适配。后续扩展时，每个参数集独立记录尺寸、哈希实例、实现版本和验收状态。

### 2.1 哈希后端必须进入算法身份

Aigis-Sig+、Aigis-Enc+、NEV 和 TRINE 的提交包区分正常运行/测速的 SHA3 路线与 ICCS 测试路线。本轮沿用官方正常运行配置；没有将测试用 pseudoXOF 或确定性 KAT RNG 接入运行模块。NSS-HQC 保留其 core 内部 SHAKE256、SHA3-512。

因此，“SHA3 版本功能通过”不能写成“ICCS KAT 已通过”，也不能把不同哈希分支放在同一个协议名称下静默切换。`pilot.json`、具体适配器 README 和构建记录均注明所选分支。若后续需要 SM3 实例，应使用对应规范和受核验的实现单独建立身份与验证向量。

### 2.2 变长签名与短共享秘密

**Aigis-Sig+ I 的 2015 是上限，不是固定长度。** 签名接口必须返回实际长度；liboqs 的 `length_signature` 可以存上限，但 provider 和 TLS 必须传输真实 `siglen`，不得补零成固定长度。

**Aigis-Enc+ I 和 NEV-C1 的共享秘密都是 16 字节。** 现有项目把 KEM 共享秘密检查为 32 字节，必须改为 descriptor 驱动。不要为了匹配旧接口补零、截断或额外散列。TLS key schedule 接收算法实际输出即可。

## 3. 下载源码中已确认的问题与处理

这些发现仅针对本次锁定 SHA-256 的官方提交包，不代表其他仓库或作者最新版本仍有相同问题。

### Aigis-Sig+

`PARAM_C <= 64` 分支在使用一个挑战符号后执行 `signs = 0`，导致后续符号位没有按规范依次使用。构建副本将其改为 `signs >>= 1`。该修复会改变实际挑战和签名输出，不能伪装成只修改 Makefile。

另一个已由 AddressSanitizer 触发的问题位于 `polyvecl_uniform_gamma1`：循环内已处理全部 L 个多项式，循环后又使用 `i == L` 调用一次 `polyz_unpack`，造成数组尾部越界。补丁删除这次多余调用，不改变有效 L 项的计算。还修复了验签失败路径中的分配释放问题；适配器在调用原始解包前检查压缩 hint 的计数，避免畸形输入越过范围。

### Aigis-Enc+

本次 `kem.c` 的三处问题与规范及执行证据一致：

- H2 派生两段输出，确定性封装 helper 的 `kr` 缓冲区只分配了一段。
- 解封装失败路径从 `sk - SEED_BYTES` 取回退种子，读取到私钥缓冲区之前。
- 回退秘密写入局部 `buf`，没有替换真正返回的 `ss`。

补丁分别扩大缓冲区到 `2 * SEED_BYTES`、从私钥末尾读取回退种子，并把条件复制目标改为 `ss`。对 I 参数集，坏密文回退与独立计算的 `SHAKE128(sk_tail || ciphertext, 16)` 一致。没有改动算法参数。

两个 Aigis 模块标为“官方 ZIP + local-fix1”，补丁文件、补丁哈希、修改前后源码哈希及修复依据均保留。**它们不是官方 v1.0.1 发布版，也不宣称已通过原始官方 KAT。**

### TRINE

原始 Makefile 源对象列表残留 `meds.o`，而提交源码使用 `trine.c`。适配构建采用官方 CMake 的明确源文件列表。原 `crypto_sign` 输出 `signature || message`，适配器返回 detached signature，并调用原有 detached 验签接口。保留原实现的可变时间计算，没有添加常量时间声明。

### NEV 与 NSS-HQC

NEV-C1 目录默认对应 `PARAMS=10`，不能根据目录名把它改成 1。其坏密文返回 `-1`；适配器保留该失败语义。

NSS-HQC 的原 README 对 `k1=16` 与 `kappa=256` 的消息长度解释留有待算法组确认的说明。本轮不擅自替作者修改参数。其解封装在生成 rejection secret 的同时返回 `-1`，所以 provider 仍必须报告失败。原代码存在全局表初始化，适配器先用互斥锁保护，不能将此版本宣传为并发优化实现。

## 4. 目标项目的真实现状

检查依据是指定提交的源码，不是对目标部署现场的重新运行。

| 组件 | 仓库锁定版本 |
| --- | --- |
| OpenSSL | 3.5.9 |
| liboqs | 0.16.0 |
| oqs-provider | 0.11.0 |
| curl | 8.14.0 |
| Nginx | 1.28.3 |

项目已经让 curl 和 Nginx 共享私有 TLS 工具链。当前四种 TLS 组合由 ECDSA / ML-DSA-65 认证与 X25519 / X25519MLKEM768 密钥交换构成。新 benchmark 路径是 `bench-1`，与付款数据展示已分离。

现有业务层 `aigis-sig / mode2-sm3 / pqmagic-ref` 是 PQMagic Aigis-Sig，尺寸为 pk1312 / sk3376 / sig2445。它没有作为 NGCC Aigis-Sig+ 注册到 TLS，不能直接改显示名称后沿用。

当前真实前端入口是 `web/src/features/benchmark/AlgorithmPicker.vue`，它已经按 API 返回数据展示选项。旧 `web/src/views/pqc/payment/modules/experiment-settings.vue` 使用 legacy store，不是这轮主要修改目标。

## 5. 中间适配层的职责

```mermaid
flowchart TB
    A["NGCC 官方提交包"] --> B["构建适配与统一 C ABI"]
    B --> C["现有 native 原语测试"]
    B --> D["项目私有 liboqs 扩展"]
    D --> E["现有 oqs-provider"]
    E --> F["OpenSSL 3.5.9"]
    F --> G["curl 与 Nginx 的 TLS 握手"]
    G --> H["现有实验引擎与结果展示"]
    C --> H
```

### 5.1 第一层：构建和原语 ABI

统一头文件为 `include/ngcc_adapter.h`。每个共享库只导出一个独有的 descriptor getter，其余上游符号隐藏，避免 `randombytes`、`crypto_sign_*`、`poly_*`、`fips202` 等同名函数互相覆盖。

descriptor 包括算法、参数集、实现身份、公私钥字节数、签名最大长度、密文和共享秘密长度，以及 KeyGen / Sign / Verify / Encaps / Decaps 函数指针。函数使用 `size_t` 表示字节长度，明确区分输出容量与实际输出长度。缓冲区归调用方所有，不跨 ABI 释放内存。

调用形式如下；完整声明在头文件中：

```c
int keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap);
int sign(uint8_t *sig, size_t sig_cap, size_t *sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *sk, size_t sk_len);
int verify(const uint8_t *sig, size_t sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *pk, size_t pk_len);
int encaps(uint8_t *ct, size_t ct_cap, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len);
int decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len);
```

返回码 `0` 表示成功，`-1` 表示无效输入/验签或解封装失败，`-2` 表示容量不足，`-3` 表示运行错误。该小型原型保留上游无法细分错误的限制；接入现有 `pq_adapter` 时再映射项目原有 `PQ_OK + valid=0` 等语义。

### 5.2 第二层：liboqs 薄桥与现有 provider

首批建议扩展项目私有 liboqs，而不是从头实现独立 provider。每个 liboqs constructor 从对应 descriptor 取得实际长度，函数包装直接调用共享库 getter 的函数指针。**握手过程不得启动外部 executable 或通过 JSON 调用原语。** 现有 native executable 只作为实验测量入口，两个入口复用同一 C 模块。

需要在 liboqs 完成构建、算法名、constructor 和选择器注册；随后扩展 oqs-provider 的生成清单，注册 TLS 名称、私用码点与实验 OID，并重新生成、编译 provider。原版 oqs-provider 不会自动发现目录里的新 `.so`。

当前 `build.sh` 只允许 `SIG_ml_dsa_65;KEM_ml_kem_768`，`prepare_provider.py` 还裁剪并核对 provider 补丁，因此这两处冻结逻辑必须有意识地扩展。不要简单绕开原版本和哈希记录。

若今后转向独立 NGCC provider，下层 ABI 可以保留；但届时必须补齐 KEYMGMT、KEM/SIGNATURE、TLS capabilities、SPKI/PKCS#8 编解码、OID 和证书签发等公共能力。对于本项目首批五算法，这项重复工作没有必要。

### 5.3 第三层：注册信息驱动项目

`pilot.json` 是本次的单一输入清单。接入仓库后，可放入 `profiles/algorithms/ngcc/` 或 `native/ngcc/` 的对应位置，再由一份生成脚本产生 native、liboqs/provider、TLS profile 和页面元数据。算法 Agent 不应各自手工修改同一套共享列表。

至少保留：来源 ZIP 哈希、参数集、哈希分支、Reference/AVX2、补丁哈希、真实输出尺寸、解封装失败语义、TLS 名称、码点、OID 和各阶段状态。Reference/AVX2 是实现选择；若两者实现相同协议字节和数学方案，应共享协议算法标识。哈希实例或数学行为改变则必须区分协议身份。

每个实验进程选定一种实现，避免同一个码点被多个 provider 同时提供而产生不确定选择。现有默认 provider 仍需提供 AES、HKDF、散列等基础算法，不能通过全局 property query 把它们过滤掉。

## 6. 真正进入 TLS 的位置

### KEM

客户端执行临时 KeyGen，把公钥放入 ClientHello 的 `key_share`；服务端执行 Encaps，把密文放入 ServerHello；客户端 Decaps；双方将算法输出的共享秘密交给原有 TLS key schedule。OpenSSL 的 `TLS-GROUP` capability 设置 KEM 模式，底层走 KEYMGMT 与 KEM 操作。

在普通 TLS 建立后再用 HTTP 传 KEM 公钥，不属于这里要求的 TLS 密钥交换适配。

### 签名

签名需要成为 TLS `CertificateVerify` 使用的算法，并提供可读取的证书公钥及相应 TLS-SIGALG 信息。TLS 上下文前缀、上下文字符串和 transcript hash 的拼接由 libssl 完成；适配器签署 OpenSSL 传入的完整消息，不自行再加 SHA-256 或重复拼接上下文。

必须分开记录叶子证书公钥算法、证书颁发者签名算法和本次 CertificateVerify 算法。第一阶段可以复用项目已有的 ECDSA CA，为 NGCC 签名公钥签发叶子证书，这样能验证 NGCC 握手签名路径；展示名称应写“NGCC 叶子认证 + ECDSA CA”，不能宣称全后量子证书链。

若客户端用 `-sigalgs` 限制算法列表，仍须允许 ECDSA CA 对叶证书所用的签发算法；只列 NGCC 可能导致证书链算法检查失败。目标 NGCC 叶密钥和实际 CertificateVerify 断言共同锁定叶认证，避免把允许经典签发者误解为允许认证回退。

浏览器只承担实验控制和展示。使用自定义 NGCC 算法的是项目私有 curl/Nginx；这不会让普通 Chrome 自动支持这些实验算法。

### 码点、OID 和字段长度

本次只规划并锁定以下私用值，未实际注册：

| 参数配置 | 计划能力 | 计划码点 |
| --- | --- | --- |
| Aigis-Enc+ I SHA3 local-fix1 | NamedGroup | `0xFE30` |
| NEV-C1 SHA3 | NamedGroup | `0xFE31` |
| NSS-HQC / HQC-128 | NamedGroup | `0xFE32` |
| Aigis-Sig+ I SHA3 local-fix1 | SignatureScheme | `0xFE50` |
| TRINE Balanced I SHA3 | SignatureScheme | `0xFE51` |

NamedGroup 与 SignatureScheme 是两个独立空间。`pilot.json` 用稳定的项目 URL 名称生成 UUID，并按 ITU 的 `2.25.<UUID整数>` 规则给出实验 OID；这些不是官方算法 OID，也不表示已获 IANA 分配。后续接入者直接复用锁定值，不能每次运行随机重生成。

TLS 的 `CertificateVerify.signature` 使用 16 位长度；单个 `key_exchange` 也有 16 位长度，且还受 ClientHello 扩展总长约束。TLS Record 分片不能扩大这些内部字段。首批尺寸满足必要条件，完整可用性仍以实际握手为准。未来遇到超过这些上限的签名或 KEM，不应让 Agent 擅自设计分片扩展并宣称兼容标准 TLS。

## 7. 现有仓库的最小改动位置

| 文件 / 模块 | 必需改动 |
| --- | --- |
| `scripts/bootstrap/crypto/build.sh` | 从清单扩展 liboqs 构建集合，链接 NGCC 模块，保留版本与产物哈希 |
| `scripts/bootstrap/crypto/prepare_provider.py` | 扩展 provider 生成输入及补丁哈希流程 |
| `native/core/build.py` | 纳入新来源、补丁、编译参数和产物记录 |
| `native/external/registry.py`、`native/core/launcher.py` | 为通用 NGCC runner 注册身份和能力 |
| `native/kem/main.c` | 去掉固定 ML-KEM adapter、32 字节共享秘密及1088字节密文假设 |
| `benchmark/types.py`、`benchmark/catalog.py` | 从生成注册表加载 KE/Auth 选项、标签与能力 |
| `benchmark/registration.py` | 将固定 2×2、四个样本和 400 条确认改为指定 profile 集合；沿用每组合 100 条消息资格检查 |
| `app/business/pqc/benchmark_api/control.py` | 修改 KE/Auth 数组 `max_length=2`，与有效注册集合及现有 case 上限一致 |
| `profiles/tls/benchmark_profiles.json`、`profiles/tls/benchmark_gateway.py` | 生成真实允许的组合，替代四项 `FIXED_BINDINGS` 和两项 group 码点映射 |
| `profiles/tls/benchmark_materials.py` | 按注册表生成 NGCC 密钥/证书，移除 ECDSA/MLDSA 二选一 OID；按新增认证配置增量生成 |
| `tools/transport/curl.py`、项目私有 OpenSSL 配置 | 确保清理环境变量后仍加载正确 provider 与模块路径 |
| `web/src/features/benchmark/AlgorithmPicker.vue` | 沿用现有动态选项，展示准确参数/实现/可用状态，主要不需重写布局 |

详细分阶段实施任务见 `integration/IMPLEMENTATION_TASKS.md`；检查提交和对应源文件 SHA-256 见 `integration/repository-targets.json`。若目标分支已变化，先重新核对这些文件，不强行套用旧假设。

现有 curl 普通传输未逐连接暴露 CertificateVerify 算法，代码将该字段记录为 null。可以沿用配置期 `openssl s_client -trace` 探针的证据，但要明确证据来源；不要把预配置值填成每次连接的实测值。

## 8. Harness 的使用与 Agent 分工

当前包在 Linux x86-64 环境下通过 GCC 13.3.0 实际构建。用户侧按既有习惯在 WSL 中编译 C；Windows 文件操作可使用 PowerShell 7。无需为本次原语构建安装完整项目后端。

依赖为 Python 3、GCC、binutils（`nm`）及 Linux 常规 C/线程支持。以下为独立适配包的已实现命令；接入主仓库后，再按项目约定包装为 `just` / `uv` 入口。

```bash
cd ngcc-pilot
python3 harness.py inspect
python3 harness.py unpack
python3 harness.py build
python3 harness.py test
# 或一次完成：
python3 harness.py all
# 单算法功能验证：
python3 harness.py test --algorithm nev-c1-sha3
```

`fetch` 命令只用于原始包缺失时重新下载，并校验锁定哈希。默认交付已包含全部原始包。脚本通过命令参数数组处理带空格的官方目录。构建前核对选定 Reference 源树与原始 ZIP；实现修复只能进入独立构建副本。

五个模块使用 `-O3 -fomit-frame-pointer -march=native -mno-avx512f -fPIC -fvisibility=hidden`，没有人为禁止 Reference 自动向量化。当前 GCC 的 AVX512 子特性均为 disabled。由于使用 `-march=native`，交付以源码与重建脚本为准，不把当前机器产物当作通用可移植二进制。

包中也提供 CMake 配置，但本轮实际执行的是直接 GCC 构建脚本；不将未执行的 CMake 路径写成验证通过。

### 给算法 Agent 的任务

先读 `agent-harness/AGENTS.md`，再用 `algorithm-task-template.md` 填入精确来源、参数集、哈希实例和独占写入目录。执行顺序为 Inspect → Build → Wrap → Primitive → EVP → TLS。单算法 Agent 主要交付前四步及注册建议；公共桥接完成后，集成 Agent 执行后两步。

这套 harness 包含**可执行构建/检查程序、机器可读清单和证据输出**。AGENTS.md 只约束 Agent 的行为；不能用一段提示词代替真实脚本和结果检查。

算法 Agent 可以修改构建入口、整理 API、隔离符号、接入系统随机数和修复有规范依据的局部实现问题。任何实现修复均须保留 patch 与身份。禁止为了编译成功修改模数、维度、拒绝采样、哈希方案、签名布局或 KEM 转换；禁止把未支持配置映射到另一个算法后返回成功。

## 9. TLS 阶段的具体完成标准

推荐顺序是三个 KEM 先分别配 ECDSA 认证，再让两个签名分别配 X25519，最后验证 2 × 3 个 NGCC 签名/KEM 组合，共 **11 个新增配置**。原有四个配置继续保留。其他组合只有在对应证据存在后才能标可用。

每个配置至少需要：

1. provider 中存在真实算法注册，而不只是能够列出模块文件。
2. EVP 实际操作和必要密钥导入导出成功；签名叶子证书能够生成、读取和验证。
3. 双端固定 TLS 1.3、目标 group 和目标握手签名；证书链及 hostname 验证开启。
4. 实际完成握手和应用数据往返，记录协商 group、CertificateVerify scheme、证书公钥/颁发者算法与工具链身份。
5. 禁用会跳过目标计算的恢复/0-RTT，并拒绝配置外算法回退。
6. 按现有项目流程完成相应全链路资格验证后才开放到实验页面。

OpenSSL provider 的成功返回值通常是 1，NGCC ABI 成功是 0，需显式映射。NEV 与 NSS-HQC 的 `-1` 转成 OQS_ERROR，再由 provider 返回失败；不能因为输出缓冲区里有字节就忽略错误。

本轮没有新增自定义网络扫描、故障注入平台、预热步骤、数据库迁移、RBAC、容器或生产运维框架。实验仍复用当前业务无关测试引擎，业务皮只负责生成和解释负载。

## 10. 验证证据与实用边界

`reports/primitive-results.json` 是统一 C ABI 检查结果，所有条目的 EVP/TLS/KAT 阶段都明确未执行。适配器各自的构建命令、源文件及模块哈希、功能检查记录在 `logs/`。

Aigis 的修前 AddressSanitizer 证据和修后针对性检查另存于日志；LeakSanitizer 因当前沙箱无法读取所需进程信息未完成，不据此声称内存泄漏审计通过。TRINE、NEV 和 NSS-HQC 的正常功能验证没有被表述为完整内存安全审计。

记录的耗时仅用于判断功能执行完成，不是可发表的性能基准。后续实验继续使用用户选定的目标 WSL/Linux 平台、编译器、CPU 绑定和真实 TLS 测量口径。算法的申报安全位数、TLS 对称套件强度、证书颁发者算法应分别展示；不能把某个高强度算法标签等同于整条 TLS 链路的安全强度。

## 11. 主要依据

- NGCC 官方候选目录：<https://www.niccs.org.cn/niccs/Round1Additional/pc/list.html>；逐包 URL / SHA-256 在 `pilot.json`。
- 项目环境锁：<https://github.com/xurq5953/NGCC-PQC-TLS/blob/a75ee9dca830dfbfebb43af3b0a721ea4e6db493/.plan/environment.lock.json>
- 项目构建入口：<https://github.com/xurq5953/NGCC-PQC-TLS/blob/a75ee9dca830dfbfebb43af3b0a721ea4e6db493/scripts/bootstrap/crypto/build.sh>
- OpenSSL TLS-GROUP / TLS-SIGALG：<https://docs.openssl.org/3.5/man7/provider-base/>
- OpenSSL KEM：<https://docs.openssl.org/3.5/man7/provider-kem/>
- OpenSSL SIGNATURE：<https://docs.openssl.org/3.5/man7/provider-signature/>
- oqs-provider：<https://github.com/open-quantum-safe/oqs-provider>
- TLS 1.3 当前规范 RFC 9846：<https://www.rfc-editor.org/info/rfc9846/>
- IANA TLS 注册表：<https://www.iana.org/assignments/tls-parameters>
- ITU UUID 与 2.25 OID：<https://www.itu.int/en/ITU-T/asn1/Pages/UUID/uuids.aspx>

涉及源码缺陷和尺寸的结论可以通过原始 ZIP、适配器 README、补丁以及实际测试日志逐项复核。来源版本、补丁版本、原语功能、EVP 和 TLS 状态分别记录，后续 Agent 可据此继续接入。
