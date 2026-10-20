# EXPERIMENT-SETTINGS-01 实施交接

本次工作包为 `.plan/experiment-settings-01.md`。实现已完成，**本次 G01—G10 全部分阶段验收通过**，最终 `resume-checks` 入口返回 0。验收时基线 HEAD 为 `bef6beb84f1ef80be90e7445fc2083fb9206e3b6`，当时修改尚未提交；后续 Git 提交和推送结果以 Git 历史及对话回执为准，历史证据的 tested_head 保持原样。用户明确批准的数据库备份、0003 迁移与绑定测试服务启动均已执行。未重做 P01—P10，旧阶段证据保持原样，不能将本次增量通过视为旧发布已重新验收。

## 已落地代码

| 范围 | 入口及行为 |
| --- | --- |
| 管理批次 | `app/business/pqc/domain/management.py`：服务端 uint32 seed、按 counts 原子创建 FROZEN 批次、创建请求幂等、列表/摘要、活动引用检查与逻辑删除。历史 Dataset 签名编码保持不变。 |
| 实验契约 | `tools/contracts/define_experiments.py`、`contracts/v1/experiment-fragments.json`：控制扩展 1.1.0；核心契约仍为 1.0.0。生成 Python/TypeScript/边界映射及前端镜像由生成器维护。 |
| 选择和预览 | `app/business/pqc/experiments/catalog.py`、`matrix.py`：实时原生签名能力、已验证 TLS 绑定、独立分类、B×S×K×F、稳定排序和摘要、全部有效才可提交、200 Case/100000 条执行上限。 |
| 持久化组 | `experiments/service.py`、`control.py`：所有权、预览过期校验、一次事务建立全部 Case、固定预定 Run UUID、幂等、完整分页、组取消。 |
| 调度与输入 | `experiments/scheduler.py`、`inputs.py`、`worker/pqc/engine.py`：沿用 SingleWorkerLease，惰性物化 Run/Acceptance，两个公开输入按 DB 快照原子无覆盖投影，READY 才可领取，冲突保留并 BLOCKED。 |
| 停止与取消 | 复用事务内 Run 取消事件；尚未开始 Run 可仅凭数据库闭合；新增内部 admission 行串行化正常 stop 与任务提交，启动时重新开放。 |
| 前端 | `experiment-store.ts`、`experiment-settings.vue`、`experiment-results.vue`：统一实验设置、多批次/签名/TLS/场景复选、独立编辑/查看状态、请求作用域、幂等重试、全部 Case 分页、组历史及复用、旧 Run 链接兼容。 |
| 结果 | 保存提交配置及真实握手观测；不以预期 group 代替实测值；缺失耗时保持 null；仅 K 改变可对照，S/K 同改不做单算法归因。 |
| 入口与交付 | `deploy/phase1/` 的迁移/源码打包/停止流程已适配；浏览器驱动更新为组流程，文档在 `docs/phase1/`。已启动绑定验收服务，尚未实际打包发布。 |

`web/.oxfmtrc.json` 排除 `src/service/pqc/generated`，使项目格式化不再改写契约生成器的精确输出。`app/core/`、`app/utils/__init__.py`、根 `justfile` 及依赖声明未修改。

安全分类来源登记在 `profiles/algorithms/`，TLS 绑定在 `profiles/tls/key-establishment-bindings.json`。未知分类明确显示未知。集成测试读取真实已登记能力；合成测试能力仅用于矩阵边界，不作为真实付款或握手证据。

## 迁移与目标环境

迁移为 Tortoise 正常生成的 `app/business/pqc/business/migrations/0003_experiment_settings.py`。由实际 MigrationExecutor 收集的 SQLite SQL：`.plan/changes/experiment-settings-01.sql`。

增量涉及：

- 新建 `biz_pqc_dataset_request`、`biz_pqc_experiment_admission`、`biz_pqc_experiment_group`、`biz_pqc_experiment_case` 四表，含唯一约束/外键。
- `biz_pqc_dataset` 增加可空 `display_name`、`deleted_at`，不改旧 seed、冻结字节、digest 或 PaymentItem。
- 无系统表修改、DROP、清表或反向迁移。原 0002 迁移未修改。

