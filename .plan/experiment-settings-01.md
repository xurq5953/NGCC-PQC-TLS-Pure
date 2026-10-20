# NGCC-PQC-TLS 实验设置、批次管理与组合实验修改 Plan

文档标识：EXPERIMENT-SETTINGS-01  
版本：1.0  
编写日期：2026-10-09  
目标仓库：https://github.com/xurq5953/NGCC-PQC-TLS  
已核查基线：master，commit bef6beb84f1ef80be90e7445fc2083fb9206e3b6  
用途：交给一个新的 Coding Agent，从现有仓库增量完成本文六项修改，不依赖此前聊天。  
文档性质：实施计划；本文件不表示代码已经修改、测试已经运行或功能已经上线。

## 0. 给执行 Agent 的启动指令

~~~text
在用户提供或当前工作区已绑定的 xurq5953/NGCC-PQC-TLS 仓库执行本 Plan。
先读本文件全文、仓库 AGENTS.md、Plan/00_COMMON_EXECUTION_SPEC.md、
Plan/00_CONTRACT_BASELINE.md，以及本文第 2 节列出的现有实现。

本次任务是“实验设置、批次管理和组合实验”的一个完整增量工作包。
现有 P01—P10 用于理解基线和查验相关回归，不因旧导航器显示某阶段
STALE 就重建已存在的功能，也不要把本次任务自动扩大为重做整个 Plan Pack。
无需依赖之前的聊天记录。

严格采用本文已经确定的产品语义、接口、组合规则、批次删除规则、
组任务持久化方法和验收条件。实际代码路径变化时先定位等价实现；
不得因路径不同而新建第二套系统。

按第 11 节的任务顺序执行；一个 Agent 可以串行完成。
共享契约、模型、迁移、入口、worker 和权限映射由主 Agent 统一修改。
完成后提交代码差异、真实检查结果、未完成项和交接文件。
只有本文要求的门禁实际通过，才可宣称本次功能完成。
Git 提交、推送和部署使用本次执行会话中已经给出的授权。
~~~

## 1. 用户需求与已经确定的实现范围

### 1.1 六项需求

1. 新建模拟批次时，业务种子 uint32 由系统自动生成，不让用户输入。
2. 新建批次后自动形成可复用的固定内容，用户不再手动点击“冻结批次”。
3. 增加批次管理，可以新增、查看、选择复用和删除批次。
4. 将“准备模拟批次”和“选择实验能力”合并为“实验设置”。
5. 用户能够选择业务签名方案、KEM 方案及相应安全强度/参数集。
6. 可选择的实验方案采用复选，执行全部已选有效参数组合，并展示完整对比结果。

### 1.2 本 Plan 对需求的具体解释

- 业务签名指付款指令的签名与验签。它沿用现有原生执行层。
- 本付款实验中的 KEM 选择指实际 TLS 密钥建立配置中的 PQ KEM；该选项必须映射到已经部署并验证的 TLS Profile。
- 经典 X25519 保留为独立对照，标为“经典密钥交换，无 PQ KEM”。
- 原生 KEM roundtrip/benchmark 与 TLS 握手是不同执行路径。本文不增加一个 KEM-only 微基准任务类型来替代付款实验中的 KEM 选择。
- 安全强度是签名或 KEM 参数集的属性。签名和 KEM 分别选择、分别展示，不设置一个全局强度值强制二者相同。
- 多选的有效执行轴固定为：批次、业务签名三元组、TLS 密钥建立配置、正常/固定故障场景。
- 当前 UI 没有开放的 packet_size、threads、concurrency、连接策略和超时，不在本次新增为可调轴。
- 本次新增一套可供已有及以后接入的算法参数使用的选择机制；实际可执行选项以实时能力和 TLS 绑定验证结果为准。本次不要求接入尚未登记的全部算法或安全级。
- 当前新增安全级所需的真实工程工作列在第 15 节，供后续独立任务使用，不计入本文六项功能的交付声明。

### 1.3 本次固定配置

| 参数 | 固定值 | 处理方式 |
| --- | --- | --- |
| 新建批次的记录数选项 | 1、100、1000 | 复选；每个选中的记录数创建一个批次 |
| 单个批次最大记录数 | 1000 | 复用现有限制 |
| packet_size | 100 | 只读展示 |
| concurrency / threads | 1 / 1 | 复用现有单 worker 串行策略 |
| connection_policy | fresh_per_packet | 只读展示 |
| connect_timeout_s | 10 | 复用现有 RunConfig |
| packet_timeout_s | 120 | 复用现有 RunConfig |
| run_timeout_s | 600 | 每个子 Run 的现有超时，不当作整组超时 |
| timing_policy | batch-monotonic-v1 | 复用现有计量口径 |
| 每个有效组合执行次数 | 1 | 再次执行同一配置时创建新实验组 |

本次不改密码算法本体、签名规范化编码、银行受理规则、真实 TLS 校验和计时定义。

## 2. 已核查的当前实现与改造入口

下表是上述固定提交中的代码事实，不是待实现功能。执行时先检查当前 HEAD 的对应实现。[R1–R8]

| 当前实现 | 事实与问题 | 主要入口 |
| --- | --- | --- |
| 批次准备 UI | 记录数单选；seed 必填；生成与冻结为两个按钮 | web/src/views/pqc/payment/modules/workbench-panel.vue |
| 页面编排 | 绑定单一 Dataset、单一 Run | web/src/views/pqc/payment/workbench.vue |
| 前端状态 | selectedCapabilityKey / selectedProfileId 为单值；startSelectedRun 只支持单 Run | web/src/service/pqc/store.ts；view-types.ts |
| 前端 API | generateDataset 要求 n 和 seed；freezeDataset 单独调用 | web/src/service/pqc/api.ts |
| 批次领域服务 | generate 创建 DRAFT；freeze_dataset 保存 B05 字节和摘要；冻结实际已经幂等 | app/business/pqc/domain/service.py |
| 批次和 Run 模型 | Run 引用共享 Dataset；Acceptance 唯一键是 (run, payment_id) | app/business/pqc/domain/models.py |
| 业务创建 | create_run 已校验所有权、冻结字节和摘要，并为每笔创建独立结果占位 | app/business/pqc/business/repository.py |
| 单 Run 创建 | create 内部分配 UUID，先写 config.json/experiment.json，再创建数据库 Run | app/business/pqc/orchestration/service.py |
| 原生能力 | 注册了 ECDSA P-256、ML-DSA-65、Aigis MODE2 SM3 和独立 ML-KEM-768 | native/baseline/registrations.json；native/external/pqmagic-aigis-sig/registrations.json；native/kem/registrations.json |
| TLS | 只有经典 X25519 与混合 X25519MLKEM768 两个 Profile | profiles/tls/profiles.json；profiles/tls/gateway.py |
| worker | 已有数据库队列、全局单实例租约、取消、恢复与结果落盘 | worker/pqc/engine.py；worker/pqc/lease.py；orchestration/repository.py |
| 历史对比 | store 最多加载两份完整结果；comparison-panel 再截取前两份 | web/src/service/pqc/store.ts；dashboard/modules/comparison-panel.vue |
| 安全声明 | security_claim 仅为 null 或 {claim, source_ref}；没有机器可读等级 | contracts/v1/capability-fragments.json |
| 数据迁移 | 增量迁移在业务目录；stage_migrations 显式暂存 0001 和 0002 | app/business/pqc/business/migrations/；migration_support.py |
| 旧 UI 门禁 | 测试依赖手输 seed、手工冻结、NSelect 与最近两轮 | tests/ui/pqc/browser/driver.mjs；gates.py |

特别注意：

- 同一 Dataset 的复用已经由模型支持，不需要复制 PaymentItem、不需要修改 payment_id，也不需要清空之前的 Acceptance。
- 同一批次在不同 Run 中业务内容相同，但 Run 上下文、密钥和签名可以不同；不要把“业务数据复用”实现成固定密码随机数。
- 当前 security_claim 为空不代表算法没有安全分类；需要有来源的结构化补充信息。Aigis MODE2 SM3 不能直接套用 Aigis-Sig+ 的参数声明。
- 删除 Dataset 的默认查询过滤不能破坏现有历史查询和恢复：recover 可能在判定 Run 已终态前调用 snapshot 读取 Dataset。

## 3. 目标页面与交互规格

保留现有“模拟付款工作台”和“实验驾驶舱”两条页面路由。批次管理嵌在工作台的“实验设置”内，不额外增加顶层业务页面。

### 3.1 统一的“实验设置”

按以下顺序排列四个区域：

| 区域 | 控件与操作 | 必须实现的行为 |
| --- | --- | --- |
| 实验批次 | 批次表格复选、新增批次、查看、删除 | 可同时选择多个已保存批次 |
| 业务签名 | 方案分组、安全分类筛选、参数集/实现复选 | 最终选中完整签名三元组 |
| KEM 与密钥建立 | 经典对照、KEM 方案、安全分类、受验证配置复选 | 最终选中确定的 TLS 绑定 |
| 执行场景与预览 | 正常/固定故障复选、组合数、预览、开始对比实验 | 一次提交整个实验组 |

禁止继续保留两个并列的“准备模拟批次”“选择实验能力”卡片。内部小节名称可以保留语义，但整体必须是统一的“实验设置”。

### 3.2 新增批次

1. 点击“新增批次”，打开模态框。
2. 记录数使用复选框：1 笔、100 笔、1000 笔。初始勾选 100 笔。
3. 可填写名称前缀；不是必填项。
4. UI 中没有业务 seed 输入框，也没有冻结按钮。
5. 点击“创建并加入实验”后，一次请求服务端。
6. 每个被勾选的记录数恰好创建一个独立 Dataset，自动生成各自业务 seed，并原子保存为 FROZEN。
7. 创建成功后，返回的批次加入列表并自动加入当前 selectedDatasetIds；保留原有选择。
8. 只创建批次，不自动启动密码计算或付款实验。
9. 创建期间禁用重复提交；失败后显示具体原因，保留表单内容。
10. 同一创建请求的网络重试使用同一个 client_request_id；再次主动创建使用新的 ID。

名称前缀省略时，由服务端生成可读名称，例如“模拟批次 2026-10-09 17:30 · 100笔 · a1b2c3d4”。名称不是主键，不要求唯一。

### 3.3 批次管理

列表默认每页 20 条，按 created_at 倒序、dataset_id 倒序稳定排序。展示名称、短 ID、记录数、创建时间、状态、使用次数和摘要前缀。完整 seed、generator_version 和完整摘要放在只读详情中。

必须支持：

- 勾选/取消勾选任意批次；跨页保留已选 ID，并显示已选数量。
- “查看”只切换预览明细，不改变勾选集合。
- 新增批次。
- 删除选定的一条批次，删除规则见第 4.4 节。
- 复用保存的批次创建新实验组。
- 从历史实验组点击“复用配置”，载入其批次和参数；已经删除或失效的选项明确标记，修正后才允许提交。

不增加批次内容编辑、批量恢复删除、复制批次、重命名等本次未要求的功能。

