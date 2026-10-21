# F02 — 提取唯一的通用完整链路，支付仅作输入与展示：Codex独立执行任务

版本2.0（2026-10-20）。本文件包含完整背景与接口；无需读取聊天记录。先读A，再按B顺序执行。前置Plan代码必须已合入；不要跳过依赖。

## A. 共同背景、范围和接口

版本：2.0，2026-10-20。用途：本机实验与演示的快速交付，不是生产支付系统。
本文件已完整嵌入每个 `Fxx_TASK.md`。独立 Agent 只拿到自己的任务文件，也能了解共同背景。

### 一、任务背景与覆盖关系

仓库：`xurq5953/NGCC-PQC-TLS`。编写时核对的 master 为 `8456cbe28bc788f67b9e648efa50611b3f064d6e`。
已有 Vue3 / Naive UI / Pinia / ECharts、FastAPI、项目私有 OpenSSL/liboqs/oqs-provider/curl/Nginx、C 签名适配器、串行 worker、批次管理和真实 TLS 付款演示。
当前问题：设置与结果堆叠；配置暴露过多内部信息；执行过程和存储依赖付款语义。
最终目标：一个通用完整链路测试内核，通用页与支付页共用；一次配置多种算法与固定网络预设；结果再分层分析。

本版替代旧快速计划和 R01–R10 的产品范围。不要将旧计划中曾经要求、但本版明确删除的功能重新加回来。
四个 Plan 顺序为 F01 → F02 → F03 → F04，全部属于最终交付范围。F01 的旧接口适配只是过渡，不是最终双执行器架构。

### 二、明确不做的功能

- 不做通用故障注入，不做金额篡改、字节篡改、重放等产品入口；不新增故障策略字段或故障组合维度。
- 不做数据条数、消息长度的配置与扫描；不做多数据集的组合对比。数据管理仍保留新建、复用、查看、删除，每组只选一份。
- 不做自定义网络参数、参数扫描、抖动、非对称链路、MTU/队列编辑器。
- 不做预热，不丢弃前几轮，不补跑失败样本直到凑够成功次数。
- 不做“握手 / 消息传输 / 本地计算”三种模式。产品只有完整链路；分析标签不得触发新测试。
- 不做连接复用/会话恢复/0-RTT/并发扫描；本版固定新连接、串行。
- 不新增独立微基准、不对 TLS 内部密码调用做复杂插桩，不默认抓包。
- 不做全套契约 v2 重写、付款历史迁移、分布式队列、动态插件宿主、生产恢复系统、新门禁框架或源码摘要锁体系。
- 不接入所有 PQC 算法，不升级前后端主版本，不引入第二套 Web 框架或第二套密码实现。

“不做故障注入”不表示删除已有验签、证书验证、输入边界检查。一个测试夹具中的坏签名检查不是用户可配置的故障功能。

### 三、固定产品决定（不是待 Agent 自选的示例）

| 项目 | 本版约定 |
|---|---|
| 新实验 | 完整链路：准备 → Sign → TCP/TLS → 发消息 → 接收端 Verify → 确认 |
| 数据 | 每组一份；通用自动负载固定 100 条，每条原始内容 256 B |
| 支付负载 | 同样 100 条，使用实际付款编码长度；不得截断或填充成 256 B |
| 长度说明 | 256 B 仅指通用原始内容，不含上下文、签名、Base64、HTTP/TLS 开销 |
| 每请求 | 固定 100 条。因此一轮一份数据、一个 HTTPS 请求、一个新连接 |
| 重复次数 | F01 沿用一次；F02 起完整支持整数 1–100，默认 5，快捷值 1/5/20 |
| 预热 | 无字段、无入口、无执行逻辑；第一次正式执行也计入统计 |
| 密钥策略 | 每 Case 生成一把消息签名密钥，各轮复用；每轮重新调用 Sign；不同 Case 不复用密钥 |
| 连接策略 | 每请求一个新的 curl 进程 / 新连接，不跟随重定向、不用代理、不重试；TLS 1.3、HTTP/1.1、无恢复、无票据、无 early data |
| 对称套件 | 保留已有统一的 TLS_AES_128_GCM_SHA256 |
| 正式执行 | 一个 worker，Case 顺序执行，每个 Case 内轮次顺序执行；不与另一组正式测量并发 |
| 本地设置 | F02 前后可先用 loopback；F03 的三个预设必须使用同一个隔离拓扑 |
| TLS 认证 | F01–F03 只有 ECDSA P-256 可用；F04 必须加入 ML-DSA-65，与前者真实对比 |
| 实现选择 | 消息签名选择精确算法/参数/实现三元组；TLS 实现属于其真实运行栈，不随消息 AVX2 开关变化 |
| 参数上限 | 200 Case；最多 1,000 个计划完整轮次，即 100,000 次计划消息处理 |
| 超时 | TCP 建连 10 s；单请求 120 s；单轮 150 s；不套用旧“整 Run 600 s”限制到重复实验 |
| 重新启动 | 中断组保留已完成样本，标记 interrupted；不自动续跑或重发，用户显式新建实验 |

