# 跨 Plan 契约基线（1.0.0）

这是设计规格，不表示当前仓库已经有这些文件或接口。P02 将它落实为可执行 Schema、类型、样例与测试。各 Plan 不得分别发明协议。所有路径为仓库相对逻辑路径，实际位置由 P01 repo-map 冻结。

## B01. 逻辑模块、单写归属

|逻辑模块|默认位置|首次负责人|
|---|---|---|
|environment|`.plan/environment.lock.json`|P01|
|bootstrap|`scripts/bootstrap/` 与 `tools/planctl.py`|P01|
|deploy_base|`deploy/pqfin-base/`|P01|
|contracts|`contracts/v1/`|P02|
|contract_tools|`tools/contracts/`|P02|
|native_core|`native/core/`|P03|
|native_baseline|`native/baseline/`|P03|
|native_tests_core|`tests/native/core/`|P03|
|native_external|`native/external/` 与 `.plan/source-selection.json`|P04|
|native_kem|`native/kem/`|P04|
|native_tests_expansion|`tests/native/expansion/`|P04|
|tls|`profiles/tls/` 与 `deploy/pqfin-tls/`|P05|
|transport|`app/business/pqc/transport/`|P05|
|bank_transport|`app/business/pqc/bank_transport/`|P05|
|tls_tests|`tests/tls/`|P05|
|domain|`app/business/pqc/domain/`|P06|
|business|`app/business/pqc/business/`|P06|
|business_tests|`tests/business/pqc/`|P06|
|worker|`worker/pqc/`|P07|
|orchestration|`app/business/pqc/orchestration/`|P07|
|run_tests|`tests/runs/`|P07|
|frontend_pqc|`web/src/views/pqc/`|P08|
|frontend_pqc_api|`web/src/service/pqc/`|P08|
|ui_tests|`tests/ui/pqc/`|P08|
|cross_tests|`tests/phase1/`|P09|
|release|`deploy/phase1/` 与 `docs/phase1/`|P10|

一个 scope 可映射多个相对文件/目录；框架路由注册、根 CMake 和前端菜单等共享文件列入相应 scope 的额外文件。每个 scope 不得为空。路径不存在也有稳定快照，新增文件会使摘要变化。不要把整个项目目录当 P01 的 scope，否则任何开发都会无意义地使 P01 过期。

## B02. 配置选择与有效能力

算法标识三元组：`algorithm_id`（算法族）、`parameter_set_id`（参数）、`implementation_id`（具体构建）；三者为 ASCII `[a-z0-9][a-z0-9._-]{0,63}`。`registration_id` 是这三项的稳定组合标识，不代替原字段。

注册描述包括：kind=signature|kem，upstream/source_commit/license，backend=openssl|liboqs|external_executable，operations，key_format，长度上界，signature_length_mode=fixed|variable，required_cpu_features，entrypoint_id，security_claim（原文体系与来源，未证实为 null）。

`entrypoint_id` 只由服务端受控映射到 argv；网页和上传文件不得指定可执行路径、工作目录、库路径或 shell 参数。

有效能力记录：declared、built、selftest_passed、runtime_compatible、available、reason_code、build_id、binary_sha256、requested_implementation、actual_implementation、implementation_evidence。`available` 必须同时满足前四项。REF/AVX2 存在不自动推导 TLS 支持。

`actual_implementation` 可为 ref、avx2、auto、unknown；auto/unknown 必须在页面原样注明。明确要求 avx2 而不能证明命中时返回 IMPLEMENTATION_UNVERIFIED/UNAVAILABLE，不退回 ref。CPU 缺少要求特性在执行优化指令前拒绝。测试可模拟能力缺失，不能伪装在真实无 AVX2 机器上执行过。

第一阶段基线：ECDSA/P-256/SHA-256（签名存标准 DER，长度可变）、ML-DSA/65（使用明确的 pure 签名、空 context，不自行添加 prehash）、一个独立源码 PQC 签名；KEM 基础测试用 ML-KEM/768。外部候选具体名称/参数必须在 `.plan/source-selection.json` 由已授权源码确认。