### 3.4 复选语义

- 算法家族、安全分类和参数集可以使用层级展示。
- 实际选择值只有完整、可执行的叶子项。
- 家族“全选”仅选择该家族当前可用的可见叶子；支持全选、清空与半选状态。
- 安全分类筛选只改变候选视图，不自动增加执行任务，不静默删除已经勾选的叶子。
- 已选叶子即使被筛选隐藏，仍在“已选配置”摘要中显示并可取消。
- 某个选项变成不可用时，保留其已选记录并显示失效原因，阻止提交；不得悄悄移除并执行剩余部分。
- 初次进入时，签名和密钥建立选项不自动代选；正常场景默认勾选。
- DEMO_MODE=false 时，固定故障项不可选并说明原因。

### 3.5 必须分开的前端状态

~~~ts
interface ExperimentSettingsState {
  selectedDatasetIds: string[];
  previewDatasetId: string | null;
  selectedSignatures: AlgorithmSelection[];
  selectedKeyEstablishmentIds: string[];
  selectedScenarios: Array<'normal' | 'first-amount-plus-one'>;
  selectedExperimentId: string | null;
  selectedChildRunId: string | null;
}
~~~

其中 AlgorithmSelection 沿用现有类型，包含 algorithm_id、parameter_set_id、implementation_id。

查看某个子 Run、切换逐笔分页、打开历史结果、刷新能力，都不得无提示地改写准备提交的新实验配置。已经提交的实验组从服务端快照展示，与可编辑表单分开。

## 4. 批次生命周期与数据一致性

### 4.1 自动业务种子

服务端普通创建入口使用 secrets.randbits(32)，结果属于整数集合 {0, …, 2^32−1}。每个新批次生成一次并持久化。

- 不使用时间戳、固定 42、浏览器 Math.random 或前端传入值作为普通创建入口的业务种子。
- 业务 seed 仅用于现有确定性合成付款生成器，不用于密码密钥、签名或 KEM 的随机数。
- 种子碰撞不是主键冲突；Dataset 用独立 UUID 标识。不要写“随机生成的 seed 必须永不相同”之类不成立的测试。
- 保留可注入随机源的测试接缝，测试 0 与 2^32−1 边界，以及重试不重新生成数据。
- 普通新接口拒绝额外 seed 字段。旧显式 seed API 和内部确定性生成函数保留兼容，测试夹具可以继续使用。

### 4.2 自动生成并固化

为新 UI 新增 create_managed_datasets 领域服务。建议把现有 generate 中的确定性付款生成部分提取为纯函数，供旧入口与新入口共同使用。

一次数据库事务内完成：

1. 登记该 owner 的创建幂等记录。
2. 生成每个批次的业务 seed。
3. 调用同一个确定性生成器。
4. 使用现有 canonical_encoding.encode_dataset 生成 B05 字节。
5. 计算 SHA-256。
6. 写 Dataset、PaymentItem、frozen_bytes、dataset_digest，最终 state=FROZEN。
7. 保存此次创建返回的 Dataset ID 列表。

任一步失败，全部回滚。新接口不得留下对用户可见的半生成 DRAFT。

批次记录数多选只决定这一步创建几个 Dataset。进入实验矩阵后，使用 Dataset ID 集合，不再额外乘“记录数”。

### 4.3 旧 DRAFT 的兼容

旧数据不要求用户补点“冻结”。

- 列表保留旧 DRAFT，并标记“开始实验时自动固化”。
- 预览接口只读计算其规范化内容和摘要，不改数据库状态。
- 创建实验组时，在同一事务锁住被选 Dataset，复核内容与预览摘要一致，再调用事务内固化 helper。
- 全部验证通过后固化并创建 Group/Case；任一失败整体回滚。
- 空或非法 DRAFT 不可用于实验，并返回具体校验原因。
- FROZEN 批次始终复用原有字节，不重新生成内容。

### 4.4 删除的唯一规定

删除采用 deleted_at 逻辑删除，含义是“从可选批次中移除，保留历史实验所需内容”。

1. 只允许所有者删除自己的批次。
2. 如果存在非终态 Run，或存在尚未物化/完成的 ExperimentCase 引用，返回 DATASET_IN_USE。
3. RECOVERY_REQUIRED/BLOCKED 在所属组尚未结束时阻止删除。用户“取消剩余组合”并完成非执行闭合后，它们作为历史证据保留，不再形成活动引用。独立旧 Run 的 RECOVERY_REQUIRED 按现有终态处理。
4. 全部引用终态后设置 deleted_at，不删除 PaymentItem、frozen_bytes、Run、Acceptance 或实验结果文件。
5. 普通批次列表排除 deleted_at 非空的记录。
6. 旧的 owner-scoped get_dataset 和历史只读访问仍允许读取已删除批次，以保持历史与恢复完整。
7. 新建单 Run、实验预览和新建实验组必须显式拒绝已删除批次。
8. 重复删除本人已删除批次返回成功，不重复修改历史内容。
9. 其他 owner 的 ID 返回通用不可访问错误，不泄露批次是否存在。
10. 删除成功后前端从当前选择中移除该 ID；查看历史组时仍显示其原批次快照并标记已删除。

删除与创建 Run/Group 必须锁相同的 Dataset 行，并使用同一事务内检查。先提交删除，则后续创建拒绝；先提交活动 Case/Run，则删除拒绝。SQLite 下同时使用条件更新和当前仓库的有界冲突重试策略验证此行为，不假设 select_for_update 在所有数据库上效果相同。

active_reference_count 不重复计数同一个 Case 及其 Run：无 Case 的独立 Run 只统计原状态机非终态；有 Case 的 Run 只按 Case 统计。所属组已终结的 Case 不统计；组未终结时，PLANNED/MATERIALIZED/未解决 BLOCKED，或关联 Run 为 QUEUED/PREFLIGHT/PREPARING/RUNNING/FINALIZING/RECOVERY_REQUIRED 的 Case 计为活动引用。已经正常完成、拒绝完成、明确失败或已取消的 Case 不因 phase 仍为 READY 而一直阻止删除。

## 5. 算法能力、安全分类与 TLS 绑定

### 5.1 现有真实条目

| 类型 | 精确注册三元组 |
| --- | --- |
| 业务签名 | ecdsa / p256-sha256 / openssl-auto |
| 业务签名 | ml-dsa / 65 / liboqs-auto |
| 业务签名 | aigis-sig / mode2-sm3 / pqmagic-ref |
| 独立原生 KEM | ml-kem / 768 / liboqs-auto |

每一项仍要通过当前实例的 available、构建、self-test 和 CPU 能力检查。注册文件存在不等于运行时可用。[R4]

付款密钥建立初始映射如下：[R5]

| key_establishment_id | 显示名称 | KEM 参数 | tls_profile_id | 实际预期组 |
| --- | --- | --- | --- | --- |
| ke-classical-x25519 | 经典对照：X25519 | 不适用 | tls-classical-v1 | X25519 |
| ke-hybrid-x25519-mlkem768 | 混合建立：X25519 + ML-KEM-768 | ml-kem / 768 | tls-hybrid-v1 | X25519MLKEM768 |

这两个新 ID 是本 Plan 规定的控制层标识，不是假定仓库中已经存在。

### 5.2 安全分类元数据

新增服务端受版本管理的参数元数据文件，建议路径：

- profiles/algorithms/parameter-metadata.json
- profiles/algorithms/security-sources.json
- profiles/tls/key-establishment-bindings.json

以 algorithm_id + parameter_set_id 精确关联安全分类，以完整三元组关联实现可用性。不要修改现有 security_claim 的数据类型，也不要把名称、参数字符串或自由文本解析成安全位数。

安全分类对象至少包含：

~~~ts
interface SecurityClassification {
  classification_id: string;
  scheme: 'nist_category' | 'classical_bits' | 'vendor_claim' | 'unknown' | 'not_applicable';
  value: number | string | null;
  label: string;
  source_ref: string | null;
}
~~~

- nist_category 的 value 只能是 1、2、3、4、5。
- classical_bits 的 value 是带来源的经典安全强度整数。
- vendor_claim 的 value 是来源明示的分类标识，不自行转成 NIST 等级。
- unknown 表示暂缺可验证来源；value 和 source_ref 为 null。
- not_applicable 用于经典对照的 PQ KEM 强度；不是“未知”。
- source_ref 是受控 token，由 security-sources.json 解析到文档地址、版本和章节；不作为文件路径或命令使用。
- 安全分类是算法/参数的标准或来源声明，不代表当前部署通过安全认证。

已核实的 NIST 参数映射：

| 参数集 | 分类 | 来源 |
| --- | --- | --- |
| ML-DSA-44 / 65 / 87 | Category 2 / 3 / 5 | FIPS 204 §4、Table 1 |
| ML-KEM-512 / 768 / 1024 | Category 1 / 3 / 5 | FIPS 203 §3.2、§8 |

上述表提供元数据依据，不宣称所有参数已经接入当前程序。[S1][S2]

当前 ML-DSA-65 和 ML-KEM-768 使用 NIST Category 3。ECDSA P-256 可以在核对对应 NIST 密钥管理资料后登记经典 128-bit 分类。Aigis MODE2 SM3 若找不到与锁定实现一致的参数来源，明确显示“来源未登记”，可按精确参数选择，但不能归入某个已知安全等级分组。

### 5.3 密钥建立可用性

新增 experiment options 聚合服务，复用现有 capabilities()/preflight() 和 gateway.resolve_profile()，补充展示元数据和绑定关系。

一个密钥建立条目可执行，必须同时满足：

- 绑定记录存在，引用的 TLS Profile 存在。
- 部署端点、组、策略及构建证据通过现有验证。
- capability/catalog revision 与预览使用的版本一致。
- 实际请求和握手证据与所选绑定匹配。

TLS 的 KEM 实现来源必须来自该 TLS 构建的证据；不得因独立原生 KEM 的 implementation_id=liboqs-auto 就将它写成 TLS 的实际实现。

业务签名三元组决定付款签名，不改变 TLS 证书。现有两条 Profile 都使用 ECDSA P-256 证书。界面、结果、导出及帮助文案都要保持这一语义。

## 6. 全组合展开规则

### 6.1 集合与精确含义

设：

- B 为已选 Dataset ID 的集合；
- S 为已选业务签名完整三元组的集合；
- K 为已选密钥建立绑定 ID 的集合；
- F 为已选场景的集合，元素为 normal 或 first-amount-plus-one。

四者都是有限离散集合，不是数域。实际实验组合为：

~~~text
C = B × S × K × F
组合数 N = |B| × |S| × |K| × |F|
预计处理记录数 W = (B 中各批次的记录数之和) × |S| × |K| × |F|
~~~

签名安全等级、KEM 安全等级、算法家族和实现形式用于确定 S 或 K，不作为第五、第六个乘数。新建时的记录数选项已经体现在 B 中。

例如：选择 2 个批次、2 个签名三元组、2 个密钥建立配置、正常和固定故障两种场景，共 16 个组合。每个组合拥有独立的预定 Run UUID，复用对应批次的同一份内容。

