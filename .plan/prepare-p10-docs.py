"""Root-owned fixed documentation preparation; no tests or services."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / ".plan/prep/p10-docs"
assert DESTINATION.resolve().is_relative_to(ROOT.resolve())
DESTINATION.mkdir(parents=True, exist_ok=True)
COMMAND = "./.runtime/tools/just --justfile deploy/phase1/Justfile"
documents = {
    "README.md": f"""# 第一阶段本机演示

项目复用 FastSoyAdmin，提供模拟付款工作台和实验驾驶舱。真实计算路径是 C 签名 → OQS curl → TLS 1.3 → OQS Nginx → 原后台银行路由 → C 验签 → 模拟指令受理。浏览器负责控制与展示，不直接执行付款链路。

在 `Ubuntu-24.04` 的绑定仓库 `/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS` 执行 `{COMMAND} start-demo`，打开 `http://127.0.0.1:19528`。这依赖已准备并校验的本机环境；首次初始化步骤见 OPERATIONS.md。

正式验收结果以 `.plan/evidence/P10.json` 和当前只读路由为准。FIRST_STAGE_ACCEPTANCE.md 列明证据入口，KNOWN_LIMITS.md 说明范围。运行包不包含演示口令、私钥、业务数据库或 Windows 字体字节。
""",
    "OPERATIONS.md": f"""# 本机运行操作

所有命令在已绑定的 WSL 仓库执行：

```bash
{COMMAND} prepare-assets
{COMMAND} provision-main
{COMMAND} provision-clean
{COMMAND} start-demo
{COMMAND} health-check
{COMMAND} status
{COMMAND} stop-demo
{COMMAND} reset-demo --yes-test-data
```

前三条用于显式准备：从已经锁定的本地依赖构建静态前端，分别初始化两份隔离演示库、原迁移与随机账号。普通 start-demo 只校验并启动，不能安装依赖、迁移或删除数据。clean profile 用于正式离线与重置验收；公开 start-demo 选择 main。

浏览器入口为 `http://127.0.0.1:19528`。main 的本地随机凭据在 `/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/tls-payments/application-p10-main/actor.json`，权限为 0600。使用其中的账号通过原登录表单登录。现有用户没有自动获得新增角色。

health-check 首次通过真实控制 API 创建单笔经典与混合 TLS Run，验证实际 C 签名验签、受理、真实握手及产物；以后读取同一已保存结果。stop-demo 先停止页面接入，通过认证接口取消非终态 Run 并等待明确终态，再停止自己的 worker、API 和网关。未知状态或所有权变化会报告 BLOCKED。

reset-demo 必须提供 --yes-test-data，只处理固定 profile 的明确合成 Dataset/Run。它保留源码、证据、依赖缓存、账号及非演示数据。部署管理器持有全生命周期锁，记录 PID、启动时间、进程组、命令摘要和命名空间；不要删锁或进程记录代替恢复审查。

后台为 20999，静态界面为 19528，两种真实 TLS 为 20443/21443。原基线 16379、19999、19527、18443、19443 的监听进程在验收中核对保持不变。
""",
    "DEMO_SCRIPT.md": """# 固定演示流程

通过原登录表单进入“模拟付款实验”。在工作台生成并冻结 100 笔合成指令，选择 ECDSA / P-256 / openssl-auto 和 tls-classical-v1，启用明确的首笔金额加一演示故障。原 Dataset 保持冻结，签名后输送载荷被篡改；真实结果应为 99 笔受理、1 笔验签拒绝。

重新生成并冻结 1000 笔。在同一 Dataset 上执行经典基线，再新建 ML-DSA / 65 / liboqs-auto + tls-hybrid-v1 Run。两 Run 的 dataset_digest 相同，run_id、key_id 和实际公钥摘要分别不同；正常结果各为 1000 笔受理。固定每包 100 笔，因此对应 10+10 个实际传输 Attempt。

进入驾驶舱，核对已受理、验签拒绝、未发送、未知、待处理五类计数及 RunResult。展开技术详情，读取实际 TLS group、证书事实和精确 Run/packet/request 绑定。对比两份历史结果，保留组合差异说明，不能将差异直接解释为某算法性能优劣。

退出后通过原表单再次登录，打开相同两份历史 Run；重复 GET 不创建 Run、不重新签名和发送。正式 G03/G04 核对结果、Acceptance 与 Attempt 指纹保持不变，复用同一真实演示，避免重复计算。重复 POST 的幂等与冲突另由当前 P09 验证。

所有金额和实体均为合成载荷。“指令已受理”不表示到账；混合密钥建立使用经典 ECDSA 证书认证，不能称为纯后量子 TLS。
""",
    "OFFLINE_AND_PROVENANCE.md": """# 离线范围与来源

