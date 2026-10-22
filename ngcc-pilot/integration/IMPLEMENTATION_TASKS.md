# 现有项目接入任务：供 Agent 分阶段执行

## 当前状态与执行约束

已有五个算法模块 `.so` 及原语测试通过记录；**liboqs/oqs-provider 注册尚未实现，EVP 与真实 TLS 尚未验收**。以下都是待执行任务。以本包 `pilot.json`、补丁和最终测试日志为输入，目标仓库已检查提交为 `a75ee9dca830dfbfebb43af3b0a721ea4e6db493`；开始时比较实际 HEAD，并读取仓库当前 AGENTS、justfile。`repo-evidence` 只是源快照，不能当作完整可运行仓库。

保持项目私有 OpenSSL **3.5.9**、liboqs **0.16.0**、oqs-provider **0.11.0**，扩展现有 oqs-provider，不另写 provider。按 A→B→C 执行；沿用项目 uv/just 流程，不新增 CI、数据库或容器。

## A．将五个 adapter 真正注册进 liboqs/oqs-provider

**改动位置：**新增 `native/ngcc/` 存放 ABI、适配器、桥接代码和 manifest；新增 `scripts/bootstrap/crypto/prepare_ngcc.py` 生成受控 liboqs 补丁；修改 `scripts/bootstrap/crypto/build.sh`、`scripts/bootstrap/crypto/prepare_provider.py`、`.plan/environment.lock.json`。

1. 将模块安装到 `.runtime/crypto/install/lib/ngcc/`。桥接层在**进程内**以受控路径 `dlopen(RTLD_NOW | RTLD_LOCAL)`，调用 manifest 指定的独有 getter；每模块加载一次并保持句柄有效，调用前校验 ABI、算法/参数/实现三元组和所有尺寸。缺模块、身份或哈希不符即不可用；密码运算不得启动 CLI 子进程。
2. 为 liboqs 增加五个 `OQS_SIG`/`OQS_KEM` 构造器、函数表、算法枚举与构建注册，以及 oqs-provider generator 所需算法元数据。桥接到统一 ABI，复用 oqs-provider 的 KEYMGMT、SIGNATURE/KEM、编码/解码与 TLS capabilities。扩展当前只允许 ML-DSA-65、ML-KEM-768 的 minimal-build 白名单，保留这两个基线；同步修改 `prepare_provider.py` 的“恰好两个”裁剪/断言。重新生成注册补丁，审核差异后更新锁文件哈希，不能删除原有校验来绕过限制。
3. 以实际 descriptor 设置尺寸，单位均为字节：

   | 参数集 | 公钥 | 私钥 | 签名上限 | 密文 | 共享秘密 |
   |---|---:|---:|---:|---:|---:|
   | Aigis-Sig+ I SHA3 local-fix1 | 928 | 2800 | 2015 | — | — |
   | TRINE balanced-I SHA3 | 16004 | 32 | 3156 | — | — |
   | Aigis-Enc+ I SHA3 local-fix1 | 656 | 1456 | — | 896 | **16** |
   | NEV-C1 SHA3 | 615 | 1246 | — | 615 | **16** |
   | NSS-HQC-128 | 3713 | 3777 | — | 5185 | 32 |

   Aigis-Sig+ 为**变长签名**：`OQS_SIG.length_signature` 表示容量上限，sign 返回实际长度，编码、传输、验签均使用实际长度，不补零。不得复用旧 PQMagic Aigis 固定 2445 字节的假设。两个 16 字节秘密原样交给 TLS 密钥派生，不能补成或另行哈希成 32 字节。
4. 明确映射：adapter `0` → `OQS_SUCCESS` → provider 成功 `1`；其他返回值 → `OQS_ERROR` → provider 失败 `0`。NEV/NSS-HQC 解封装 `-1` 必须失败，NSS 即使写出了拒绝秘密也不能当成功；Aigis-Enc+ 的隐式拒绝按原实现保留。容量不足、随机源失败和签名无效均不能伪成功。CertificateVerify 使用 OpenSSL 提供的完整 TLS 输入，不额外预哈希或重复加入上下文。
5. 从 `pilot.json` 生成名称、OID 和码点：三个 KEM 为 `0xfe30..0xfe32`，两个签名为 `0xfe50..0xfe51`，顺序与 manifest 一致。正式 OID 未确认，现有 `2.25.<UUID整数>` 为 ITU UUID 弧下的**实验身份**，不得替换成猜测的正式 OID。当前全部 `planned_not_implemented`、`enabled=false`；注册实现与用户可用状态分开记录。
6. 强制保存官方 ZIP SHA-256、所选源码/哈希分支、全部本地补丁 SHA-256、编译器/flags、模块/桥接/liboqs/provider 哈希和生成补丁哈希。Aigis 两个 `local-fix1` 名称必须保留；不得冒充官方新版本或既有 PQMagic 算法。后续任一身份变化使旧验收证据失效。

