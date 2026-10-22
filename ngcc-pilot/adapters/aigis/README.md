# Aigis 首批原语适配：I / SHA3 / local-fix1

本目录实现 `ngcc_adapter.h` v1 的两个独立共享模块。当前状态是 **primitive_pass**：构建、原语功能、输入边界及针对已发现越界问题的 AddressSanitizer 回归通过。没有实现 OpenSSL provider、证书编解码或 TLS 握手，也没有声称官方 KAT、完整安全审计或生产可用。

## 身份、尺寸与导出

| 项目 | Aigis-Sig+ | Aigis-Enc+ |
|---|---|---|
| algorithm_id | `aigis-sig-plus` | `aigis-enc-plus` |
| parameter_id | `I-sha3` | `I-sha3` |
| implementation_id | `official-88242576a3ae8f9d-reference-local-fix1` | `official-1c053133175cd189-reference-local-fix1` |
| 公钥 / 私钥字节 | 928 / 2800 | 656 / 1456 |
| 签名字节 | 变量长度，最多 2015 | — |
| 密文字节 / 共享秘密字节 | — | 896 / **16** |
| 共享模块 | `build/libngcc_aigis_sig_i.so` | `build/libngcc_aigis_enc_i.so` |
| 唯一动态导出 | `ngcc_aigis_sig_i_get_v1` | `ngcc_aigis_enc_i_get_v1` |

来源是本次下载的官方 ZIP，不是声称已更新的官方 v1.0.1：

- `downloads/Aigis-Sig+.zip`，SHA256 `88242576a3ae8f9d090b0c9045020f04ee9b5ae828e01b839f25267959e9c7ea`。
- `downloads/Aigis-Enc+.zip`，SHA256 `1c053133175cd189fd9f0e058bde684168f55a6fc3871de2a755404a08990186`。

编译使用各包的 `Reference_Implementation/Aigis-…+-I`。Sig 的提交包有重复一层 `Implementations/Implementations/`，路径在 `build.py` 和 provenance JSON 中明确记录。不能把这里的 Plus / I / SHA3 实例注册成项目既有 PQMagic Aigis-Sig mode2 / SM3 实例。

## 构建与复现

在 `ngcc-pilot` 根目录运行：

```sh
python3 adapters/aigis/build.py
python3 adapters/aigis/test.py
python3 adapters/aigis/test_asan.py
```

`build.py` 校验原始 ZIP 摘要，将所需 C/H 文件复制到本目录 `build/` 后应用带前置条件的局部修复。原始 `upstream/` 始终只读。每份 patch、每个使用的原始源码文件、修复前后的文件及最终模块都有 SHA256 记录。被修改的构建副本以 LF 写出；patch 由规范化文本生成，复现应使用此脚本。`--prepare-only` 只准备源码。

已实际使用 GCC 13.3.0 构建；主要选项为 `-O3 -fomit-frame-pointer -march=native -mno-avx512f -fPIC -fvisibility=hidden -std=c11 -Wall -Wextra`，定义 `PARAMS=1 USE_SHA3`。Enc 额外定义 `NGCC_AIGIS_ENC` 用于 RNG 函数原型适配。链接使用 version script 和 `--no-undefined`；`nm -D --defined-only` 验证每个模块仅导出对应 getter。模块使用提交包的 `fips202.c`，无需链接 OpenSSL。

`CMakeLists.txt` 可被根工程 `add_subdirectory(adapters/aigis)` 引用，目标为 `ngcc_aigis_sig_i`、`ngcc_aigis_enc_i`，输出固定在本目录 `build/` 以保持 manifest 路径一致。本环境没有 CMake，因此本轮验证的是 GCC/Python 构建入口，CMake 配置尚未执行。`-march=native` 产物面向本机；发布到其它机器应在那里重新构建并验证。

## 哈希与随机数的选择依据

两份官方规范的 **§5.2** 均以 SHA3 家族作为默认实现。两份原 Makefile 的速度目标 `speed128_sha3` 均定义 `USE_SHA3`；KAT 目标分别定义 `USE_ICCS` 和 `USE_NICCS_API`。本适配选择官方运行/测速的 SHA3 分支，没有把正确性测试的伪 XOF 作为运行时哈希，也没有将 SM3 静默换成 SHAKE。

Sig I 的规范表 3 使用 SHAKE128、SHAKE256、48 字节 SHAKE256 CRH 和 SHA3-256；Enc I 的表 3 使用 SHA3 家族，并定义 16 字节共享秘密，其拒绝函数为 `SHAKE128(s || ciphertext, 16)`。Enc I 的 `Hash-128` 是规范定义的 Keccak 容量 256、后缀 `01`、128 位输出实例，不能随意替换成 SHA3-256 截断。此处保留提交包原 `hashkdf.c/fips202.c`。

原 `randombytes.c`、KAT `rng.c`、DRNG/AlgorithmInstance、KAT main 和 speed main 都不进入模块。`os_random.c` 用 Linux `getrandom()`，处理短读和 EINTR，以线程局部失败标记让 ABI 在熵源错误时返回失败并擦除输出。没有固定种子、测试 DRBG 或 `rand()`。Sig `msig_sign` 是确定性签名，不额外请求随机数。

## 必需局部修复

### Aigis-Sig+

完整补丁为 `patches/aigis-sig-i-local-fix1.patch`，摘要 `1253cf6065f73e34aa0ce68310584b35c029815fc2d1683b4fd58c0d0fc6abf9`。

