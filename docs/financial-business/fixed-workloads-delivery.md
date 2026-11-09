# 固定金融场景 TLS 改造交付记录

日期：2026-11-09。基线：`bb6f3edc7dc1b20c0f33ec0f5715b52fcfa7c11a`；开发分支：`feat/financial-fixed-tls-workloads`。

执行输入为 Downloads 中的 NGCC-PQC-TLS_Plan.md。按用户后续指示，风控已改为 **2,000 个独立查询、8 条 TLS 持久连接、固定 8 并发持续发送直至完成**，移除计划 QPS 和时隙限制。此策略标记为 `financial-execution-2`，历史固定速率快照继续按原策略读取，不隐式升级。数据格式与摘要版本保持兼容。

后续完整部署验收将风控的有界周期截止时间从 60 秒调整为 120 秒，当前版本为 `financial-execution-3`；业务规模与 8 并发调度不变。本文原始运行证据保留当时的版本和快照，不改写为新策略的验证。部署包在目标实例重新验证当前策略，最新结果见包旁的 `package-verification.json`。

## 实现范围

- 后端冻结三场景参数；`bench-4` 拒绝负载参数覆盖，配置摘要和幂等键绑定数据摘要及执行策略快照，组合预算按真实工作项和 HTTP 请求计算。
- 100/1,000/2,000 项精确 UTF-8 JSON；每块 100 项的认证上传、原子提交、所有权隔离、完整分页与摘要复核，旧 100 项摘要和历史读取不变。
- 不可变周期上下文、逐请求身份与内容确认、进程安全确认账本；支付 1 POST，清算 10 个严格顺序块，风控 2,000 个单项 POST。
- 锁定 libcurl/libssl 的 WSL 原生客户端；openHiTLS 多请求 TLSStream 与有界接入。每周期独立连接，不重试已提交业务；客户端和网关连接 ID / 请求序号交叉验证。
- 取消、中断、部分完成与未开始分开处理。修复并发原子替换期间读取旧 fd 被误判为非法文件的竞态；硬链接仍被拒绝。中断恢复保留 Receiver 已确认条数，缺失的客户端完成状态和墙钟值明确为未知。
- 金融页只读规格；重复采样移到 TLS 测试方法。结果显示完整周期观测、确认率、请求数、吞吐及真实净载荷；一次观测不冒充多个完整周期分位数。
- 没有新增连接初始化时延、复用请求时延或冷热连接比较。新客户端未接入逐握手 CPU 追踪，相关值为 null 和缺测原因；原有历史 CPU 数据保留。
- 用户已授权补齐 `R_PQC_OPERATOR` 的创建上传、写入分块、提交数据集三项接口白名单。角色仍使用 `self` 数据范围，接口权限与所有权校验保留；已有运行实例将在下一次正常启动初始化时同步权限种子。

## 真实 TLS 支持矩阵

代表算法：ML-DSA-65 / ML-KEM-768；Hybrid 为 X25519 + ML-KEM-768。数字依次为 **唯一业务确认 / 成功 HTTP 请求 / 业务周期 TLS 连接数**。每项为一个完整周期观测，不据此作算法性能排名。

