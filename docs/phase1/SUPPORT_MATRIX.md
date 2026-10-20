# 能力与来源矩阵

> 表中的条目来自当前仓库的注册清单、profile 与锁文件。网页实际可用性以目标实例的实时 `/capabilities` 和门禁证据为准；文档里的注册项本身不证明 binary 在当前目标实例构建、self-test 或运行成功。

## 付款签名与独立 KEM

|能力|注册三元组|类型 / 来源|演示语义|
|---|---|---|---|
|ECDSA 基线|`ecdsa / p256-sha256 / openssl-auto`|签名；OpenSSL 3.5.9，`openssl-auto`|经典基线；DER 签名长度可变。|
|ML-DSA|`ml-dsa / 65 / liboqs-auto`|签名；liboqs 0.16.0|付款签名能力；只有 runtime capability 表示 available 时可选择。|
|Aigis-sig|`aigis-sig / mode2-sm3 / pqmagic-ref`|签名；固定 PQMagic commit `b9ea5ce134966b8f90d637bab97178a92ae130f3`，`std` / ref 实现|参数集为 MODE2，SM3 上游默认后端；源码清单未登记 AVX2 实现，不得暗示有 AVX2。|
|ML-KEM|`ml-kem / 768 / liboqs-auto`|KEM；liboqs 0.16.0|独立 keygen / KEM roundtrip 能力，不是付款签名能力，也不代表 TLS Profile 已用它。|

工作台从当前服务能力列表动态取得签名选项。`available=false`、无 registration 或未证明的实现必须保持不可选，并显示服务端原因。ML-KEM 是 `kind=kem`，从付款签名列表排除。

AVX2 实现命中、其他 CPU 或硬件支持均按实际能力证据判断；未验证的实现不可声明支持。本阶段未测 CPU 利用率、P99、FPGA 或 HSM，不代表已满足全部赛题硬件要求。

## TLS Profile

|Profile|协商预期|公共策略/边界|
|---|---|---|
|`tls-classical-v1`|TLS 1.3；`X25519`；`TLS_AES_128_GCM_SHA256`；端点 ref `p05-gateway-classical-20443`|验证对端和主机名；server 证书公钥类型 ECDSA P-256；关闭 early data 和 session resumption；每包 fresh connection。|
|`tls-hybrid-v1`|TLS 1.3；`X25519MLKEM768`；`TLS_AES_128_GCM_SHA256`；端点 ref `p05-gateway-hybrid-21443`|同样验证对端和主机名；server 证书公钥类型仍为 ECDSA P-256；关闭 early data 和 session resumption；每包 fresh connection。|

Profile 独立于付款签名三元组。`tls-hybrid-v1` 的预期 group 是混合 key exchange group；不能称为“纯 PQC TLS”。TLS CertificateVerify 算法不是当前 `profiles.json` 所证实的量，不能由服务器证书公钥类型推断。

## 冻结来源与许可证提示

|依赖/来源|锁定版本或 commit|锁中许可证说明|
|---|---|---|
|FastSoyAdmin|`release/v1.0.0-beta.4` / `db7a5f560e571d60d83d152cdf8abbc3cb5866f8`|MIT；这是 prerelease tag。|
|OpenSSL|`3.5.9` / `45e844fa2a14ec92d146bd8f5778ac130b6625fb`|Apache-2.0。|
|liboqs|`0.16.0` / `5a1a854b0dc9f2141bdc771c555ee60c37950183`|MIT，包含上游子组件 notices。|
|oqs-provider|`0.11.0` / `a635e341d6a4624d9bba36d158804762f316fe5e`|MIT。|
|OQS curl|`curl-8_14_0` / `4dacb79fcdd9364c1083e06f6a011d797a344f47`|`curl`；发行材料保留对应上游许可证及 notices。锁定可执行版自报 `8.14.0-DEV`。|
|Nginx|`release-1.28.3` / `9b958b000776c88036cd800c66e7e4ad39e6fd41`|BSD-2-Clause。|
|Redis|`7.2.16` / `335554f18caf7bbf6b0ac2b3548133d750f00a1b`|BSD-3-Clause。|
|PQMagic|`b9ea5ce134966b8f90d637bab97178a92ae130f3`|源选择记录声明 Apache-2.0；归档许可证需随包核对。|
|uv / just|`0.12.22` / `1.58.0`|MIT OR Apache-2.0 / CC0-1.0。|
|Node / pnpm|`v24.16.0` / `v12.8.0`|MIT with bundled third-party notices / MIT。|
|Python|`3.12.15`|PSF-2.0 with included notices。|

`oqs-demos` 在锁定 commit 的许可证为 `NOASSERTION`，只作为参考并明确排除交付。不能从 `source-selection.json`、表格或历史 report 手工推断当前 gate PASS；P10-G06 要在实际展开包中核对许可证、来源、hash 和排除项。

## 实验控制扩展 1.1.0

核心签名与结果契约仍为1.0.0。批次管理、多签名/密钥建立/场景选择、B×S×K×F矩阵、组级幂等、延迟物化与完整分页结果使用控制扩展1.1.0。当前TLS绑定仍仅X25519与X25519MLKEM768。安全分类按精确算法/参数关联来源；元数据包含某个等级不表示当前原生库或TLS已接入它。Aigis MODE2 SM3来源未登记时显示未知，不套用其他Aigis参数声明。
