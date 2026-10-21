# F03 — 三个固定网络预设与同源结果分析：Codex独立执行任务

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

你是F03实现Agent。F02已提供唯一通用engine、每组一份固定数据、重复执行、轻量文件结果和两个ECDSA认证TLS Profile。本阶段只增加固定网络环境和结果分析，不重写底层、不增加任何用户自定义参数。

输入必须包含F02代码及handoff。核对可真实执行一轮后再改造；不要把F02缺少的重复逻辑悄悄放进独立TLS runner。

### 2. 先读的文件

- 共同范围、F02 handoff、`benchmark/engine.py`、`transport.py`、`results.py`、`types.py`、`store.py`。
- `profiles/tls/benchmark_gateway.py`、Benchmark Nginx模板与现有API监听配置。
- 公共SettingsPage、ExperimentSummary、结果组件及API/store。
- `.plan/environment.lock.json`的路径/二进制信息、现有start/stop/status注册、进程控制工具。
- `tc-netem`手册中delay、rate、loss的语义；仅用于正确施加三个预设，不借此扩展功能。

### 3. 修改范围

新增 `profiles/network/presets.json`、`benchmark/network.py`、`scripts/network_lab/`；扩展F02 engine调用点、Nginx受控网络接入、样本统计及前端结果。
禁止：用户可写tc参数、扫描器、任意网卡/目的URL、抓包产品功能、独立握手模式、新的生产运维系统。

### 4. 执行步骤

#### 步骤 1：写死三个预设

```text
local:    每方向附加延迟0 ms；不注入限速；丢包0%
delay20:  每方向附加延迟20 ms；不注入限速；丢包0%
limited:  每方向附加延迟50 ms；每方向10 Mbit/s；每方向随机丢包1%
```

目录ID就是local/delay20/limited。显示名可中文，参数值不能按Agent对“真实网络”的判断修改。
预设文件由维护者代码管理，不开放API编辑。前端只提交ID，后端拒绝额外delay/rate/loss字典。
“20ms”是单向附加值，不能标成RTT20ms。local不是实际零延迟，也不是物理无限带宽。
1%是每方向丢包配置，不承诺本次有限样本恰好丢1%的包。

#### 步骤 2：先检查隔离网络能力

检查已配置WSL发行版中iproute2、network namespace、veth、netem和运行权限。不要默认有Docker，不要求安装Kubernetes/容器平台。
缺少软件/权限时列出具体项及所需操作，按授权边界处理。已有loopback实验仍能运行，但必须标topology=loopback-v1，不能把delay20/limited降级为local。
只有三个预设真实可施加，本Plan的网络部分才完成。

#### 步骤 3：使用同一个三节点拓扑

```text
ns-client -- veth -- ns-router -- veth -- ns-server
  curl                  tc                TLS Nginx
```

所有三个预设都走这个拓扑；只能改变router两侧朝接收端出向的队列配置。local不得改走host loopback。
建议固定两条隔离链路：10.231.0.0/30和10.231.0.4/30，地址仅在namespace中使用；路由只添加在这些namespace中。若内部名字/地址与本项目已有资源冲突，报明冲突，不接管不明资源。
转发只在ns-router内开启，不修改主机默认路由、lo、Wi-Fi网卡或全局net.ipv4.ip_forward。
每个组创建一套带短group ID前缀的资源；Case之间只切换preset，组结束清理。不要每轮新建一次拓扑。
固定MTU和队列内部设置，记录到环境摘要；不把它们变成页面参数。

#### 步骤 4：打通接收端，但不暴露控制面

TLS网关运行在ns-server；控制API、Redis和worker仍在主机正常网络。
优先使用一个私有、非abstract的Unix socket作为跨namespace的内部转发入口，文件系统共享，路径只在私有runtime中。
具体实施：在现有主机Nginx配置中增加只监听该Unix socket的receiver转发server，精确代理bench-receiver路径到原API的127.0.0.1端口；namespace中的TLS Nginx再proxy_pass到这个socket。复用同一个FastAPI应用，不另起第二套业务服务。
Unix入口不挂登录/管理/任意路径，不对外监听；保留namespace TLS网关注入的可信TLS关联信息和内部凭据，不能用主机这一跳的明文连接信息覆盖它。
socket权限、runtime路径沿用现有私有工具。若既有应用已提供可用UDS，则直接复用，不额外加转发。

