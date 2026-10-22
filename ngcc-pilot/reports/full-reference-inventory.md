# NGCC 全量 Reference C 适配结果

官方签名 34 项、KEM 41 项，75 份原包均已下载并锁定 SHA-256。另 9 个独立密钥交换包已单独下载。22 项通过正常原语功能检查，21 项满足当前 TLS 注册必要条件；TLS 握手状态由统一 runtime 报告提供。Aigis 的已知官方缺陷独立记录，不作为功能适配的排除条件。

| 类别 | 算法 | 原语 | TLS 候选 | 原因 |
| --- | --- | --- | --- | --- |
| 签名 | Aigis-Sig+ | pass | 是 | 官方原始 Reference C / SHA3，正常签名验签通过；保留已知缺陷及诊断记录。 |
| 签名 | BiT | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | cedrus+c | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | cedrus-α | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Chinith | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | COMPASS-SIG | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | CS | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | DARTS | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | DOVE | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Facto-DSA | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Flextree | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Galas Signature | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | GreatWall | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | Lynxer | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | MORNING-ATLAS | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Octarine | blocked | 否 | 非 ICCS 路径依赖 AVX2 或汇编，不符合 Reference C 要求。 |
| 签名 | OPS Digital Signature Algorithm | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Origami | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Phoenix | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | QingLuan | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | ReSolveD-alpha | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | Rhyme | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | shuttle | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | Sigurd | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | SQIsign2D2 | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | SQIsign2D-push12 | fail | 否 | 官方 Reference 原语检查触发断言失败，未修改算法核心。 |
| 签名 | SQIsignTriangle | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | SYDO | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | Tins | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | TRINE | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| 签名 | TSUOV | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | UVW signature | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | VDOO | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| 签名 | YuanYang.DSA | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | Aigis-Enc+ | pass | 是 | 官方原始 Reference C / SHA3，正常封装解封装通过；保留已知缺陷及诊断记录。 |
| KEM | Amoeba | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | BAG-Loong | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | BAG-Piglet | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | BIKE_MLThre | blocked | 否 | Reference 仅提供 ICCS 路径；非 ICCS 优化实现不符合要求。 |
| KEM | BRA | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | BRQC | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | BW-KEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | CheetahKEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | C-Multi-UR-AG | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | COMPASS-KEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | CTL | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | DKEM | blocked | 否 | 官方 SHA3 参考分支缺少 fips202.c 实现，无法链接。 |
| KEM | DTRU | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | FLIT | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | HARE | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | HEP-QC | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | LoongKEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | Lore | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | MAMBA-Frost | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | MAMBA-Viper | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | Mithril | blocked | 否 | 非 ICCS 路径依赖 AVX2 或汇编，不符合 Reference C 要求。 |
| KEM | Mito | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | MORNING-Scabbard | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | NEV | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | NSS-HQC | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | NTRE | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | OAEP-NTRU | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | Polar-KEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | PolarLAC | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | QIMEN-PIKE | fail | 否 | 官方 Reference 原语检查触发断言失败，未修改算法核心。 |
| KEM | QCTM | pass | 否 | 公钥或签名大小超出 TLS 1.3 字段容量。 |
| KEM | QUBE | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | Rudraksh2 | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | Scloud+ | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | TRIKE | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | TriQ-KEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | UVW-KEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | Weaver | pass | 是 | 官方 Reference C 非 ICCS 路径；模块摘要已核对。 |
| KEM | YuanYang.KEM | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |
| KEM | ZEN | blocked | 否 | 官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。 |

强度仅记录官方对应参数声明，保守映射为 provider 桶，不表示 NIST 对 NGCC 算法的认可。全部算法核心保持原包内容；失败时不修复算法或关闭断言。原先 BIKE 优化路径已禁用。
