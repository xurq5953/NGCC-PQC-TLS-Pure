# 全算法 TLS 接入审计

更新：2026-10-23T09:02:20.495692+00:00

每个签名搭配 ML-KEM-768，每个 KEM 搭配 ML-DSA-65，另测三个 RFC 10024 组与两种 ECDSA 认证；不代表穷举签名/KEM 笛卡尔积。

正式实验已成功覆盖 94 个算法选项，每次成功确认 100 条合成消息。

已实测命名空间网络预设：delay20、limited、local

普通用户配置检查覆盖 2406 个可生成监听器，其中 2247 个涉及 NGCC。
检查时把监听地址映射为临时本地端口，实际执行 Nginx 配置检查；没有执行命名空间或应用 netem。
网络助手的调用预算为 3000，覆盖最多 200 个 case、1000 次目标成功及重试预留。

六个已知 NGCC TLS 限制保留可选择状态；未修改原始算法实现。DOVE、VDOO 已通过将 Reference OpenSSL 证书接收上限从 100 KiB 调为 4 MiB 恢复。OPS 的 TLS 内部名称与证书 CN 长度限制已修复；首次选择时可自动准备证书并热启用监听器。

|来源|类型|算法|参数|正式实验/限制|
|---|---|---|---|---|
|NIST|KEM|ML-KEM|512|三种网络预设均成功（每次 100 条确认）|
|NIST|KEM|ML-KEM|768|三种网络预设均成功（每次 100 条确认）|
|NIST|KEM|ML-KEM|1024|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|ML-DSA|44|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|ML-DSA|65|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|ML-DSA|87|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|Falcon|512|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|Falcon|1024|三种网络预设均成功（每次 100 条确认）|
|NIST|KEM|HQC|1|三种网络预设均成功（每次 100 条确认）|
|NIST|KEM|HQC|3|三种网络预设均成功（每次 100 条确认）|
|NIST|KEM|HQC|5|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|sha2-128s|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|sha2-128f|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|sha2-192s|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|sha2-192f|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|sha2-256s|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|sha2-256f|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|shake-128s|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|shake-128f|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|shake-192s|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|shake-192f|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|shake-256s|三种网络预设均成功（每次 100 条确认）|
|NIST|签名|SLH-DSA|shake-256f|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Aigis-Sig+|I-sha3|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|BiT|128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|cedrus+c|CEDRUSC-160f|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|cedrus-α|CEDRUSALPHA-160f|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Chinith|sm4th_d3_128f_loose|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|COMPASS-SIG|128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|CS|CS-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|DARTS|128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|DOVE|DOVE_classic_ref|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Facto-DSA|Facto-DSA-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Flextree|Flextree-160f|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Galas Signature|Galas-160F|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|GreatWall|greatwall-128f-sha3|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Lynxer|lynxer-160f-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|MORNING-ATLAS|lwrdsa128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Octarine|Octarine-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|OPS Digital Signature Algorithm|OPSsig-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Origami|Origami-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Phoenix|phoenix-shake-128f|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|QingLuan|QingLuan-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|ReSolveD-alpha|resolved-alpha-160f-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Rhyme|rhyme-shake-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|shuttle|shuttle-128-sha3|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Sigurd|Sigurd-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|SQIsign2D2|SQISign2Dsquare-Level1-eff|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|SQIsign2D-push12|lvl1|密钥生成触发原始实现断言|
|NGCC|签名|SQIsignTriangle|lvl1-ref-iccs|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|SYDO|sydo_160f|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|Tins|Tins128|原始实现生成的签名未通过证书请求验签|
|NGCC|签名|TRINE|balanced-i-sha3|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|TSUOV|TSUOV_128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|UVW signature|UVW-128|签名操作超时，未完成证书准备|
|NGCC|签名|VDOO|vdoo_128|三种网络预设均成功（每次 100 条确认）|
|NGCC|签名|YuanYang.DSA|yuanyang-1024|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Aigis-Enc+|I-sha3|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Amoeba|Amoeba-576|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|BAG-Loong|Loong-Block-ms-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|BAG-Piglet|bag_piglet128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|BIKE_MLThre|reference|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|BRA|BRA-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|BRQC|BRQC-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|BW-KEM|BW_KEM_C128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|CheetahKEM|Cheetah128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|C-Multi-UR-AG|CMultiURAG-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|COMPASS-KEM|COMPASS-KEM-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|CTL|CTL-257-512|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|DKEM|DKEM-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|DTRU|ref|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|FLIT|flit-128-fips202|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|HARE|HARE-128-KR-ref-iccs|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|HEP-QC|Implementations|公钥超过 TLS KeyShare 的 65535 字节字段上限|
|NGCC|KEM|LoongKEM|Loong128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Lore|lore-l1-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|MAMBA-Frost|mamba-frost-128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|MAMBA-Viper|mamba-viper-128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Mithril|Mithril-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Mito|Mito-1-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|MORNING-Scabbard|scabbard128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|NEV|NEV-C1|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|NSS-HQC|HQC-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|NTRE|NTRE-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|OAEP-NTRU|OAEP-NTRU-1296|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Polar-KEM|PolarKEM-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|PolarLAC|polarlac-128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|QIMEN-PIKE|NGCC-1-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|QCTM|qctm-128|公钥超过 TLS KeyShare 的 65535 字节字段上限|
|NGCC|KEM|QUBE|qube-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Rudraksh2|lwekem128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|Scloud+|scloudplus-128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|TRIKE|TRIKE-2|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|TriQ-KEM|TriQ-KEM-128|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|UVW-KEM|UVW-KEM-128|公钥超过 TLS KeyShare 的 65535 字节字段上限|
|NGCC|KEM|Weaver|weaver-128-shake|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|YuanYang.KEM|yuanyang-1024|三种网络预设均成功（每次 100 条确认）|
|NGCC|KEM|ZEN|Implementations|三种网络预设均成功（每次 100 条确认）|
|经典|签名|ECDSA|P-256|三种网络预设均成功（每次 100 条确认）|
|经典|签名|ECDSA|P-384|三种网络预设均成功（每次 100 条确认）|
|经典|签名|SM2|SM2|当前 OpenSSL/OQS 未实现 RFC 8998 的 SM2 TLS 1.3 身份认证|