#### 步骤 5：建立小型受控网络命令入口

创建/设置/关闭操作接受group ID和preset ID，不接受shell、接口名、IP和任意可执行路径。
特权操作只负责本项目namespace/veth/tc及登记的Nginx/curl进程启动；API与完整worker不以root运行。
curl在ns-client启动后使用原用户身份执行，仍只能使用已登记的二进制、参数和文件。不得通过网页提供sudo密码。
构造命令用argv，不拼shell；目标固定来源于TLS注册表，server_name保持原证书中的名字，通过受控--resolve映射到ns-server地址，保留SNI及hostname验证。
未取得权限时阻止受损网络运行，不能用Python sleep、前端动画或随机延迟模拟。

#### 步骤 6：把网络挂到唯一engine

Group准备阶段启动隔离拓扑及对应TLS网关。每Case运行前应用preset并保存实际qdisc摘要，之后按F02原流程执行R轮。
进入netns的进程准备开销若不在curl内部计时，可能仍计入online墙钟，这是实际工具开销；不要偷偷减去一个估计常数。
准备、切换网络和清理不计入每轮online_elapsed_ms。设置页只读展示实际拓扑/环境，不能拿F02 loopback和F03 namespace默认计算严格加速比。
请求失败仍按F02规则记录和继续；网络不是新的业务场景、不是另一套执行器。

#### 步骤 7：做一次简单生效检查，不做预热

在开发/验收时检查qdisc与少量ping：delay20相对local的往返附加延迟大致40ms，limited大致100ms，允许主机处理抖动。
这只是独立的网络配置验证，不是正式组每Case的握手预热。正式运行不发送并丢弃前几次HTTPS请求，也不忽略第1轮。
不设严格纳秒级通过阈值、不做复杂丢包统计证明；limited的有限样本可以没有观察到丢包，不能人为改结果凑数。

#### 步骤 8：将网络多选接入既有设置区

“测试数据与网络”中显示三个紧凑复选项，每项下方一行实际参数。默认只选local。
没有“自定义”“扫描”“高级网络”按钮，没有延迟/带宽/丢包输入框。
数据仍一份固定100条；repetitions沿用F02，不新增预热。
预检/提交使用最新catalog返回的可用预设；失效已选项保留并阻止开始。
摘要按S×K×A×N计算；例如1签名×2KE×1认证×3网络×5轮=6 Case、30轮、3000条计划消息。数字由后端校验，不是页面硬编码。

#### 步骤 9：完善逐轮原始样本

每轮至少保存group/case/repeat身份、数据摘要、算法三元组、auth/KE/profile/network ID、实际协商和证书验证状态、online_elapsed_ms、Sign/Verify compute、curl原始计时、应用上传/下载字节、确认数、状态和失败原因。
继续保存F02已存在的字段，不另建一份TLS结果库。所有统计从这些样本计算。
如果握手已完成而请求超时，TLS观测仍可存在；如果未握手，不能把0作为延迟样本。
通信大小只命名为“HTTP请求体/响应体”“签名实际长度”。不能把它们改成“握手流量”。

#### 步骤 10：实现统一结果计算

在`benchmark/results.py`实施共同约定的nearest-rank P50/P95、成功率、确认吞吐和样本计数。前端不重算另一套统计。
分开返回：计划轮数、已开始轮数、成功、失败、超时、用户取消、未执行；明确成功率分母。
只读结果接口可从已完成JSONL实时聚合；本项目规模内无需统计缓存服务或后台分析任务。
所有单位和null原因保持一致。多次读取不得改变运行状态或写新的测量样本。

