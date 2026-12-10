# openHiTLS 后端

实验页面中的 `openhitls` 使用 **openHiTLS 0.4.0-alpha17**。项目固定了官方 Git 标签、提交 `75e368c20dbdaf63125e9ccb5937747e0f65eafb` 和源码归档 SHA-256。选用此预发布版是为了使用其默认 provider 已注册的 ML-DSA TLS 1.3 签名方案。[上游固定版本](https://github.com/openHiTLS/openHiTLS/tree/openhitls-0.4.0-alpha17)

## 算法来自哪里

| 参数 | openHiTLS 调用的实现 |
| --- | --- |
| ML-KEM 512/768/1024 | openHiTLS 原生 ML-KEM。兼容层注册纯 KEM 的 TLS 组 0x0200–0x0202 |
| ML-DSA 44/65/87 | openHiTLS 原生 ML-DSA 和原有 SignatureScheme 0x0904–0x0906 |
| SLH-DSA 的 12 个 SHA2/SHAKE 参数 | openHiTLS 原生 SLH-DSA；兼容层注册项目使用的实验签名编号 |
| Falcon 512/1024、HQC 1/3/5 | 已登记的 NIST Reference C 共享模块 |
| NGCC 的 376 个参数集 | OpenSSL + OQS 和铜锁也使用的同一路径、同一摘要的 Reference C 模块 |

`libngcc_provider.so` 实现 openHiTLS 的密钥管理、KEM、签名、证书密钥解码及 TLS 能力注册。共享模块只通过项目的字节 ABI 调用。原生算法在选择项中使用 openHiTLS 版本，共享模块使用自己的源码提交或归档摘要；实际注册情况可以检查 `provider-build-report.json` 的 `implementation_source` 和 `implementation_version`。

纯 ML-KEM 的 TLS 层和原生 ML-KEM 密钥序列化层使用了不同的公钥参数名。构建时的 [小补丁](mlkem-tls-key.patch) 允许同一组原生公钥读写函数接受两种参数名。长 SLH-DSA 签名需要超过默认 20 KiB 的握手消息缓冲区，构建使用上游的 `HITLS_HS_BUFFER_SIZE_LIMIT` 将其设为 4 MiB。项目算法使用现有 OID 和线上编号。[openHiTLS provider 接口](https://github.com/openHiTLS/openHiTLS/blob/openhitls-0.4.0-alpha17/include/crypto/crypt_eal_implprovider.h)

## 在 WSL 构建和验证

从项目根目录运行。需要项目固定的工具链、已构建的 NGCC 和 NIST 共享模块，以及本项目用于签发测试证书的 OpenSSL 环境。构建过程中获取并校验 openHiTLS 源码，产物统一放在 `.runtime/tls-hitls/`。重建前先结束使用该前缀的实验。[NGCC 模块构建](../ngcc/README.md) · [NIST 模块构建](../nist/README.md)

```bash
J=.runtime/tools/just
$J --justfile native/tls_hitls/Justfile build
$J --justfile native/tls_hitls/Justfile provider
$J --justfile native/tls_hitls/Justfile transport-build
$J --justfile native/tls_hitls/Justfile verify
$J --justfile native/tls_hitls/Justfile interop
$J --justfile native/tls_hitls/Justfile managed-check
$J --justfile native/tls_hitls/Justfile matrix-check
```

`verify` 通过 openHiTLS 两端的真实 TLS 1.3 握手、证书与主机名检查、HTTPS 应答建立验证记录。`managed-check` 使用临时数据，通过项目工作进程、TLS 网关和接收端确认一批 100 条消息。

准备好 OpenSSL + OQS 和铜锁运行时后，`interop` 分别用 Aigis-Sig/Aigis-Enc 和 ML-DSA-65/ML-KEM-768 交换客户端、服务端角色，将结果写入 `interop-report.json`。`matrix-check` 检查三个运行时的产物、376 个 NGCC 共享模块的路径和摘要，并逐项核对算法选择页中的 23 个 NIST 参数、实现来源和版本。[OpenSSL 构建](../tls_reference/README.md) · [铜锁构建](../tls_tongsuo/README.md)

## 实验范围

工作台可以提交 openHiTLS 的 TLS 1.3 探索组合，历史通过记录提供配置预设。能力注册、TLS 握手成功和 HTTPS 请求成功分别记录。公钥尺寸超过 TLS KeyShare 上限的参数仍可在目录中选择，执行失败原因会记录在对应组合。当前 WSL 隔离网络助手仅登记 OpenSSL + OQS，openHiTLS 在该环境下可使用本机网络。

证书签发使用项目内的 OpenSSL CLI，原生 ML-DSA/SLH-DSA 使用标准算法 OID，NGCC/Falcon 使用既有共享模块的证书编码。openHiTLS 客户端与服务端通过 `libhitls_tls` 和其 PKI 接口执行握手、收发密文、验证证书链和主机名；HTTP 请求与响应由项目的本机实验传输层处理。运行时的证书工具、TLS 库和实际选定算法版本分别留痕。