不强制签名等级与 KEM 等级相同。只要各自真实可用，两个不同分类的选项也可以组合，结果分别展示两者。

### 6.2 去重、排序和有效性

服务端为唯一展开权威。前端只显示服务端预览，可以作即时计数，但不能自行决定最终任务列表。

1. 按值去重 Dataset ID、签名三元组、绑定 ID、场景。
2. B 按规范化 UUID 字符串升序。
3. S 按 algorithm_id、parameter_set_id、implementation_id 的字典序。
4. K 按 key_establishment_id 字典序。
5. F 顺序固定为 normal，然后 first-amount-plus-one。
6. 循环顺序 B → S → K → F，序号从 1 开始。
7. 每个唯一元组只产生一个 Case；combination_hash 对该规范元组及固定策略计算。
8. 任一集合为空，不能提交。
9. 未知 ID、跨 owner 批次、已删除批次、KEM 混入签名、未知参数、叶子与注册目录/绑定不一致、不可用绑定、未开放故障，都必须返回可定位原因。
10. 已经提交的叶子不得被静默跳过；存在失效选项时整组不能提交，用户修正后重新预览。
11. 全部验证成功后才持久化 Group/Case，不允许“有效的前半组先开始”。

安全分类、算法家族和实现筛选是前端构造叶子选择的辅助条件，不进入 ExperimentSelection。服务端以 signatures 和 key_establishment_ids 为唯一选择，按受控元数据重新解析并冻结安全分类；不推断浏览器曾勾选哪些筛选器。筛选隐藏的已选项必须仍在“已选配置”摘要中明确可见，不存在不可见的隐含选择。

### 6.3 本次新增的产品限额

这是本 Plan 的防误操作策略，不是当前代码已经存在的限制：

- 一组最多选择 20 个 Dataset。
- 一组最多 200 个 Case。
- 一组计划处理记录数 W 不超过 100000。
- 任一限额超出，预览给出计数和超出项，并阻止创建；不得截取前 200 个或静默缩小工作负载。
- 不显示未经实测的预计完成时间。

### 6.4 预览与提交的一致性

preview_hash 必须覆盖规范化选择、对应数据摘要与生成器版本、选定算法/实现、TLS 绑定的完整快照、场景、固定 Run 策略，以及 capability/catalog revision。使用确定性 JSON 编码后计算 SHA-256；不把时间戳放进摘要。

catalog_revision 使用确定的稳定投影：参数元数据、来源目录、绑定内容；算法 manifest；按三元组排序的 declared、built、selftest_passed、runtime_compatible、available、reason_code、build_id、binary_sha256、requested_implementation、actual_implementation；完整 TLS Profile。存在可空字段时保留明确 null。

不将 self-test 动态 UUID 证据引用、临时路径、探测/请求时间或缓存生成时间计入 revision。现有 self-test 会生成随机证据标识；它们仍需保存在证据/组快照中，但不构成配置漂移。相同构建与可用性的多个 API/worker 进程必须得到相同 revision，实质能力、构建、绑定或元数据变化才使 revision 改变。

创建时服务端重新校验并比对 preview_hash。发生批次内容变化、删除、能力变化或绑定变化时，返回 PREVIEW_STALE 或明确的能力错误，不执行旧预览的一部分。

同一 client_request_id 已成功建组时，先执行幂等命中检查并返回原组；不能因为之后能力变化而把网络重试变成另一组实验。

## 7. 新增数据模型、契约与迁移

### 7.1 模型设计

沿用 Tortoise、现有 BaseModel/AuditMixin 和 app_system 模型注册方式。新增模型统一放在 app/business/pqc/domain/models.py，并更新 app/business/pqc/models.py 的导出。不要新增另一个数据库连接或修改通用 BaseModel。

| 模型 | 必要字段/约束 | 用途 |
| --- | --- | --- |
| Dataset 扩展 | display_name 可空；deleted_at 可空 | 管理元数据，不进入 B05 内容编码 |
| DatasetCreationRequest | owner_id；client_request_id；request_hash；dataset_ids JSON；唯一 (owner_id, client_request_id) | 多批次创建请求幂等 |
| ExperimentGroup | experiment_id UUID；owner_id；client_request_id；request_hash；preview_hash；control_contract_version；selection_snapshot；catalog_snapshot；cancel_requested_at 可空；创建/更新时间；唯一 (owner_id, client_request_id) | 持久化整组配置与取消意图 |
| ExperimentCase | case_id UUID；group FK；dataset FK；ordinal；combination_hash；planned_run_id UUID 唯一；run OneToOne FK 可空；phase；run_config_snapshot；execution_metadata_snapshot；materialization_error 可空 | 一组中的一个确定组合 |

ExperimentCase 额外约束：

- 唯一 (group, ordinal)、唯一 (group, combination_hash)。
- group 和 dataset 的删除策略使用 RESTRICT。
- run 关联也使用 RESTRICT；其实际 Run UUID 必须与 planned_run_id 一致。
- phase 只取 PLANNED、MATERIALIZED、READY、CANCELLED、BLOCKED。
- PLANNED：尚未创建 RunMetadata。
- MATERIALIZED：已创建对应 RunMetadata 和 Acceptance，但输入文件尚未确认完整。
- READY：输入投影就绪，由现有 Run 状态机接管。
- CANCELLED：Case 已取消。可以没有关联 Run，也可以关联已正式闭合为 CANCELLED 的 Run；不得仅改 Case.phase 隐藏仍为 QUEUED 的 Run。
- BLOCKED：物化/输入校验冲突，保留诊断并停止该组继续调度。
- 已物化 Run 的最终状态和结果以 RunMetadata 为准，不在 Case 中另存一套 RunResult。
- phase=READY 不表示实验完成；必须继续读取关联 Run 的状态。
- 预定 UUID 在创建 Group 时生成，后续重试、恢复和物化不得更换。

execution_metadata_snapshot 必须保存现有 experiment.json 所需的 fault_plan、fault_description、manifest、capability、process_policy，以及本组对应的密钥建立绑定/安全分类快照。只能保存公共元数据和受控引用，不能包含密钥、令牌或共享秘密。

Group 的展示状态和各类计数由 Case 与关联 Run 的持久化状态推导。可以缓存投影，但不能把内存计数作为权威。

### 7.2 契约兼容策略

将新控制对象定义为“实验控制扩展 1.1.0”，在新 DTO 中使用 control_contract_version="1.1.0"。原有 Dataset、RunConfig、RunResult、CryptoTask、PaymentPacket 的 schema_version="1.0.0" 和已签名编码继续保持原语义。

具体实现：

1. 新增 contracts/v1/experiment-fragments.json，定义新管理 DTO、能力 DTO、预览 DTO、Group/Case DTO。
2. 更新 tools/contracts/assemble_schema.py 的 SOURCES/FORMAL，将新对象纳入同一条生成和验证流程。
   同步修改 tools/contracts/generate_types.py 的 _load_schema()、_formal_objects() 和 tools/contracts/test_contracts.py 中“恰好12个 formal 对象”的硬编码，改为校验“原12个核心对象完整保留 + 本次控制对象完整登记 + 名称唯一 + 引用有效”，不能仅放宽为任意非空集合。
3. 为新对象建立完整正例和反例；不要手工修改 generated/contracts.ts 或 generated/models.py。
4. 新对象的 control_contract_version 必须有固定常量定义；不要把原公共 schema_version 常量从 1.0.0 全局替换。
   experiment-fragments.json 顶层仍使用当前 schema bundle 格式版本 schema_version="1.0.0"；1.1.0 只用于新 DTO 内 control_contract_version。不增加当前 schema_validation 不支持的顶层键。
   ExperimentCreateRequest 的 JSON Schema 使用包含所有字段的完整 object，不能对 additionalProperties=false 的 ExperimentSelection 用 allOf 追加字段。TypeScript 的 extends 只是表达字段关系，不规定 JSON Schema 的实现方式。
5. 在 contracts/v1/README.md、INTERFACES.md、control-api-map.json 和变更记录中明确“原核心契约 1.0.0 + 新实验控制扩展 1.1.0”。
6. 通过正常生成工具刷新 schema、类型、边界字段映射和 lock；lock 摘要发生变化必须可追溯到这次显式扩展。
7. 现有 Dataset DTO 的 additionalProperties=false 保留。display_name、deleted_at、管理统计放在新 DatasetSummary 中。
8. 现有 RunConfig/RunResult 不追加 experiment_id；关系存储在 Group/Case 和新的外层 DTO 中，保持旧结果可直接读取。
9. 新控制字段进入既有 snake_case/camelCase 边界；继续拒绝同一字段双别名冲突。
10. 以回归证明旧 Dataset/Run/签名编码向量仍有效，B05 及签名负载字节没有改变。
11. 新错误码在现有统一错误源登记，再生成前后端定义；不得只在某个前端分支写字符串。
12. 将扩展说明、影响文件、旧新契约摘要写入 .plan/changes/experiment-settings-01.json。不得手写旧阶段 PASS。

在 tools/contracts/validate.py 增加必要的新控制对象语义校验入口，验证分类取值、计数与 Case/Run 关联；结构生成成功不能替代这些交叉约束。

新增 formal DTO 建议名称固定为：

- dataset_summary、managed_dataset_create_request、managed_dataset_create_result；
- security_classification、key_establishment_option、experiment_options；
- experiment_selection、experiment_preview_request、experiment_preview；
- experiment_create_request、experiment_group_summary、experiment_case_view；
- experiment_result_entry，以及相应分页封装。

### 7.3 迁移

1. 读取现有模型与迁移历史，确认下一增量编号。基线中预期为 0003；若当前 HEAD 已使用该编号，使用真实下一编号，不覆盖旧迁移。
2. 用仓库已配置的 Tortoise 迁移工具生成迁移；不直接写 SQL 修改运行数据库。
3. 迁移只新增本次业务表/列/索引，不重建原业务表，不改用户、角色等系统表结构。
4. 旧 Dataset：display_name 可以为空并使用展示 fallback；deleted_at=NULL。旧记录不生成新 seed，不重新固化已有 FROZEN。
5. 更新 business/migration_support.py 的 stage_migrations，使增量按顺序进入暂存包；同时更新测试夹具及实际部署使用的迁移 staging 入口。
6. 使用新建隔离测试数据库：先应用旧版本迁移，再写入合成 Dataset、冻结字节、Run 和受理结果，随后通过真实 MigrationExecutor 升级并逐项比较。无需读取或复制实际业务库，不能用 generate_schemas 代替迁移测试。
7. 先检查生成 SQL，再在执行会话已授权的目标数据库应用。仓库 AGENTS.md 如仍要求目标迁移确认，应先完成代码、迁移文件、隔离验证并提供具体 SQL；不能提前停在“是否允许改数据库”的泛问。
8. 不对目标部署库、用户业务库或需要保留的数据运行 db-reset、删库或反向迁移。已有 P06-G05 rollback_smoke 只在夹具新建的 UUID 隔离测试库执行；保留该回归，同时增加上述带旧版本合成数据的正向升级测试。