本版删除的是数据规模这个实验变量，不表示数据规模在一般情况下不影响性能。

### 四、计数和状态的准确含义

- Group：用户点击一次开始生成的一组实验。
- Case：一个精确消息签名选择 × 一个密钥建立选择 × 一个 TLS 认证选择 × 一个网络预设。
- Repeat：一个 Case 内对整份 100 条数据执行一遍完整在线流程。编号从 1 开始。
- 本版每 Repeat 对应一个请求和一个连接尝试；提前原生失败时可能尚未建立连接。
- 组合数 `C=|S|×|K|×|A|×|N|`。签名参数及实现已经包含在 S 的精确叶子中；安全分类、重复次数、数据集不另乘一次。
- 计划轮次 `C×R`，计划消息数 `100×C×R`。计划握手尝试数最多 `C×R`；实际次数必须从执行记录读取。
- 不兼容的已选绑定阻止开始，并给出具体组合原因；不静默忽略选项，也不生成假可用选项。
- 每轮状态固定为 `success / failed / timeout / cancelled / not_run`。应用确认另用 `verified_count / confirmed_count / unknown_count`，HTTP 200 不等于成功。
- 完成 100 条合法确认才是 success。返回坏签名、少条目、关联不匹配等均不是 success。
- 普通网络超时/传输失败计为该轮失败并继续下一轮；不重试该轮。密码程序异常、身份验证错误、协商不匹配、配置漂移停止整组，保留结果和明确原因。
- 用户取消使未开始轮次 not_run；它们不进入“已执行轮次”的成功率分母。中断/取消组不能显示为已完成。
- 关闭页面不取消；刷新通过 group_id 只读恢复。单机重启不承诺断点续跑。

### 五、计量口径

1. `case_setup_ms`：Case 的消息 KeyGen、上下文准备/登记等，单独记录。数据生成、证书生成和网络环境建立的耗时可记到组级准备信息，不重复计到每轮。
2. `online_elapsed_ms`：完成该轮载荷信封准备和登记后，在调用 Sign 批处理之前取客户端单调时钟；收到并校验整份确认后结束。包含这段路径内的原生进程启动、Sign、编码/发包、TCP/TLS、服务端验证和确认等实际开销；不含之后的结果汇总与导出。
3. `sign_compute_ns / verify_compute_ns`：只保存原生适配器真实返回的计算时间。不能由进程时间换算、不能从旧独立 KEM 基准搬数值。
4. 保留 curl 原始 `time_namelookup/time_connect/time_appconnect/time_starttransfer/time_total`、应用上传/下载大小、连接数与退出码。
5. TLS 阶段观测为 `(time_appconnect-time_connect)×1000` ms，仅限本版约束下的一条已完成握手的新连接。握手完成但 HTTP 后续失败时仍可保留握手时间；握手未完成时为 null，不使用失败输出中的 0 冒充实测。
6. 新传输write-out增加time_namelookup。`tcp_connect_observed_ms=(time_connect-time_namelookup)×1000`，只在TCP连接完成、原始顺序有效时提供；time_namelookup作为前置解析/准备观测，不冒充TCP时间。`request_total_ms=time_total×1000`。它包含 TCP/TLS 与消息交互，不能与握手时间相加。
7. `post_tls_exchange_ms=(time_total-time_appconnect)×1000` 只在握手完成、原始计时有效时提供，命名为“TLS 后请求与确认”，不是“纯网络传输时间”。不能减去远端 Verify 后命名成网络耗时。
8. 分解图只使用同一个 curl 计时域中的非重叠阶段；消息 Sign、远端 Verify 等嵌套/跨进程数据单独展示。总耗时不强行等于全部指标之和。
9. 所有 ns 在 JSON 中以十进制字符串保存；ms 用有限非负 number。无值用 null + reason；不能填 0、NaN 或 Infinity。
10. TLS 内部 KEM compute、TLS 内部认证 Sign/Verify compute、完整握手线上字节、TCP 重传字节本版不新增插桩；不显示空白“大卡片”伪装功能，可在技术详情说明未采集。
11. 证书 DER 字节数（F04）是静态证书信息，不叫握手通信量；HTTP body 大小也不叫 TLS 线速流量。
12. 方法名固定 `fullchain-curl-v1`，记录实际 curl/OpenSSL/nginx 版本、原生实现和网络拓扑。旧 P10 方法或不同拓扑不自动混算。

