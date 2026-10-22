# NEV / NSS-HQC 首批原语适配

本目录只实现统一 NGCC 原语 ABI；未实现 OpenSSL Provider、TLS 码点、证书或 TLS 握手，不能据此标记 `tls_pass`。

## 运行

在 `ngcc-pilot` 根目录运行：

```bash
python3 adapters/other_kem/build.py
```

可用 `--algorithm nev`、`--algorithm nss_hqc`、`--cc /path/to/gcc`、`--output-dir /path/to/modules`。脚本不联网、不安装系统依赖，不执行原始 Makefile 中的 KAT/测速主程序。提供的 CMakeLists.txt 可由根工程 `add_subdirectory(adapters/other_kem)` 引入；当前环境没有 CMake，实际验证使用 Python + GCC 路线。

| 项目 | NEV | NSS-HQC |
|---|---|---|
| `algorithm_id` | `NEV` | `NSS-HQC` |
| `parameter_id` | `NEV-C1` | `HQC-128` |
| `implementation_id` | `Reference-SHA3` | `Reference` |
| 产物 | `build/modules/ngcc_nev_reference.so` | `build/modules/ngcc_nss_hqc_reference.so` |
| 唯一导出 getter | `ngcc_nev_get_v1` | `ngcc_nss_hqc_get_v1` |
| 公钥字节 | 615 | 3713 |
| 私钥字节 | 1246 | 3777 |
| 密文字节 | 615 | 5185 |
| 共享秘密字节 | 16 | 32 |

上述尺寸来自实际构建后 getter 返回的 descriptor，并非以算法名称推算。

## NEV 的具体选择

使用原始目录 `upstream/NEV/Implementations/Reference_Implementation/NEV-C1`，严格复用其默认 SPEED 目标对应配置：`PARAMS=10`、`USE_SHA3`，即 `N=512, q=769, COMPRESS=0`。这里 **NEV-C1 并不是 PARAMS=1**：`PARAMS=1` 对应另一个压缩配置 `NEV-512-769-C` / `NEV-C1-c`。选择 C1 的依据是原 Makefile 的默认目标和现成的未压缩序列化，不引入另一套参数或压缩分支。

原始 Makefile 的 KAT 目标使用 `USE_ICCS`，SPEED 目标使用 `USE_SHA3`。本适配保留官方已有的 SHA3 运行分支：`Hash=sha3_128`、`Hash2=sha3_256`、`KDF=shake128`，其中 `sha3_128` 是提交包自身实现，不宣称其为标准 SHA3 函数名。未把 ICCS correctness-only 伪哈希/伪 XOF替换进运行路径，也没有将现有 ICCS KAT 文件当成 SHA3 分支的 KAT 已通过证据。

编译原始 `poly.c ntt.c owpke.c verify.c sample.c pack.c cca.c cpa.c symmetrics/hashkdf.c symmetrics/fips202.c`，排除 `randombytes.c`、`kat_test/*` 和 `speed_test/*`。

包装原始 `kem_cca_keygen(pk,sk)`、`kem_cca_enc(ss,ct,pk)`、`kem_cca_dec(ss,ct,sk)`。第三个接口原来没有 const 标记，适配器复制 ct/sk 到局部数组后调用，随后擦除局部私钥，保证 ABI 的输入只读约定。该复制成本属于初适配开销。

NEV `cca.c` 原始解封装在重加密比较失败时返回非零且不写共享秘密。本适配保留该行为，映射为 `NGCC_ERR_INVALID`。**没有添加新隐式拒绝机制，也没有把错误当成功返回全零密钥。**TLS 层应尊重此原始行为；若未来要更改拒绝方式，应作为单独的算法/实现变更审查。

后续 liboqs 胶水必须将 `NGCC_OK` 映射为 `OQS_SUCCESS`，将 `NGCC_ERR_INVALID` 或其它非零返回映射为 `OQS_ERROR`。Provider 只在 `OQS_SUCCESS` 时返回 OpenSSL 成功值 `1`，否则返回 `0` 并传播失败；不能使用未成功产生的共享秘密继续派生 TLS 密钥。