## 8. API 约定

控制 API 前缀沿用 /api/v1/business/pqc/v1。表中字段为领域层 snake_case；HTTP 成功仍使用现有 Success 包装和 camelCase。前端只在既有边界规范化一次。

业务错误沿用当前 HTTP 200 + Fail(code="4400", data.errorCode=...) 机制；不要改成新的裸 HTTPException 或声称所有业务冲突都会返回 HTTP 409。框架已有鉴权/语法错误仍按原机制处理。

### 8.1 新接口

| 方法/相对路径 | 请求或查询 | 返回和确定行为 |
| --- | --- | --- |
| POST /datasets | counts；可选 name_prefix；client_request_id | ManagedDatasetCreateResult；一次创建并固化所有批次 |
| GET /datasets | page=1；page_size=20，最大100 | DatasetSummary 分页；只返回本人未删除批次 |
| GET /datasets/{id}/summary | 无 | 本人批次的管理摘要；允许历史只读时返回已删标记 |
| DELETE /datasets/{id} | 无 | {dataset_id, deleted_at}；活动引用时拒绝 |
| GET /experiment-options | 无 | 签名选项、密钥建立绑定、安全分类、场景、固定策略、限额、catalog_revision |
| POST /experiments/preview | ExperimentSelection | 规范化选择、N/W、前200个以内完整 Case 预览、invalid_selections、can_execute、preview_hash |
| POST /experiments | client_request_id；preview_hash；ExperimentSelection | 持久化 Group/Case，返回 ExperimentGroupSummary；不等待整组执行结束 |
| GET /experiments | page=1；page_size=20，最大100 | 本人实验组分页 |
| GET /experiments/{id} | 无 | 组快照、状态、各类计数、进度 |
| GET /experiments/{id}/cases | page=1；page_size=20，最大100 | 稳定 ordinal 顺序的 Case 分页；包括未开始和失败项 |
| GET /experiments/{id}/results | page=1；page_size=20，最大50 | Case 信息 + RunResult 或 null + 原因；不受最近20个 Run 限制 |
| POST /experiments/{id}/cancel | 无 | 持久化取消意图；返回组当前状态，可能仍在取消中 |

保留已有 /datasets/generate、/{id}/freeze、GET Dataset/items、/capabilities、单 /runs 及其结果/事件/工件接口。新 UI 的正常路径使用新接口，旧客户端和门禁继续可用。

POST /experiments/preview 在路由登记时不得被 /experiments/{id} 的 UUID 路径遮蔽。沿用框架路由组织方式，测试精确路径。

### 8.2 请求字段

~~~ts
interface ManagedDatasetCreateRequest {
  control_contract_version: '1.1.0';
  client_request_id: string;       // UUID，客户端用于请求幂等
  counts: Array<1 | 100 | 1000>;   // 非空；去重、升序后处理
  name_prefix?: string;            // 去首尾空白后 0..64 个字符
}

interface ExperimentSelection {
  control_contract_version: '1.1.0';
  dataset_ids: string[];
  signatures: AlgorithmSelection[];
  key_establishment_ids: string[];
  scenarios: Array<'normal' | 'first-amount-plus-one'>;
}

interface ExperimentCreateRequest extends ExperimentSelection {
  client_request_id: string;
  preview_hash: string;            // 服务端预览返回的 SHA-256
}
~~~

不接收 owner_id、run_id、任意端点 URL、二进制路径、TLS group 字符串、私钥引用或“自报可用”字段。它们由服务端身份、注册目录和绑定解析决定。

### 8.3 主要响应字段

DatasetSummary：

- dataset_id、display_name、state、item_count；
- seed、generator_version、dataset_digest、created_at、deleted_at；
- run_count、active_reference_count；
- 对旧 DRAFT 提供 needs_freeze=true。

ExperimentPreview：

- normalized_selection、catalog_revision、case_count、planned_item_executions；
- invalid_selections，每项含字段路径、选项标识、error_code、可读原因；
- can_execute；
- cases：ordinal、dataset_id/digest/count、signature、key_establishment、scenario；
- preview_hash：只有全部有效时返回非空值；
- 固定 Run 策略快照。

ExperimentGroupSummary：

- experiment_id、control_contract_version、created_at、status；
- selection_snapshot、case_count、planned_item_executions；
- pending_count、active_count、completed_count、rejected_run_count、failed_count、cancelled_count、recovery_required_count；
- cancel_requested_at；
- 所有计数必须基于当前组，不混入全局最近 Run。

七类计数按 Case 互斥分类，顺序为：已闭合 CANCELLED → 关联 Run 为 RECOVERY_REQUIRED 或未解决 BLOCKED → COMPLETED → COMPLETED_WITH_REJECTIONS → FAILED → PREFLIGHT/PREPARING/RUNNING/FINALIZING → 尚未运行。分别进入 cancelled_count、recovery_required_count、completed_count、rejected_run_count、failed_count、active_count、pending_count。

其中 pending 只允许无 Run 的 PLANNED，以及 Run=QUEUED 的 MATERIALIZED/READY。COMPLETED_WITH_REJECTIONS 只进入 rejected_run_count。七类之和必须等于 case_count；非法模型组合返回一致性错误，不能默认计入 pending。已取消闭合的原 BLOCKED 保留 materialization_error，但不再重复计入 recovery。关联 Run 为 RECOVERY_REQUIRED 的历史项始终计入 recovery_required_count，即使所属组已取消结束。

“从未开始”指没有关联 Run 离开过 QUEUED；仅创建 RunMetadata 或完成公共输入投影不代表开始实验。

ExperimentResultEntry：

- case_id、ordinal、planned_run_id、run_materialized；
- Dataset/签名/密钥建立/场景的不可变快照；
- phase、run_state、counts、materialization_error；
- result: RunResult | null；
- result_reason_code。

对未物化的 Case，planned_run_id 可显示为预定标识，但“打开 Run”不可调用不存在的旧 Run API。

/cases 与 /results 共用以下基础投影；后者另附完整 result 和 result_reason_code：

~~~ts
interface ExperimentCaseRuntimeView {
  phase: 'PLANNED' | 'MATERIALIZED' | 'READY' | 'CANCELLED' | 'BLOCKED';
  run_materialized: boolean;
  run_state: RunState | null;
  counts: RunCounts | null;
  materialization_error: ContractErrorObject | null;
}
~~~

RunState、RunCounts 和错误对象复用现有契约类型/形状。无关联 Run 时 run_state/counts=null；已物化时从数据库中的关联 Run/Acceptance 投影。READY 不能被前端解释为已完成；RunResult 尚为空时仍可显示真实 Run 状态和计数，计时则继续为空。

### 8.4 幂等与错误

创建批次和创建实验组分别维护唯一 (owner_id, client_request_id)。

- 同 key + 相同规范化请求：返回原资源，不新增 Dataset/Group/Case。
- 同 key + 不同规范化请求：IDEMPOTENCY_CONFLICT。
- client_request_id 不决定业务随机种子，不用作加密随机数。
- 请求顺序或重复元素经规范化后等价，应命中同一 request_hash。
- 请求 hash 覆盖用户实际选择及创建时需要核对的 preview_hash，排除 client_request_id 本身和展示用临时字段。
- 网络超时后 UI 保留原 key；收到确定失败后允许用户修改内容并生成新 key。
- 并发相同 key 由数据库唯一约束和有界事务重试保证，不只靠按钮禁用。
- 已成功创建的批次后来被删除，旧创建请求重试仍返回原 ID 和当前摘要，不复活、不重建批次。

新增明确错误码：DATASET_IN_USE、DATASET_DELETED、EXPERIMENT_NOT_FOUND、EMPTY_SELECTION、INVALID_EXPERIMENT_SELECTION、EXPERIMENT_LIMIT_EXCEEDED、PREVIEW_STALE、IDEMPOTENCY_CONFLICT。已有能力、权限、内容冲突、数据库错误优先复用现有码。错误码显示不能泄露其他 owner 的资源元数据。

## 9. 持久化实验组与现有 worker 的集成

本 Plan 选定唯一实现：先原子保存全部 Group/Case，由现有单 worker 逐个物化对应 Run。不要另建 Celery、Redis 任务列表、浏览器调度器或额外 worker 服务。

延迟物化用于降低提交瞬间以及提前取消时的数据库写入；全部执行完成后仍会保留每个 Run 的独立结果记录，不声称减少了最终证据量。

### 9.1 创建实验组

服务端依次执行：

1. 验证身份、请求结构和幂等键。
2. 规范化选择，展开完整矩阵。
3. 在事务外读取和验证当前密码/TLS 能力，构造完整不可变快照。
4. 为所有 Case 预分配 planned_run_id。
5. 开启数据库事务，按固定 UUID 顺序锁住所有相关 Dataset。
6. 再检查 owner、deleted_at、内容摘要/版本、数量限制及 preview_hash。
7. 如存在合法旧 DRAFT，在同一事务内固化。
8. 原子创建 ExperimentGroup 和全部 ExperimentCase。
9. 提交后返回组 ID。此时 Case 均为 PLANNED，不创建密码密钥，不发送任何付款包。

组内任一选项无效，不能保存可执行的半组。数据库事务内不运行 native、HTTP、TLS、Redis、文件写入等外部操作。

### 9.2 必须拆分现有单 Run 创建逻辑

当前 orchestration.service.create() 会自行生成 UUID 并先写文件，不能直接循环调用它物化 Case。

抽取以下职责，名称可按仓库风格微调，语义必须一致：

- build_run_config：纯构造/校验，接收服务端分配的确定 run_id。
- create_run_in_transaction：接收已有数据库事务，复用现有所有权、冻结字节、摘要、generator_version 校验，创建 RunMetadata 与 Acceptance。
- materialize_case：使用 Case 中的预定 UUID 幂等创建/关联 Run。
- ensure_case_inputs：从数据库公共快照补齐并核验 config.json 和 experiment.json。
- claim_ready_run：只把输入就绪、未被组暂停的确定 Run 从 QUEUED 改为 PREFLIGHT。

旧单 Run create API 使用这些共享 helper，保持原有输入/输出兼容。它没有 ExperimentCase，本次保持“先完整发布公共输入文件，再创建数据库 RunMetadata/Acceptance”的队列发布顺序。文件写入失败时不能出现无 READY 门控的独立 QUEUED Run；数据库失败留下的无引用私有输入目录不可调度。

实验组子 Run 使用“数据库先提交 + Case READY 门控”；旧独立 Run 使用“输入先完成 + 数据库后发布”。二者复用配置、验证和文件 helper，不强行统一发布顺序，也不复制一份弱化校验的业务创建实现。

### 9.3 worker 单次循环

所有操作继续在现有 SingleWorkerLease 所有权内进行：