统计固定：延迟只对该指标确实存在的样本计算；总体成功延迟仅取 success 轮次，并同时显示失败/超时数。P50/P95 使用 nearest-rank：排序后索引 `ceil(p*n)-1`；n=0 为 null，n=1 为该值。n<20 提示“小样本，仅作实验观察”。不删除离群值。成功率 `成功轮数/已执行且非用户取消的轮数`；分母为 0 时 null。确认吞吐 `已确认消息总数/全部已执行且非用户取消轮次的 online_elapsed 总秒数`，失败耗时包含在分母中。

### 六、最低限度的数据和接口约定

F01 继续使用旧 API；F02 建立以下轻量接口并切换公共前端。不是创建一个正式协议产品，不要求 JSON Schema 大工程或新生成器。一个 Python 类型定义文件和对应 TypeScript 类型即可。

#### 6.1 新设置草稿

```json
{
  "spec_version": "bench-1",
  "dataset": {"source": "auto", "dataset_id": null},
  "message_signatures": [
    {"algorithm_id": "<catalog value>", "parameter_set_id": "<catalog value>", "implementation_id": "<catalog value>"}
  ],
  "key_establishment_ids": ["ke-x25519-mlkem768"],
  "tls_authentication_ids": ["auth-ecdsa-p256"],
  "network_profile_ids": ["local"],
  "repetitions": 5
}
```

`<catalog value>` 是说明占位符，程序和测试不得使用它。消息算法 ID 取现有登记原值，不另造名称。
`dataset.source` 仅 auto/existing；existing 必须给属于当前用户的有效 ID，auto 必须为 null。不要增加 count、message_size、warmup、fault、test_mode 或 arbitrary_url 字段。
新API拒绝未知执行字段，不得忽略warmup/fault/test_mode/custom_network/count/message_size等输入后仍返回成功。
固定注册 ID：`ke-x25519`、`ke-x25519-mlkem768`；`auth-ecdsa-p256`、F04 的 `auth-mldsa65`；网络 `local / delay20 / limited`。
固定名称不代表自动可用：catalog.available 仍取真实环境检查。

#### 6.2 建议落地为以下确切端点

均位于现有应用中，不创建第二套 FastAPI。控制端点使用已有登录/权限和 owner 校验；接收端不使用浏览器 token，而使用已有网关信任边界的通用化版本。

| Method | 完整路由 | 行为 |
|---|---|---|
| GET | `/api/pqc/v1/bench/options` | 可用消息算法、TLS 配对、网络、固定策略、上限 |
| GET | `/api/pqc/v1/bench/datasets?page=1&q=` | 当前 owner 的数据列表，每页 20 |
| POST | `/api/pqc/v1/bench/datasets` | 固定规格自动生成，或支付适配器提交100条已编码内容；返回数据 ID |
| GET | `/api/pqc/v1/bench/datasets/{id}` | 摘要及有界明细 |
| DELETE | `/api/pqc/v1/bench/datasets/{id}` | 软删除，不破坏历史引用 |
| POST | `/api/pqc/v1/bench/preview` | 只读校验、组合明细及计划计数，不生成文件/Run/网络环境 |
| POST | `/api/pqc/v1/bench/experiments` | `{client_request_id,draft}`，原子受理为一个组 |
| GET | `/api/pqc/v1/bench/experiments` | owner 历史，每页20 |
| GET | `/api/pqc/v1/bench/experiments/{id}` | 状态、Case摘要、已完成轮次 |
| GET | `/api/pqc/v1/bench/experiments/{id}/samples` | 原始轮次样本，page/page_size/case_id；最大每页100 |
| POST | `/api/pqc/v1/bench/experiments/{id}/cancel` | 请求停止本组，不删除已完成样本 |
| GET | `/api/pqc/v1/bench/experiments/{id}/export?format=csv` | F03实现；每正式轮一行，返回统计同源数据 |
| POST | `/api/pqc/v1/bench-receiver/packets` | 内部被测接收端，只能经受信网关调用 |