没有独立候选源码时 P04 明确 BLOCKED:EXTERNAL_SOURCE_REQUIRED；不能悄悄改成又一个 liboqs 算法，也不自动下载未知国产实现。P01 可以不因该项缺失阻塞其他底座；P04 不得假通过。

## B03. TLS 与实验预设分离

TLS Profile：id、TLS=1.3、HTTP=1.1、expected_group、cipher_policy、CA 引用、server_name、endpoint_ref、expected_cert_public_key_type、verify_peer=true、verify_hostname=true、early_data=false、session_resumption=false、connection_policy=fresh_per_packet、source/build/evidence 摘要。

第一阶段两个 Profile：`tls-classical-v1` 用 X25519；`tls-hybrid-v1` 用 X25519MLKEM768。TLS_AES_128_GCM_SHA256 作为相同的 TLS 1.3 对称套件；服务端证书同一 ECDSA P-256 测试证书链。若冻结组合不支持这些配置，P01/P05 阻塞并列证据，不自行更名降级。

TLS 证书公钥类型、证书签发签名算法、实际握手 CertificateVerify 签名算法分别存储；最后一项无法直接测得时为 null，不能从证书类型推断。混合密钥建立+经典认证不能标成“纯后量子TLS”。

Profile 只能由配置维护者注册；网页只选择经过真实验证的 id。实验预设绑定 TLS Profile 与付款签名三元组，但二者数据库与能力模型分开。P03/P04 新签名不要求 TLS 证书适配。

## B04. 数据集与付款记录

Dataset：dataset_id、state=DRAFT|FROZEN、generator_version、seed（仅业务数据种子，不用于密码随机数）、currency=CNY、items、dataset_digest、created_at。第一阶段测试生成 1..1000 条，页面预设 1、100、1000；每包最多 100 条。可无自由编辑，仅生成与冻结。

Payment：payment_id、payer_id、payee_id（ASCII 标识 1..64 字节）、amount_fen（整数，1..10^12）、currency 固定 CNY、purpose（NFC Unicode，UTF-8 长度 1..256 字节，不允许 NUL/CR/LF）。所有总金额 <=10^15；拒绝浮点、NaN、负数、整数溢出。不得通过浮点乘 100 构造金额。

冻结时按 payment_id 的 ASCII 字节顺序排序，检查唯一性，序列化后计算摘要并保存不可变原始快照。修改必须创建新 dataset_id，旧 Run 保持旧快照。

ID 字段只标识测试实体，不可用真实银行卡号、身份证或真实客户数据。金额只是模拟业务载荷，第一阶段不代表到账。

## B05. 规范字节：不依赖 JSON 属性顺序

`lp(s) = u32be(len(UTF8(s))) || UTF8(s)`；长度是字节数，整数为无符号大端，禁止 BOM、结尾 NUL 与多余尾字节。

`record_bytes = lp(payment_id) || lp(payer_id) || lp(payee_id) || u64be(amount_fen) || lp(currency) || lp(purpose)`。

`dataset_bytes = ASCII("PQFIN-DATASET-V1") || 0x00 || u32be(n) || concat(record_bytes_i)`；不包含 dataset_id、Run、算法或时钟，所以同一工作负载的 digest 可复用。`dataset_digest=SHA256(dataset_bytes)`，使用小写十六进制。

每笔实际签名的消息精确定义为：

```text
ASCII("PQFIN-PAY-V1") || 0x00
|| lp(run_id) || lp(dataset_id) || lp(dataset_digest)
|| lp(algorithm_id) || lp(parameter_set_id) || lp(key_id) || lp(tls_profile_id)
|| record_bytes
```

run_id 为服务端生成 UUID 的小写带连字符文本。实现 id 不进入消息，因为相同标准编码下 REF/AVX2 应可互验；Run 配置仍绑定具体实现，服务端不得信任请求去选择它。

传输包包含 run_id、packet_id、request_id、records，每个 record 只传 `payment_id`、`payload_b64`、`signature_b64`；payload 为上述消息的完整原始字节。Base64 使用 RFC4648 标准带填充，解码要严格检查非法字符、非规范编码及长度。

