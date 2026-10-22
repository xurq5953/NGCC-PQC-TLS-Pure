# NIST 官方 Reference C 接入

本目录构建 5 个算法家族、23 个参数集的隔离共享库，暴露项目现有 `ngcc_algorithm_v1` ABI。签名用于 TLS 身份认证，KEM 用于 TLS 密钥交换。`catalog.declarations()` 是不加载动态库的页面声明；`catalog.algorithms()` 合并 `registry.json` 中的实际构建和原语结果。TLS 握手结果由 TLS 后端单独记录，`tls_eligible` 仅表示允许进入该验证阶段。

| 算法 | 参数 | NIST 安全类别 | 官方参考来源 |
| --- | --- | --- | --- |
| ML-KEM | 512 / 768 / 1024 | 1 / 3 / 5 | [CRYSTALS Kyber ref](https://github.com/pq-crystals/kyber/tree/3edd5af5991927164edd4aacebfcbee00b8064e7/ref) |
| ML-DSA | 44 / 65 / 87 | 2 / 3 / 5 | [CRYSTALS Dilithium ref](https://github.com/pq-crystals/dilithium/tree/d35ba3fe5449bee3e6d43e1f296c3ca818bd36be/ref) |
| HQC | 1 / 3 / 5 | 1 / 3 / 5 | [HQC 官方提交](https://gitlab.com/pqc-hqc/hqc/-/commit/161cd4fdf6b4a5198cf40b3a1243f9f27f13e03d)，由锁定 liboqs 0.16.0 携带的 `pqc-hqc_hqc-*_ref` |
| Falcon | 512 / 1024 | 1 / 5 | [Falcon 官方 Reference 20211101](https://falcon-sign.info/Falcon-impl-20211101.zip) |
| SLH-DSA | SHA2、SHAKE 各 128s / 128f / 192s / 192f / 256s / 256f | 1 / 1 / 3 / 3 / 5 / 5 | [SPHINCS+ 官方 consistent-basew 分支 ref](https://github.com/sphincs/sphincsplus/tree/129b72c80e122a22a61f71b5d2b042770890ccee/ref) |

ML-DSA-44 的正式类别为 2；Falcon 没有类别 3 参数。HQC 和 Falcon 是 NIST 选择的算法，不将它们标记为已经发布的 FIPS 算法。SLH-DSA 只接 pure 形式；SHA2、SHAKE 和 s/f 是参数选择，不额外创建算法家族。

## Reference 保证和适配边界

- ML-KEM、ML-DSA 使用原作者 `ref/`，不使用 liboqs 0.16.0 默认的 `mlkem-native` / `mldsa-native`。保留上游文件原样，外部 ABI 做长度检查和空签名上下文传递。
- Falcon 使用官方参考库的整数模拟浮点路径：`FALCON_FPEMU=1`、`FALCON_FPNATIVE=0`，明确关闭 AVX2、FMA、Cortex-M4 汇编、ChaCha20 keygen 替代及未对齐访问快捷路径。
- HQC 强制 `HQC_ARCH_REF=1`。liboqs 携带的上游 API 原有 SHA3 调用通过本目录的 shim 连接官方 CRYSTALS Reference SHA3，SHAKE 连接官方 SPHINCS+ Reference SHAKE。增量 SHA3 输入仅做拼接，未修改 HQC 算法。随机字节用 `getrandom`，不使用 KAT RNG。
- SLH-DSA 使用官方 `consistent-basew` 提交，**不能使用 master 冒充 SLH-DSA**：master 的 FORS 位序仍为 SPHINCS+。外部适配仅补充 FIPS 205 纯签名的 `0x00 || ctx_len || ctx || M`，TLS 上下文为空。未修改官方 FORS 或其他算法实现。
- 编译源文件为显式 C 文件列表；禁用 GCC 自动向量化、AVX、AVX2、AES 指令、PCLMUL。模块不链接 libcrypto 或 liboqs，不使用运行时 CPU 分派，不包含 ICCS 路径。普通 C 编译器优化 `-O2` 不代表使用上游 optimized 实现。
- 每个 `.so` 只导出一个 descriptor getter。所有官方源码包 SHA256、源文件 SHA256、编译命令和模块 SHA256 都有记录。HQC 的 archive SHA256 指锁定 liboqs 的 Git archive，并同时记录实际 HQC 上游提交。

## 构建和验证

在仓库根目录、WSL 中执行：

```sh
.runtime/tools/just --justfile native/nist/Justfile fetch
.runtime/tools/just --justfile native/nist/Justfile build
.runtime/tools/just --justfile native/nist/Justfile check
```

下载存放 `.runtime/nist/downloads/`，源码解包至 `.runtime/nist/sources/`，共享库在 `.runtime/nist/lib/`，日志在 `.runtime/nist/logs/`。构建前重新校验归档，恢复其中的源码；不修改官方源码。`registry.json` 保存可供 provider 构建读取的确切参数、长度、原语结果、OID、TLS 名字和 getter。

2026-10-22 的 WSL 验证：23/23 keypair、签名验证或封装解封装、篡改拒绝和短缓冲区拒绝通过。18 个已标准化参数（ML-KEM 3、ML-DSA 3、SLH-DSA 12）还通过独立 OpenSSL 3.5.9 原生实现的互操作验证：Reference 签名由原生 OpenSSL 验证；原生 OpenSSL 对 Reference 公钥封装，再由 Reference 私钥解封装。Falcon/HQC 不宣称存在原生 OpenSSL 对照。

ML-KEM/ML-DSA 保留 oqs-provider 的标准名称及 TLS code point。Falcon 沿用 oqs-provider 0.11 的实验名称和分配。HQC 新提交与 SLH-DSA 的 TLS 注册使用本项目私有 code point；这些 TLS code point 不宣称为标准分配。SLH-DSA 的算法 OID 仍使用 FIPS 205 对应的 NIST OID。
