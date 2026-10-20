# 运行限制

- 第一阶段是模拟付款指令受理原型，不接真实资金，不提供余额、账务或到账语义。
- tls-hybrid-v1 使用 X25519MLKEM768 混合密钥建立和经典 ECDSA P-256 证书认证；握手 CertificateVerify 签名算法未直接测得时保留 null。
- Aigis-sig 当前使用 MODE2、SM3、独立 PQMagic std/ref 源码实现；没有经证实的 Aigis AVX2 实现。liboqs-auto 与 openssl-auto 原样报告 auto，不推定具体优化路径。
- 每包 fresh TLS connection、无会话恢复、无 early data；性能仅代表此机器、数据和组合，不是银行吞吐承诺。CPU/P99/FPGA/HSM 与赛题全部硬件能力未测。
- 单个串行 worker、每包最多 100 笔、单批最多 1000 笔；页面每页 50 笔。Dataset 生成/冻结/恢复使用有界完整 DTO。
- KEM roundtrip 是独立能力，不能进入付款签名选择器，也不自动表示可作 TLS 证书。
- 离线从零构建与跨机器可移植交付未验证。演示运行依赖已冻结的本机 WSL 工具链、私有依赖环境和合法本地中文字体。
- 第二阶段账务、Blnk、算法优化或新增硬件另行立项。

- 实验组最多20批次、200 Case、100000笔计划处理；每组合执行一次。组内无失败自动重试或待恢复后继续执行接口。
- 新功能的实际验收状态以 experiment-settings-01 证据为准；旧P01—P10证据因源码变化可能为STALE，不能据本次局部回归宣称全部重新通过。
