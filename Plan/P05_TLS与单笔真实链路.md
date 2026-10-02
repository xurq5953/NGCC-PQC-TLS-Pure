# P05：TLS Profile 与单笔付款真实链路

Plan Pack 1.0.0 ｜ 本轮仅执行此 Plan，不自动推进下一轮。

## 0. 可直接交给独立 Agent 的任务指令

你是本阶段主 Coding Agent。项目为“后量子金融驾驶舱 + 企业网银批量付款指令受理”第一阶段原型。复用现有 FastSoyAdmin、OQS curl/Nginx 与 C 密码实现，不开发真实银行账务。请先读取本目录 `00_COMMON_EXECUTION_SPEC.md`、`00_CONTRACT_BASELINE.md`、`plan_index.json`；它们和本文件组成完整任务上下文，禁止依赖历史聊天猜测。

确认 REPO_ROOT，读取仓库 AGENTS.md，运行只读 `tools/route_plan.py --repo REPO_ROOT`。本 Plan 的硬依赖是 **P03**。依赖未通过先退出并说明缺口；已有实现但缺少证据先补验收，不能重写。取得 `P05.lock` 后按 S01 起顺序执行。下述可并行任务的子智能体均必须是 **GPT-6-luna-xhigh**，不可用时按共同规格串行退化。

## 1. 本轮目标与结束边界

复用已跑通的OQS curl/Nginx，形成两个可选TLS Profile，并完成一笔真实签名付款的网络验证。协议证据必须与该笔请求关联，而不是旁边另跑一次openssl。此时只验证，不做批次状态或数据库受理。

本 Plan 的规模估计为“较大；真实协议集成与证据关联”，表示工程相对工作量，不代表确定的 Agent 天数。预计超出本轮范围时拆成同 Plan 内可恢复子步骤，不自行新增产品功能。

## 2. 输入、前置检查与复用

依赖P03的真实runner和P02 Packet/RunContext接口；P01测试CA与专用OpenSSL/OQS版本。P04可以并行且不是本轮前置。P06业务可未实现，使用只读fixture RunContext；不能为等业务实现再延后首次网络集成。查[S04][S05][S06]确认冻结Nginx变量和curl选项。

## 3. 文件修改归属与明确交付物

本轮 scope_keys：`tls, transport, bank_transport, tls_tests`。以 `.plan/repo-map.json` 为实际路径来源；默认路径见共同契约 B01。主 Agent 可更新本阶段 gates/evidence/handoff，公共接口变更须遵守 C08。

交付profiles/tls中的两个严格Profile、独立网关配置、transport.run_packet接口、bank_transport.verify_packet真实实现、最小verify-packet路由及测试fixture。保存per-request TLS evidence JSON，包含request_id/run_id/packet_id、server connection id、协议/group、Profile、证书public-key类型与指纹、client校验结论和原始证据引用。

服务端private upstream与控制页面分开暴露；银行路由必须有网关凭据与来源约束，不能公开接受“verified=true”。测试CA私钥不进入证据或前端。

## 4. 内部执行顺序（不得跨越屏障）

### P05-S01. 确定Profile和部署配置

固定X25519和X25519MLKEM768、TLS1.3、HTTP1.1、相同TLS对称套件、相同经典证书链。客户端校验主机名与CA；限制group不降级。两个Profile采用独立server块/端口或固定映射，不为每个请求动态改全局nginx配置。实例端口由P01确认后记录。

### P05-S02. 实现可信网关元数据

Nginx生成request_id并覆盖X-PQFIN证据头、内部token。配置访问日志输出真实ssl_curve/ssl_protocol/connection，不能用ssl_curves支持列表。未知group hex由冻结OpenSSL注册表验证映射。元数据检查失败或无实际group就拒绝验证Profile。证书公钥/签发算法来自实际证书文件，不冒称CertificateVerify测得。

### P05-S03. 实现transport.run_packet

输入只接受registered_profile_id、受控payload文件和run context；URL由白名单解析，禁止用户传任意host以防SSRF。通过argv调用OQS curl，禁代理/跳转/retry/insecure，使用B10超时。把body、headers、stats分开写，响应退出码/HTTP/业务状态分别解析。进程未结束或输出不完整不得返回成功。

### P05-S04. 实现真实verify服务与最小路由

只读fixture提前登记run_id、数据摘要和公钥。接收合法body后核查上下文，使用P03调用C verify_batch，对原payload验签，再对比冻结字段。返回VerifiedPacket，不写业务数据库。最小路由只能在本项目演示环境启用且受同样认证边界约束。