统一响应沿用项目成功/失败包装；不要把内部函数返回值当成可任意更换的 HTTP 协议。路径若已被当前代码使用，保留同语义实现；真实挂载前缀冲突必须在交接中列出唯一映射，不能让前后端各猜一份。
自动创建数据和提交组共用一次 client_request_id；重试相同请求返回同一个 group_id，改变请求内容却复用 ID 应返回冲突。只实现一个文件锁保护的小型提交索引，不建设分布式幂等系统。

#### 6.3 文件存储和单 worker

新数据与结果固定使用现有私有 runtime_data_root 下的 `benchmark/`，不新增业务数据库表，不另起 SQLite，不在 Git 仓库中保存运行数据。

```text
benchmark/
  datasets/<dataset_id>/metadata.json + items.jsonl
  groups/<group_id>/config.json + status.json + samples.jsonl + summary.json
  groups/<group_id>/cases/<case_id>/context.json + secrets/...
  submissions/<owner>/<client_request_id>.json
```

JSON 更新使用临时文件+原子替换；samples.jsonl 单 worker 追加。保留已有私有目录权限和受控路径工具。public API 不接受可执行文件路径、输出路径、CA路径、命令行字符串。当前单机只允许一个活动组；第二个不同组返回 EXPERIMENT_BUSY，不新增复杂队列。新组公开状态固定为 queued/running/completed/completed_with_failures/failed/cancelled/interrupted：所有计划轮结束且全成功为completed，全部结束但有普通失败为completed_with_failures，配置/认证/原生致命错误为failed，取消和中断分别保留对应状态。不要另建补偿状态机。
`samples.jsonl`只写已经开始的轮次；未开始数量由计划减去已开始数得到，不伪造时长为空的“实测样本”。CSV导出已开始轮次，组级摘要另保留计划与未开始数量。
复用已有 worker 生命周期和互斥能力，新组不能依赖旧 PaymentItem/Acceptance 表。F02 后旧创建接口不再创建付款专属 Run，返回明确只读/已迁移信息；历史 GET 仍可用。

### 七、架构与运行约束

- 新执行算法、计时、TLS、网络、统计逻辑只有一份。通用页和支付页提交同一种草稿、调用同一个入口、读取同一 group_id。
- 可复用旧函数；禁止把 payment engine 整文件复制一份后改名作为长期第二内核。
- 支付适配器只能编码数据和提供展示映射。不可解析 payload 中的金额来决定内核状态。
- 通用代码不得 import 支付适配器、旧 PaymentItem/Acceptance、银行控制模块。历史适配可留在明确的可选模块。
- `PQC_PAYMENT_ENABLED` 只控制支付包装；`PQC_LEGACY_HISTORY_ENABLED` 只控制旧历史装配。测试纯模式时二者均为 false。通用前端构建/源码集合排除支付与旧业务执行模块；后端在原已绑定运行目录的独立进程中，用测试导入阻断器禁止这些模块并真实运行。这样验证“不能依赖支付”，而不强行复制/重绑定已锁定的WSL与密码库路径。
- 字符串 `pqfin`、旧私有根路径名、已有数据库里残留的旧表不等于运行依赖，不为改名做大迁移。
- 复用当前锁定的 C 库和 curl/Nginx；不改成浏览器 fetch 或 Python 默认 ssl 承担被测 TLS。
- F04 优先验证已有 OpenSSL 3.5.9 运行栈。依赖有算法不等于 TLS 已支持；不可用就报告具体原因，不把一个 ECDSA Profile 换名成 ML-DSA。
- 实际需要构建差异时隔离新构建；同组经典/PQC对比使用同一传输栈。不得覆盖旧 P10 二进制或伪造旧验收摘要。

