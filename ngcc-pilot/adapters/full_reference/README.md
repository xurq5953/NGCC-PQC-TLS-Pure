# 全量 Reference C 适配

此目录从已锁定的官方 ZIP 中校验/解出原始源码，用独立 ABI 包装接入系统随机源。算法源文件与 ZIP 逐字节相同；编译使用 `-march=x86-64 -mno-avx`，不选择优化版、AVX2 或算法汇编。

| 构建入口 | 参数 | 原语结果 |
| --- | --- | --- |
| `build.py` | TRINE-128-balanced / NEV-C1 / NSS-HQC-128 的官方 SHA3/SHAKE Reference | 均通过 |
| `more.py` | Phoenix-SHAKE-128f、Lore-L1-SHAKE、WeaverKEM-128-SHAKE、Scloudplus-128-SHAKE | 均通过 |
| `more.py` | FLIT-FIPS202-REF128、PolarLAC-128-SHAKE、MAMBA-Viper-128-SHAKE、MAMBA-Frost-128-SHAKE | 均通过 |
| `more.py` | QCTM-128 | 通过；公钥 167987 字节超出 TLS 字段，禁用 TLS |
| `more.py` | DKEM-128 / DKE_HASH=2 / DKE_FORCE_SCALAR | 原包仅含 FIPS202 声明，缺少实现，链接失败 |
| `pike.py` | QIMEN-PIKE / PIKE_BUILD_TYPE=ref / SHAKE / 无汇编 GMP | 构建通过；原语在 `ec/ref/ecx/biextension.c:185 point_ratio` 断言失败 |

`kem_adapter.c` 负责不同官方 KEM ABI 的参数顺序、长度/容量检查和错误码；`phoenix_adapter.c` 保留官方变长签名；`pike_adapter.c` 适配动态查询尺寸的 KEM 接口。所有成功项都经过密钥生成、签名/验签或封装/解封装、篡改、容量/长度及唯一导出符号检查。隐式拒绝算法还验证损坏密文产生不同且可重复的拒绝秘密，不改变原算法拒绝行为。

MAMBA-Frost 选择官方 `OPT_LEVEL=REFERENCE` 对应的 `frost_macrify_reference.c`、SHAKE128 矩阵后端和纯 C AES；不编译随包 SHAKEx4/AVX2 文件。Scloud+ 使用官方 `_shared/scloudplus_core/ref`、common 和 `SCLOUDPLUS_FAMILY_SHAKE` 分支。FLIT 的 Reference FIPS202 源码位于 `Additional_Implementation/FLIT_FIPS202_REF128`，没有选择同目录的 OPT 版本。PolarLAC 使用官方 `BIT_USE_SHAKE=1` 与官方 OS 随机路径。

在仓库根目录、WSL 中执行：

```sh
.runtime/tools/just --justfile ngcc-pilot/Justfile reference-adapters
.runtime/tools/just --justfile ngcc-pilot/Justfile more-reference
.runtime/tools/just --justfile ngcc-pilot/Justfile more-reference Lore
.runtime/tools/just --justfile ngcc-pilot/Justfile pike-reference
.runtime/tools/just --justfile ngcc-pilot/Justfile collect-reference
```

最后一项仅输出汇总和报告；统一集成者在其他 Agent 冻结模块后使用 `collect-reference --write` 发布注册表。QIMEN 的纯 C GMP 前缀由 `adapters/more_signatures/Justfile gmp` 构建，禁止退回系统汇编 GMP。

`result.json`、`more-result.json`、`pike-result.json` 记录真实原语状态；`build/*/build.json`、`primitive.json` 和 `evidence/` 记录命令、源码摘要与退出码。模块和原始包摘要由全量 collector 核对。`security-claims.json` 位于 pilot 根目录，给出官方参数强度出处；其声明不是独立安全评估。

`inspect.py`、`check_alternatives.py` 和 `read_zip.py` 用于记录全 75 项的 Reference 哈希调用路径。默认 Makefile 使用 ICCS 不等于不存在官方其他分支；反之，包里含 FIPS202 文件也不等于算法实际调用它。`key_exchange_review.py` 将额外 9 个独立密钥交换协议单独记录，当前签名/KEM ABI 不伪装这些会话协议。
