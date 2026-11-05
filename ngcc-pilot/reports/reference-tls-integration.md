# Reference C TLS 集成交付说明

> 本文记录此前非 ICCS 阶段。最新阶段已接入全部 75 项 NGCC 签名/KEM，包含 51 项明确标记的 ICCS 路径。
> 官方缺陷与运行诊断不再作为 NGCC 实验注册的排除条件，详见 [全量当前清单](full-reference-inventory.md) 和 [ICCS 适配说明](../adapters/iccs/README.md)。以下旧可用数量和禁用结论不代表当前菜单。

核对日期：2026-10-23。本文记录实际归档、注册表和验收报告。最终服务已重启成功、全部运行；页面与 390 像素移动布局已完成最终验收。

## 已接入范围

已下载并记录 SHA-256 的 NGCC 官方原包共 **84 份：34 个签名、41 个 KEM、9 个独立密钥交换协议**。来源为 [NGCC 官方目录](https://www.niccs.org.cn/niccs/Round1Additional/pc/list.html)；完整 URL、原包大小和摘要见 [签名/KEM 下载清单](../full-catalogue.json) 与 [独立密钥交换下载清单](../catalogue-key-exchange.json)。

75 项签名/KEM 中，22 项通过正常原语功能检查，21 项满足 TLS 登记必要条件；其中 Rhyme 在本轮真实 TLS 复验出现随机签名验证失败，当前不启用。20 项通过当前 Reference 后端的真实 TLS 与 HTTPS 验收：

| 类别 | 当前 TLS 可用算法 |
| --- | --- |
| 签名，10 项 | Aigis-Sig+、BiT、COMPASS-SIG、DARTS、GreatWall、Lynxer、Phoenix、ReSolveD-alpha、SHUTTLE、TRINE |
| KEM，10 项 | Aigis-Enc+、FLIT、Lore、MAMBA-Frost、MAMBA-Viper、NEV、NSS-HQC、PolarLAC、Scloud+、Weaver |

这些结果只覆盖 [NGCC 注册表](../registry.json) 中登记的精确参数、哈希分支和实现，不自动扩展到同算法的其他参数。完整逐项状态见 [75 项结果表](full-reference-inventory.md) 和 [源码审查详情](full-reference-assessment.json)。

其余 **55 项在菜单中保留并禁用**，原因如下：

| 数量 | 原因 | 具体范围 |
| ---: | --- | --- |
| 47 | Reference 运算依赖 ICCS，未提供可选非 ICCS 路径 | 详见逐项结果表 |
| 1 | Reference 只有 ICCS；非 ICCS 分支属于优化实现 | BIKE-MLThre |
| 2 | 非 ICCS 分支依赖 AVX2/汇编 | Mithril、Octarine |
| 1 | 当前 TLS 功能复验不稳定：三次新证书/握手仅一次成功，另两次分别证书签名和 CertificateVerify 失败 | Rhyme |
| 1 | 官方 SHA3 参考分支缺少 FIPS202 实现，无法链接 | DKEM |
| 2 | 官方 Reference 原语触发断言，未修改算法或关闭断言 | QIMEN-PIKE、SQIsign2D-push12 |
| 1 | 原语通过，但公钥 167987 字节超过 TLS 字段容量 | QCTM |

9 个独立密钥交换协议已做来源和会话接口审查，见 [独立协议清单](key-exchange-inventory.json)。它们不属于上述 41 个 KEM；当前签名/KEM ABI 尚未实现这些独立协议的 TLS 绑定，没有将它们冒充 KEM，也没有把接口尚未接入写成算法自身缺陷。

NIST 目录接入 **5 个家族、23 个参数实例**：ML-KEM 512/768/1024，ML-DSA 44/65/87，HQC 1/3/5，Falcon 512/1024，以及 SLH-DSA 的 SHA2、SHAKE 各 128s/128f/192s/192f/256s/256f。均已通过 Reference 原语和本次 TLS/HTTPS 验收。精确官方来源、提交摘要和参数见 [NIST 注册表](../../native/nist/registry.json) 与 [来源及实现说明](../../native/nist/README.md)。HQC、Falcon 不被标为已经发布的 FIPS 算法。

## Reference 与安全强度边界

算法只使用官方 **Reference C、非 ICCS** 路径，不选 AVX2、NEON、手写算法汇编或运行时 CPU 分派版本，不修复官方算法核心。DARTS、FLIT 的官方 Reference FIPS202 实现位于附加实现目录，依据实际源码和构建清单判定。原有 BIKE 优化产物已停用，历史 BIKE 组合报告不能证明当前能力。

Aigis-Sig+ 与 Aigis-Enc+ 使用官方原始 Reference I / `USE_SHA3` 路径，不应用历史 `local-fix1`。已知缺陷单独记录，不作为其功能接入排除条件；正常往返成功和失败的安全诊断分别保存。来源、原始源码摘要和验证范围见 [签名适配](../adapters/aigis_reference_sig/README.md) 与 [KEM 适配](../adapters/aigis_reference_kem/README.md)。

统一后端使用独立安装前缀 `.runtime/tls-reference/install`。OpenSSL 配置为 `no-asm no-ml-kem no-ml-dsa no-slh-dsa`；liboqs 内置 PQC 实现禁用，由已核对摘要的 Reference ABI 模块提供算法，避免绕回默认优化实现。详见 [OpenSSL 构建报告](../../.runtime/tls-reference/build-report.json)、[provider 构建报告](../../.runtime/tls-reference/provider-build-report.json) 和 [Reference 后端说明](../../native/tls_reference/README.md)。

安全强度筛选使用对应参数的来源证据。NGCC 的 `claimed_security_bits` 是官方声明，provider 桶按声明保守向下映射，`nist_level=null`，**不表示 NIST 对 NGCC 的认证**。例如 Lynxer 保留经典 160 位声明并映射至最低桶；ReSolveD-alpha 按官方补充规范较低的经典 128 位目标登记。参数证据保存在注册表的 `security_claim_evidence`，不根据算法名字或哈希输出长度猜测安全级别。

## TLS 模式、证书与 SM2

TLS 设置第一项保留协议模式。签名与 KEM 独立选择；签名决定 TLS 身份认证，KEM 用于密钥建立。纯 PQC 模式要求 PQC 叶证书及 PQC CA，CA 与叶证书使用所选同一签名算法，不接受经典 CA 签发的 PQC 叶证书冒充全 PQC 身份链。

在此前 29 套 CA/叶证书材料基础上，增量生成 Aigis-Sig+ 的 CA/叶证书。Rhyme 原有材料保留，当前不启用；当前启用材料为 27 套 PQC 签名参数和 2 套经典 ECDSA 参数，见 [本轮材料生成记录](../../.runtime/tls-reference/aigis-materials.log)。证书算法、CA/主机名验证、密钥匹配等检查入口在 [reference_materials.py](../../profiles/tls/reference_materials.py)，报告不保存私钥或共享秘密。

只有混合模式展示经典密钥建立选项；当前接入 [RFC 10024](https://www.rfc-editor.org/rfc/rfc10024.html) 定义的三个组：

| KEM | 经典分量 | TLS NamedGroup |
| --- | --- | --- |
| ML-KEM-768 | X25519 | X25519MLKEM768 |
| ML-KEM-768 | P-256 | SecP256r1MLKEM768 |
| ML-KEM-1024 | P-384 | SecP384r1MLKEM1024 |

RFC 10024 定义的是混合密钥建立，不是“双签名”机制。当前不任意拼接 NGCC KEM 与经典算法，也不偷偷替换所选 KEM。签名选择仍独立控制 CertificateVerify。

SM2 已列入经典算法菜单。真实 EVP 签名/验签和篡改拒绝通过，但锁定的 OpenSSL/OQS 不支持 [RFC 8998](https://www.rfc-editor.org/rfc/rfc8998.html) 的 SM2 TLS 1.3 身份认证签名，故该选项保留说明并禁用；EVP 能力不算 TLS 能力。依据为 [能力探测报告](../../.runtime/tls-reference/capability-probe.json)。

## 实际验收

| 验收层次 | 结果 | 证据 |
| --- | --- | --- |
| 真实 TLS 1.3 握手 | **46/47 通过**；两项 Aigis 通过，Rhyme 失败 | [handshake-report.json](../../.runtime/tls-reference/handshake-report.json) |
| curl → Nginx HTTPS 应用往返 | **46/46 通过**；仅运行已通过握手的组合 | [application-report.json](../../.runtime/tls-reference/application-report.json) |
| 验收摘要绑定 | provider、握手、应用报告 SHA-256 一致，43 个 PQC 参数可用 | [validation-report.json](../../.runtime/tls-reference/validation-report.json) |
| 当前页面 Aigis-Sig+ + Aigis-Enc+ 纯 PQC 实验 | **100/100 条确认**，进度到 100%，无页面错误 | [Aigis 完整验收](aigis-tls-integration.md)、[页面结果](aigis-ui-regression.json) |
| 上一版本正式页面 NGCC 纯 PQC 流程 | 100 条模拟消息全部确认，实验完成，无页面错误；属于加入 Aigis 前的运行时 | [reference-ui-regression.json](reference-ui-regression.json) |
| 上一版本标准混合组完整实验 | 4 组 × 100 条，合计 **400 条确认**；属于加入 Aigis 前的运行时 | [reference-hybrid-fullchain.json](reference-hybrid-fullchain.json) |

47 个隔离握手用例由 28 个签名参数配 ML-KEM-768、16 个 KEM 参数配 ML-DSA-65、3 个标准混合组组成；不是对全部签名/KEM 笛卡尔组合的穷举承诺。握手与 HTTPS 报告记录实际协商组、CA/主机名验证，并确认未复用会话。

Rhyme 本轮三次独立证书/握手检查中，一次通过，两次分别出现 CertificateVerify bad signature 和 certificate signature failure。未修改其原始模块；首次失败、成功重试和第二次失败分别保存为 [首次握手](../../.runtime/tls-reference/handshake-aigis-initial.json)、[重试一](../../.runtime/tls-reference/handshake-rhyme-retry-1.json)、[重试二](../../.runtime/tls-reference/handshake-rhyme-shake-128.json)。它仍保留算法选项，当前实际失败使其不能启用；已知缺陷本身不是对 Aigis 的准入门禁。

上一版本的 4 组完整混合实验覆盖：ML-DSA-65 + X25519MLKEM768、ML-DSA-65 + SecP256r1MLKEM768、ML-DSA-87 + SecP384r1MLKEM1024、ECDSA P-384 + SecP384r1MLKEM1024；本轮三种标准混合组已重新通过独立握手与 HTTPS，但未将旧 400 条报告视作新运行时完整实验资格。

页面只在原语、Reference 实现、模块摘要和对应 TLS 验收同时满足时启用算法；读取保存的验证摘要，不在页面加载时执行动态库、证书或握手探测。执行开始后再进行运行环境检查与预备步骤，作为实验进度的一部分。

## 页面和实验行为

- 已取消业务消息签名环节；页面“签名”选择即 TLS 身份认证签名，消息不再额外签名或验签。
- 签名、KEM 按算法来源和算法/参数独立选择，提供安全强度筛选及简短不可用原因；业务设置与 TLS 设置互不要求先完成对方。
- 页面使用轻量声明目录。本轮 Aigis 页面记录：目录响应 **139 ms**，实验提交 **600 ms**，开始前预览请求为 **0**；这些是本次实测，不是时延保证。
- “模拟生成”按钮首次渲染可见，生成 100 条合成数据并完成实验；不读取业务消息正文用于验证报告。
- 实验显示进度条，已观察到 TLS 准备、连接、传输、完成阶段，进度从 10%/20% 至 100%。
- 桌面及移动布局材料见 [桌面菜单](reference-menu-desktop.png)、[移动菜单](reference-menu-mobile.png)。390 像素移动宽度最终人工验收通过：无横向溢出或裁切，用户名收起，算法列表与参数上下排列；NGCC 单参数算法及已选项只显示 BiT、FLIT 等原名。

Reference 新后端当前仅支持 `local` 网络。`delay20`、`limited` 等网络命名空间选项保留禁用原因，防止进入旧优化运行路径；它们不包含在本次已通过能力中。

TLS 库选择字段、后端身份和登记入口已保留扩展位置，当前实际后端为 `oqs-reference`（OpenSSL + OQS）。后续增加其他 TLS 库仍需实现其能力声明、算法/组映射、运行适配与真实验收，不能仅添加下拉选项就宣称支持。相关入口见 [后端定义](../../profiles/tls/backends/reference.py)、[算法目录](../../benchmark/reference_catalog.py) 和 [独立选择到 TLS 的绑定](../../profiles/tls/reference_bindings.py)。

## 重建与复验入口

从仓库根目录在 WSL 中执行，Python 统一由项目 uv 启动：

```sh
# 来源与 Reference 原语模块
.runtime/tools/just --justfile ngcc-pilot/Justfile catalogue fetch
.runtime/tools/just --justfile ngcc-pilot/Justfile catalogue key-exchange
.runtime/tools/just --justfile ngcc-pilot/Justfile reference-adapters
.runtime/tools/just --justfile ngcc-pilot/Justfile more-reference
.runtime/tools/just --justfile ngcc-pilot/adapters/more_signatures/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/more_signatures/Justfile gmp
.runtime/tools/just --justfile ngcc-pilot/adapters/more_signatures/Justfile sqisign
.runtime/tools/just --justfile ngcc-pilot/Justfile pike-reference
.runtime/tools/just --justfile ngcc-pilot/adapters/more_signatures/Justfile finalize
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile original
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile check
.runtime/tools/just --justfile ngcc-pilot/Justfile collect-reference --write
.runtime/tools/just --justfile native/nist/Justfile fetch
.runtime/tools/just --justfile native/nist/Justfile build
.runtime/tools/just --justfile native/nist/Justfile check

# 统一 Reference TLS、独立握手与 HTTPS
.runtime/tools/just --justfile native/tls_reference/Justfile build
.runtime/tools/just --justfile native/tls_reference/Justfile provider
.runtime/tools/just --justfile native/tls_reference/Justfile transport-build
.runtime/tools/just --justfile native/tls_reference/Justfile probe
.runtime/tools/just --justfile native/tls_reference/Justfile handshake
.runtime/tools/just --justfile native/tls_reference/Justfile application

# 增量证书与对应检查
.runtime/tools/just --justfile tests/benchmark/Justfile reference-materials
.runtime/tools/just --justfile ngcc-pilot/Justfile check-collector
.runtime/tools/just --justfile tests/benchmark/Justfile reference-check
```

构建命令不会自动重启服务。正式网关加载新产物后，完整混合资格验证入口为：

```sh
.runtime/tools/just --justfile tests/benchmark/Justfile reference-qualify <现有合成实验组ID>
```

重建改变注册表、模块或运行产物摘要时，旧资格不能代替新验收。SQIsign、QIMEN 的命令用于复现已记录的官方失败，不会将其启用。上一版本页面实验组为 `94a57cda-2016-42b1-97ae-ca999ca03e7b`；本轮 Aigis 页面组为 `d12b51d8-336e-43fd-aa6d-daafc7a49891`，100/100 条确认。验收入口是 `.runtime/tools/just --justfile tests/benchmark/Justfile aigis-ui`。
