# P04：独立源码PQ算法与KEM扩展验证

Plan Pack 1.0.0 ｜ 本轮仅执行此 Plan，不自动推进下一轮。

## 0. 可直接交给独立 Agent 的任务指令

你是本阶段主 Coding Agent。项目为“后量子金融驾驶舱 + 企业网银批量付款指令受理”第一阶段原型。复用现有 FastSoyAdmin、OQS curl/Nginx 与 C 密码实现，不开发真实银行账务。请先读取本目录 `00_COMMON_EXECUTION_SPEC.md`、`00_CONTRACT_BASELINE.md`、`plan_index.json`；它们和本文件组成完整任务上下文，禁止依赖历史聊天猜测。

确认 REPO_ROOT，读取仓库 AGENTS.md，运行只读 `tools/route_plan.py --repo REPO_ROOT`。本 Plan 的硬依赖是 **P03**。依赖未通过先退出并说明缺口；已有实现但缺少证据先补验收，不能重写。取得 `P04.lock` 后按 S01 起顺序执行。下述可并行任务的子智能体均必须是 **GPT-6-luna-xhigh**，不可用时按共同规格串行退化。

## 1. 本轮目标与结束边界

在业务/前端深度依赖之前，证明统一入口适用于一个独立源码PQC签名和一个KEM。独立源码必须来自已确认的用户候选工程；不能再选一个同库算法来代替异构集成。第一阶段不要求将该候选接入TLS。

本 Plan 的规模估计为“较大；源码接口差异是主要变量”，表示工程相对工作量，不代表确定的 Agent 天数。预计超出本轮范围时拆成同 Plan 内可恢复子步骤，不自行新增产品功能。

## 2. 输入、前置检查与复用

读取source-selection中的授权源码路径、算法版本、参数和许可证；路径不存在或多个候选未选定时只请求确认一份。只读检查已有api.h、构建文件、REF/AVX2目录与测试向量。不得修改候选算法本体来“适配期望结果”。P03的共用接口与金向量是唯一入口。

## 3. 文件修改归属与明确交付物

本轮 scope_keys：`native_external, native_kem, native_tests_expansion`。以 `.plan/repo-map.json` 为实际路径来源；默认路径见共同契约 B01。主 Agent 可更新本阶段 gates/evidence/handoff，公共接口变更须遵守 C08。

交付native/external/<source-id>的薄适配、构建配置和manifest；native/kem的ML-KEM-768基础任务。REF必须来自已能运行的实现；已有AVX2且机器支持则验证，否则如实记录不可用（不是伪通过硬件测试）。

交付extension-diff.md：新增算法前后文件差异，指出是否仅适配器/构建/注册改变；如必须改共用代码，说明原通用缺陷并重跑P03/P02。不要触碰付款业务或前端。

## 4. 内部执行顺序（不得跨越屏障）

### P04-S01. 选择并锁定独立候选

确认算法是否真是PQC签名、具体参数宏、签名是detached还是signed-message API、密钥编码及返回值。确定publickey/secretkey/sig大小由该版本实际头文件取得。选定项写source-selection，并注明是否国产；不按命名猜安全级别。

### P04-S02. 建立独立目标并隔离符号

保留上游源码，单独编译runner目标避免crypto_sign/randombytes冲突。可调整胶水类型和构建路径，不修密码数学。上游需修bug时记录缺陷并阻塞相应目标，不能把算法变化塞入本Plan。构建根列表由主Agent合入。

### P04-S03. 适配独立签名与现有接口

将其签名封装为B07，若API返回signed-message必须检查长度并抽取正确detached部分，附上游验证对照。原生verify处理原payload，输出标准valid与actual_siglen。接到P03同一白名单注册流程。

### P04-S04. 并行实现KEM基础任务

通过liboqs ML-KEM-768实现真实keygen/encaps/decaps一致性；只输出match和长度。测试损坏密文遵从隐式拒绝语义，不要求返回错误码。明确KEM不适合payment_signature，用户选到此能力会预先拒绝。

### P04-S05. 验证REF与已有AVX2

源码已有两种实现时使用独立目标和明确编译flags；支持机器上执行REF→AVX2验签和反向互验，仅同参数/同编码。没有AVX2目标或硬件时保留unavailable原因，必过的是选择保护与真实REF，不编造优化速度。