绑定环境：WSL `Ubuntu-24.04`；运行数据根为 `/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c`。目标为该根下 `tls-payments/application/application.sqlite3`。

用户批准后已通过 SQLite backup 创建一致性备份，`quick_check=ok`；随后通过既有 worker 初始化入口应用了 0003。只读历史确认现为 `0001_initial`、`0002_pqc_business`、`0003_experiment_settings`。备份为私有目录 `experiment-settings-backups/application-pre-0003-fead1072ac654db9869a7367067c9a75.sqlite3`，大小 78446592 字节，SHA-256 `c150f490b8f250b342a53b5d16b23139c8d0284b71c9b60b8fc5954ae11b51f0`。

迁移与服务操作已得到本聊天中用户的明确批准，**不要再为同一范围请求确认**。Redis、API、两个 TLS 测试端点已启动。运行记录在 `.plan/changes/experiment-settings-01-target.json`。旧 TLS 进程记录经 PID 不存在、进程组不存在、端口空闲和配置归属核验后保留归档；没有按端口或进程名给其他进程发信号。测试 API 偶有常规停止超时，辅助入口仅在完整身份未变时对其已登记进程组作有界停止，并保留停止记录。

按新代码启动后，官方初始化会为 `R_PQC_OPERATOR` 登记本次新增控制路由权限，并开放实验 admission；不通过直接 SQL 修改权限表。

## 实际检查与证据

统一入口为 `.runtime/tools/just --justfile tests/experiments/Justfile <target>`，在绑定 WSL 仓库运行；其包装器使用冻结的私有 uv 环境，不安装依赖。

| 检查 | 已观察结果 |
| --- | --- |
| contracts | 912 条执行断言通过，生成物及锁检查通过 |
| unit | 57 条执行断言通过 |
| integration | 200 条执行断言通过：数据库/HTTP 集成 106 条，独立进程 94 条；涵盖真实隔离 SQLite 迁移及事务、旧 0002 合成数据正向升级、真实 operator HTTP 权限、隔离 Redis、八个持久化窗口及并发取消/物化 |
| 真实 Group 故障恢复 | 70 条执行断言通过；实际原生签名进程死亡、已受理 100 笔后的中断/取消、竞争 worker、终态落盘后租约恢复及删除历史批次后恢复 |
| 后端类型检查 | 0 error |
| 前端 typecheck / build | 通过 |
| 前端 PQC unit | 37 项通过，包括晚到响应、幂等、36 行分页、共享读取、离页取消成员关系查询，以及 GET 队列不发出已关闭作用域的读取 |
| 原 Run unit 回归 | 268 项通过 |
| 根 just check | 最终修改后通过：后端 521 项通过、1 项跳过，前端公共测试 28 项通过；前端 lint 为 0 error、12 warning |
| 不可用能力浏览器门禁 | 新隔离浏览器环境中再次通过 32 条执行断言；正常登录、真实禁用选项、KEM 不混入签名列表、无创建请求、真实 operator HTTP 拒绝及无持久化 |
| 只读浏览器回归 | 14 条执行断言通过；实际查看批次、页面切换、Run 深链接刷新、网络时间证明的请求串行和错误检查 |
| source-check | 浏览器脚本 `node --check`、`git diff --check`、只读 Plan 状态检查；以最终证据的退出码为准 |
| e2e / G10 | 最终统一入口分阶段复核通过 1297 条执行断言：保留 32 个真实 Run 的执行和工作流证据，加上修复后的只读浏览器回归、源码一致性及全部银行结果/TLS/公开工件复核；未重复密码工作负载，原 ERROR 证据保留 |

机器可读记录：`.plan/evidence/experiment-settings-01.json`，包含命令、退出码、实际断言数、日志及 SHA-256。原始日志在 `.plan/evidence/raw/experiment-settings-01/`。变更映射与契约旧/新摘要在 `.plan/changes/experiment-settings-01.json`。740 项交付源码清单和 283 项验收源码快照已逐项核对 SHA-256，均无差异。不要将不同运行或累计输出相加造成虚增；pytest/Vitest 测试项与执行断言是不同口径，未单独报告断言的命令记录为 0，测试项见 `test_cases_passed` 和原始日志（原 Run pytest 回归为 268 项）。