### 八、独立 Agent 的工作方式

先读取本 Plan 列出的少量相关文件、AGENTS.md、现有工具入口并看 `git status --short`。沿用当前工作区，不切回或 reset 到本文基线，不覆盖用户修改。
只实施本 Plan 的编号步骤。找不到同职责代码时报告实际发现并按给定目录新增；不得把“适配当前代码”理解为全面重构。
现有仓库要求授权的迁移、服务重启、部署和权限修改，仍按其规定处理；缺少授权时完成独立代码工作，明确列出未执行操作，不能偷偷绕过。
不自动 commit/push，不重新维护 Pxx/Rxx 证据，不执行压力测试全集。每个 Plan 只完成其三个轻量检查；提交代码前仍遵守仓库已有 check 规定。
依赖按顺序合入；本版不要求并行 Agent、worktree 或新的调度器。
最后更新 `docs/benchmark/Fxx-handoff.md`，控制在约30行：实际路径与基线、改动文件、已实现入口、真实执行命令/结果、没有实现的内容、下一阶段必需接口。只有代码/模拟通过而没有实机验证时写清“未验证”，不写“完成真实实验”。

## B. 本阶段的具体工作

### 1. 本阶段任务

你是F02实现Agent。F01已把设置组件公共化，但仍调用旧付款后台。本阶段将所有新实验切换到同一个通用测试内核，保留旧结果只读入口；不增加数据库表，不编写全面历史迁移。
必须已经取得F01改动和交接文件。缺少公共设置页时先完成明确缺口，不另写第二套页面。

交付后应同时可运行：通用自动数据实验、支付编码数据实验。两者调用相同的执行函数，不是各维护一个runner。

### 2. 先读的文件

- `AGENTS.md`、`.plan/environment.lock.json`（只读，不打印秘密）、`docs/phase1/USAGE.md`。
- F01 handoff、公共设置组件、`web/src/service/pqc/experiment-store.ts`。
- `worker/pqc/engine.py`、`lease.py`、`runtime.py`、`entrypoint.py`。
- `app/business/pqc/orchestration/service.py`、`observations.py`；`transport/client.py`。
- `app/business/pqc/business/control.py`、`bank_transport/`中的认证、router、验证调用；`module.py`、`models.py`、`entrypoint.py`。
- `native/core/launcher.py`、`native/core/include/pqfin.h`、`native/core/process_control.py`。
- `profiles/tls/gateway.py`、`profiles/tls/profiles.json`、`deploy/pqfin-tls/nginx.conf.template`。
- 当前四个生命周期命令实际调用的服务配置/管理器文件；通过入口定位，不猜测另一份运行目录。

### 3. 固定的代码组织

```text
benchmark/                         # 可独立导入，不依赖FastAPI/付款ORM
  types.py                         # 轻量类型和检查
  dataset.py                       # 固定数据生成、读取、摘要
  encoding.py                      # 通用签名字节
  store.py                         # 私有文件存储
  engine.py                        # 唯一新的完整链路执行函数
  receiver.py                      # 验证和确认逻辑
  transport.py                     # 通用受控curl调用，调用已提取的共用低层工具
  results.py                       # F02基础汇总，F03扩展
app/business/pqc/benchmark_api/    # 现有应用中的控制和内部receiver薄路由
applications/payment/              # 可选数据编码与显示映射
worker/pqc/                        # 原进程入口和锁；调度benchmark，不再生成旧付款Run
profiles/tls/benchmark_profiles.json + benchmark_gateway.py
```

若已有完全同职责模块则复用并在handoff给出对应关系；只因名字不同不能再造一个。不要建立抽象插件注册中心。
控制路由的actor/response辅助函数应提到中性模块，如`app/business/pqc/control_support.py`；不能为了调用`actor_from_user`而导入整个旧付款control并装配其写路由。

### 4. 执行步骤

#### 步骤 1：先提取可复用能力，再改调用方