接收端对收到的 payload 原始字节验签，再按此格式解析并与预登记 Run/冻结数据对比；不能对重新生成的另一个消息验签。可先做有界结构解析以拒绝畸形数据，但不得在验签成功前记账/受理。payload 内外 payment_id、run_id 必须匹配。

P02 必须生成并提交独立可检查的金样例：字段 JSON、payload.hex、dataset_digest、每段偏移和长度；Python 编码器与 C 编码/解析测试都使用同一向量。负面样例：金额改1分、UTF-8非法、长度截断、尾字节、字段调换、重复JSON键、run替换。

## B06. 密钥、RunContext 与信任边界

每次实验生成一个付款签名密钥（不逐笔 keygen），初始化结束再开始批次计时。私钥只在企业运行目录，权限0700目录/0600文件；Windows存储若不可保障使用WSL本地文件。测试密钥不是长期生产密钥。

受控 RunContext 由主后台创建，包含 run_id、dataset摘要、允许付款记录摘要集合、payer_id、algorithm/parameter、key_id→公钥编码与摘要、TLS Profile、会话认证引用。公钥通过初始化阶段内部登记，不接受付款请求上传任意公钥。

网关内部令牌和实验令牌独立随机生成，不使用业务seed，不硬编码到仓库。内部银行路由不可被浏览器直接调用：隔离网络/绑定地址 + 网关凭据检查；受控控制路由复用已有用户认证。关闭全局认证不是解决测试的方法。

Nginx 删除并覆盖外部 `X-PQFIN-*` 证据头，注入自身 request_id、TLS 版本、协商 group、连接标识、Profile id和内部凭据。接收端只信任来源受限且凭据正确的网关元数据。日志禁止输出内部凭据与 Authorization。

请求 Profile 与 RunContext 不同必须拒绝。Run 不能由任意请求临时创建；跨 Run 重放因 payload 绑定和已登记上下文检查而拒绝。

## B07. 原生进程接口

所有适配器实现统一进程协议，网络/数据库不进入 C：

```text
<registered-binary> --task <受控task.json绝对路径> --out <受控output目录>
```

task：schema_version、task_id、operation、算法三元组、key_ref、message_refs（原始二进制文件）、signature_refs、iterations（仅bench）、输出引用；KEM任务使用受控key/ct引用。允许 operation=keygen|sign_batch|verify_batch|kem_roundtrip|benchmark。

结构化stdout为JSONL事件；诊断stderr。正式result.json原子写：先tmp，fsync/关闭后rename。签名/公钥文件用二进制，signature_actual_length与buffer_capacity分开，不补零到最大长度再传输。核心验证任意返回值前先检查result完整性。

进程退出：0=已处理完所有合法任务（verify_batch部分/全部签名不正确也为0并逐条valid=false）；2=输入/Schema错误；3=算法/实现不可用；4=内部/RNG/原生失败。超时由外层标 NATIVE_TIMEOUT，不要求各OS统一信号退出码。EOF、半行JSON、缺少最终result都不是成功。

KEM回环只输出shared_secret_match和长度，不输出共享秘密。损坏密文的期望按照算法规范；隐式拒绝KEM不要求函数返回错误码，只验证不会崩溃且不会错误地产生原密钥/结果按其规范。测试随机种子可仅限上游KAT测试，生产适配器不得使用固定RNG。

默认大小边界：单payload<=4096B，单signature<=1MiB，公钥<=16MiB，私钥<=64MiB，单packet原始HTTP body<=16MiB，记录数<=100。按manifest实际长度再收紧；超出上限返回LIMIT_EXCEEDED，不截断；未来超大参数需要明确规格变更。

## B08. 实验与业务状态分离

Run：QUEUED→PREFLIGHT→PREPARING→RUNNING→FINALIZING→COMPLETED/COMPLETED_WITH_REJECTIONS。执行异常到 FAILED；取消到 CANCELLED；重启发现运行中或结果不确定到 RECOVERY_REQUIRED。不得将失败自动转换成完成。

Dataset永远不出现SIGNING/SENDING/ACCEPTED状态。逐笔结果：PENDING、ACCEPTED、REJECTED、NOT_SENT、UNKNOWN。反复HTTP尝试保存在 Attempt，不增加数据集条数。