**阶段产出：**可重复构建补丁、安装清单，以及逐算法 EVP 密钥生成、KEM/签名、SPKI/PKCS#8 往返和签名 CSR 的真实结果。核验 provider/TLS 能力列表确有注册名称；此时仍不能宣称 TLS 已通过。

## B．去除 Python 注册、证书和 TLS 配置中的硬编码

以同一 manifest 生成或读取注册信息，修改以下已有路径：

| 路径 | 必须完成的修改 |
|---|---|
| `native/CMakeLists.txt`、`native/core/build.py` | 构建/登记 NGCC runner 与模块；源码、补丁和产物纳入 provenance |
| `native/external/registry.py`、`native/core/launcher.py` | 去除固定三个 runner 分组；KEM 自检读取 descriptor，不固定 `ss=32` |
| `native/kem/main.c` | 按注册 ID 选择 adapter，移除固定 ML-KEM、`ct=1088/ss=32` |
| `profiles/algorithms/parameter-metadata.json` | 精确尺寸、变长签名、哈希/补丁身份；声明强度与安全评估分开 |
| `profiles/tls/benchmark_profiles.json`、`profiles/tls/benchmark_gateway.py` | 去除固定四行/`FIXED_BINDINGS`，从注册表解释 group 码点；生成独立本地端口与配置，证据绑定实际模块哈希 |
| `profiles/tls/benchmark_materials.py` | ALGORITHMS、OID、trace 名称注册表化；目录已存在时仍增量创建缺失证书 |
| `benchmark/types.py`、`benchmark/catalog.py` | 选项/标签注册表化；按已验收组合决定可用性，不能将新增选项的笛卡尔积全部标可用 |
| `app/business/pqc/benchmark_api/control.py` | 调整两个选择数组的 `max_length=2` 限制 |
| `benchmark/registration.py` | 去除固定 2×2、样本数 4、消息数 400；按指定 profile 集合验收并保持每组合 100 条消息资格检查 |
| `tools/transport/curl.py`、`benchmark/transport.py` | 受控环境继续指向私有配置、模块与库；实际客户端固定 TLS 1.3、目标 group 和 CA/hostname 校验 |

证书继续使用 ECDSA P-256 CA，NGCC 签名叶证书保留 SAN localhost/127.0.0.1、serverAuth、digitalSignature；核验密钥匹配与真实公钥 OID。该链应标为“PQ 叶认证＋经典签发者”。离线证书生成可沿用私有 OpenSSL CLI。`web/src/features/benchmark/AlgorithmPicker.vue` 已动态渲染，只补必要状态说明；不改旧支付实验页面。

**阶段产出：**现有四基线加下述十一条候选 profile、对应证书及配置；候选仍为未验收，不向用户报告可用。

## C．真实 TLS 验收并逐组合开放

使用同一私有栈的 Nginx 服务端、OpenSSL 诊断客户端和实际 curl 传输，执行以下 **11 个新增组合**：

| 服务端叶证书/CertificateVerify | 密钥交换 | 数量 |
|---|---|---:|
| ECDSA P-256 | Aigis-Enc+、NEV-C1、NSS-HQC-128，各一个 | 3 |
| Aigis-Sig+、TRINE，各一个 | X25519 | 2 |
| Aigis-Sig+、TRINE，各一个 | 上述三个 NGCC KEM，全交叉 | 6 |

每次建立新连接，关闭票据/会话缓存并断言未恢复，固定目标算法且禁止回退。保留 CA 与 hostname 校验；实验私有码点必须在两端一致。记录真实 TLS 1.3 握手、实际协商 group/码点、**实际 CertificateVerify**、叶证书指纹、CA/hostname 校验结果及应用数据成功收发。不能用配置值代替观测；允许经典 CA 签名不意味着允许叶认证退回 ECDSA。

若用客户端 `-sigalgs` 限制协商列表，须同时允许 ECDSA CA 对叶证书使用的签发算法；仅列 NGCC 签名可能使证书链算法检查失败。用目标 NGCC 叶密钥和握手后的 CertificateVerify 断言锁定叶认证，不把证书签发算法也误限成 NGCC。

先做逐组合诊断，再通过现有每组合 100 消息资格流程。另回归原有四组合：ECDSA/ML-DSA-65 × X25519/X25519MLKEM768。普通 curl 连接未暴露 CertificateVerify 时继续报告 `null/not_exposed_by_transport`，诊断证据单独关联，不伪造逐连接字段。

**完成条件：**交付每个组合的 build/primitive/EVP/TLS 分层结果、日志及完整身份指纹，只有真实通过的组合才解除 disabled；失败项保留 blocked 与原因。NGCC 签名×X25519MLKEM768、ML-DSA×NGCC KEM 等其他组合未验证前不得标可用。原语正确性、协议互通和算法安全审计是独立结论，本次通过记录不能升级为安全认证。
