# Aigis-Enc+ I Reference C 适配

本目录保持官方算法原始语义，以 `PARAMS=1`、`USE_SHA3` 编译 `Reference_Implementation/Aigis-Enc+-I`。没有应用历史 pilot 的 `local-fix1`，没有编译 AVX2、其他优化实现或 ICCS 辅助函数。适配层仅转换 `ngcc_adapter_v1` 接口、检查长度，并使用 Linux `getrandom` 替换测试用随机数入口。

官方包为 `downloads/Aigis-Enc+.zip`，SHA256 `1c053133175cd189fd9f0e058bde684168f55a6fc3871de2a755404a08990186`。完整源码哈希及排除清单见 [source-provenance.json](evidence/source-provenance.json)，候选注册行见 [result.json](result.json)。C 构建与运行均在 Ubuntu-24.04 WSL；使用标量 C 编译配置，明确禁用 AVX/AVX2、AES 指令和编译器向量化。

接口尺寸为公钥 **656**、私钥 **1456**、密文 **896**、共享秘密 **16** 字节。共享秘密没有填充或扩展为 32 字节。导出 getter 为 `ngcc_aigis_enc_plus_i_reference_get_v1`，模块为 `build/libngcc_aigis_enc_plus_i_reference.so`，SHA256 `a96f36c0ddd0e301f604af06b3a721bb573f8744e7050528b4f1bea40ab466f3`。

本次实际验证：

- 原始未补丁 C 接口合法往返 **100/100** 通过：[original-probe.json](evidence/original-probe.json)。
- 公共 ABI 合法往返 **100/100**、空指针/容量/输入长度检查 **11/11** 通过；模块仅导出 getter：[primitive.json](evidence/primitive.json)。
- 错误密文的独立规范 H3 拒绝检查 **0/32** 匹配；其中 **25/32** 仍返回合法密文原共享秘密：[security-diagnostics.json](evidence/security-diagnostics.json)。这一项失败，不属于功能通过范围。
- 合法解封装的 ASan 检查失败：官方 `kem.c:76` 无条件读取私钥之前 16 字节：[original-probe-asan.log](evidence/original-probe-asan.log)。

上游还保留 `cmov(buf, ...)` 未将拒绝结果写回 `ss` 的错误；未调用的确定性 `mdkem_enc` 也保留 16 字节缓冲区接收 32 字节哈希输出的问题。本适配只调用 `mkem_enc`。历史 `local-fix1` 能改变上述行为，但正常合法往返不需要它，本次不应用。候选行明确保留 `security_validation_status=fail`、`ind_cca=false`、`upstream_known_issues` 和验证范围；`primitive_status=pass` 只表示合法密文与 ABI 功能通过。

官方规范 PDF 第 15 页（正文第 13 页）§4 声明 Aigis-Enc+-512 的经典/量子目标为 128/80 位，与 `PARAMS=1` 的维度及输出尺寸相符。`oqs_level=1` 仅是按该声明保守映射的配置档位，`nist_level=null`；不代表此实现通过安全验证。证据位置包含在 [result.json](result.json) 中。实际 TLS 握手及 HTTPS 由统一运行时另行验收，此目录没有提前标记通过。

在仓库根目录的 WSL 中重建：

```sh
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile original
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile sanitize
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile spec
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile check
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_kem/Justfile lint
```

`sanitize` 目标保存真实失败返回码和日志后完成取证；其目标退出成功仅表示报告写入完成，不能视为 ASan 通过。`check` 不输出或保存密钥、共享秘密，仅记录计数、来源和失败状态。
