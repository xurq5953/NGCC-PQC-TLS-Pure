# 实际实验 CPU 采集验收

2026-11-08，在本机 main 服务完成 CPU 采集、持久化、统计、导出与页面显示的完整验证。实验通过真实 API 创建，交给已注册 worker 执行；数据集为新生成的合成数据，未读取既有业务实验。开发基线为 `6dd10f1`。

## 修复内容

原实现虽然能在独立本机 PoC 里采集，但 `benchmark/transport.py` 会主动跳过默认 namespace 实验路径，也跳过 openHiTLS，因此实际实验显示“未采集”。现在统一读取双端 CPU trace，复用现有 helper 降权后的加载能力；helper、setuid launcher、部署脚本、权限种子和数据库结构均未修改。

openHiTLS 新增 EAL 运算边界的线程 CPU 计量，并用服务端 CertificateVerify 输入域分离握手签名、验签与证书链验签。同时修复原有 openHiTLS CSV 列重命名覆盖输出缓冲区的问题。

纯 PQC 页面显示 KEM KeyGen / Encaps / Decaps 和 CertificateVerify Sign / Verify。hybrid 页面显示三项 `hybrid_*_cpu_ns` 组合 CPU 及两项签名 CPU，明确标为“PQC + 经典部分”；没有将组合耗时冒充内部纯 PQC 耗时。所有计量采用 `CLOCK_THREAD_CPUTIME_ID`，CPU ns 使用十进制字符串保存。

## 真实 API 与 worker 结果

以下五组实验累计 22 次成功 TLS 握手、2,200 条合成记录确认。每个 case 执行两次，五项适用 CPU 指标均取得两份有效观测；逐项验证 P50/P95、双端连接身份、CSV 数字列和 JSON 样本。统计样本较小，本次用于验证采集链路，不用于算法性能排名。

| 配置 | 网络 | 成功握手 | 新测试组 |
| --- | --- | ---: | --- |
| OpenSSL native ML-DSA-44 / ML-KEM-512 | local / delay20 / limited，namespace | 6 | `6a8cee2b-18ae-4a69-8124-5470c8f18cda` |
| OpenSSL shared-module Aigis-Sig-Plus-I-SHA3 / Aigis-Enc-Plus-I-SHA3 | local / delay20 / limited，namespace | 6 | `a1800622-5cc8-438a-b733-88ac36d7b563` |
| OpenSSL ML-DSA-44 / X25519MLKEM768 hybrid | local / delay20 / limited，namespace | 6 | `8d714e0a-1a9e-4120-9385-bd5e3d857208` |
| Tongsuo Aigis 纯 PQC | local | 2 | `3baa501a-8282-4b92-a0cf-4a7a753fa445` |
| openHiTLS Aigis 纯 PQC | local | 2 | `8ded746d-c35f-453c-a3df-6ccfcf133bab` |

完整数值与 trace 元数据见 [真实 API 报告](live-api.json)。另有 [9 次独立 namespace/netem 采集](namespaces.json)，覆盖 NIST、NGCC、hybrid 与三种网络，未调用业务 API。

## 实际页面结果

[浏览器报告](browser.json) 使用发布后的本机页面和真实 API，未注入模拟响应或绘图数值。登录后检查五组实验，每种已执行网络的 P50/P95 均与 API 独立分位数核对；两张 CPU 图及网络图均正常绘制，表格无“未采集”。1366px、375px 共 10 张截图，无整体横向溢出、无页面脚本异常。

| 配置 | 1366px | 375px |
| --- | --- | --- |
| NIST 纯 PQC | [桌面](screenshots/oqs-reference-pure_pqc-6a8cee2b-1366.png) | [窄屏](screenshots/oqs-reference-pure_pqc-6a8cee2b-375.png) |
| NGCC 纯 PQC | [桌面](screenshots/oqs-reference-pure_pqc-a1800622-1366.png) | [窄屏](screenshots/oqs-reference-pure_pqc-a1800622-375.png) |
| Hybrid 组合 CPU | [桌面](screenshots/oqs-reference-hybrid-8d714e0a-1366.png) | [窄屏](screenshots/oqs-reference-hybrid-8d714e0a-375.png) |
| Tongsuo | [桌面](screenshots/tongsuo-pure_pqc-3baa501a-1366.png) | [窄屏](screenshots/tongsuo-pure_pqc-3baa501a-375.png) |
| openHiTLS | [桌面](screenshots/openhitls-pure_pqc-8ded746d-1366.png) | [窄屏](screenshots/openhitls-pure_pqc-8ded746d-375.png) |

## 复现与边界

在仓库根目录的 WSL 环境使用现有工具链：

```sh
just --justfile tests/benchmark/Justfile results-cpu-format
just --justfile tests/benchmark/Justfile results-check
just --justfile tests/benchmark/Justfile results-cpu-runtime-check
just --justfile tests/benchmark/Justfile results-cpu-namespaces
just --justfile tests/benchmark/Justfile results-backend-check
just --justfile tests/benchmark/Justfile ui-check
just --justfile tests/benchmark/Justfile results-cpu-live
just --justfile tests/benchmark/Justfile results-cpu-live-browser
```

`results-cpu-live` 会创建新合成实验；浏览器命令只读取该命令报告列出的新实验，不枚举其他业务记录。最后一组若因导出失败中断，可修复后用 `results-cpu-live-resume <group_id>` 复核已完成的组，无需重复执行握手。

项目门禁结果见 [检查记录](quality-gates.json)。本次已获用户确认并通过现有 main 生命周期安全更新服务，等待活动实验结束、保留历史数据，无数据库迁移。历史实验没有保存 CPU trace，不能事后补造，需要重新运行才会产生真实 CPU 数据。

仍未验证所有算法参数组合、provider 后台线程池或 hybrid 内部纯 PQC 子操作。完整口径与缺失判定见 [计量说明](../tls-crypto-cpu-measurement.md)。