### P05-S05. 串行打通两个Profile的一笔付款

真实C签名后由curl发送同一负载，分别验证经典/混合TLS。每次使用新run上下文与匹配payload，不能把旧Run的消息拿到新Run冒充可复用签名。保存该次网关request_id对应日志和返回值。即使请求接收成功，group证据不匹配仍标PROFILE_MISMATCH。

### P05-S06. 执行网络和身份负面用例

错误CA、错误主机名、group不匹配、仿造证据头、缺token、陌生key_id、跨Run重放、篡改金额均需失败。测试Nginx→银行的内部直连绕过会被拒绝。不能把TLS失败都包装成验签失败。

### P05-S07. 固定外部接口并交接给P07

交付run_packet与verify_packet调用样例、错误表、真实证据样例和停止服务方式。P07只组合此服务与P06，不重新实现TLS或另写一个验签成功路径。

## 5. 子智能体分工与可并行范围

S01由主Agent冻结接口和网关端口后：A负责tls/deploy与可信证据配置；B负责transport调用与结果解析。银行verify服务/根router由主Agent实现，避免与P06互改业务模块。二者完成后S05真实连接由主Agent串行执行；只读子Agent按“可否伪造成功”审查，不能与测量同时跑负载。

每个子任务只写分配文件；模型固定 `GPT-6-luna-xhigh`。所有 Schema、全局构建列表、全局路由、数据库迁移编号和阶段证据由主 Agent 串行写入。子 Agent 返回文件清单、测试证据和剩余问题；主 Agent 完成合入后才能进入下一屏障。

## 6. 逐项验收门禁

P01 负责建立统一运行器；后续 Plan 为下列 gate 登记实际命令。单用例入口为 `python tools/planctl.py verify P05 --case <gate-id>`；整轮入口为 `python tools/planctl.py verify P05`。命令在已确认运行时仓库中执行。输入写明“真实”时不允许用 mock 通过。

|Gate ID|输入/执行动作|必须观察到的结果|
|---|---|---|
|P05-G01|真实签名付款分别通过两个Profile|每次valid=true，实际TLS1.3/group正确，request_id可关联|
|P05-G02|错误CA/主机名/仅支持不相交group的客户端|握手或策略校验失败，不降级，不出现accepted|
|P05-G03|外部伪造X-PQFIN头、直连银行、缺凭据|元数据被网关覆盖；绕过路径403或不可达|
|P05-G04|正确TLS下发送篡改payload/未知key/跨Run消息|C验签/授权检查拒绝，不回verified=true|
|P05-G05|模拟curl超时/错误HTTP/截断结果|分清transport/native/business错误；缺结果为不确定/失败，不成功|
|P05-G06|审计该次付款TLS证据、连接与计时口径|来自同一次请求；ssl_curve非列表；无代理/跳转/复用；累计时间不称KEM耗时|

必需 gate 全部成功、断言数非零、无暗中跳过，才可生成 `P05.json` 的 PASS 证据。仅测试文件存在不算通过。

## 7. 必须避免的失败与负面场景

禁止curl -k/--insecure，禁止为了测试把所有证书都信任。禁止只显示预设group；禁止从cipher名字推断认证签名；禁止用s_client预检成功替代curl这一笔证据。不得使用未隔离网关headers作身份授权。

## 8. 阻塞、回退与变更策略

冻结Nginx不能输出实际group时优先在本项目网关观察点做最小可审查适配；不得改密码库或用猜测补值。确需协议栈版本变更先走P01重验。任何信任链/证据缺口阻塞本Plan PASS，不以“仅Demo”放宽。

失败时只回退本轮明确创建且未被用户修改的临时数据；不得回退用户源码、删除前置 Plan 的成果或改验收期望。记录错误原文、环境、最小复现和恢复条件。

## 9. Codex 歧义收紧清单（提交前逐项检查）

检查客户端信任链不是关闭；检查传输目标不是绕到管理接口；检查request_id由网关产生且被保存；检查失败日志无token；检查production接口没有可由请求设置的verified布尔值；检查fresh_per_packet计时清楚写含每包启动开销。

## 10. 本轮交接与下一步定位

写 `.plan/handoffs/P05.md`：范围、实际文件、执行命令、门禁结果、真实产物路径、known_limits、子 Agent 使用记录；不得只写“已完成”。执行本轮完整验收和受影响上游回归，检查工作区差异，更新证据后再运行只读路由，报告下一 ready Plan。主 Agent 释放自己取得的阶段锁，本轮结束，不自动继续开发。
