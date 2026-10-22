# KEM 第 6–10 项适配结果

按官方 Key Encapsulation 分类页展示顺序，下载并校验 BRA、BRQC、BW-KEM、CheetahKEM、C-Multi-UR-AG 五个 ZIP。原包保存在 `ngcc-pilot/downloads/`，URL、大小和 SHA-256 已锁定在本目录 `sources.json`。

本批五项均为 **blocked：没有可直接选择的非 ICCS 运行路径**，未注册为 TLS 可用。没有修改算法实现，也没有用 SHA3 替换 ICCS 函数来制造未获官方定义的新算法身份。

| 算法 | 已检查的参数/实现核心数 | 阻塞依据 |
|---|---:|---|
| BRA | 6 | Reference/Optimized 的 `src/kem.c` 均硬编码 ICCS `pseudohash(512, ...)` 用于 FO 转换 |
| BRQC | 6 | Reference/Optimized 的 `src/kem.c` 均硬编码 ICCS `pseudohash(512, ...)` 用于 FO 转换 |
| BW-KEM | 18 | Reference、AVX2 和 ARM 的哈希/XOF 后端均为 `symmetric-iccs.c`；Reference README 也明确说明 |
| CheetahKEM | 12 | Reference、Optimized 和 Additional 的 `KEM_Cheetah.c` 直接调用 ICCS `pseudoXOF`/`sm3hash` |
| C-Multi-UR-AG | 6 | Reference/Optimized 的 `src/kem.c` 均硬编码 ICCS `pseudohash(512, ...)` 用于 FO 转换 |

BRA/BRQC/C-Multi-UR-AG 虽携带 XKCP 和 SHAKE 辅助源码，KEM 核心仍固定调用 ICCS；仅存在 SHAKE 文件不能证明完整 KEM 有合规运行分支。

`result.json` 提供每个核心文件在原始 ZIP 中的精确路径、SHA-256、相关调用的行号及代码片段。未构建 ICCS 运行库，原语、EVP 与 TLS 没有被误报为通过。完整原始 ZIP 包含所有实现；本地解压仅用于阅读，部分与 x86-64 无关的 ARM 工具链副本可省略。

在仓库根目录的 WSL 中重新核验：

```sh
.runtime/tools/uv run --no-project --python 3.12 ngcc-pilot/adapters/kem_second/audit.py
```

脚本会核对已锁定 ZIP 哈希、检查全部 48 个实现/参数核心并重建 `result.json`。如果任何核心不再含预期 ICCS 调用，脚本停止并要求重新审查，不会自动断言可适配。