本机环境绑定 Windows 工作区与 Ubuntu-24.04 WSL。交付包含不同的构建源码清单和已准备运行物料清单；清单为显式文件、实际 SHA-256 和许可证映射。完整归档及库存由 P10-G06 生成，准确路径由 `.plan/evidence/P10.json` 给出。

G03 在独立 user/network namespace 中启用 loopback，保持当前 UID，只启动本项目服务和独立的认证 Redis。它核对外部 TCP 443 不可达、loopback 可达，再通过真实浏览器执行完整 TLS/C/受理演示。宿主与其他应用的网络不变。没有 CDN 脚本、在线字体或外部测试服务器；九份 Iconify collection 从锁定的本地包提供。

浏览器中文字体使用本机已有 `/mnt/c/Windows/Fonts/msyh.ttc` 的固定受控引用和摘要。字体字节不复制到源码、证据或归档，浏览器 Fontconfig 只引用当前授权机器；新机器若没有同等合法本地字体，需要单独准备并验证。Playwright、Chromium 和 ALSA 依赖均使用已锁定本地缓存。

源版本由 `.plan/environment.lock.json` 与 `.plan/source-selection.json` 指明。FastSoyAdmin、OpenSSL、liboqs、oqs-provider、curl、Nginx、Redis、PQMagic 及工具链保留实际许可证与上游 notices。无根许可证的 oqs-demos 仅为参考，排除运行与分发。

已准备环境断网运行的证明不等于离线从零编译，也不证明任意新机器可直接解包运行。应用库、Run、随机 JWT secret、CA/服务器私钥和 actor 文件本地生成并留在私有 Linux 数据根，不进入运行包。
""",
    "KNOWN_LIMITS.md": """# 运行限制

- 第一阶段是模拟付款指令受理原型，不接真实资金，不提供余额、账务或到账语义。
- tls-hybrid-v1 使用 X25519MLKEM768 混合密钥建立和经典 ECDSA P-256 证书认证；握手 CertificateVerify 签名算法未直接测得时保留 null。
- Aigis-sig 当前使用 MODE2、SM3、独立 PQMagic std/ref 源码实现；没有经证实的 Aigis AVX2 实现。liboqs-auto 与 openssl-auto 原样报告 auto，不推定具体优化路径。
- 每包 fresh TLS connection、无会话恢复、无 early data；性能仅代表此机器、数据和组合，不是银行吞吐承诺。CPU/P99/FPGA/HSM 与赛题全部硬件能力未测。
- 单个串行 worker、每包最多 100 笔、单批最多 1000 笔；页面每页 50 笔。Dataset 生成/冻结/恢复使用有界完整 DTO。
- KEM roundtrip 是独立能力，不能进入付款签名选择器，也不自动表示可作 TLS 证书。
- 离线从零构建与跨机器可移植交付未验证。演示运行依赖已冻结的本机 WSL 工具链、私有依赖环境和合法本地中文字体。
- 第二阶段账务、Blnk、算法优化或新增硬件另行立项。
""",
    "FAQ.md": """# 常见问题

**为什么按钮不可选？** 页面使用真实 effective capabilities；未构建、自测未通过、运行环境不兼容或要求的实现无法证明时，显示具体 unavailable 原因。不能将 ref 自动替代要求的 avx2。

**为什么有“未采集”或“结果待确认”？** 未测量值保持 null 与 reason_code；传输不确定结果为 UNKNOWN。页面不将它们补成零、成功或验签拒绝。

**为什么重启后不能启动？** 先用 status 核对明确所有者、端口和私有文件权限。存在活动任务恢复记录、来源摘要变化、缺离线资源或外部进程占用时会拒绝；保留诊断后处理具体原因。

**为什么健康检查第二次没有新 Run？** 首次已保存两种 TLS 的真实结果，后续核对同一历史指纹，避免重复实验。需要新实验时通过工作台明确创建新 Run。

**离线包有没有口令和私钥？** 没有。账号、应用 secret、CA/服务器及每 Run 私钥只保存在受控本地数据根。公开材料仅含可分发源码、静态资源、受控运行物料和许可证。

**为什么不是纯 PQC TLS？** 混合密钥建立与服务器认证分别测量，经典 ECDSA 证书认证仍然存在。
""",
}
for name, content in documents.items():
    destination = DESTINATION / name
    assert destination.parent == DESTINATION and not destination.is_symlink()
    destination.write_text(content, encoding="utf-8", newline="\n")
support = DESTINATION / "SUPPORT_MATRIX.md"
support.write_text(support.read_text(encoding="utf-8").replace("能力与来源矩阵草稿", "能力与来源矩阵").replace("未验证", "未验证"), encoding="utf-8", newline="\n")
print("Prepared fixed P10 documentation; no PASS claim or execution.")