#### 步骤 11：结果页分为三个标签

**总体对比**：Case表，展示算法/KE/认证/网络变化、online P50/P95、确认吞吐、成功率、样本数。默认以选中组全部Case为数据源，不只取最近20条。

**阶段分析**：分别展示消息Sign、TCP、TLS阶段、TLS后请求与确认；Verify在请求阶段内部单列。禁止把request_total、TLS、Verify全相加作为总耗时。
可以用同一个curl计时域的连续区间做分解图，跨进程compute用旁边的小表。无需“精确CPU/网络占比”的伪结论。

**详细数据**：可按Case分页看Repeat原始指标、实际配置、错误和计量方法；技术详情列出未采集指标，不堆一排空卡片。

#### 步骤 12：图表固定为少量可解释视图

使用现有ECharts，交付：

- 分组柱图：不同配置的在线链路P50/P95。
- 分组柱图：三个网络预设下的TLS阶段P50/P95。
- 同条件消息Sign/Verify compute对比图或表。
- 成功率与失败数表。

网络预设是分类轴；limited同时改变三个因素，不画成“只改变延迟”的连续曲线，不插值、不拟合。
提供“比较消息签名 / 比较密钥建立 / 比较TLS认证 / 比较网络”的结果筛选；它们不是运行模式。改变一个比较轴时，其他维度必须选择固定值；多因素总览标“组合配置对比”。
TLS认证目前只有一种，F04之后用同一组件出现两项。没有有效样本显示“—”，不画0柱。

#### 步骤 13：实现基线与导出

基线只在当前筛选的可比Case中选择，默认不主动选一个看起来最快的Case。
本版相对耗时比定义为`当前P50/基线P50`，标签写“相对耗时，越小越快”。基线缺测/为0不计算；避免“加速比”方向含糊。
CSV每正式Repeat一行，带身份、配置、方法、单位列、状态、原始指标；可另导出整个组JSON。字段命名稳定，ns保持整数文本，null用空值并保留reason列；字符串CSV正确转义。
图表切换、筛选、基线、导出只GET已有结果，不能触发新建或补采。

#### 步骤 14：生命周期与简短使用说明

将namespace、辅助Nginx、Unix转发入口纳入现有实验生命周期。取消/正常结束/异常时只停止自己登记的PID和接口。
资源所有权无法确定就报告不能自动清理，不能为“退出干净”删除所有ngcc前缀资源或主机qdisc。
更新使用说明：三个preset参数、一次完整重复的含义、样本数与小样本提示、计时不含setup、分析页不重跑。

### 5. 本 Plan 只做三项检查

1. 静态检查+一个固定样本统计测试，覆盖null/失败/P50/P95和嵌套计时，确保前端只展示服务端结果。
2. 真实1签名×2KE×3网络×5轮，得到6 Case、30轮、3000条计划处理；检查qdisc及简单延迟对照；不要求所有丢包条件一定零失败，不要求算法性能达到预设值。
3. 在运行中取消一次，确认剩余轮不补跑、自有网络资源清理且控制页仍可用；再切换分析标签/导出，检查没有任何启动请求和新增样本。

如果namespace不可用，报告具体阻塞并保留loopback能力；这不等于本Plan网络功能已完成。

#### 检查命令与测试文件约定

本Plan提供`tests/benchmark/test_f03_statistics.py`，以固定少量样本核对P50/P95、失败分母和null。运行`uv run --offline python -m unittest discover -s tests/benchmark -p 'test_f03_*.py'`及`pnpm --dir web typecheck`。NetEm生效与30轮流程在现有实例执行，记录实际helper命令与结果即可；不注册Pxx/Rxx gate。

### 6. 给F04的交接

提供：namespace网关配置生成位置、每profile监听端口/名字、证书加载位置、网络lease接口、runtime栈标识、auth目录接入点、结果筛选字段。
F04只能扩展真实auth/KE配对，不能更改本Plan三个preset、重复语义或统计方法来获得“更好看的性能”。
