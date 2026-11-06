# 用同一套 NGCC 算法运行铜锁与 OpenSSL

实验配置中的 `oqs-reference` 对应 OpenSSL + OQS，`tongsuo` 对应铜锁 8.5.0。两个后端分别编译自己的 libssl、libcrypto、provider、curl 和 Nginx，使用同一份 NGCC 算法共享库。一次实验选定一个后端，客户端、网关、证书签发和运行记录都使用该后端。

铜锁上游另行提供 NGCC-provider。其私用 NamedGroup、SignatureScheme 和证书 OID 有自己的分配。本项目保留现有算法标识和线上编码，互通范围是安装本项目兼容层的两端。直接使用上游 NGCC-provider 的客户端需要另行对齐编码并验证。[铜锁 8.5.0](https://github.com/Tongsuo-Project/Tongsuo/releases/tag/8.5.0) · [上游 NGCC-provider](https://github.com/Tongsuo-Project/NGCC-provider/tree/36bd5e201c95a8d146aafe2df089f43718ff75f7)

## 在 WSL 中构建

为实验页面启用铜锁原生 NIST 支持时，依次运行下列命令。ML-KEM、ML-DSA、SLH-DSA 的 18 个参数使用铜锁默认 provider。构建步骤为 SLH-DSA 注册本项目的 12 个私用 TLS 签名编号。Falcon 和 HQC 的 5 个参数使用项目的共享模块。NGCC 参数也继续使用同一批模块。

```bash
J=.runtime/tools/just
$J --justfile native/tls_tongsuo/Justfile nist build
$J --justfile native/tls_tongsuo/Justfile nist provider
$J --justfile native/tls_tongsuo/Justfile nist transport
$J --justfile native/tls_tongsuo/Justfile nist verify
```

产物和证据位于 `.runtime/tls-tongsuo-native/`。完成全部 23 个 NIST 参数和 NGCC、混合握手对照验证后，实验使用该前缀。额外组合可通过 `nist verify --pair SIGNATURE_ID KEM_ID` 加入验证批次。下文中的 `build/provider/transport-build/verify --interop` 则用于复现原有 Reference-only 实验及跨库测试。

在已经配置好项目工具链的 WSL 仓库根目录运行。已有 OpenSSL + OQS 实验环境可以直接复用算法模块。全新检出时，先按项目锁文件准备 liboqs、oqs-provider、curl 和 Nginx 的源码。按 `ngcc-pilot/registry.json` 中各族的构建配方准备基线模块和 GMP，再构建 NGCC 参数模块与 NIST 模块。[基线签名与 GMP](../../ngcc-pilot/adapters/more_signatures/README.md) · [NGCC 参数模块](../ngcc/README.md) · [NIST 参数模块](../nist/README.md) · [原有 OpenSSL 后端](../tls_reference/README.md)

```bash
J=.runtime/tools/just
$J --justfile native/tls_tongsuo/Justfile build
$J --justfile native/tls_tongsuo/Justfile provider
$J --justfile native/tls_tongsuo/Justfile transport-build
$J --justfile native/tls_tongsuo/Justfile verify --interop
```

`build` 获取铜锁 8.5.0，核对提交 `80cfbe3eb194a4d30da90742273c305ad4d096be` 和源码归档 SHA-256。产物在 `.runtime/tls-tongsuo/install`。两套 TLS 库的共享对象文件名相同，每个子进程独立设置 provider 配置和库搜索目录。重建某个前缀时，先结束正在使用该前缀的实验。

## 验证与实验

`verify` 默认交叉组合 Aigis-Sig+-I、BiT-128 与 Aigis-Enc+-I、NEV-C1，在铜锁上验证四组纯 PQC TLS 1.3 握手和 curl/Nginx HTTPS 请求。加上 `--interop` 需要已有 OpenSSL + OQS 前缀，还会逐组验证 OpenSSL 自连，以及两库互为客户端和服务端。检查覆盖签名和 KEM 的模块文件与摘要、实际 NamedGroup、CertificateVerify 编号、PQC CA 与叶证书、主机名和 HTTP 响应。

要验证其他参数，使用 NGCC 注册表中的签名和 KEM 标识。可以重复指定 `--pair`。每次验证发布本次通过的默认组合和额外组合，旧的额外组合若仍需出现在菜单中，应一并列出。

```bash
.runtime/tools/just --justfile native/tls_tongsuo/Justfile verify --interop \
    --pair aigis-sig-aigis-sig-ii aigis-enc-ii-sha3
```

在实验配置的 **TLS 库** 中选择 **Tongsuo TLS**，使用 **纯 PQC** 模式和 **本机** 网络，选择验证过的签名与 KEM 组合。选择项依据铜锁自己的 `validation-report.json`。报告过期或某组验证失败时，该组合不会进入菜单。三份构建报告以及 `handshake-report.json`、`application-report.json` 均在 `.runtime/tls-tongsuo/`。本轮覆盖 TLS 1.3；混合组、TLCP、SM2 TLS 认证和网络损伤实验不在铜锁已验证范围内。

## 接入另一种 TLS 库

1. 从 `ngcc-pilot/registry.json` 和 `parameter-registry.json` 读取同一参数记录。`native.ngcc.modules.reference_modules` 校验模块摘要，`module_spec` 生成 C 加载描述符。
2. 通过 `ngcc_module_open` 加载并核对 ABI、算法身份、参数、回调和缓冲区长度。调用描述符上的 `keypair`、`encaps/decaps` 或 `sign/verify`。模块句柄应覆盖所有回调的生命周期。[加载接口](../../ngcc-pilot/include/ngcc_module.h) · [字节 ABI](../../ngcc-pilot/include/ngcc_adapter.h)
3. 在新库中绑定自己的 TLS 注册、证书编码和握手回调。支持 OpenSSL provider 接口的库可以复用这里的 provider 构建器；接口不同的库可以直接消费模块 ABI。为新后端注册独立的运行时、传输命令和握手验证，按实际通过的组合开放实验。