最终真实实验结果：

| 组 | Case / Run | 总笔数 | 受理 | 拒绝 | 未知 / 未发送 |
| --- | --- | --- | --- | --- | --- |
| `2024f9e6-5d2f-4cca-a343-7bcc6c9f8e74` 正常 | 8 | 404 | 404 | 0 | 0 / 0 |
| `372e3a14-9988-4d38-b44c-c83e8d12a888` 复用 | 8 | 404 | 404 | 0 | 0 / 0 |
| `ee257df4-68bc-4c7c-b0a5-29d8aa0dc222` 正常 + 固定故障 | 16 | 808 | 800 | 8 | 0 / 0 |

合计 32 个独立 Run、1616 笔、1608 受理、8 拒绝。两个批次和摘要在复用组保持不变。真实业务签名为 ECDSA P-256 / ML-DSA-65；TLS 实测为 X25519 / X25519MLKEM768，证书仍为 ECDSA P-256。

## 验收进展与边界

- G06/G07：独立进程 94 条和真实链路 70 条均通过。真实链路的独立记录为 `.plan/evidence/experiment-settings-01-live-process.json`，原始记录为 `raw/experiment-settings-01/live-process-779d62f60d8a4256b010326bca8c0c0a.json`。使用真实原生/TLS/银行受理，没有以模拟成功替代。
- G08/G09：Store、HTTP、数据库分页和比较条件检查通过；32 个 Run 的逐项 UI 配置/握手断言、修复后只读浏览器回归与全部真实结果/工件复核通过。
- G10：此前失败涉及工作台多根节点、脚本遗漏助手、历史结果预加载、浏览器请求节奏和新标签页需要重新登录。另有一轮完成全部 8 个组合与旧链接核对后，在集中刷新页面时遇到真实 RATE_LIMITED；脚本增加最近 61 秒全部 API 请求预算，为页面初始化预留余量，未改 Guard 或清空限流 key。对应修复均保留在源码中，失败浏览器证据留在 `raw/P08/`。一次格式同步影响了运行中的网页，该轮已终止作废。最终重跑覆盖 8 Run/404 条、复用组和故障 16 Run/808 条（800 受理/8 拒绝）；不能以后台完成代替网页证据。
- 负向能力测试按 Naive UI 实际禁用根元素类验证，不假设组件包含原生 input。关闭标签页后通过正常表单重新登录，再打开同一实验链接，检查不产生新的创建请求。
- 最后一轮完整网页执行已产生全部 32 个真实 Run：8 / 8 / 16 Case，404 / 404 / 808 笔；84 个工作流断言通过。原整体状态仍是 ERROR，不能改写为 PASS：最终读请求事件计数和宿主网络抖动导致门禁失败。原记录为 `raw/P08/experiment-settings-1b0ed6e3f72d40cab45b6b9868cebfbd/P08-G05-browser/browser-observation.json`，锚定信息为 `.plan/evidence/experiment-settings-01-execution-stage.json`。
- 修复只涉及前端 GET 串行队列。恢复脚本会验证：移除队列后 API 源码与实际执行阶段逐字节相同；其余生产源码不变；当前原生 manifest、可用性、实现、binary hash 和完整 TLS Profile 与执行快照相同。再结合新的只读浏览器回归，对全部 32 个 Run 的真实银行计数、公开 API、packet/request 绑定和 TLS 工件独立复核。任何一项失败都会返回非零，不重复密码工作负载，不伪造新执行。
- 本机 WSL 网卡/路由出现反复删除重建，Chromium 曾报告 ERR_NETWORK_CHANGED。浏览器现使用独立用户/网络命名空间，仅通过私有 Unix socket 字节透传访问原前端；银行、worker 和真实 TLS 仍在原命名空间。图标由锁定的 `@iconify/json@2.2.472` 通过既有 VITE_ICONIFY_URL 配置提供，不依赖公网 CDN。
- 浏览器保留原始请求事件重叠；只有明确取消或网络计时证明前一响应已经结束的事件晚到，才从“仍在执行的并发”中排除。DevTools 响应体被回收的诊断保留，并要求同一不可变接口在正常 UI 中重新读取校验；实际 JSON 错误和任何页面/接口/网络错误继续导致失败。
- 原始失败命令日志另存为 `raw/experiment-settings-01/execution-original-e2e-bb0a746f305f99fec061beb152251fbafbb5c804ada370ed4f016b586c722ae1.log`，摘要与锚定记录中的原日志 SHA-256 相同；最终成功日志没有覆盖这份原始归档。
- P10 完整打包端到端未重跑，旧导航器受影响阶段可以为 STALE；更新源码清单或本次通过的回归不能使旧发布证据自动重新有效。