NEV `randombytes` 的原函数返回 `void`，无法传播熵源错误。适配器对当前 KeyGen/Encaps 的纯栈调用路径建立线程局部 `setjmp/longjmp` 失败边界，OS 熵源失败时返回 `NGCC_ERR_INTERNAL` 并擦除输出。当前上游在随机数调用外围没有堆分配；若更新上游，此假设需要重新核对。未通过 getter 暴露内部原函数。

## NSS-HQC 的具体选择

使用原始 `Implementations and Test_Vectors/Implementations/Reference_Implementation/HQC-128` 中的 `nss_hqc_core.c` 与 `code_layer.c`。直接包装 `nss_hqc_keygen/enc/dec`；原始 `KEM_AlgorithmInstance.c` 只是转发到这三个函数，因此没有必要再链接其 KAT 导向的接口层。

原核心内置的 SHAKE256、SHA3-512 和域分离均保持不变。核心通过 `get_random_number(&drng_algorithm, ..., bits)` 请求运行时随机数；本适配提供隐藏的 OS 熵源桥，检查 bit 长度为整字节后调用 Linux `getrandom()`，不链接 `drng.c` 或 KAT 主程序。隐藏的 `drng_algorithm` 只满足原符号依赖，桥函数不读取或修改它。

核心文件本身含有 KAT seed 函数，但未暴露在动态模块 ABI 中，且 KAT seed 状态始终未启用；链接器使用隐藏符号和节回收移除不被运行接口引用的测试函数。运行时不会调用确定性 KAT 熵源。

原始 GF 查表初始化使用无锁全局静态状态。Reference 适配器在三个公开操作外围加一个互斥锁，保证同一模块被并发调用时不竞争初始化；这会串行执行 NSS-HQC 操作，**不能把该初适配的吞吐量当成已优化并发实现**。

原始解封装在失败时计算并写入 hash 派生的 rejection secret，同时返回 `NSS_ERR_DECAP=-1`。适配器原样保留输出并返回 `NGCC_ERR_INVALID`。因此它具有拒绝密钥输出，但其 C API 仍显式报告失败，不应标成“调用端无法观察失败”的完全隐式拒绝接口。

后续 liboqs/provider 映射同样是 `-1 → NGCC_ERR_INVALID → OQS_ERROR → provider 返回 0`。**输出缓冲区里存在一个与原密钥不同的 rejection secret，不代表本次调用成功。**握手必须依据返回值失败，不能因为 NSS-HQC 写入了新字节就把 `-1` 改成成功。若算法规范最终要求隐藏失败指示，需要由算法方确认并单独更新实现，不能由适配 Agent 自行改造。

原包 README 明确记录：`k1=16` 与 `kappa=256` 的消息长度解释还需要算法组最终确认；`params.h` 也带有 provisional 标注；Optimized_Implementation 暂为与 Reference 相同的可移植基线。本适配没有自行调整这些参数。原语冒烟检查通过不能消除这些上游语义待确认事项。

## 验证与范围

实际工具链：GCC 13.3.0，Linux x86-64。公共 flags 为 `-O3 -fomit-frame-pointer -march=native -mno-avx512f -fPIC -fvisibility=hidden`，另加 C11、节回收及 `-Wl,-z,defs`。每个库通过 linker version script 只导出一个 getter。两者都无需链接 OpenSSL，未使用系统 OpenSSL 3.0 伪装为项目的 OpenSSL 3.5.9 TLS 环境。

已执行：

- 两个共享库均编译、加载成功。
- 每个算法 16 次独立随机 KeyGen/Encaps/Decaps，所有返回值为 0 且双方共享秘密相等。
- 改动密文一个 bit 后均返回 `NGCC_ERR_INVALID`；NEV 的输出保持调用前值，NSS-HQC 输出变为拒绝密钥，与上游代码行为吻合。
- 密文长度少 1 字节时返回 `NGCC_ERR_INVALID`；共享秘密缓冲区少 1 字节时返回 `NGCC_ERR_BUFFER`。
- `nm -D --defined-only` 验证每个库仅导出自己的 getter。

证据：`logs/other_kem_build.json`、`logs/other_kem_nev_build.log`、`logs/other_kem_nss_hqc_build.log`、`logs/other_kem_smoke.json`。

未执行：完整 KAT 比较、正式解密失败概率测量、侧信道审计、完整安全评估、OpenSSL EVP 测试、TLS 握手、Nginx/curl 集成。未修改任何 upstream 原始文件。