1. **挑战符号位：** `polyvec.c::unpack_c` 的 `PARAM_C <= 64` 分支把 `signs = 0` 改为 `signs >>= 1`。I 的权重为 24、II 为 44，因此这两个参数都受原分支影响。官方规范 Algorithm 24 在每个位置使用下一个符号位。本轮仅构建 I。该修复改变原始错误实现的输出/兼容性，不能宣称原官方 KAT 已通过，也不能与未修复实现混用。
2. **签名采样越界：** `polyvecl_uniform_gamma1` 的循环已经对 `0 <= i < PARAM_L` 各多项式执行解包，循环外又调用一次 `polyz_unpack(v->vec + i, outbuf)`，此时 `i == PARAM_L`。删除这个冗余调用。I 每个多项式为 512 个 `int32_t`，解包按 15 位读取 960 字节，合法输出数组长度为 `PARAM_L=2` 个多项式；循环外调用会多写整整一个多项式。该问题已由 ASan 在正常签名上复现，修复不改变任何有效向量元素或参数。
3. **验签失败清理：** `msig_verf` 分配 `buf` 后两个早退路径补 `free(buf)`，不改变数学运算或有效输出。
4. **适配器输入校验：** 原 `unpack_h` 无长度和计数界限。包装器在调用前校验 hint 分段数、计数和、确切字节数、填充位、每段位置严格递增及末段非空，避免未验证输入造成栈/输入越界并拒绝非规范编码。合法签名字节不重编码。

`msig_sign` 的输出是 detached signature，虽然形参叫 `sm`，并不附加消息。本 ABI 返回实际长度，provider 层不能写死为 2015，也不能假定签名等长。上游消息复制循环使用 `int`，包装器据此限制消息大小，避免整数溢出。

### Aigis-Enc+

完整补丁为 `patches/aigis-enc-i-local-fix1.patch`，摘要 `059101c0d0aa92178e343e8c9bebd3a8b24023dbe65281271410a481bae3aa6d`。

1. `mdkem_enc` 的 `kr[SEED_BYTES]` 改为 `kr[2*SEED_BYTES]`，因为 H2 同时输出共享秘密和加密 coins。该 helper 不导出到公共 ABI，但本轮原生回归单独调用了它。
2. `mkem_dec` 的拒绝种子地址从 `sk-SEED_BYTES` 改为 `sk+SK_BYTES-SEED_BYTES`。规范 §3.3 / Algorithm 20 的秘密钥布局是 `sk' || pk || H1(pk) || s`，拒绝种子位于最后 16 字节。原地址在堆分配秘密钥之前读 16 字节，原版对照运行由 ASan 证实。
3. `cmov(buf, buf2, SEED_BYTES, fail)` 改为 `cmov(ss, buf2, SEED_BYTES, fail)`，使失败时实际返回 `H3(s,c)`。有效路径不变。

固定长度的坏密文执行隐式拒绝，ABI 仍返回成功并给出拒绝秘密，不能将其改成明文的“密文有效性”错误。输入长度不符在包装器返回 `NGCC_ERR_INVALID`。规范 Algorithm 20 的输出标题写 `B^32`，但其步骤 8、表 3 以及代码 I 的 `KEM_BYTES` 均对应 `κ′=16`，本适配按 16 字节记录并测试。

## 实测结果与范围

`logs/aigis-tests.json` / `.stdout` 记录公共 ABI 测试：

- Sig：16 次独立 keypair/sign/verify，消息长度覆盖 0、1、33、1024；16 次错误消息、16 次改动挑战、16 次截断签名拒绝；3824 次越界 hint 分段计数拒绝；容量和 key 长度检查。最终一次运行实际签名长度为 1994–2011 字节，上限由参数固定为 2015。
- Enc：32 次独立 keypair/encaps/decaps；32 个改动密文的拒绝秘密与原共享秘密不同、重复解封装一致，并逐个与 Python `hashlib.shake_128(sk[-16:] + bad_ct).digest(16)` 的独立规范计算相同；容量及输入长度检查通过。

`logs/aigis-asan.json` 和对应 `.log` 记录原生 ASan 回归：Sig 128 次失败验签、240 个畸形计数、2017 种按实际长度分配的签名输入；Enc 32 次有效/拒绝路径及 32 次 deterministic helper roundtrip。修复后这些用例通过。`aigis-sig-before-boundary-fix-asan.log` 保留循环外写越界证据，`aigis-enc-original-asan.log` 保留官方原始源的秘密钥前读越界证据。

LeakSanitizer 尝试因沙箱无法读取 `/proc/<pid>/task` 而失败，证据为 `logs/aigis-lsan-unavailable.log`；随后明确禁用泄漏检测运行 ASan，因此**未声称 LSan 通过**。编译告警原样保留：含旧代码未使用变量/const/指针类型告警，Enc 还存在未被运行入口调用的 `polyvec_ss_getnoise`、`polyvec_ee_getnoise` 未初始化局部索引告警；本轮没有扩展修复这些未进入当前调用路径的例程。

官方 KAT 尚未执行。测试通过不证明密码安全、常数时间、所有未定义行为或任意恶意私钥导入安全。后续接 provider 前需要将该准确源码和补丁版本固定，补充与提交方确认的 SHA3 一致性向量、密钥导入校验、编码器/解码器、证书和 TLS 接入测试。本目录不会将当前结果描述为 TLS 成功。

完整可复核记录在 `logs/aigis-build.json`、`logs/aigis-source-provenance.json`、`logs/aigis-tests.json` 与 `logs/aigis-asan.json`。
