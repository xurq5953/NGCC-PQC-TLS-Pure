# NGCC top-10 历史集成结果

> 当前结果以 [全量 75 项 Reference C 清单](reports/full-reference-inventory.md) 和
> `registry.json` 为准。旧 BIKE 优化实现已按最新要求禁用，本文的 7 组合验证仅属历史记录。
> 当前共 22 项正常原语功能通过、21 项 TLS 注册候选；全量来源还包含单独分类的 9 个密钥交换协议。
> 下表中两个 Aigis 的历史排除结论已撤销：现适配官方原始 Reference C / SHA3，缺陷仅记录，不修复算法核心。

从[官方目录](https://www.niccs.org.cn/niccs/Round1Additional/pc/list.html)按各分类展示顺序下载签名与 KEM 各 10 个原始 ZIP，使用 `registry.json` 锁定 URL、完整 SHA-256、顺序、精确参数和状态。下载包位于 `downloads/`。

本次只接入官方已有的非 ICCS 分支，不修复算法核心，不应用历史 pilot 的 Aigis 修复补丁。通过表示下表所列参数和实现通过功能验收，不表示其他参数集或算法安全性评估通过。

## 当前实验口径：仅研究 TLS

2026-10-22 按最新需求取消业务消息签名。当前页面的“签名算法”直接选择 TLS
服务器身份认证签名，与 KEM 独立选择；不再提供第三个身份认证菜单。
新建实验使用 `bench-2` / `tls-curl-v1`，组合为 TLS 签名 × KEM × 网络。
执行端不生成业务签名密钥，不签名消息；接收端只核对消息身份和内容并确认，
不调用业务验签适配器。新样本、统计与 CSV 不再包含业务签名/验签时间或签名长度。
旧 `bench-1` 记录保留原始数据，并在页面标明旧测量口径；复用时只继承 TLS 和数据设置。

验证：前端 77 项、后端 37 项检查通过。真实页面运行 BiT TLS 签名 + BIKE-MLThre KEM，
100 条模拟消息全部确认；ML-DSA TLS 签名 + X25519MLKEM768 的隔离网络实验也确认
100 条。页面菜单请求 87 ms、提交 547 ms（本次实测）。见
[TLS 页面验证](reports/tls-only-ui-regression.json)、[NIST 验证](reports/tls-only-nist-regression.json)
和[当前菜单截图](reports/tls-only-menu-desktop.png)。

以下全链路与业务签名 runner 记录是此前集成阶段的历史验收，不代表新实验仍执行业务签名。

| 官方序号 | 签名算法 | 结果 | KEM 算法 | 结果 |
| --- | --- | --- | --- | --- |
| 1 | Aigis-Sig+ | 排除：官方实现缺陷 | Aigis-Enc+ | 排除：官方实现缺陷 |
| 2 | BiT | 接入：128 / SHAKE / Reference | Amoeba | 排除：仅 ICCS 路径 |
| 3 | CEDRUS+C | 排除：仅 ICCS 路径 | BAG-Loong | 排除：仅 ICCS 路径 |
| 4 | CEDRUSɑ | 排除：仅 ICCS 路径 | BAG-Piglet | 排除：仅 ICCS 路径 |
| 5 | Chinith | 排除：仅 ICCS 路径 | BIKE-MLThre | 接入：128 / SHA3 / Optimized |
| 6 | COMPASS-SIG | 接入：128 / SHAKE / Reference | BRA | 排除：仅 ICCS 路径 |
| 7 | CS | 排除：仅 ICCS 路径 | BRQC | 排除：仅 ICCS 路径 |
| 8 | DARTS | 接入：128 / FIPS202 / Reference | BW-KEM | 排除：仅 ICCS 路径 |
| 9 | DOVE | 排除：仅 ICCS 路径 | CheetahKEM | 排除：仅 ICCS 路径 |
| 10 | Facto-DSA | 排除：仅 ICCS 路径 | C-Multi-UR-AG | 排除：仅 ICCS 路径 |

具体调用链、文件位置和排除证据见 [registry.json](registry.json)、[签名审查](adapters/signatures/README.md)、[KEM 1–5 审查](adapters/kem_first/README.md)及 [KEM 6–10 审查](adapters/kem_second/README.md)。包内含有 SHA3/XKCP 文件并不代表算法运行时具有非 ICCS 路径。

实现包含统一 C 字节 ABI、独立算法模块、可复现构建 harness、私有 liboqs/oqs-provider 登记、EVP 接口、证书、TLS 1.3、消息签名 runner 和实验页面。实验使用私有码点及 OID，NGCC 网络配置仅支持本机 `local`。

| 验收层 | 实际结果 | 证据 |
| --- | --- | --- |
| 原语 | 3 个签名各 23 项、KEM 20 项检查通过 | 各 `adapters/*/evidence/` 与 `result.json` |
| EVP | 4 个算法通过；包含 PEM 往返和实际输出长度检查 | [tls-integration.json](reports/tls-integration.json) |
| 消息签名 | 3 个 runner 通过批量签名、篡改拒绝及取消检查 | [native-results.json](reports/native-results.json) |
| TLS | 7 个真实 TLS 1.3 + Nginx/curl 组合通过 | [tls-integration.json](reports/tls-integration.json) 与 `reports/tls-evidence/` |
| 定向回归 | 37 项通过，契约生成物与摘要检查通过 | `.runtime/tools/just ngcc-check` |
| 新增组合全链路 | 7 个组合各 100 条合成消息，700 条全部确认 | [fullchain-results.json](reports/fullchain-results.json) |
| 基线组合恢复 | 原有 4 个组合各 100 条合成消息，400 条全部确认 | 同上，`baseline_restoration` |

7 个 TLS 组合是 ECDSA+BIKE、三个 NGCC 签名各自配合 X25519，以及三个 NGCC 签名各自配合 BIKE。验收检查 CA/主机名、实际协商 group、CertificateVerify 精确码点、叶子公钥身份和应用数据往返，关闭会话复用及 early data。

公开 TLS trace 已去除临时会话秘密；各目录的 `export.json` 分别记录原始日志与脱敏日志的 SHA-256。TLS 报告中的 `trace_sha256` 对应原始日志摘要。

2026-10-22 已增量生成 3 份签名叶子证书并受控重启本地服务。实验入口为
<http://127.0.0.1:19528/login>。本次新增组合与基线恢复共确认 1,100 条合成消息，
均复用现有 worker 和接收端。基线恢复同时验证了 namespace helper 的命令一致性；
NGCC 使用 loopback，不改变已安装 helper。

页面响应回归：内部产物路径/算法 ID 摘要表在 HTTP 输出时转成数组，保留磁盘身份
和资格摘要，修复响应字段名错误。算法菜单只读取登记信息；原生自检、TLS 证书与
运行环境校验移至提交后的 worker 准备阶段。HTTP 请求保留 60 秒超时，运行进度单独轮询。

2026-10-22 页面调整：消息签名、KEM 和 TLS 身份认证独立选择，分类后仅显示算法原名；
业务与 TLS 设置可分别进入。业务页不加载算法和数据列表，数据抽屉打开时才加载列表，
不再随编辑自动发送预览请求。“模拟生成”按钮在首次进入和选用已有数据时均显示，
点击后生成 100 条模拟付款指令。未选择业务数据时可直接使用默认测试消息启动实验。

真实浏览器实测算法名单响应 79 ms、提交 517 ms；一组 BiT 消息签名、BIKE-MLThre KEM、
ECDSA TLS 认证的 100 条模拟付款消息全部确认。观察到算法检查、TLS 检查、密钥准备、
签名、传输和完成阶段，最终进度 100%。没有页面异常或先前的超时/字段名错误。
前端门禁 77 项测试、后端定向回归 36 项通过；见 [ui-regression.json](reports/ui-regression.json)
和[菜单截图](reports/algorithm-menu-desktop.png)。

在 WSL 内执行 `.runtime/tools/just ngcc all` 可从已锁定的官方原包重建并重复原语、EVP、native 和独立 TLS 验收。实验页面的可执行状态另由本地网关与 100 消息全链路资格决定，不能由独立 TLS 报告推断。详见[集成与复现说明](../native/ngcc/README.md)。