1. 按现有规则 recover 上次租约。
2. 先检查当前 stop 信号和持久化组取消意图。
3. 查找已经物化但仍需补齐输入的 Case，恢复其公共输入投影。
4. 处理已有可领取的 QUEUED Run；关联组 Case 只有 READY 才可领取。
5. 没有可领取 Run 时，从最早的可执行组选择最小 ordinal 的 PLANNED Case。
6. 在短事务中锁 Group/Case/Dataset，复核取消状态，然后用 planned_run_id 创建 RunMetadata + 全部 Acceptance，并关联 Case，phase=MATERIALIZED。
7. 事务外执行 ensure_case_inputs。
8. 输入核验通过后记录 phase=READY，再将这个明确的 QUEUED Run 领取为 PREFLIGHT。
   在准备执行时按第 6.4 节稳定字段核对当前 manifest、binary_sha256、build_id、实际实现、绑定和完整 TLS Profile 与 Case 快照一致；service.prepare 及实际 TLS 传输入口也要核对所用配置，不能只比较算法名/profile_id。能力当前不可用时按明确能力错误结束该 Case；实质配置漂移时记录冲突并阻塞该组，不替换快照、不换 UUID。自检证据随机 ID 变化不算漂移。
9. 调用现有 execute()，复用 prepare、真实签名、TLS 发送、银行验签、事件和 RunResult 保存。
10. 结束后继续下一项；同一时刻只有一个 Run 执行密码/网络实验。
11. 正常 --once 模式只实际处理一个 Run；如果一开始只有 PLANNED Case，也应先物化并处理其中一个，不能误报无任务。

组的顺序为 created_at、experiment_id 升序，组内为 ordinal 升序。独立旧 Run 保留原有队列兼容性，可以先于后续新物化 Case 执行，但同组不会乱序或并行。

claim_next 和所有可能启动该 Run 的 prepare/native/TLS 的领取入口必须遵守 Case=READY、组未取消/暂停的条件。必须在领取事务内锁住 Group 并复核，不能只在循环开始时检查。

取消未执行的 Run 使用独立的“仅取消闭合”入口，不要求输入 READY，也不得进入 execute/prepare/native/TLS。该入口持有 SingleWorkerLease，核实 Run 仍为 QUEUED、存在持久化取消意图、无 RunContext、无 Attempt 且付款结果均为 PENDING；然后仅依据数据库快照将记录收束为 NOT_SENT，计时保持 null，保存合法 CANCELLED RunResult。不要为取消伪造一次 PREFLIGHT 执行。

取消闭合不读取/修复冲突的 config.json/experiment.json，不生成密钥、不覆盖冲突文件；有 Context/Attempt 或其他异常证据时不得使用此快速路径，走已有恢复处理。普通执行领取不能通过放宽 READY 条件支持取消。

非执行闭合必须使旧 /runs/{id} 和 /result 能读取合法数据库结果。工件层需要识别“执行前取消、输入未确认”的情况：不把冲突输入发布为实际执行配置，不为通过工件检查覆盖保留文件。无法生成某个旧输入工件时返回受控原因；Case 诊断与数据库结果仍完整可读。

### 9.4 数据库与文件崩溃窗口

数据库中的配置快照是可重建输入的权威。新增安全的配置投影写入方法，仅作用于 config.json、experiment.json：

- 序列化规则固定，例如 UTF-8、键排序、紧凑 JSON、末尾换行。
- 在同一目录创建临时文件，写完后 fsync，再原子发布并 fsync 目录。
  发布须具备“不覆盖已存在目标”的原子语义，例如同文件系统硬链接发布；不能先检查 exists 再用会覆盖目标的 os.replace。遇到目标已存在，转入内容核验。
- 目标已存在时安全读取，核对规范化内容与数据库快照相等；相等则复用。
- 发现内容不同、截断或类型不合法，记录 CONTENT_CONFLICT，将 Case 标记 BLOCKED，保留文件与诊断。
- 不覆盖冲突文件，不更换 Run UUID，不把已存在文件视作一定正确。
- 不把该策略扩展为重建密钥、签名、Attempt、银行受理记录或真实测量结果。
- 延续现有运行目录、所有权、权限和路径校验；只处理本 Case 的确定路径。

| 崩溃位置 | 恢复后必须出现的行为 |
| --- | --- |
| Group 事务提交前 | 没有半组或孤立可执行 Case |
| Group 已提交、HTTP 回复前 | 相同 key 返回原组及原 Case UUID |
| Run/Acceptance 物化事务提交前 | Case 仍可从 PLANNED 重试，没有半份 Acceptance |
| Run 已物化、两个输入文件尚未写齐 | Case=MATERIALIZED；下一 worker 补齐同一 Run 的公共输入 |
| 一个文件已完整发布、另一个未发布 | 校验并复用前者，补齐后者 |
| 文件已齐、READY 状态未提交 | 重新核验后设为 READY，不创建新 Run |
| 已进入 PREFLIGHT/执行中 | 沿用现有租约恢复和 RECOVERY_REQUIRED，保留已受理结果，不自动再次发送 |
| Run 已终态、租约清理前 | 允许历史只读 Dataset；恢复后不能重新执行该 Run |

### 9.5 取消、失败和组状态

取消接口在一个数据库事务中完成权威变更：锁 Group，按固定 Run UUID 顺序锁已物化关联 Run，在持锁状态下重新判断是否终态；若尚未终态，写 cancel_requested_at，将 PLANNED 及没有关联 Run 的 BLOCKED Case 改为 CANCELLED（保留诊断），并向所有仍非终态的关联 Run 写入幂等 CANCEL_REQUESTED 事件，然后一起提交。

从现有 request_cancel 提取接收同一事务的 helper；不得先提交组标记再循环独立事务写 Run 取消事件。cancel.json 只是提交后的可重建投影。materialize_case 和 claim_ready_run 均锁同一 Group 并在自己的事务中检查取消标记；运行中继续通过现有持久化 RunEvent 监视取消。

- 未物化 PLANNED Case 原子改为 CANCELLED，不创建 RunMetadata/Acceptance。
- 已物化或已开始的 Run 使用现有 request_cancel 和终态闭合机制。
- 取消与物化锁同一 Group/Case；事务提交后不能再为已取消的 PLANNED Case 创建 Run。
- 已接受的模拟指令保留，不能因为取消回滚银行受理。
- 未物化取消项在结果表显示“未执行，已取消”，计时为 null。
- 单个 Run 发生明确 FAILED 时记录失败并继续其他 Case。
- 单个 Run 有验签拒绝，保留 COMPLETED_WITH_REJECTIONS，不当作算法执行崩溃。
- RECOVERY_REQUIRED 或 BLOCKED 暂停该组后续 Case。本次不新增组内恢复执行/确认继续接口；现有 RECOVERY_REQUIRED Run 已是不可变终态，不会因再次 recover 转为成功或继续发送。
- 用户可执行“取消剩余组合”结束该组：未物化项取消，已物化未开始项走仅取消闭合，活动项走原取消流程，保留 RECOVERY_REQUIRED 结果与 BLOCKED 诊断。需要再实验时由用户显式创建新组，不恢复原 Run。
- 不添加自动失败重试；用户可在处理不确定结果后显式复用配置创建新组。

组状态按以下优先级推导：

1. 已请求整组取消，仍有可调度 PLANNED、未闭合 QUEUED 或活动 Run：CANCELLING，继续取消闭合。
2. 已请求整组取消，上述待闭合项已清零：CANCELLED，即使保留历史 recovery_required_count>0；异常结果继续可见。
3. 未请求整组取消且存在未解决 BLOCKED/RECOVERY_REQUIRED：RECOVERY_REQUIRED，暂停后续 Case。
4. 尚有 PLANNED/QUEUED/活动项：从未开始则 QUEUED，否则 RUNNING。单独取消一个子 Run 不提前终结仍有待执行项的组。
5. 所有 Case 都明确 FAILED：FAILED；所有 Case 都已取消：CANCELLED。
6. 其余全部已终态且存在 FAILED：PARTIAL_FAILED。
7. 其余全部已终态且存在子 Run 单独取消：PARTIAL_CANCELLED。
8. 没有失败/取消但有验签拒绝：COMPLETED_WITH_REJECTIONS。
9. 所有 Case 正常完成：COMPLETED。

组取消请求针对已经终态的组应幂等返回原状态，不将已完成组改成 CANCELLED。状态投影单测要覆盖取消与最终完成的竞态。

Group 的 RECOVERY_REQUIRED 是需处理状态，不属于组已终结；允许取消剩余组合。原单 Run 的 RECOVERY_REQUIRED 仍保持原终态语义。成功取消后，历史异常不再形成活动批次引用。

### 9.6 页面刷新、服务停止和重启

- 页面只提交一次 POST /experiments；刷新后用 experiment_id 恢复，不能重新 POST。
- 关闭浏览器只停止前端轮询，实验继续由 worker 驱动。
- 正常 stop 流程先停止接收新提交，再取消尚未完成的 Group（包括只有 PLANNED Case 的组），随后沿用现有 Run 的取消和终态等待。
- 不能只查询 RunMetadata 来判断“没有活动实验”，否则遗漏尚未物化的组合。
- 重新 start 不自动重跑已经 CANCELLED/COMPLETED 的组。
- 异常退出后，未开始 Case 的持久化记录保留；已进入执行的 Run 继续按现有恢复规则处理。
- 需要在 deploy/phase1/lifecycle.py 及实际 stop/状态调用链中做必要联动；不重写部署体系。

## 10. 完整结果展示与对比

### 10.1 结果按实验组读取

新增“组合实验结果”表，替代主对比区域的“最近两轮对照”。

- 通过 experiment_id 获取该组所有 Case，稳定分页。
- store.refreshRecentRuns 的“最多两个完整结果”和 comparison-panel 的 slice(0,2) 不能继续作为组结果的数据来源。
- 最近运行列表可以保留为历史入口，但不决定本组结果是否可见。
- 排队、未物化、失败、取消、待恢复的组合也要占据对应行，不能只列成功项。
- 每一行都能关联到唯一 Case/Run，不混用同一批次不同 Run 的逐笔状态。
- 打开已物化子 Run 继续使用现有事件、逐笔结果、真实曲线、处理链和工件入口。
- 同一个组结果超过 20 条时仍能翻页查全，不能只显示“最近20条”的交集。

表格最少显示：

| 类别 | 列 |
| --- | --- |
| 标识 | 组合序号、批次名称/ID、记录数、子 Run ID |
| 签名 | 算法、参数集、安全分类、请求实现、实际实现及已有证据 |
| 密钥建立 | KEM 参数/安全分类、经典组件、TLS Profile、实际协商组 |
| 场景 | 正常或固定故障 |
| 结果 | Run 状态、已受理/拒绝/未知/未发送数量 |
| 已有性能指标 | batch_elapsed_ms、accepted_throughput、sign_compute_ns、verify_compute_ns、tls_phase_observed_ms |
| 追溯 | 错误原因、配置快照、环境/构建标识、打开详情 |

所有指标来自已有完整 RunResult 或现有观测接口。单位在列标题或值旁明确标出；如果将 ns 格式化成 ms，只做单位换算并标记显示单位。