列出当前实际提供Sign/Verify、启动受控子进程、解析curl计时、读取可信网关记录的函数。
将其中不涉及付款的代码移动为共享工具，让新路径调用。必要时旧只读/兼容代码也调用同一工具。
不得复制整个付款engine/client文件作为新实现；不得重写ML-DSA/AIGIS等算法。
现有能力枚举若依赖付款orchestration，提取其“原生能力发现”部分，使benchmark不导入PaymentItem/Acceptance。

#### 步骤 2：实现固定通用数据与数据管理

自动数据固定100条×256 B。seed在服务端生成一次uint32；数据生成可固定为`SHAKE256("NGCC-DATA-1\0" || u32be(seed) || u32be(item_index)).digest(256)`，item_index=1..100。保存seed和generator_version，仅用于复现数据，不接管原生库RNG。
数据digest定义为SHA256：`"NGCC-DATASET-1\0" || u32be(100) || Σ(u32be(len(raw_i)) || raw_i)`。显示名、created_at、数据ID不进入digest。
数据创建接口提供两种输入：auto（生成上述固定数据）和encoded（恰好100条已编码字节，供支付适配器）；encoded单条非空且<=3072 B，超过则拒绝，不能截断。
执行草稿只引用auto/existing，不能直接带任意执行路径或代码。
列表按created_at倒序、每页20；支持q按名称搜索；详情可分页看消息和摘要。DELETE只标记deleted_at，历史引用和文件保留；活动组引用时拒绝删除。
默认开始时自动创建，单独“新建并选用”也调用同一生成函数。历史复用默认使用原dataset_id，不自动换数据。

#### 步骤 3：实现通用签名信封，不解释载荷

本版采用以下确切字节格式，避免Agent自行选择JSON签名方式：

```text
b"NGCC-BENCH-1\0"
|| group_uuid.bytes                 # 16 B
|| case_uuid.bytes                  # 16 B
|| u32be(repeat_index)              # 1..repetitions
|| u32be(item_index)                # 1..100
|| dataset_sha256_raw               # 32 B
|| case_config_sha256_raw           # 32 B
|| u32be(len(raw_payload))
|| raw_payload
```

UUID是标准16字节形式，不是36字符文本。Case配置摘要来自排序键、紧凑分隔符、UTF-8的JSON，包含数据摘要、精确签名选择、TLS/网络绑定和固定策略，排除created_at及界面标签。
Python准备这些原始字节后直接交给现有C Sign。不要新写一个C编码器。
传输JSON仅携带group/case/repeat/index、上述信封的payload_b64和signature_b64。Base64是传输编码；服务端对解码后的实际收到字节Verify，不对重新编码内容Verify。
不同轮次信封不同，因此即使输入内容相同也不能复用旧签名；不承诺随机签名输出必定不同，只要求真实再次调用算法。

#### 步骤 4：为每个Case登记最小上下文

准备时登记：group/case、owner、数据摘要、配置摘要、唯一消息签名算法三元组、public key引用和格式、100条原始载荷摘要、预期TLS Profile。
每Case执行一次真实KeyGen，私钥只在本机私有case目录；native程序异常必须失败，不使用固定密钥填补。
内部接收端按group/case读取该上下文，不能接受HTTP请求额外指定公钥、算法、输出路径。
所有待测请求必须匹配登记上下文。Repeat和item身份参与确认关联；不新增付款受理表或消息队列。

#### 步骤 5：实现通用接收端

内部路由固定`POST /api/pqc/v1/bench-receiver/packets`，通过Nginx及现有等价网关凭据/来源验证进入。
解析有界请求，恰好100个唯一item；解码信封，检查长度、上下文和原始载荷摘要，然后对收到的字节执行真实C Verify。
响应包含group_id、case_id、repeat_index、request_id、每个item的verified/confirmed/error_code，以及真实verify_compute_ns。只有签名有效且上下文匹配才confirmed=true。
重复/多余/缺失item均返回明确错误，不能根据HTTP200或“返回了数组”当作成功。
不查询金额/账户/币种，不导入旧银行router，不维护账本。
内部结果和错误也不输出私钥、共享密钥或网关token。

#### 步骤 6：新增受控Benchmark网关映射，保留旧Profile含义