| 后端与版本 | 模式 | 场景 | 确认 / POST / 连接 | 状态 | run_id |
| --- | --- | --- | --- | --- | --- |
| oqs-reference · 3.5.9 | pure_pqc | payment-batch-v1 | 100 / 1 / 1 | PASS | `383515cb-74cb-4c9d-9eb6-a0ebed4bd24e` |
| oqs-reference · 3.5.9 | pure_pqc | clearing-exchange-v1 | 1000 / 10 / 1 | PASS | `43472248-8a4f-4553-83f6-00e42792dc84` |
| oqs-reference · 3.5.9 | pure_pqc | risk-query-v1 | 2000 / 2000 / 8 | PASS | `709993ff-9734-41b7-a05e-0e1498291a9c` |
| tongsuo · 8.5.0 | pure_pqc | payment-batch-v1 | 100 / 1 / 1 | PASS | `8b1a6ce6-3212-4c99-b063-7d32b0197e62` |
| tongsuo · 8.5.0 | pure_pqc | clearing-exchange-v1 | 1000 / 10 / 1 | PASS | `6ebf72ec-13af-4541-b8d9-df9f0b66a78c` |
| tongsuo · 8.5.0 | pure_pqc | risk-query-v1 | 2000 / 2000 / 8 | PASS | `7333ff58-06f3-4985-b3b3-e5b287da37f7` |
| openhitls · 0.4.0-alpha17 | pure_pqc | payment-batch-v1 | 100 / 1 / 1 | PASS | `56e689bb-e5ad-4e4e-9924-e6425e5a29f8` |
| openhitls · 0.4.0-alpha17 | pure_pqc | clearing-exchange-v1 | 1000 / 10 / 1 | PASS | `bec81b0d-49a0-479c-8095-f4dda3966afd` |
| openhitls · 0.4.0-alpha17 | pure_pqc | risk-query-v1 | 2000 / 2000 / 8 | PASS | `9dd0f293-e944-41c7-8549-8bb9d1c0f6ec` |
| oqs-reference · 3.5.9 | hybrid | payment-batch-v1 | 100 / 1 / 1 | PASS | `0f893687-c292-428c-81b5-cdb35ed82118` |
| oqs-reference · 3.5.9 | hybrid | clearing-exchange-v1 | 1000 / 10 / 1 | PASS | `ceb595ea-f123-4524-9b75-74fcdafb144a` |
| oqs-reference · 3.5.9 | hybrid | risk-query-v1 | 2000 / 2000 / 8 | PASS | `c765730f-7cf8-40ee-90b8-a2300c2c7762` |

三个场景的数据摘要在所有后端及模式中一致：

- 支付：`8329689154555e87da4d949027b1fc349ada3cdad8ef442c149097ed67d78e3e`
- 清算：`1588421141176db941951d2572155b32028b19dcfe833b753592696ab2a82f5f`
- 风控：`4e89676fc059747f5112a0e1809d9943b8e43fa6ed60dbaa4a110155ce701b94`

资格绑定执行源码和运行时报告摘要，其他算法组合保持 NOT_RUN；旧的单请求资格不能代替新场景资格。机器上的资格文件保存在原私有 benchmark/workload-qualifications 目录，复查入口为 `just --justfile tests/financial-business/Justfile.fixed live`。

## 验证与证据

- 基线项目门禁 PASS：752 后端测试、125 前端测试；原五档浏览器回归 PASS。
- 最终后端门禁 PASS：763 测试、1 个既有跳过、57 个子测试；28 项固定场景及历史兼容聚焦测试、2 项 API 边界测试 PASS。日志：[后端门禁](../../.runtime/fixed-backend-final.log)。
- 授权后的操作员权限与 API 边界聚焦测试 PASS：7 项，覆盖角色种子与实际控制路由一致性。复查：`just --justfile tests/financial-business/Justfile.fixed permissions`；[日志](../../.runtime/fixed-upload-permissions.log)。
- 权限补齐后的 `just check backend` PASS：格式化与类型检查通过，764 项测试、1 个既有跳过、57 个子测试通过；[最新后端门禁日志](../../.runtime/fixed-upload-permissions-backend-check.log)。
- 前端项目门禁：见 [全项目门禁日志](../../.runtime/fixed-release-check.log)；金融业务隔离门禁：见 [隔离检查日志](../../.runtime/fixed-financial-check.log)。已有 8 条 ESLint 警告保留，无新增错误。
- 三后端 × 三场景纯 PQC、OpenSSL+OQS × 三场景 Hybrid，共 12 项真实 TLS 验收 PASS。数据：[当前源码支持矩阵](../../.runtime/fixed-workloads/verified-matrix.json)，日志：[纯 PQC](../../.runtime/fixed-live-final.log)、[Hybrid](../../.runtime/fixed-hybrid-live.log)。
- 受管 Worker → 真实 TLS → 正式 FastAPI Receiver 的三场景集成 PASS（OpenSSL+OQS、隔离存储与临时凭据）。风控 run_id：`6fce0cd7-09bd-4cea-b3a2-b86b0cae96ed`，2,000/2,000 次确认。日志：[最终集成](../../.runtime/fixed-engine-final.log)，数据：[结果](../../.runtime/fixed-workloads/engine/oqs-reference/result.json)。未重启现有实例或读取业务表。
- 竞态修复前的 1,995/2,000 失败集成保留在 [原失败日志](../../.runtime/fixed-engine-live.log)，没有改成成功或自动补发。
- 浏览器 PASS：三场景、390/768/1024/1440/1600 宽度、清算 50 页重取、真实结果包展示。[浏览器结果](../../.runtime/fixed-workloads/browser/result.json)。浏览器自身不执行 TLS；结果截图读取上述真实运行数据。
- openHiTLS 传输重建及原有真实握手验证 PASS：27 组，见 [验证日志](../../.runtime/fixed-hitls-verify.log)。

