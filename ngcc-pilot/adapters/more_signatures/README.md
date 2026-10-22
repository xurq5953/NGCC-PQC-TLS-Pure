# 追加签名 Reference C 适配

从 `full-catalogue.json` 的官方 ZIP 和 SHA256 中提取指定源码。适配器只处理长度/返回值、签名封装和系统随机源，不修改官方密码算法。

| 算法 | 路径及参数 | 非 ICCS 路径 | 结果 |
| --- | --- | --- | --- |
| GreatWall | `Reference_Implementation/GreatWall128f` | SHA3 随机预言机、SHAKE 叶 PRG、官方纯 C AES PRG | 原语通过 |
| Rhyme | `Reference_Implementation/Rhyme-SHAKE/Rhyme-SHAKE-128` | `RHYME_NO_AES`、官方 SHAKE | 原语通过 |
| Lynxer | `Reference_Implementation/Lynxer-160f` | 官方 `XOF=SHAKE` 路径，未定义 `XOF_PSEUDO` | 原语通过 |
| ReSolveD-alpha | `Reference_Implementation/ReSolveD-alpha-160f` | 官方 `XOF=SHAKE` 路径，未定义 `XOF_PSEUDO` | 原语通过 |
| SHUTTLE | `Reference_Implementation/SHUTTLE-128` | 官方 `SHA3_MODE`、标量 FIPS202 + `ntt_ref.c` | 原语通过 |
| SQIsign2D-push12 | `Implementations/sqisign2d_lvl1` 中 CMake `SQISIGN_BUILD_TYPE=ref` | `ENABLE_ICCS_KAT=OFF`，官方 SHAKE + 系统随机源 | 构建通过；原语触发官方密钥编码互素性断言，禁止启用 |

Lynxer/ReSolveD 的官方 Reference 随包 SHAKE 文件名带 `opt64`，内容是纯标量 C Keccak 和 `times4-on1` 四次串行封装，不是 AVX2 算法实现。本目录不使用 `-march=native`、AVX2/AVX512、AES-NI、PCLMUL、CPU 分派或手写汇编。Reference 编译中禁用 GCC 自动向量化。

SHUTTLE 官方 Reference Makefile 默认 ICCS，但原始 `xof.h`、`symmetric.c` 和 `fips202.c` 已提供 `SHA3_MODE`；本适配仅选该官方分支，不编译 Additional 中的 AVX512 实现。GreatWall 原始 API 输出 `M || signature`，适配层拆出签名，验证时恢复该格式。

SQIsign 原语进程以 `SIGABRT` 退出，位置 `src/sqisign.c:439`：`secret_key_encode` 的 `!ibz_cmp(&gcd, &ibz_const_one)` 断言失败。没有关闭断言，没有替换算法。其依赖 GMP 6.2.1 来自 GNU 官方归档，SHA256 为 `fd4829912cddd12f84181c3451cc752be224643e87fac497b69edddadc49b4f2`；使用 `--disable-assembly --disable-shared --enable-static --with-pic` 构建，以免系统 GMP 自动调用汇编。

另已核查 Octarine 的非 ICCS Additional：Makefile 明确 `-mavx2 -mbmi2`，算法源包含 `ntt.S`、`intt.S`、`pointwise.S`、`poly_avx.S`、`packing_avx.S`、`crt_avx.S`，不属于允许的 Reference C 路径。不能因为随包存在 `fips202.c` 就标记它可用。

在 WSL 仓库根目录通过本目录 Justfile 执行 `build`、`gmp`、`sqisign`、`finalize`。`result.json` 供全量 registry 合并；`evidence/` 保存构建命令、官方源哈希和独立子进程原语检查。所有状态仅表示原语检查，TLS 握手另行验证；没有从参数名称推测 NIST 安全类别。

安全声明来自原始 ZIP 内规范与源文件，具体位置保存在 `security_claims.py` 和结果中的 `security_claim_evidence`。GreatWall/Rhyme/SHUTTLE 经典声明为 128 位，Lynxer 首档为经典 160 / 量子 80 位，ReSolveD-alpha 按官方补充表的 NGCC 目标保守记录经典 128 / 量子 80 位。GreatWall 主规范声明 128 参数为经典 128 / 量子 68 位，但补充说明将其列为额外参数，不作为三个 NGCC 评估档位的代表。上述参数均不冒充正式 NIST 类别：`nist_level=null`；provider 的 `oqs_level=1` 只是由明确经典安全声明映射的保守工程档位，`security_level_basis=claim_floor_mapping` 明确记录这一点。