### P04-S06. 做不改上层的扩展回归

使用同格式task运行三种签名并比较输出Schema。扫描业务/调度模板是否不需要新增algorithm分支。新增manifest使有效能力可发现，但缺二进制/selftest的manifest应不可用。KEM记录不显示为付款方案。

### P04-S07. 验收并移交异构结果

保存候选上游commit/文件hash、注册项、build flags、测试向量结果与extension-diff。若P03共用层有修复，先重验P03再本Plan，更新依赖证据而不是仅修改PASS文本。

## 5. 子智能体分工与可并行范围

S01—S02主Agent确认源码与ABI后，A负责独立签名adapter与功能测试，B负责KEM任务与隐式拒绝测试；两者独占native_external与native_kem。主Agent串行合入全局构建/registry并执行交叉互验。硬件优化性能测试持measurement锁，不与两个构建同时运行。

每个子任务只写分配文件；模型固定 `GPT-6-luna-xhigh`。所有 Schema、全局构建列表、全局路由、数据库迁移编号和阶段证据由主 Agent 串行写入。子 Agent 返回文件清单、测试证据和剩余问题；主 Agent 完成合入后才能进入下一屏障。

## 6. 逐项验收门禁

P01 负责建立统一运行器；后续 Plan 为下列 gate 登记实际命令。单用例入口为 `python tools/planctl.py verify P04 --case <gate-id>`；整轮入口为 `python tools/planctl.py verify P04`。命令在已确认运行时仓库中执行。输入写明“真实”时不允许用 mock 通过。

|Gate ID|输入/执行动作|必须观察到的结果|
|---|---|---|
|P04-G01|同一执行协议运行授权独立源码候选|真实keygen/sign/verify通过，来源不同于liboqs且版本可追溯|
|P04-G02|候选正常/错误消息/错误key/截断签名与上游测试|符合其API语义；detached提取正确；不靠改算法使之通过|
|P04-G03|真实ML-KEM-768封装解封装与损坏密文|正常shared_secret_match=true；负面按规范处理、不输出秘密|
|P04-G04|有效能力发现与错误操作路由|未构建项不可用；KEM不能选为付款签名；新增候选无需改上层字段|
|P04-G05|REF/AVX2选择守卫和实现证据|存在且可运行才enabled；不支持显式拒绝；auto不会被标avx2|
|P04-G06|全套P03回归与扩展diff检查|原两个算法仍通过；只改允许边界或提供经审查的共用修复记录|

必需 gate 全部成功、断言数非零、无暗中跳过，才可生成 `P04.json` 的 PASS 证据。仅测试文件存在不算通过。

## 7. 必须避免的失败与负面场景

不同安全级别、不同参数的密钥不能跨验并当作接口失败。不要把上游参考实现命名中含AVX2就标实际命中。不得将KEM共享秘密base64输出到网页。不得把国产候选缺源码时更换算法这一决策交给子Agent自行猜。

## 8. 阻塞、回退与变更策略

独立源码未确定即EXTERNAL_SOURCE_REQUIRED阻塞；主Agent只请求明确源码路径及参数。AVX2缺失不阻塞REF与扩展门禁，但必须在P10限制中保留；不允许把“尚未实现AVX2”写成“AVX2测试通过”。候选已有功能错误先隔离该项，不重写密码方案。

失败时只回退本轮明确创建且未被用户修改的临时数据；不得回退用户源码、删除前置 Plan 的成果或改验收期望。记录错误原文、环境、最小复现和恢复条件。

## 9. Codex 歧义收紧清单（提交前逐项检查）

检查至少有一份真正独立工程的PQC签名；检查KEM验证不是只比长度；检查隐式拒绝不是被误报失败；检查动态capabilities来自运行探测而不是文件存在；检查新算法没有引入新的业务模型/页面分支。

## 10. 本轮交接与下一步定位

写 `.plan/handoffs/P04.md`：范围、实际文件、执行命令、门禁结果、真实产物路径、known_limits、子 Agent 使用记录；不得只写“已完成”。执行本轮完整验收和受影响上游回归，检查工作区差异，更新证据后再运行只读路由，报告下一 ready Plan。主 Agent 释放自己取得的阶段锁，本轮结束，不自动继续开发。