在一轮中 `(run_id,payment_id)` 为唯一键；受理后再发相同payload（签名随机字节可不同）需先验签，再返回duplicate=true和原结果，不新增受理数。相同ID不同内容返回CONTENT_CONFLICT，保留原结果。坏请求不覆盖已有ACCEPTED结果。首轮已REJECTED项目不在同Run更换内容后重执行，修正需新Run。

单包语法错误/未授权/TLS元数据无效则整包不受理；合法包中逐条验签独立给结果，允许99通过1拒绝。业务原子性为逐笔唯一插入，不声称整包全或无。数据库事务及唯一约束防止并发重复，不用内存set代替。

终态计数恒等式：N=accepted+rejected+not_sent+unknown；处理中再加pending。重复尝试数单列。sent不等于accepted，HTTP200也不等于业务成功。取消时未发为NOT_SENT、已发但未确认是UNKNOWN；已经ACCEPTED不能回滚成未发。

第一阶段不自动重试付款POST。传输超时先UNKNOWN；按私有结果查询核对，不重复执行。失败重跑创建新Run；业务数据可同一份，密钥和签名重新生成。

## B09. HTTP 与公共服务接口

控制接口逻辑列表（默认 `/api/pqc/v1`，P02明确冻结实际base）：

```text
GET  /capabilities
POST /datasets/generate
POST /datasets/{dataset_id}/freeze
GET  /datasets/{dataset_id}
GET  /datasets/{dataset_id}/items?page=1&page_size=50
POST /runs
GET  /runs/{run_id}
GET  /runs/{run_id}/items?page=1&page_size=50
GET  /runs/{run_id}/events?after_seq=0&limit=200
GET  /runs/{run_id}/result
POST /runs/{run_id}/cancel
GET  /runs?limit=20
```

控制响应沿用已冻结框架wrapper，不猜测HTTP200即成功；P02在 `control-api-map.json` 明确 wrapper字段、业务成功值、大小写映射和错误码，前端只有一个规范化适配函数。核心协议统一snake_case，不分别维护两套含义不同的 DTO。

银行路由是隔离的专用 APIRouter，采用本包原始协议，不套所有HTTP200的管理CRUD包装：P05 `/api/pqc/v1/bank/verify-packet` 只回逐笔验证；P07 `/api/pqc/v1/bank/packets` 才持久化受理。认证403、过大413、语法422、上下文冲突409；合法包含签名拒绝仍200且逐项valid/decision明确。

银行服务接口固定：`verify_packet(packet, trusted_gateway_context, registered_run_context)->VerifiedPacket`；`accept_verified(VerifiedInstruction)->AcceptanceResult`。后者不能从HTTP直接反序列化“verified=true”构造；生产构造器只由验证服务可调用。P06单元测试可用明确测试factory，生产入口不得导入它。

P05使用内存/文件只读fixture RunContext，不建业务数据库；P07通过协议接上P06的真实RunContext存储。两个阶段复用同一验证管线，禁止保留第二套“演示直接成功”路径。

## B10. 执行策略与时间口径

第一阶段固定一个运行中的Run、顺序处理包、每包最多100笔、fresh_per_packet。每包启动一个curl进程，不逐笔启动；单笔测试例外。该取舍用于简化原型取消与证据关联，整体指标明确包含每包进程启动/协议开销，不宣称最高吞吐。连接复用和单进程并发压测属于第二阶段。

本策略每包应观察一个新连接、无session复用和early data。禁止curl自动retry、follow redirect、环境HTTP代理、insecure或silent fallback；connect timeout默认10s，单包max-time默认120s，整Run默认600s。可在受控profile改超时，但超时属于实验配置。慢算法测试超时则报告限制，不能删掉用例。

企业侧一次调用sign_batch签完本Run；银行每包一次verify_batch。业务payload生成、数据冻结、keygen和公钥登记在batch timer外；开始签名前记t0，所有结果确认/失败归档前记t1。`batch_elapsed_ms=(t1-t0)`用同一进程单调时钟。

C `sign_compute_ns`、`verify_compute_ns`只围绕实际函数调用，不含进程启动、读文件、分配和JSON。同时可报告native_wall_ms表示含外层开销；二者不能相加成端到端。库初始化与warmup不进入compute计时。