当前 tls_phase_observed_ms 继续表示已有 TLS 阶段观测，不能重命名为 KEM 计算耗时或纯网络传输耗时。

### 10.2 对比条件与归因

不同签名或 KEM 正是本次要比较的变量，不能继续要求它们完全相同才展示对比。

每个对比集合同时展示三类信息：

1. 工作负载与控制条件：dataset_digest、generator_version、记录数、packet_size、threads、concurrency、连接策略、超时、timing_policy、environment_digest。
2. 主动改变的配置：签名三元组、密钥建立绑定、场景。
3. 证据差异：完整 TLS Profile 快照、所有 build_ids、构建/来源摘要、实际实现与握手观测。

比较规则：

- 不同 Dataset 内容分组展示，不把不同批次规模的结果合并成一个平均值。
- 工作负载与控制条件一致、只有签名配置变化，可标记为“签名配置对照”。
- 只有密钥建立绑定变化，可标记为“TLS 密钥建立配置对照”；同时检查其他 TLS 策略是否改变。
- 除 group、绑定 ID、对应端点引用等必然随选择变化的字段外，若证书、cipher、协议、验证策略、会话策略等也改变，要列出差异，不能归因于单个 KEM 算法。
- 签名与密钥建立同时变化，标记“组合变化”，展示结果但不自动断言提升来自单一算法。
- native build_id 随所选签名实现变化时保留证据，不能仅凭 build_ids 不完全相同就隐藏整组对照。
- 实际环境变化、同一个绑定的来源/构建意外漂移、计时口径变化，明确提示控制条件不同。
- 固定故障场景与正常场景分开分析；不能用大量拒绝产生的短耗时宣布性能更好。
- result=null、计时缺失、UNKNOWN 都显示“未完成/未采集/待确认”及原因；不能填 0 或映射为成功。
- 仅展示原始实测值即可满足本次要求。若计算相对倍数，分母必须来自有效完整结果且大于 0，控制条件不一致时不计算自动性能结论。
- 不把整组排队时间纳入某个子 Run 的密码/业务耗时。

### 10.3 前端请求生命周期

沿用 store 中已有的 AbortController、请求作用域、晚到响应防护和分页隔离机制，扩展为 Group/Case 语义。

必须做到：

- 新请求只有一次 createExperiment，不在浏览器 for/await 调用 createRun。
- 不调用旧 startSelectedRun 来循环组合，因为它会重置单 Run 作用域。
- URL 使用 experiment_id；打开子 Run 可附 run_id，但要校验它属于当前组和当前用户。
- 旧仅含 run_id 的链接继续可用。
- 恢复已提交组时只 GET，不触发自动 preview/create POST。
- 设置更改后原 preview_hash 失效；重新预览才可提交。
- 正在提交的请求禁用重复点击；不要用“当前某个 Run 正在运行”来取消整个组剩余任务。
- 用户可以准备下一组设置；后端已保存的组快照不随表单变化。
- 离开页面只取消 HTTP 读取与定时器，不发送组取消请求。
- “取消实验组”与“取消当前子 Run”明确区分。主结果区提供前者，子 Run 详情保留后者。
- 预览、设置提交、批次列表、组轮询和子 Run 详情使用互不污染的 loading/error 状态。
- “开始对比实验”不可用时，在按钮旁显示具体原因，不只用灰色按钮表达。

## 11. 可直接执行的任务分解

以下任务共同构成一个完整交付。单 Agent 按顺序执行；可并行部分见第 12 节。

### T00 仓库确认与基线记录

输入：本 Plan、用户仓库、当前工作区。

操作：

1. 确认实际 Git 根，读取适用 AGENTS.md。
2. 记录 git status --short、HEAD、与已核查基线的相关文件差异。
3. 读取现有 .plan/repo-map.json、justfile、运行/迁移配置说明；不要在未知目录重建项目。
4. 阅读第 2 节相关代码，以及 tests/ui/pqc、tests/business/pqc、tests/runs 的现有门禁。
5. 在已绑定环境通过只读入口确认数据库迁移历史和实验服务状态。
6. 创建本任务的工作分支/隔离环境，仅在当前会话已授权范围内操作；不覆盖用户未提交修改。
7. 在交接文件写明本次工作包名称和当前代码映射。无需为了这份增量任务重编号 P01—P10 或修改旧导航器算法。

输出：基线记录、受影响文件清单、实际执行环境和可用命令。缺少真实依赖时记录具体阻塞，仍可先完成不依赖运行环境的代码和静态工作。

### T01 统一契约与纯数据结构

主 Agent 独占修改：

- contracts/v1/experiment-fragments.json（新增）；
- tools/contracts/assemble_schema.py、generate_types.py、define_common.py，以及确需调整的验证/边界生成代码；
- contracts/v1/examples/ 中的新实例；
- contracts/v1/README.md、INTERFACES.md、control-api-map.json；
- 正常生成的 schema、types、field-map、boundary、lock；
- .plan/changes/experiment-settings-01.json。

操作：实现第 7.2、8 节，先冻结请求/响应字段、错误码、phase 与组状态定义，再允许其他 Agent 编写接口消费者。

验收：新正反例可验证；旧字节向量不变；旧 Dataset/RunResult 可读；双别名冲突仍被拒绝；生成产物 --check 一致。

### T02 模型与迁移

主 Agent 独占修改：

- app/business/pqc/domain/models.py；
- app/business/pqc/models.py；
- app/business/pqc/business/migrations/ 下一增量；
- app/business/pqc/business/migration_support.py；
- 对应隔离迁移测试/夹具。

操作：落地第 7.1、7.3 节；确认所有唯一约束和关系；以旧库升级验证新增列和表。

验收：旧数据/摘要不变；既有 Run/Acceptance 仍可查询；并发幂等键不能创建重复资源；新迁移确实被 staging 使用。

### T03 批次管理与自动固化

允许修改：

- app/business/pqc/domain/service.py；
- app/business/pqc/business/control.py；
- app/business/pqc/business/repository.py 中新的删除状态检查及共享创建 helper；
- tests/business/pqc/ 中相关测试。

操作：

1. 提取确定性付款纯生成函数。
2. 增加自动 seed 的多批次创建。
3. 完成列表、summary、删除接口。
4. 处理旧 DRAFT 自动固化与旧 API 兼容。
5. 为新 Run/Group 创建入口检查 deleted_at。
6. 按第 4.4 节的互斥活动引用规则实现 active_reference_count；不能把所有 READY Case 都视作活动，也不重复统计 Case 与其关联 Run。
7. 实现创建和删除共享锁顺序及有界重试。

验收：第 13 节 G02/G03 全部通过，原批次复用/幂等受理门禁保留。

### T04 能力目录、安全分类与矩阵预览

建议新增：

- app/business/pqc/experiments/__init__.py；
- app/business/pqc/experiments/catalog.py；
- app/business/pqc/experiments/matrix.py；
- app/business/pqc/experiments/schemas.py；
- profiles/algorithms/parameter-metadata.json；
- profiles/algorithms/security-sources.json；
- profiles/tls/key-establishment-bindings.json。

操作：

1. 复用 capabilities 和 profile 验证。
2. 实现带来源的安全分类关联。
3. 返回当前实例真实可选签名与密钥建立项。
4. 将矩阵展开实现为独立、确定性的纯逻辑。
5. 预览层附加所有权、批次、能力和限额校验。
6. 生成 catalog_revision 和 preview_hash。
7. 不改 native adapter，不重新构建未要求的新参数。

验收：集合去重、排序、计数、非法组合、失效选择、来源分类和 TLS 映射均有正反例；可用性不能由浏览器自报。

### T05 实验组服务与 worker

建议新增：

- app/business/pqc/experiments/repository.py；
- app/business/pqc/experiments/service.py；
- app/business/pqc/experiments/control.py；
- app/business/pqc/experiments/projection.py。

需要修改：

- app/business/pqc/orchestration/service.py；
- app/business/pqc/orchestration/repository.py；
- app/business/pqc/orchestration/runtime_files.py 或新增职责明确的输入投影模块；
- app/business/pqc/business/repository.py 的共享事务内创建 helper；
- worker/pqc/engine.py；
- tests/runs/ 的相关回归；
- 新 tests/experiments/。

操作：逐条实现第 9 节；保持现有 SingleWorkerLease 与执行链。组提交只持久化 Case，运行时再逐个物化。

验收：同 key 重试、原子建组、相同 Run UUID 恢复、输入 READY 门控、组取消、单例 worker、失败继续和不确定结果暂停都有可运行证据。

### T06 入口、权限、停止流程与资源注册

主 Agent 负责整合：

- app/business/pqc/entrypoint.py、module.py 中实际需要挂载新路由的位置；
- app/business/pqc/init_data.py；
- deploy/phase1/lifecycle.py 及实际调用该停止/状态逻辑的文件；
- 已有部署来源/资源清单生成入口；
- 相关权限/运行环境夹具。

操作：

1. 在现有控制平面挂载新路由，不挂到银行 raw API。
2. 更新 API_ROUTES；新增属于基础批次控制的路由同时更新 P06_ROUTE_KEYS 的“已知部分挂载”集合。
3. 通过既有 ensure_role 让 R_PQC_OPERATOR 获得明确的新 API 权限，保持 data_scope=self。
4. 对所有 Group/Case/批次读写校验 authenticated owner；不能仅隐藏前端按钮。
5. 修改安全停止流程，使没有物化 Run 的 PLANNED 组也会被取消并闭合。
6. 若部署/离线包通过显式清单收集源码，将新 experiments 模块、元数据、迁移和前端资源纳入正常生成流程。
7. 对 deploy/phase1/source-files.json 等派生清单重新生成真实摘要，不手工伪填哈希。
8. 遵守实际执行会话对迁移、权限 seed、服务操作的授权；必要时在代码与可审查变更完成后请求具体操作确认。

验收：普通实验操作员可完整使用新增功能；其他用户不可跨 owner 读取/取消/删除；stop 后无 PLANNED 组残留为可继续执行；新部署能够加载新模块。

### T07 统一前端设置与批次管理

允许修改：

- web/src/service/pqc/api.ts；
- web/src/service/pqc/types.ts、view-types.ts、store.ts；
- web/src/views/pqc/payment/workbench.vue；
- web/src/views/pqc/payment/modules/workbench-panel.vue；
- 上述 modules/ 下新增 dataset-manager.vue、signature-selector.vue、key-establishment-selector.vue、experiment-preview.vue，或职责等价的少量组件。

操作：实现第 3 节和第 10.3 节。保留现有 Vue3/TypeScript/Naive UI 风格，不新增前端框架或大幅重做整站。

验收：

- 普通路径看不到 seed 输入、冻结按钮或签名/TLS 单选下拉；
- 一次创建多个数量档位批次；
- 勾选集合与预览分离；
- 确切列出选中的签名叶子、KEM/TLS 绑定、场景和组合数；
- 提交整组一次，刷新可恢复；
- 旧 run_id 深链接可打开；
- 迟到响应、分页切换和离页清理不污染状态。

