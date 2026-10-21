# F04 — 完成 ECDSA / ML-DSA-65 TLS 身份认证对比：Codex独立执行任务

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

你是F04实现Agent。本阶段是四阶段最终交付的必做项，不是可选研究。F03已能用现有ECDSA认证，比较消息签名、两个KE和三个固定网络预设。
任务：加入真实ML-DSA-65 TLS服务器认证，使同一设置页可以独立多选“消息签名 / TLS密钥建立 / TLS身份认证”，并由同一个engine运行与分析。

本版目标仅为ECDSA P-256与ML-DSA-65两类认证；不接入全部签名候选、不增加PQC CA整链模式、不增加客户端证书认证或独立握手测试入口。

### 2. 先读的文件

- F02/F03 handoff、`profiles/tls/benchmark_profiles.json`、`benchmark_gateway.py`、三个网络预设与namespace网关模板。
- `.plan/environment.lock.json`中的openssl/liboqs/oqs-provider/curl/nginx版本、路径与构建信息。
- `scripts/bootstrap/crypto/build.sh`和provider生成配置（先读，不默认重构）。
- `benchmark/transport.py`、类型/组合/结果模块、前端auth选择和比较筛选。
- 实际锁定OpenSSL/curl的help与算法列表；OQS provider官方说明中的原生算法/Provider启用规则。

编写时锁中OpenSSL是3.5.9，liboqs 0.16.0，oqs-provider 0.11.0，curl 8.14.0。文件声明不等于当前进程实际加载，必须核对被调用的二进制。

### 3. 修改范围

修改Benchmark专属TLS profile、证书生成、网关绑定、能力探测、transport的必要观测、公共算法选择与结果auth维度。
不覆盖旧P10的20443/21443 Profile、隔离安装或历史摘要。不添加另一条“PQC专用runner”。不更换F03的计时方法、网络拓扑和固定负载。

### 4. 执行步骤

#### 步骤 1：按固定顺序确认现有栈可用性

使用项目锁定二进制而非PATH中的系统openssl/curl，检查：

1. 实际OpenSSL版本、Provider装载、curl TLS后端和实际链接库。
2. 是否具备ML-DSA-65密钥生成/签名能力。
3. 是否具备该方案的TLS签名算法支持、证书生成/加载能力。
4. Nginx与curl是否使用同一可支持该认证的栈。

优先使用当前OpenSSL的原生支持，不因为oqs-provider列表中没有ML-DSA就直接判缺失，也不为了把算法显示在oqs-provider下而降级OpenSSL。
UI的`auth-mldsa65`是产品ID；对应openssl名称/OID/TLS方案名以当前真实运行栈为准，写进注册表。Agent不得猜一个字符串然后把握手失败改成“自动回退”。

#### 步骤 2：只做必要的构建调整

现有栈可用就不编译新栈，只增加证书和Profile。
若只是配置/链接错误，修正Benchmark专属配置。
若锁定源码具备能力但现有构建未启用，使用同一锁定源码在独立Benchmark构建目录补构建；保存简短版本/命令清单，经典和PQC双方均使用它。
若确需新依赖版本而现有授权/源码不满足，报告准确原因与最小变更建议，本阶段标未完成；不得自动升级整个项目到latest，也不得复制ECDSA Profile改名字假装完成。
不引入第二种传输工具来让只有ML-DSA的一组使用不同测量路径。

#### 步骤 3：固定证书策略

两种认证统一采用同一个ECDSA P-256测试CA，直接签发叶子，保持相同server_name/SAN、有效期策略、EKU=serverAuth、keyUsage规则及发送链条数量。
两个叶子分别为ECDSA P-256和ML-DSA-65密钥。每个TLS监听只配置本profile的一个叶子，不同时放一个可回退的ECDSA证书。
服务端发送叶子，根CA仅作为客户端信任锚；如果已有实现要求发送不同链条，统一两种配置并记录，不能只给PQC一组多加一层链。
证书生成只在环境准备/材料失效时执行，不在每Case或每Repeat生成。
结果必须标明“ML-DSA叶子认证 + ECDSA CA”；这不是完整后量子信任链，不标“全后量子TLS”。
私钥留在私有运行目录，不打包进源码/CSV/截图。已有有效材料继续复用，普通启动不重置证书。

#### 步骤 4：建立四个确定的TLS绑定

| Profile ID | 产品认证ID | 产品KE ID | 网关端口 |
|---|---|---|---|
| bench-ecdsa-x25519 | auth-ecdsa-p256 | ke-x25519 | 22443 |
| bench-ecdsa-x25519mlkem768 | auth-ecdsa-p256 | ke-x25519-mlkem768 | 23443 |
| bench-mldsa65-x25519 | auth-mldsa65 | ke-x25519 | 24443 |
| bench-mldsa65-x25519mlkem768 | auth-mldsa65 | ke-x25519-mlkem768 | 25443 |

表中是应实现的目标，不表示创建JSON即算支持。每条binding必须经过步骤5验证。
保持相同TLS1.3、HTTP1.1、cipher、信任策略、无会话恢复/票据/early-data。
客户端仅使用登记目标，server_name用于SNI/hostname验证；网络namespace内端口与本地登记一致。端口冲突报告，不随机换一个未记录端口。
消息签名算法不影响此表；选Reference/AVX2只能选择已登记的消息实现，不改变TLS Provider。

#### 步骤 5：验证真实认证，不只看证书生成成功

对四个binding逐一：

- 使用项目OpenSSL客户端做一次受控握手诊断，显式校验CA和hostname、遇验证错误返回失败，记录实际版本/组/CertificateVerify方案及叶子指纹。
- 再用正式curl路径完整传输100条消息，确认CA/hostname验证通过、网关Profile与实际组正确、接收端验签与确认正常。

