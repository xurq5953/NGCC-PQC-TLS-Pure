# Aigis 原始 Reference C TLS 适配验收

2026-10-23：Aigis-Sig+ 与 Aigis-Enc+ 已在正式本地实验页面启用。两者使用官方原始 Reference C 的 I 参数 / `USE_SHA3` 分支，不使用 ICCS、AVX2 或历史 `local-fix1`，不修复算法核心。已知官方缺陷仅记录，不作为这两项算法的功能适配排除条件。

| 项目 | Aigis-Sig+ | Aigis-Enc+ |
| --- | --- | --- |
| 页面角色 | TLS 身份认证签名 | TLS 密钥建立 KEM |
| 登记 ID | `aigis-sig-plus-i-sha3` | `aigis-enc-plus-i-sha3` |
| 公钥 / 私钥字节 | 928 / 2800 | 656 / 1456 |
| 签名 / 密文字节 | 签名最大 2015，保留实际变长长度 | 密文 896 |
| 共享秘密字节 | — | 16，未补齐或额外散列 |
| 原语功能 | 3 组 harness 消息及容量/长度检查；8 组独立原始签验通过 | 两组各 100 次合法封装/解封装；11 项 ABI 检查通过 |
| 隔离 TLS + HTTPS | 配合 ML-KEM-768 通过 | 配合 ML-DSA-65 通过 |

原始来源、逐文件摘要、构建参数及验证范围见 [签名适配说明](../adapters/aigis_reference_sig/README.md)、[KEM 适配说明](../adapters/aigis_reference_kem/README.md) 和各目录的 `result.json` / `evidence/`。正常功能成功不覆盖失败的 ASan/错误密文诊断；这些失败保留原始结果。桥接元数据保留 `euf_cma=false`、`ind_cca=false`，不据此阻断正常 TLS 功能。

## 真实页面实验

服务更新后从 [本地实验页面](http://127.0.0.1:19528/pqc/benchmark) 独立选择 Aigis-Sig+ 与 Aigis-Enc+，使用纯 PQC TLS、同算法 PQC CA/叶证书，生成 100 条模拟消息并执行一次实验：

- 实验组：`d12b51d8-336e-43fd-aa6d-daafc7a49891`。
- 结果：`completed`，**100/100 条确认**，无页面错误。
- 目录响应 139 ms；提交 600 ms；进度 10% → 20% → 100%（本次实测）。
- 初次渲染“模拟生成”按钮可见；业务页面未加载算法目录；实验前未发出预览请求。
- 实验没有业务消息签名；签名选择仅用于 TLS 身份认证。
- 未出现 `timeout of 1000ms` 或 `response object has an invalid member name`。
- 桌面及 390px 移动布局检查通过，两个算法均以原名独立显示、选择。

证据：[页面回归结果](aigis-ui-regression.json)、[桌面截图](aigis-menu-desktop.png)、[移动截图](aigis-menu-mobile.png)。页面报告绑定当前 `validation-report.json` 的 SHA-256：`5e891d1cff2f6980fdd794e67456c98f0980386d9c6398deeccd2053c9beca86`。

## 运行时与回归

统一 provider 构建包含 44 个参数实例。完整检查为 **46/47 次握手通过、46/46 次 HTTPS 往返通过**，包括两个 Aigis 和全部三个标准混合组。当前可用 43 个参数实例（NGCC 20 + NIST 23）。报告见 [握手](../../.runtime/tls-reference/handshake-report.json)、[HTTPS](../../.runtime/tls-reference/application-report.json)、[摘要绑定](../../.runtime/tls-reference/validation-report.json)。

本轮还发现既有 Rhyme 实际验签不稳定：三次独立证书/握手仅一次成功，另两次分别在 CertificateVerify 和证书签名验证失败，因此当前保留选项但不启用。未修改其原包。失败与复测证据见 [完整交付说明](reference-tls-integration.md)。此项没有阻碍 Aigis 接入。

collector 回归 4 项、Reference 选择及 TLS 合同回归 34 项通过。两个新适配目录及公共桥接格式检查通过。旧 19 个 NGCC 模块的 SHA-256 没有改变。服务已恢复运行，新增 Aigis-Sig+ 的证书材料，保留原有材料和实验记录。

## 复现

在项目根目录的 WSL 中执行；重建 provider 前先停止使用该前缀的服务：

```sh
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile original
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile check
.runtime/tools/just --justfile ngcc-pilot/Justfile collect-reference --write
.runtime/tools/just --justfile native/tls_reference/Justfile provider
.runtime/tools/just --justfile native/tls_reference/Justfile handshake
.runtime/tools/just --justfile native/tls_reference/Justfile application
.runtime/tools/just --justfile tests/benchmark/Justfile reference-materials
# 恢复本地服务后运行真实页面实验：
.runtime/tools/just --justfile tests/benchmark/Justfile aigis-ui
```
