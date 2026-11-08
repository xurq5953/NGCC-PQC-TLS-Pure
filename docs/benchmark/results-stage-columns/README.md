# 实验结果页交付与验收

> 本页保留首次交付时的历史验收记录。默认实验路径的 CPU 采集、openHiTLS 和 hybrid 组合 CPU 已继续完成，且已安全更新运行服务；当前状态以 [实际采集验收](../cpu-runtime/README.md) 为准。

日期：2026-11-08。实施基线：`03445ce9fd5668542188ec34515dfb6059e5d42f`。开发分支：`codex/benchmark-results-stage-columns`。

## 已实装

- 保留原有“图表比较 / 阶段分析 / 详细数据”三标签、默认标签、全局筛选、基线、导出和逐轮钻取；`SampleDetails.vue` 未修改。
- 修复进度被逐轮样本请求阻塞的问题。组状态与样本独立读取，保留约 1 秒轮询，处理切组/离开/重入/过时请求；0% 无最小伪填充，终态保留真实进度。8px 轨道和渐变支持 reduced-motion。
- 热力图签名/KEM 平级，原有色阶与矩阵保留。CDF 同图多选，默认 1 条、最多 8 条；3 个受控 worker 按 Case 分页读取，独立缓存、失败重试、筛选和串组取消，使用原始成功样本构建经验分布。
- 阶段分析改为两张独立 CPU 图和一张网络图，均为竖向分组柱，无堆叠或占比。默认固定网络、4 个配置、最多 6 个；短编号、完整配置映射、P50/P95、自适应 CPU 单位、完整表格及缺失状态。
- 新增实际 TLS EVP 运算边界的线程 CPU 采集，隔离 CertificateVerify；双端 trace 验真、逐项 nearest-rank、精确 ns 字符串、API 类型、CSV/JSON、历史兼容均已接入。

## 受限与未实装

CPU 当前是 `evp_operation_boundary`，含 EVP/provider 调度开销；不是独立数学内核计时。真实覆盖为本地 OpenSSL backend 的 NIST、NGCC 两组。openHiTLS CPU、namespace/netem 双端 CPU、hybrid 的纯 PQC 子操作、后台线程池归集与全部 backend/参数组合验证尚未完成。这些情况显示缺失，不把 curl 或旧 wall trace 转成 CPU 数值。

未重启现有服务、未迁移数据库、未修改权限种子，未运行真实业务实验；CPU PoC 使用独立端口和固定测试响应。实现范围、关联规则与测量限制见 [计量说明](../tls-crypto-cpu-measurement.md)。

## 验收证据

- 前端项目门禁：类型检查、lint/格式化、14 个测试文件共 124 项测试通过。存在的 8 条 lint warning 位于未修改的旧面板。
- 后端相关测试：33 项通过；完整后端门禁的格式化与静态检查通过，747 项测试通过、1 项跳过，另有 52 个子测试通过。环境准备与计数见 [门禁记录](quality-gates.json)，完整日志位于 `.runtime/results-backend-gate.log`。
- [真实 CPU PoC](cpu-poc.json)：NIST 与 NGCC 各 4 个并发连接加 1 次新连接重试，共 10 个成功握手；五项 CPU 均采集。真实协商失败、超时不形成有效观测。10,000 次空括号校准 P50/P95 均为 100 ns。
- [修改前浏览器记录](browser-before.json) / [修改后浏览器记录](browser-after.json)：1440、1366、1024、768、375px，无整体横向溢出和控制台异常；0/1/25/50/99/100% 实际宽度误差不超过 1%，轨道 8px；CDF 1/2/4/8 条曲线。

截图使用隔离合成数据；其中的 CPU 数字只用于验证绘图，不是 PoC 的实验测量结果。CPU 实测只以 `cpu-poc.json` 为证据。

| 标签 | 1440px | 768px | 375px |
| --- | --- | --- | --- |
| 图表比较 | [前](before/overall-1440.png) / [后](after/overall-1440.png) | [前](before/overall-768.png) / [后](after/overall-768.png) | [前](before/overall-375.png) / [后](after/overall-375.png) |
| 阶段分析 | [前](before/stages-1440.png) / [后](after/stages-1440.png) | [前](before/stages-768.png) / [后](after/stages-768.png) | [前](before/stages-375.png) / [后](after/stages-375.png) |
| 详细数据 | [前](before/details-1440.png) / [后](after/details-1440.png) | [前](before/details-768.png) / [后](after/details-768.png) | [前](before/details-375.png) / [后](after/details-375.png) |