诊断是开发/能力登记，不是正式实验每组每Case的预热。不在正式运行前偷偷执行一批握手并丢弃。
不能用`openssl s_client`默认退出码替代显式证书验证结论；不能用“-k可以连通”作为可用。
只有两项都通过才available=true。能力失败保留具体原因，不能将选项从用户已选集合静默删除。

#### 步骤 6：区分“配置事实”“登记诊断”和“每连接实测”

结果分别保存：

- `configured_authentication_id`、叶子公钥算法、证书签发者签名算法、证书指纹和链条DER字节数：来自本次绑定材料。
- `probe_certificate_verify_scheme`、诊断时间、对应runtime/profile指纹：来自步骤5的一次登记诊断。
- `observed_certificate_verify_scheme`：仅当正式同一次curl连接的可信输出确实给出时填写。

读取当前锁定curl实际输出；已有对应信息时只提取最小白名单字段，不输出带token的完整verbose日志。
如果当前curl不提供每连接CertificateVerify，保持observed=null、reason=not_exposed_by_transport。展示“绑定已验证”与“本连接未单独采集”两种事实，不能把probe值复制成所有连接的实测。
本版不为这一字段引入新的C/libcurl测试客户端或TLS内部补丁；不改变已经一致的完整链路计时方法。
实际组仍使用受信网关的同连接证据，不能单凭配置expected_group填入observed_group。

#### 步骤 7：补充能直接得到的大小信息

记录真实叶子DER字节数、发送证书链DER总字节数、消息签名实际长度。可以用于解释两种认证材料的差别。
字段和图表必须明确“证书DER大小”，不称“整个握手通信量”。不要使用curl size_upload/size_download来补这个握手流量指标。
TLS内部Encaps/Decaps计时、TLS内部Sign/Verify计时、加密记录和重传线上字节仍不新增采集；这是已声明范围，不需要自行扩展成插桩研究。

#### 步骤 8：启用原设置区中的认证复选

在F01已有“TLS身份认证”行把只读ECDSA改为两个真实available选项，多选语义与其他算法行一致。
默认仍只选ECDSA，避免用户升级后组合数悄悄翻倍；已有草稿/历史选择不被自动重写。
认证和KE在界面独立选择，后端按四个binding关系解析，不能只把A和K做盲目乘法。选中不可用配对阻止开始并列出原因。
不新增“PQC模式/高级TLS页面”，不把auth选择绑死到消息签名算法。

#### 步骤 9：沿用同一个engine和网络

只扩展catalog/profile解析和Case快照。F02 engine仍是唯一入口，F03三个preset仍共用原namespace拓扑。
各Case使用自己的消息签名密钥，不与服务器证书私钥混用；TLS临时密钥建立继续由TLS库正常执行。
切换auth不得同时改变HTTP版本、cipher、额外代理层、日志详细程度或计时定义。
若必须更换传输栈，组内两种auth都使用新栈，runtime_id相同；旧栈历史标记不同环境，不自动做严格加速比。

#### 步骤 10：完成结果页的认证比较

沿用总体/阶段/详细三个标签。认证比较默认固定消息签名、KE和网络，横轴ECDSA/ML-DSA-65，显示TLS P50/P95、在线链路P50/P95、成功率和样本数。
详细信息区同时列出消息签名、TLS认证、TLS组、CA算法，防止术语混淆。
DER大小是可单列的小表，不作为在线时间可相加的一段。
图表筛选仍只读，不能点击“看TLS认证分析”时再跑一套握手基准。

#### 步骤 11：把最终演示路径与缺测说明补齐

最终一键流程为：一份数据 → 选消息签名/KE/认证/网络 → 设重复次数 → 开始 → 总体/阶段/详细结果。
说明现有可用参数集与实现，不声称全面支持所有PQC签名或全部TLS Charts数据。
更新使用说明和F04 handoff中的确切演示组合、证书策略、实际运行栈与未采集字段。
无需生成巨型交付报告或新的Pxx/Rxx门禁包。

### 5. 本 Plan 只做三项检查

1. 相关静态/配置检查；确认四个绑定、两种叶子、同一CA/信任策略，且界面/接口拒绝不可用配对。
2. 真实运行1消息签名×2KE×2认证×3网络×5轮：12 Case、60轮、6000条计划处理；验证两种真实认证证据及图表/导出auth字段。允许真实网络失败，但不能缺一种认证后仍报告全部完成。
3. 一个错误CA的负面夹具必须失败；再打开F03已有历史，确认没改旧Profile与统计含义、没有把登记诊断值当成每连接实测。

错误CA只在测试夹具中使用，不增加产品故障入口。F04不能完成时报告具体阻塞并保留已可用的F01–F03；不能改成“F04是可选项”来宣称全部交付。

#### 检查命令与测试文件约定

本Plan提供`tests/benchmark/test_f04_bindings.py`，核对四个绑定与配对拒绝，不使用这个静态测试代替握手证明。运行`uv run --offline python -m unittest discover -s tests/benchmark -p 'test_f04_*.py'`及`pnpm --dir web typecheck`。60轮真实运行和错误CA夹具使用实际锁定OpenSSL/curl，handoff写完整实际命令、选用证书引用和结果，不包含秘密材料。

### 6. 最终退出条件

四个阶段的公共页面、唯一内核、固定网络预设、重复采样、分层结果及两种TLS认证已真正接通，且可关闭支付包装独立运行。
交接只列实际改动与真实命令。没有执行或没有观测到的事项必须明确为未验证/未采集，不用推测补全。
