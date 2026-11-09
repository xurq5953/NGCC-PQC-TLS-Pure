# 完整链路实验使用说明

入口：[通用实验](http://127.0.0.1:19528/pqc/benchmark)。`./experiment.sh start` 和 `restart` 成功后会在当前终端显示登录网址、账号和密码；凭据来自原私有实例的actor.json，沿用原登录和权限。`status` 不显示密码。

1. 选择固定场景：支付 100 项 / 1 POST / 1 条新连接；清算 1,000 项 / 10 顺序 POST / 同一长连接；风控 2,000 查询 / 2,000 POST / 固定 8 长连接，固定 8 并发持续发送直至完成，不设 QPS 限制。原始 JSON 每项分别为 1,024 / 2,048 / 512 B。
2. 保存不可变数据集后独立选择 TLS 库、PQC/Hybrid、KEM、认证和网络。后端以版本化 Profile 强制请求分组和连接行为。
3. 在 TLS 测试方法设置完整周期重复采样，默认 5 次。所有组合重放同一数据，每周期独立建连，失败业务不补采；最多 40,000 HTTP 请求和 3,600 秒周期截止时间预算。每个后端×场景须有新资格，旧单请求资格不适用。
4. 点击开始。关闭页面只停止查询；通过URL中的group_id恢复结果。明确取消保留已开始样本，其余为not_run。
5. 在总体、阶段、详细标签查看结果；筛选、手选基线和CSV/JSON导出均只读取已有样本。

新契约为 `bench-4`，确认率以计划业务项为分母，取消、部分和未发送如实保留；耗时按完整周期观测。旧 `bench-1/2/3` 数据与导出继续按原口径读取。新模式不增加连接初始化/复用请求时延；旧 curl 阶段不可用时留空。详见 [金融固定场景说明](../financial-business/README.md)。

新客户端当前仅开放 `local`，网络命名空间助手尚未授权新客户端；其他网络明确拒绝。以下为**旧 bench-1/2/3 原始网络、认证与计量说明**，不应套用于新固定场景。

三个网络预设均走client→router→server隔离拓扑，MTU1500、队列1000：

| 预设 | 每方向附加延迟 | 每方向速率 | 随机丢包 |
|---|---:|---:|---:|
| local | 0 ms | 不限速 | 0% |
| delay20 | 20 ms | 不限速 | 0% |
| limited | 50 ms | 10 Mbit/s | 1% |

20 ms是单向值，往返附加约40 ms。有限样本的实际丢包比例不保证恰好1%。实际拓扑、qdisc和参数保存在组/样本中；不可用预设阻止提交，不把受损网络静默降级成本地。

认证可多选ECDSA P-256与ML-DSA-65，默认只选ECDSA。两种叶子共用原ECDSA P-256测试CA、SAN、365天有效期策略、serverAuth和digitalSignature，只发送一个叶子，根CA仅作信任锚。因此ML-DSA选项标为“ML-DSA叶子认证 + ECDSA CA”，不表示完整后量子信任链。

实际使用原锁定OpenSSL3.5.9、curl8.14.0-DEV和Nginx1.28.3；四个绑定为22443/23443/24443/25443。绑定需同时通过显式CA/hostname握手诊断和100条正式curl完整链路验证才显示可用。诊断只用于环境登记，不在每组、每Case前执行预热。

总体的在线P50/P95只统计成功轮次；确认吞吐分母包含已执行失败轮次的耗时。分位数使用nearest-rank，不丢弃离群值；每Case默认5条样本，应按小样本观察。

阶段指标来自同一次curl连接；TCP、TLS、请求总时间存在包含关系，不能相加。原生Sign/Verify计算保留ns整数文本，缺测为null及原因。基线需手选，比较时固定其他维度，相对耗时越小越快。

在「阶段分析」点击「选择组合」可以勾选本次实验的算法和网络条件，横向滚动查看同图对比。切换 P50 或 P95 后，每列取该组合请求总耗时达到该分位的成功轮次。颜色、耗时和百分比均来自该轮。旧版业务签名实验以在线链路总耗时为分母。

新实验在同一条 TLS 连接的两端以单调时钟记录实际公钥操作调用的耗时。密钥生成只含握手内的临时密钥，证书签发及长期密钥准备发生在实验前。「其他操作 / 网络传输」是总耗时扣除已测公钥操作后的余额。TCP、TLS 握手和请求确认另列，握手时间包含其中的公钥操作。历史样本或缺少计时的运行显示可用的传输阶段，缺测项显示为「—」。使用 WSL 隔离网络时，维护者需在没有活动实验时更新现有网络助手，命令为 `sudo .runtime/tools/just --justfile scripts/network_lab/Justfile update-script-reviewed`。

详细数据分别列出证书材料、登记的 CertificateVerify 方案与连接观测。完整 TLS 握手线上字节和 TCP 重传字节仍未采集。

在PowerShell通过原生命周期启动/停止/查看：

```powershell
./experiment.ps1 start
# 将start替换为restart、stop或status执行对应操作
```

WSL内也可直接执行`./experiment.sh start`、`restart`、`stop`或`status`。健康实例重复start直接复用；组件提前退出时先安全停止，再启动一次。restart用于安全停止后部署当前源码，构建过期时自动更新并保留旧构建。worker取得执行锁并完成恢复后才接收新实验；stop先取消活动组并等待明确终态，保留结果。重启WSL后的失效基准网关记录会在进程、配置、监听端口及Unix socket归属核验通过后保留归档；不会按PID盲目结束进程或删除结果。存在活进程、被复用PID或归属变化时仍阻止启动并保留现场。

点击「开始实验」后，worker 会检查隔离网络环境。运行目录或 netem 模块缺失时，会通过已安装的固定 helper 恢复 `/run/ngcc-network-lab` 和已安装的 netem 模块，校验内核版本、模块 SHA256 和 source version。首次安装或更新已审核 helper 时使用：

```powershell
wsl -d Ubuntu-24.04 --user root -- bash -lc 'cd /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS; .runtime/tools/just --justfile scripts/network_lab/Justfile install-reviewed'
```

公开实验启动入口只装配新版历史。`PQC_PAYMENT_ENABLED` 控制付款业务装配，对应前端构建变量为 `VITE_PQC_PAYMENT_ENABLED`。

开发验收脚本在WSL仓库根目录通过项目uv运行；使用原私有虚拟环境：

```bash
export UV_PROJECT_ENVIRONMENT="$(jq -r .runtime_data_root .plan/repo_binding.local.json)/framework/venv"
export UV_NO_SYNC=1 PYTHONPATH="$PWD"
.runtime/tools/uv run --offline python tests/benchmark/run_f04_live.py --group-id 2ea2202d-0d7c-4b8d-8faa-7da160e4b69b
```

已完成的30轮和60轮组、命令及限制见[F03交接](F03-handoff.md)和[F04交接](F04-handoff.md)。这些记录使用真实结果，不覆盖先前失败组或旧P10验收摘要。