### T08 实验组结果和完整对照

允许修改：

- web/src/views/pqc/dashboard/modules/comparison-panel.vue；
- web/src/views/pqc/dashboard/modules/cockpit-panel.vue；
- web/src/views/pqc/dashboard/cockpit.vue；
- 视需要新增 experiment-results.vue；
- web/src/service/pqc/store.ts 和必要纯投影 helper；
- 相关 UI 单测。

操作：实现第 10 节；通过实验组专用 API 读取所有 Case/RunResult；消除两处“只比较最近两轮”的限制；按实际变化维度说明可比条件。

验收：16 组合完整展示；超过20组合可翻页查全；每行数据绑定正确；未知、取消、失败和未采集不伪成功；查看子 Run 不篡改新实验设置。

### T09 现有门禁迁移与新集成验收

修改现有测试，不得把不再符合产品流程的断言简单删除而没有替代覆盖：

- tests/ui/pqc/browser/driver.mjs：改 createDataset 辅助流程，移除普通 UI 填 seed/freeze 步骤，改复选交互。
- tests/ui/pqc/gates.py：更新 Group/Case/Run ID 集合和真实结果断言。
- tests/ui/pqc/unit/store-projection.test.ts：迁移单 Run 假设，保留所有竞态保护。
- tests/ui/pqc/unit/panel-display.test.ts、api-boundary.test.ts：覆盖新字段和显示。
- 既有 G03 “KEM 不能作为业务签名”断言保留，并新增独立的 TLS KEM 区。
- 原 G05 两轮比较改为至少一个多组合组的对照，保留工作负载/环境差异保护。
- deploy/phase1/browser_driver.mjs 以及生产包烟测若复制了旧 UI 选择逻辑，同步更新。
- 新增 tests/experiments/Justfile、单测/数据库集成用例和证据输出入口。

验收标准见第 13 节，不以页面截图或源码存在替代真实执行。

### T10 文档与交接

更新以下实际受影响文档：

- docs/phase1/USAGE.md；
- docs/phase1/DEMO_SCRIPT.md；
- docs/phase1/FAQ.md；
- docs/phase1/SUPPORT_MATRIX.md；
- docs/phase1/KNOWN_LIMITS.md；
- worker/pqc/README.md；
- 相关 API/契约说明。

正常操作说明改为：

“新增或勾选批次 → 勾选签名和密钥建立参数 → 勾选场景 → 预览组合 → 开始对比实验 → 查看完整组结果”。

说明自动业务 seed、自动固化、删除保留历史、每组合独立 Run、当前真实 KEM 支持范围、组取消与恢复。不再要求手动输入 42 或点冻结。

交接文件建议保存为 .plan/handoffs/experiment-settings-01.md，包含当前 HEAD、代码差异、真实测试命令与退出码、使用的实际能力、迁移情况、证据位置、未通过项和后续范围。

## 12. 依赖与并行执行

默认顺序：

~~~text
T00 → T01 → T02 → T03 → T04 → T05 → T06 → T07 → T08 → T09 → T10
~~~

可选并行仅用于节省开发时间：

| 时点 | 可并行内容 | 必须遵守的隔离 |
| --- | --- | --- |
| T01/T02 契约和模型完成后 | 批次领域/API；能力目录/矩阵纯逻辑；前端组件骨架 | 不并改模型、生成类型、入口和权限种子 |
| 后端 API 语义已冻结后 | worker/组服务；前端设置/结果组件 | 前端夹具以冻结 DTO 为准，不能自创返回结构 |
| 集成完成后 | 只读代码审查；文档更新 | 正式密码/TLS 测量只允许一组，不并跑编译/压测 |

推荐文件归属：

- 主 Agent：契约、模型、迁移、事务 helper、worker、入口、权限、部署/停止联动、最终集成。
- 写代码 Agent A：批次专属领域逻辑与独立测试，具体到文件/函数边界。
- 写代码 Agent B：前端组件、API/store 改造与 UI 测试。
- 只读审查 Agent：审查组合完整性、幂等、删除历史、取消恢复和结果真实性，不提交共享文件。

Agent A 对 business/repository.py 的修改由主 Agent 合并，避免与 T05 的共享事务 helper 同时编辑。若不能可靠隔离，改为串行，不降低验收标准。

若在原 Plan Pack 的执行约定下使用子 Agent，遵循其 C07 对模型标识和文件归属的要求；宿主不能提供指定模型/隔离能力时，记录限制并由主 Agent 串行完成。不要把某个模型调用成功当作功能完成证据。

## 13. 必须通过的验收矩阵

G01—G10 是本次工作包自己的门禁分组，不表示仓库已有同名测试，也不替代既有 P01—P10 的历史证据。实现新 tests/experiments/ 入口后运行，并自动输出本次证据。

### G01 契约和兼容

| 用例 | 预期 |
| --- | --- |
| 旧 Dataset/RunConfig/RunResult 正例 | 继续通过并可读取历史数据 |
| 新扩展 DTO 正反例 | 版本、必填字段、类型和未知字段校验正确 |
| camelCase 与 snake_case 同时提供同一字段 | 边界拒绝冲突 |
| 原 B05/中文/ASCII 签名负载向量 | 字节及摘要不变 |
| 生成文件和 contract.lock | 与正常生成工具 --check 一致 |

### G02 自动 seed、自动固化和创建幂等

| 用例 | 预期 |
| --- | --- |
| 新建 counts=[1,100,1000] | 恰好3个 FROZEN 批次，条数分别准确；无手工冻结请求 |
| 普通创建请求额外传 seed | 拒绝未知字段 |
| 注入随机源依次返回0和2^32−1 | 两个边界均正确持久化，未溢出/截断 |
| 同 key 顺序/并发重试 | 相同 Dataset ID 和内容，不额外生成 |
| 同 key 修改 counts/name_prefix | IDEMPOTENCY_CONFLICT |
| 生成中途注入失败 | 无半批次、无部分创建请求结果 |
| 冻结旧合法 DRAFT | 不需要手点冻结，内容与预览一致 |
| 批次创建/浏览完成但未点击开始 | 没有 Run、Case 执行或付款发送 |

原有独立环境能力自检不被计入 Case 的实验执行，也不能用作本次真实付款门禁的替代证据。

### G03 复用、删除和所有权

| 用例 | 预期 |
| --- | --- |
| 同 Dataset 执行多个组合 | 同 dataset_id/digest，不同 Run UUID，独立 Acceptance |
| 同 payment_id 在不同 Run 被正常受理 | 不与历史受理冲突 |
| 无活动引用的批次删除 | 列表移除；旧组/Run/逐笔和工件可读 |
| 有 PLANNED Case、活动 Run 或待恢复项时删除 | DATASET_IN_USE |
| 删除和创建实验组并发 | 删除成功后不能新建；先有活动引用则删除失败 |
| 同 owner 重复删除 | 幂等成功 |
| 用户 B 访问/删除/取消用户 A 的资源 | 拒绝，且不泄露存在性 |
| 终态 Run 在租约清理前，批次已删后触发恢复 | 历史读取与恢复不失败、不重发 |

### G04 选择与组合展开

| 用例 | 预期 |
| --- | --- |
| 2批次×2签名×2密钥建立×2场景 | 正好16个唯一 Case |
| 数组乱序、重复元素 | 规范化后集合/顺序/hash稳定，不重复执行 |
| 空批次/签名/K/场景集合 | 无可提交预览，不创建任务 |
| KEM 三元组传入 signatures | 拒绝类型不匹配 |
| 未注册参数、不可用 CPU/构建、自报 group/路径 | 拒绝，不 fallback |
| 勾选安全分类过滤后选定叶子 | 只按最终 S/K 展开，强度不再乘一次 |
| 新增两种记录数后选两个 Dataset | B=2，不再额外乘记录数档位 |
| 上限内200 Case及超限201 Case | 前者可预览，后者明确拒绝，不截断 |
| W=100000 与超出界限 | 边界准确，不能整数溢出 |
| DEMO_MODE=false 选择固定故障 | 明确拒绝 |
| TLS KEM 绑定与实际 profile/group 不符 | 不能通过预检/结果校验 |

可以使用测试能力目录构造上限和不可用情况；这些单测不能作为真实算法已接入的证明。

### G05 预览、建组和请求幂等

| 用例 | 预期 |
| --- | --- |
| 预览后批次内容/可用性/绑定改变 | PREVIEW_STALE 或具体能力错误，无半组 |
| 预览非法选项后提交 | 整组不创建，不偷偷执行有效子集 |
| 相同 key 重复/并发创建 | 唯一 Group，Case/预定 Run UUID 完全一致 |
| 提交成功但响应丢失后重试 | 返回原组，不再签名/发送第二组 |
| 多 Case 建组事务中断 | 全部回滚，worker无半组可领取 |
| 新 key 再次提交相同选择 | 新 Group 和新 Run UUID，复用原 Dataset |
| 已成功建组后能力变化，再重试同 key | 返回原组，不新建或替换任务 |

### G06 物化与崩溃恢复

逐一注入第 9.4 节八个窗口，校验：

- planned_run_id 保持不变；
- Group/Case/Run/Acceptance 数量与关系准确；
- 输入未 READY 前没有 native keygen、签名或 TLS 请求；
- config.json 与 experiment.json 的规范化内容等于数据库快照；
- 完整文件复用、缺失投影补齐、冲突文件保留并阻塞；
- 已开始 Run 的未知结果不自动重发；
- 恢复不产生第二份银行受理；
- 两个 worker 进程不能同时执行两个 Run。

### G07 取消、失败和停止流程

| 用例 | 预期 |
| --- | --- |
| 全组尚 PLANNED 时取消 | 全部 Case 终态取消，0个实际 Run |
| 中间一个 Run 执行时取消 | 已受理保留；当前 Run 按实际结果闭合；后续不开始 |
| 取消与物化并发 | 不出现取消成功后新启动的漏网 Case |
| 单个已物化子 Run 取消 | 其他 Case 继续；全部结束后有部分取消则 PARTIAL_CANCELLED，不提前终结组 |
| 单个 Run 明确失败 | 保留失败，后续 Case继续，组最终为 PARTIAL_FAILED/FAILED |
| 某个 Run RECOVERY_REQUIRED | 组显示待恢复，后续 Case暂停 |
| 待恢复/BLOCKED 组执行“取消剩余组合” | 未执行 Run 可不依赖 READY 完成非执行闭合；组最终 CANCELLED，异常证据保留且批次可逻辑删除 |
| 取消事务在提交前/后分别中断 | Group 取消标记与 Run 取消事件一起提交或一起回滚，不遗漏当前 Run |
| 对已完成组再发取消 | 返回原终态 |
| 正常 stop 时只有 PLANNED Group | 组被取消，不在 restart 后自动继续 |
| 浏览器关闭 | 后端组继续；重新打开只读恢复 |
| --once 只有 PLANNED Case | 物化并执行一个 Run 后退出，剩余 Case 保留 |

### G08 前端交互与读取隔离