验收结束时只读状态核对：本轮三个组均自然终态、没有取消标记，summary/results API 均返回 200/0000；受理数与上表相符。测试账号有 96 个历史 Run，均保留，未清空历史。当时 API、Redis 与两个 TLS 端点已按批准启动；临时浏览器、Vite 与验收 worker 在各自门禁后按所有权清理，不能把测试前端 20527 当作长期运行的发布服务。

2026-10-20 15:22（Asia/Shanghai），根据用户的停止请求完成后续清理：旧 P10 管理器 23162 已不存在，但验收 TLS 网关 991 和 API 223164 仍在运行，导致旧记录恢复安全检查阻塞。通过已有 `just --justfile deploy/pqfin-tls/Justfile stop` 按身份停止验收服务，再运行 `./experiment.sh stop`，原恢复器核验并完整归档 7 份失效记录。`status` 与重复 `stop` 均返回 stopped/0；19528、20999、20443、21443 无监听，共享 Redis 16379 保留。没有修改生产代码、降低所有权检查或修改业务数据。归档位置与命令结果见 `.plan/evidence/experiment-settings-01-stop.json`；此清理不代表重新完成 P10 启动或发布验收。

2026-10-20 后续启动修复：旧 P10 静态资源绑定旧 P08 快照，启动被正确阻止。发布构建现显式核验 EXPERIMENT-SETTINGS-01 的业务、worker、算法/TLS、契约及 PQC 前端源码完整清单和逐文件摘要，记录实际证据来源；保留旧 P08 结论，未将它改写为通过。通过停止状态下的 `refresh-assets` 保留旧构建并用锁定离线依赖重建，失败可恢复原构建。修复长数据根路径下 Unix socket 寻址、锁定 Nginx 的 OpenSSL 环境，以及安全停止审查遗漏的实验组 GET/取消精确路由白名单。

独立 P10 main 数据库已先做一致性备份再显式应用既有 0003；备份位于 main 实例的 `migration-backups/pre-0003-4b4a8b604a2c42b3bce280c60581baea.sqlite3`，SHA-256 `a0a927681e7c0936d2a1e99a32ac9e16104e4867e27e034850dfeb08f9d15753`，quick_check=ok。既有账号、密码和数据保留，升级分支不重复种子初始化。首次升级返回新增 `upgraded` 状态曾被旧管理器摘要校验拒绝，迁移实际已完成；现只允许显式 provision 返回该状态，未重复迁移或重新 provision 数据。

实际 `start`、安全 `restart` 和后续 `status` 已通过，最终保持 main 运行，入口 `http://127.0.0.1:19528/login`。19 项启动回归通过；完整 `just check` 返回 0，后端 540 项通过/1 项跳过，前端公共测试 28 项通过，前端 lint 12 条 warning/0 error。更新后的交付清单 743 项摘要全部一致。真实发布入口登录、入口 JS、经静态代理认证的实验选项（控制契约 1.1.0）、迁移表元数据和备份摘要均复核通过，新增业务工作负载为 0。机器记录为 `.plan/evidence/experiment-settings-01-startup.json`；项目级检查原始输出为 `raw/experiment-settings-01/startup-project-check.log`。这是本次生命周期修复与启动观察，不表示 P10 全套发布门禁重新通过，也不覆盖此前 32 个真实 Run 的历史验收源码快照。

复核当前工作包可用 `just --justfile tests/experiments/Justfile resume-checks`；它会重跑项目检查、前端检查和负向浏览器门禁，再执行有严格源码/构建一致性限制的 `recheck`。`e2e` 则创建全新真实工作负载，受原有有限测试账号历史边界约束，后续新变更需要重新选择相应门禁，不能把本次恢复入口当作任意改动后的缓存许可。
