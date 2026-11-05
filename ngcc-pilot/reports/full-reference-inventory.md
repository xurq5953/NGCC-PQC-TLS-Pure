# NGCC 全量 Reference C 接口适配结果

全部 **34 项签名、41 项 KEM** 均已完成构建与项目 ABI 登记，可在页面选择实验。其中 **51 项使用 ICCS、24 项使用非 ICCS 路径**。
原语诊断为 67 项通过、8 项失败。页面明确标记 ICCS，并保留各项运行诊断。

TLS 列仅记录本轮握手与 HTTPS 诊断，接口适配状态和实际运行结果分别展示。完整结果见 [接口审计](adaptation-audit.json)、[ICCS 构建说明](../adapters/iccs/README.md) 与当前运行时验证报告。

| 类别 | 算法 | 辅助路径 | 接口适配 | 原语诊断 | TLS/HTTPS 诊断 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| 签名 | Aigis-Sig+ | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | BiT | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | cedrus+c | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | cedrus-α | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Chinith | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | COMPASS-SIG | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | CS | ICCS | pass | fail | pass | 保留官方实现与诊断记录 |
| 签名 | DARTS | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | DOVE | ICCS | pass | fail | pass | 保留官方实现与诊断记录 |
| 签名 | Facto-DSA | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Flextree | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Galas Signature | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | GreatWall | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Lynxer | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | MORNING-ATLAS | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Octarine | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | OPS Digital Signature Algorithm | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Origami | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Phoenix | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | QingLuan | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | ReSolveD-alpha | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Rhyme | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | shuttle | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Sigurd | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | SQIsign2D2 | ICCS | pass | fail | pass | 保留官方实现与诊断记录 |
| 签名 | SQIsign2D-push12 | 非 ICCS | pass | fail | fail | 保留官方实现与诊断记录 |
| 签名 | SQIsignTriangle | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | SYDO | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | Tins | ICCS | pass | fail | fail | 保留官方实现与诊断记录 |
| 签名 | TRINE | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | TSUOV | ICCS | pass | fail | pass | 保留官方实现与诊断记录 |
| 签名 | UVW signature | ICCS | pass | fail | fail | 保留官方实现与诊断记录 |
| 签名 | VDOO | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| 签名 | YuanYang.DSA | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Aigis-Enc+ | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Amoeba | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | BAG-Loong | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | BAG-Piglet | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | BIKE_MLThre | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | BRA | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | BRQC | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | BW-KEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | CheetahKEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | C-Multi-UR-AG | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | COMPASS-KEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | CTL | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | DKEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | DTRU | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | FLIT | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | HARE | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | HEP-QC | ICCS | pass | pass | fail | 超出 TLS 字段尺寸，保留实验项并记录实际失败 |
| KEM | LoongKEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Lore | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | MAMBA-Frost | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | MAMBA-Viper | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Mithril | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Mito | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | MORNING-Scabbard | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | NEV | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | NSS-HQC | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | NTRE | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | OAEP-NTRU | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Polar-KEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | PolarLAC | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | QIMEN-PIKE | 非 ICCS | pass | fail | pass | 保留官方实现与诊断记录 |
| KEM | QCTM | 非 ICCS | pass | pass | fail | 超出 TLS 字段尺寸，保留实验项并记录实际失败 |
| KEM | QUBE | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Rudraksh2 | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | Scloud+ | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | TRIKE | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | TriQ-KEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | UVW-KEM | ICCS | pass | pass | fail | 超出 TLS 字段尺寸，保留实验项并记录实际失败 |
| KEM | Weaver | 非 ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | YuanYang.KEM | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |
| KEM | ZEN | ICCS | pass | pass | pass | 保留官方实现与诊断记录 |

全部模块在同一进程加载并核对 ABI 版本、尺寸、回调、唯一导出 getter 与 SHA-256。原始来源见 `full-catalogue.json`；运行和安全诊断不等同于接口适配。
ICCS 项不宣称安全类别；未知强度的 provider 内部桶不代表安全保证。官方算法主体不因诊断失败而修补。

另外 9 项独立密钥交换协议仍单列于 `key-exchange-inventory.json`；它们是会话协议，不属于本表签名/KEM 的 75 项。