F02增加两个新的基准Profile：`bench-ecdsa-x25519`、`bench-ecdsa-x25519mlkem768`，本机端口固定22443、23443。端口占用时报告冲突，不随意换端口。
复用锁定Nginx/OpenSSL及已有ECDSA证书，若域名使用既有server_name，则保留该名字及证书验证。
新配置仅允许bench-receiver路径，不开放任意代理；仅监听本机loopback。旧20443/21443的付款Profile和已登记摘要不改含义。
控制面仍在现有API；被测接收端装配在同一应用。为F03预留受控Unix socket连接现有API的方式，但F02不创建namespace。
网关写入/记录自身request_id、profile、TLS版本、组、cipher、session_reused和connection_requests；外部同名头先删除/覆盖。

#### 步骤 7：使用通用curl传输，不直接调用接收函数

保留现有锁定curl二进制和私有调用目录。请求只能选择服务端登记的Profile ID。
固定HTTP/1.1、TLS1.3、证书及hostname验证、无代理、无重定向、无自动重试；禁止 -k。curl的首个参数用--disable/-q忽略用户.curlrc；显式清空Expect头，避免不同请求体尺寸触发100-continue策略差异。新write-out增加time_namelookup，不改变旧历史解析格式。
每Repeat启动一次新curl进程，发送100条一次请求，获取真实write-out、响应和网关记录。
调用方给出受控参数结构，禁止前端传curl命令字符串。提取共用低层代码后，新transport不导入付款编码/验证函数。
本阶段已经按共同口径保存TLS阶段观测及原始计时，F03只扩展统计和显示，不更换测量方式。

#### 步骤 8：实现唯一engine和重复循环

唯一入口形如`execute_group(group_id, stop_requested)`，由已有单worker调用，而不是FastAPI请求内同步跑测试。
Case顺序按签名三元组→KE ID→认证ID→网络预设目录顺序；Repeat按1..R。先不随机化执行顺序。
每Case准备一次密钥；每Repeat准备新信封并登记其身份，开始online计时，Sign全部100条、发请求、校验全部确认、结束计时并保存样本。
F02即支持repetitions整数1..100、默认5，无预热。完成最后一轮即结束，不因为失败再补测。
样本写入按组单worker追加；不要每条消息单独写一张ORM表。

#### 步骤 9：实现最小状态与取消

使用共同约定中的单机状态；最多一个活动组，新组忙时返回EXPERIMENT_BUSY。
保留现有进程互斥/归属管理，不新增Redis/Celery队列。
用户取消设置标志；在阶段之间检查，阻塞curl由现有进程控制和明确超时退出，保留已完成样本。不使用Web页面是否打开来控制worker。
启动发现上次RUNNING遗留时标interrupted，保留文件，不自动重发。不要为此添加付款级补偿/事务日志恢复。
普通网络失败继续下一轮；密码失败、证书/协商错误停止组。错误字段要让页面区分两类。

#### 步骤 10：实现最少控制API并统一提交

使用共同接口表，新增API仍使用既有认证、权限包装和owner隔离。不要从请求中的owner_id取得权限。
preview是纯函数式读取：验证数据、能力、组合数及上限；auto数据按100条计算，不创建数据。
create用一个小型文件锁保护提交索引，先查询相同owner/request ID，重复则返回原group；同ID不同draft拒绝。执行调用不放进提交锁。
auto在一次提交中创建一份数据、生成精确配置和Case，最后将组标queued。中途失败的已准备数据ID保存在同一提交记录中，重试不生成第二份。
组配置和实际数据摘要不可被后续修改；显示名或支付标签单独存放。
F02基础summary保存计数和单轮数据；F03补充分位数/图表，不改变基本身份与类型。

#### 步骤 11：把F01切换到新接口

复用原公共组件和store，把旧请求函数替换为bench请求适配。原前端draft映射到共同JSON结构。
新数据摘要可以准确显示100条×256 B；支付数据按实际大小显示。
重复次数变为可编辑整数及1/5/20快捷值；网络仍只读local、TLS认证仍只读ECDSA。
开始不再走旧createBatches+legacy submit，改为bench create一次请求；300ms自动预检和错误定位继续保留。
新组状态每1s只读轮询，离开页停止轮询不取消实验；通过URL中的group_id恢复。不新增WebSocket。

#### 步骤 12：将支付包装移到调用端