`accepted_throughput=unique_accepted/(batch_elapsed_ms/1000)`只在t>0时有效；t=0或未采集为null，不除0。曲线按单调时间桶统计已确认的唯一受理记录；不依据总条数虚构线性曲线。P99/CPU/握手字节数第一阶段不要求。

curl `time_appconnect`是累计时间；只有fresh/direct/no redirect下才可报告 `(time_appconnect-time_connect)*1000`为 `tls_phase_observed_ms`，不能命名KEM耗时。应用上传字节数不能命名TLS握手字节数。跨机器墙钟时间不直接相减。

实际 group 证据优先使用 Nginx `$ssl_curve`（不是客户端支持列表 `$ssl_curves`）；未知hex标识必须与冻结OpenSSL group列表映射验证。若取不到实际组则PROFILE_UNVERIFIED，不能拿另一条s_client预检替代本次付款的证据。[S04][S05]

## B11. 实验产物与可复现性

每Run保存 config.json、dataset引用+digest、events.jsonl、result.json、逐笔结果、经过脱敏的curl/网关关联证据、build ids与环境摘要。secret路径不作为可下载产物。配置保存实际值而非只有profile id，以避免后来改profile改变历史含义。

compare key包含dataset_digest、生成器版本、包大小、连接策略、线程数、计时口径、运行环境与build。不同签名或TLS是允许的比较变量，但同时改变两项时标记combined_change，不归因单个算法。

历史结果与实时状态明确标mode=realtime|history；没有值为null+reason，不使用0填空。展示界面可以固定动画速度，但动画不得影响或修改实际事件和性能时间。

## B12. repo-map 与证据的精确JSON结构

`.plan/repo-map.json` 顶层为 `{"version": 1, "project_id": "与project.json相同", "scopes": {"environment": [".plan/environment.lock.json"], ...}}`；scope键必须覆盖plan_index.json的scope_defaults，值为非空相对路径数组。省略号仅表示需填写全部scope，不得出现在实际JSON。Windows/WSL根目录另存repo_binding.local.json，严禁当相对scope。

`.plan/project.json` 至少有project_id与pack_version。证据字段source_snapshot必须原样使用 `route_plan.py --snapshot Pxx` 的数据结构；`_gate_registration` 会自动纳入对应gate定义文件的摘要，避免修改门禁但沿用旧PASS。证据gates为数组，每项至少id、status=PASS、exit_code=0、assertions>0、command（argv字符串数组）、log（仓库内相对路径）；log须同时列入artifacts数组并带sha256。

证据dependency_evidence_sha256是每个硬依赖ID到其evidence文件SHA-256的映射。证据生成后源码或日志发生变化需要重新验收；生成器不向被快照源码写入时间戳或PASS标识，以免自我失效。scope应覆盖所有实际改动源码，root路由/菜单补丁也须在所属scope，不只包含新目录。

## B13. 审查后补充的跨阶段边界

P01可先写source-selection的候选缺失记录，P04是最终选定/锁定独立源码的责任者；该文件计入native_external快照。源目录中已存在选择记录但无adapter时，路由器提示RECONCILE_EXISTING，只表示应核查已有文件，并非认为P04实现完成。

P05验证成功后的内容与冻结数据不一致统一返回CONTENT_CONFLICT；不同签名字节但相同payload的合法重复不是冲突。已有ACCEPTED记录不因后续无效签名或冲突Attempt改变。

P09不依赖P08交付：涉及“UI协议”时核查P02/有效能力的返回结构，不把P08尚未完成的页面当P09失败；实际浏览器交互归P08/P10。

真实TLS证据默认只采集公开握手元数据与关联ID，不启用SSLKEYLOGFILE、Nginx会话密钥日志或采集会话秘密。证书签发私钥、客户端签名私钥、共享秘密和内部认证令牌不得进入普通日志。

每个gate的实现者必须明确其assertions统计来自测试报告，不能用固定1填充。给router的合成单元测试会使用固定占位值，但只存在临时测试库，不可生成生产项目的PASS证据。