截图入口：[风控手机页](../../.runtime/fixed-workloads/browser/risk-390.png)、[支付页](../../.runtime/fixed-workloads/browser/payment-1600.png)、[清算页](../../.runtime/fixed-workloads/browser/clearing-1600.png)、[风控真实结果](../../.runtime/fixed-workloads/browser/real-oqs-reference-risk-query-v1.png)、[openHiTLS 真实结果](../../.runtime/fixed-workloads/browser/real-openhitls-risk-query-v1.png)。原页面基线位于 `.runtime/fixed-workloads/baseline/`。

## 尚未执行或限制

- 新持久客户端尚未获现有受权网络命名空间助手允许：delay20 / limited 为 NOT_RUN，前后端明确拒绝，不静默降级；当前新场景仅开放 local。
- 新客户端逐握手 CPU 追踪为 NOT_RUN，缺测留空；现有历史 CPU 追踪维持原样。
- 现有登录实例未重启，因此原在线实例的登录到新界面操作未执行；正式 Worker / Receiver 在隔离存储内通过真实 TLS 验证。
- 未涉及 ORM 模型或迁移，未应用数据库迁移；仓库根目录没有 .env，本任务未查询业务表或改生产配置。

## 变更文件

- `app/business/pqc/benchmark_api/control.py`
- `app/business/pqc/benchmark_api/init_data.py`
- `app/business/pqc/benchmark_api/receiver.py`
- `app/business/pqc/benchmark_api/service.py`
- `benchmark/catalog.py`
- `benchmark/cycle_protocol.py`
- `benchmark/cycles.py`
- `benchmark/dataset.py`
- `benchmark/encoding.py`
- `benchmark/engine.py`
- `benchmark/export.py`
- `benchmark/menu.py`
- `benchmark/persistent_transport.py`
- `benchmark/qualification.py`
- `benchmark/results.py`
- `benchmark/store.py`
- `benchmark/types.py`
- `benchmark/uploads.py`
- `benchmark/workloads.py`
- `docs/benchmark/USAGE.md`
- `docs/financial-business/fixed-workloads-delivery.md`
- `docs/financial-business/README.md`
- `native/tls_hitls/socket_api.py`
- `native/tls_hitls/transport.py`
- `native/tls_reference/persistent_client.c`
- `profiles/tls/benchmark_gateway.py`
- `README.en.md`
- `README.md`
- `tests/benchmark/fixed_workload_engine.py`
- `tests/benchmark/fixed_workload_live.py`
- `tests/benchmark/fixed_workload_report.py`
- `tests/benchmark/test_fixed_api.py`
- `tests/benchmark/test_fixed_workloads.py`
- `tests/benchmark/test_workflow_menus.py`
- `tests/financial-business/browser.mjs`
- `tests/financial-business/control.js`
- `tests/financial-business/fixed-browser.mjs`
- `tests/financial-business/Justfile.fixed`
- `web/src/features/benchmark/BenchmarkPage.vue`
- `web/src/features/benchmark/BenchmarkResults.vue`
- `web/src/features/benchmark/CombinationDrawer.vue`
- `web/src/features/benchmark/ExperimentSummary.vue`
- `web/src/features/benchmark/FixedCycleResults.vue`
- `web/src/features/benchmark/SampleDetails.vue`
- `web/src/features/benchmark/SettingsPage.vue`
- `web/src/features/financial-business/__tests__/handoff.test.ts`
- `web/src/features/financial-business/__tests__/payload.test.ts`
- `web/src/features/financial-business/BusinessDatasetDrawer.vue`
- `web/src/features/financial-business/BusinessPayloadForm.vue`
- `web/src/features/financial-business/BusinessPayloadPreview.vue`
- `web/src/features/financial-business/BusinessSummary.vue`
- `web/src/features/financial-business/CommunicationLoadForm.vue`
- `web/src/features/financial-business/digest.ts`
- `web/src/features/financial-business/FinancialBusinessSettings.vue`
- `web/src/features/financial-business/payload.ts`
- `web/src/features/financial-business/useBusinessDraft.ts`
- `web/src/service/pqc/benchmark-api.ts`
- `web/src/service/pqc/experiment-store.ts`
- `worker/pqc/benchmark_worker.py`