`applications/payment/`生成100条合成付款记录，编码成raw payload并调用同一个通用数据接口，得到dataset_id，再提交同一个BenchmarkDraft。
付款记录与item_index映射保存在应用附加元数据，不进入engine控制分支。不能写`if application == payment: run_payment_engine()`。
支付UI使用相同SettingsPage、结果API和指标组件，仅替换数据摘要/明细和“已确认消息”的文字解释。只称“模拟指令确认”，不说真实到账。
不再提供旧金额篡改按钮，不在后台保留新实验故障参数。

#### 步骤 13：让旧执行路径只读退出

F02切换前先确认旧活动任务已结束或由已有安全取消流程结束；不要自动迁移/重放活动付款任务。
所有旧新建Run/新建实验写入口不再产生付款专属执行任务，返回LEGACY_READ_ONLY并指向新界面。旧历史GET、旧数据和原始结果仍可保留。
已有旧engine恢复函数可保留给历史维护，但不得成为新任务的另一种执行分派；不要为兼容继续承诺旧新建演示也要完整运行。
不要清空旧数据库，不重新计算旧摘要。

#### 步骤 14：真正解除装配依赖

通用默认路由应在`web/src/views/pqc/benchmark/`，不由payment目录作为唯一入口；旧付款入口只做支付包装/历史跳转。
模块、模型导出、init_data、entrypoint、worker在纯模式下不导入旧PaymentItem/Acceptance及付款router。公共actor/权限帮助函数从中性文件导入。
复用现有应用认证库；“纯测试”不等于删除用户登录系统。新库只需框架表，无新付款表要求。
F02添加两个可选装配开关，按共同约定进行纯模式验证。旧历史默认保留是否启用由当前安装配置决定，不能隐式加载。

#### 步骤 15：接入原生命周期并给出一次真实访问路径

仅增量调整现有start/stop/status所登记的服务命令和进程列表，使新worker与网关被正常启动、停止和查询。
stop先拒绝新实验并请求当前组停止，再关闭其进程；status读取新组状态。不要通过手工后台启动一组无人管理的进程完成“演示”。
现有版本/静态资产校验若阻止新代码运行，增加可识别的新构建登记，不改写旧Pxx的PASS文件，不删除锁绕过检查。
涉及实际部署/重启授权时按AGENTS处理；代码实现与实际启动验证分开报告。

### 5. 本 Plan 只做三项检查

1. 相关Python/前端检查，以及一个通用信封/确认测试：身份改变、少一个item或无效签名不能判成功。只做夹具，不做故障注入功能。
2. 固定100条，选择一项消息签名×两个已有KE×5轮，真实Sign→TLS→Verify→确认，得到2个Case、10轮、1000条计划处理；核对两个KE的真实协商和一次取消后不伪造剩余轮。
3. 两个可选开关关闭，通用前端构建排除支付/旧业务页面；后端在原绑定路径的独立测试进程中阻止import applications.payment及旧business/bank_transport/domain模块，真实跑一轮并确认sys.modules未加载它们。另在允许历史的原配置中打开一份旧结果，再用支付包装读取同一新Run，核对指标一致。

第3项不删除用户工作区或旧数据库，不克隆并重绑定冻结的密码运行时。导入阻断器仅是测试夹具，不进入生产代码；若必须加载付款模块才能通过，则本Plan未完成解耦，不能只截图菜单隐藏宣称完成。

#### 检查命令与测试文件约定

本Plan提供`tests/benchmark/test_f02_core.py`（unittest，测数据/信封/确认）及只在测试中使用的payment import阻断夹具。纯逻辑检查命令为`uv run --offline python -m unittest discover -s tests/benchmark -p 'test_f02_*.py'`；前端使用`pnpm --dir web typecheck`。真实TLS与纯模式验证使用已经绑定的实验实例，通过网页或认证API执行，不建立另一套验收平台。若环境要求私有uv，沿用现有入口对应二进制；不能换系统Python。测试文件是本Plan要提交的，不假定已经存在。

### 6. 对下游的交付

handoff必须给出：唯一engine入口、native调用方式、共用curl工具位置、新API实际完整路径、runtime根读取方法、网络包装调用点、TLS Profile目录、样本示例、可选模块清单。
F03应能直接在传输前后挂接网络环境，不需要另写engine；F04应能增加auth/KE配对，不需要新建结果模型。