- seed 输入和手工冻结按钮从普通用户流程消失。
- 签名、参数、安全分类和密钥建立候选支持复选语义。
- 看批次明细不改变 selectedDatasetIds；看子 Run 不改变新实验设置。
- 提交只调用一次 createExperiment，重复点击不多建组。
- experiment_id 刷新恢复只发读取请求。
- 批次跨页勾选、Case 分页和逐笔分页互不影响。
- 能力失效项不静默丢弃；按钮显示禁用原因。
- 保留晚到响应、旧请求作用域、重复事件和离页清理回归。
- 原 run_id 深链接与历史结果工件仍可用。
- 新 API 权限以真实 R_PQC_OPERATOR 验证，不只用超级用户。

### G09 完整结果与归因

- 16 Case 全部有结果行，Run ID 与配置一一对应。
- 36 Case 的分页夹具能访问所有行，证明不受最近20轮/前2轮限制。
- 不同批次摘要分组；不同 S/K/F 变化展示准确。
- 相同数据、仅 K 变化时可展示密钥建立配置对照，而非一律“不可比”。
- S/K 同时变化时不产生单算法归因。
- null、UNKNOWN、FAILED、提前 CANCELLED 都不变为零耗时/成功。
- 现有 TLS 时间字段不被解释为 KEM 计算。
- 组级计数是互斥分区，总和与 Case 数相符；验签拒绝不重复计入完成与失败。
- 新增公开结果/验收日志和可导出的工件没有私钥、认证令牌或共享秘密；既有受保护运行目录中的私密材料继续按原规则管理。

### G10 真实端到端验收

在现有已绑定 Linux/WSL 测试实例执行，使用真实可用的 ECDSA、ML-DSA-65，以及两个现有 TLS Profile。

基本必测：

1. 用 UI 创建 counts=[1,100]，获得两个自动固化批次。
2. 勾选 ECDSA、ML-DSA-65。
3. 勾选经典 X25519、混合 X25519MLKEM768。
4. 只勾选 normal，预览并创建一组。
5. 预期 2×2×2×1=8 个真实 Run，合计 (1+100)×2×2=404 条模拟受理记录。
6. 每个 Run 的签名配置、Dataset 摘要、TLS Profile 与实际握手组逐一匹配，全部有完整结果。
7. 正常环境下应全部受理；任何失误按真实结果失败处理，不用 fixture 替代该门禁。
8. 同样复用这两个 Dataset 再建一组，Dataset ID/digest 不变，Group/Run UUID 全新。
9. 过程中验证页面刷新不会新增 Group/Case/Run。

DEMO_MODE 可用的隔离演示测试还必须验证：

- 同时勾选 normal 和 first-amount-plus-one，共16个 Run。
- 每个固定故障 Run 只让规定的第一笔传输副本变更，原 Dataset 摘要不变。
- 正常 Run 共8个；固定故障 Run 共8个，每个拒绝1笔。
- 总记录数808，其中预期验签拒绝8笔、受理800笔，且没有 UNKNOWN/意外未发送。
- 1笔批次的故障 Run 受理数为0，这是正确的拒绝结果，不能伪造吞吐或把拒绝当失败计时样本。

若目标环境缺少必需真实依赖，G10 标记 BLOCKED 并给出依赖/构建/端点原因；不得用测试能力目录、模拟握手或截图替代成功证据。

## 14. 检查入口与完成定义

### 14.1 命令规则

使用仓库 just/uv/pnpm 的既有入口。先看实际 Justfile，保持已绑定 Linux/WSL 路径映射。不要在浏览器或本次写 Plan 的环境冒充完成代码验证。

现有入口示例：

~~~sh
git status --short
git rev-parse HEAD
just --list
just dbhistory

just fmt
just check

just --justfile tests/business/pqc/Justfile all
just --justfile tests/ui/pqc/Justfile unit
just --justfile tests/ui/pqc/Justfile typecheck
just --justfile tests/ui/pqc/Justfile build
~~~

迁移生成/应用用现有 just makemigrations、just migrate，先检查 SQL；不要在需要先检查的场景直接运行会连带应用的 just mm。

为本次任务新增的 tests/experiments/Justfile 至少提供以下目标。它们是待实现接口，不能在尚未添加时声称已经存在：

~~~sh
just --justfile tests/experiments/Justfile contracts
just --justfile tests/experiments/Justfile unit
just --justfile tests/experiments/Justfile integration
just --justfile tests/experiments/Justfile e2e
just --justfile tests/experiments/Justfile all
~~~

- contracts：运行现有 assemble_schema/generate_types/freeze 的检查和新增 DTO 边界测试。
- unit：矩阵、分类、组状态、纯投影、前端语义的必要测试。
- integration：真实测试数据库迁移、事务、所有权、物化/取消/恢复。
- e2e：G10 真实 C/TLS/银行受理和新的网页流程。
- all：按依赖顺序执行上述目标，任一失败即返回非零；全部结束后生成证据。

新 Justfile 内 Python 命令使用 uv run，并调用当前仓库所用的绑定运行包装器。不能临时改用不一致的系统 Python 或绕过真实 TLS。

在单个目标已足以定位和验证某项修复后，不因“多测更好”反复重跑整套性能实验。最终按仓库规定执行 just check 和本次必需集成门禁；已有 P06/P07/P08/P10 的受影响运行/停止/浏览器门禁应选取明确映射的回归，不手写历史 PASS。

### 14.2 交付物

1. 上述所有必要源码、契约、数据库迁移、界面和文档修改。
2. 本任务的变更清单与迁移说明。
3. 自动生成的验收证据，建议路径 .plan/evidence/experiment-settings-01.json。
4. 证据包含 tested_head、相关源码摘要、每个 gate 的实际命令/退出码/断言数、运行环境、实际算法/TLS 配置、Group/Run 关联，以及经脱敏的日志/结果引用。
5. .plan/handoffs/experiment-settings-01.md。
6. 对失效的旧阶段证据如实显示 STALE，不因本次部分回归通过而宣布整套 P01—P10 全部重新验收通过。

### 14.3 完成检查表

- [ ] 普通新建批次不接收用户 seed。
- [ ] 新批次自动 FROZEN，旧 DRAFT 自动固化兼容完成。
- [ ] 批次可新增、查看、多选复用和删除。
- [ ] 删除不破坏历史，不允许删除活动 Case 依赖。
- [ ] 两块旧设置已合并。
- [ ] 签名、KEM/TLS 绑定和安全分类有真实来源且支持复选。
- [ ] 当前实际可用与未接入参数区分准确。
- [ ] B×S×K×F 全部组合精确生成，无重复、无遗漏、无静默跳过。
- [ ] 整组预览、提交、幂等和持久化实现。
- [ ] 单 worker 逐个物化，输入 READY 前不执行密码/TLS。
- [ ] 取消、停止、重启和崩溃恢复覆盖未物化 Case。
- [ ] 所有组合结果可查看，超过20条不丢失。
- [ ] 真实配置、单位、缺失值和比较归因正确。
- [ ] 新旧 API、权限和迁移验证通过。
- [ ] 旧 UI 门禁已按新流程更新且关键断言保留。
- [ ] G10 真实链路通过，或明确列为阻塞而不宣称全部完成。
- [ ] 文档和实际产品操作一致，交接和证据已保存。

## 15. 后续接入更多参数时的边界说明

本节用于防止把“显示一个参数名”误当成算法/TLS 集成。本节不是当前六项功能的额外交付要求。

如果后续要求 ML-DSA-44/87 或 ML-KEM-512/1024 实际可执行，必须另立明确接入任务，至少核查：

| 层次 | 已发现的相关位置 | 必须完成的工作 |
| --- | --- | --- |
| liboqs 构建 | scripts/bootstrap/crypto/build.sh | 当前 OQS_MINIMAL_BUILD 只含 SIG_ml_dsa_65 与 KEM_ml_kem_768；扩参数需真实重建与构建证据 |
| provider 准备 | scripts/bootstrap/crypto/prepare_provider.py | 检查锁定方法名、可用性与 provider 路径 |
| 签名适配 | native/baseline/liboqs/adapter.c；native/core/registry.c；registrations | 函数分派、长度、descriptor、参数/实现与 key metadata 匹配 |
| KEM 适配 | native/kem/adapter.c；main.c；registrations | 当前不仅 adapter 固定768，main还有固定承诺前缀与2400/1184/1152相关格式常数 |
| TLS 契约 | contracts/v1/capability-fragments.json；tools/contracts/define_common.py | Profile ID/actual_group 等枚举和验证约束 |
| TLS 网关 | profiles/tls/gateway.py；profiles.json；Nginx模板及部署入口 | 组、端点、证书策略、绑定与真实握手证据 |
| 运行材料 | 原生/TLS构建、资源清单、离线包、哈希/来源记录 | 同步真实产物并保留许可证与版本追溯 |
| 端到端 | tests/native、tests/tls、tests/runs、tests/ui | 每个宣称可用的新参数都应真实执行并验证实际协商结果 |

不能从独立 ML-KEM roundtrip 成功推断 TLS 支持同参数，也不能从 OpenSSL 某版本的理论功能推断当前裁剪构建/网关已启用该组。加入新等级后，本文的安全分类和有效叶子选择机制应能够读取它们；扩展不应要求再次重写组合算法。

## 16. 代码与标准来源

以下仓库链接固定到已核查 commit，便于新 Agent 对照。实际执行仍以当前工作区代码为准。

- [R1 工作台设置](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/web/src/views/pqc/payment/modules/workbench-panel.vue)
- [R2 前端状态与运行历史](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/web/src/service/pqc/store.ts)
- [R3 Dataset 和 Run 模型](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/app/business/pqc/domain/models.py)
- [R4 原生签名注册](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/native/baseline/registrations.json)，[Aigis 注册](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/native/external/pqmagic-aigis-sig/registrations.json)，[KEM 注册](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/native/kem/registrations.json)
- [R5 TLS Profiles](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/profiles/tls/profiles.json)
- [R6 单 Run 创建与预检](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/app/business/pqc/orchestration/service.py)
- [R7 worker 和恢复](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/worker/pqc/engine.py)
- [R8 两轮结果对比](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/web/src/views/pqc/dashboard/modules/comparison-panel.vue)
- [R9 能力契约](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/contracts/v1/capability-fragments.json)
- [R10 批次生成与固化](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/app/business/pqc/domain/service.py)
- [R11 业务持久化](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/app/business/pqc/business/repository.py)
- [R12 迁移 staging](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/app/business/pqc/business/migration_support.py)
- [R13 最小构建配置](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/scripts/bootstrap/crypto/build.sh)
- [R14 当前使用说明与能力边界](https://github.com/xurq5953/NGCC-PQC-TLS/blob/bef6beb84f1ef80be90e7445fc2083fb9206e3b6/docs/phase1/USAGE.md)
- [S1 NIST FIPS 204](https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.204.pdf)，§4，Table 1，ML-DSA 参数和安全分类。
- [S2 NIST FIPS 203](https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.203.pdf)，§3.2、§8，ML-KEM 参数和安全分类。