原始实现诊断：Tins 的验签路径比较未初始化的 test_h_piop；SQIsign2D-push12 密钥生成触发原始断言；UVW signature 在本次 65 秒证书审计预算内未完成。HEP-QC、QCTM、UVW-KEM 公钥分别为 285889、167987、208013 字节，超过 TLS KeyShare 的 16 位长度字段。

完整机器记录由 `tests/benchmark/audit_reference.py` 在本地生成到 `ngcc-pilot/reports/all-algorithm-experiments.json`，证书检查见 [all-certificate-audit.json](all-certificate-audit.json)。

命名空间实测：303 次成功 TLS 实验，确认 30300 条消息；每种网络预设覆盖 94 个可用算法选项。
三种预设均核对路由命名空间内 r0/r1 两个方向的真实 netem 参数、TLS 1.3 协商、证书和主机名校验；所有实验命名空间均已关闭。
现有网络助手已更新为 network-lab-2，安装凭据见 [network-helper-update.json](network-helper-update.json)。setuid 启动器和内核模块的前后哈希一致。
全部 9 种有序预设切换已实测核对，见 [network-preset-transitions.json](network-preset-transitions.json)。运行器在发送请求前还会核对实际队列参数。
页面三网络实验、进度条与详细数据响应解析已通过，见 [network-ops-ui-regression.json](network-ops-ui-regression.json)。原始 tc 字段 loss-random 仅在公开 API 中规范为 loss_random，原始审计证据保持不变。

此前一轮发现 netem 的 replace 操作会让本地/延迟预设继承限速值；该轮完整记录保存在机器报告的 superseded_network_audits 中，未计入最终网络预设验收。
现改为切换时重建队列，修复后重新运行全部算法网络实验。
前轮观察：Rhyme / ML-KEM 在 delay20 下出现一次失败尝试，该组重试后已完成成功目标。实验组 582be181-606d-40f1-b671-ef1c8416af9c；该记录不用于最终网络参数验收，也不对原始实现作故障归因。
