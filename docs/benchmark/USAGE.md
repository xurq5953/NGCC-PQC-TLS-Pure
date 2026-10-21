# 完整链路实验使用说明

入口：[通用实验](http://127.0.0.1:19528/pqc/benchmark)。`./experiment.sh start` 和 `restart` 成功后会在当前终端显示登录网址、账号和密码；凭据来自原私有实例的actor.json，沿用原登录和权限。`status` 不显示密码。

1. 选择一份数据：自动生成或复用已有数据；每组固定100条。通用自动内容为256 B/条，模拟付款使用实际编码长度。
2. 独立选择消息签名、TLS密钥建立、TLS身份认证和网络预设。消息签名需精确选择算法/参数/实现；切换它不会改变TLS运行栈。
3. 设置每组合重复次数1–100，默认5。组合数为四个选择数量的乘积；每轮处理100条、一个新curl进程和TLS连接，固定串行，不预热或重试补采。
4. 点击开始。关闭页面只停止查询；通过URL中的group_id恢复结果。明确取消保留已开始样本，其余为not_run。
5. 在总体、阶段、详细标签查看结果；筛选、手选基线和CSV/JSON导出均只读取已有样本。

通用页与`/pqc/payment/workbench`使用同一执行内核、组和统计。付款包装仅编码100条模拟指令并提供展示映射，不填充或截断到256 B。旧历史仍可读，旧创建接口返回迁移提示。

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

详细数据区分绑定材料、登记CertificateVerify和每连接观测。当前正式传输未单独暴露完整CertificateVerify方案，observed为null及not_exposed_by_transport，不能用probe补成实测。证书DER大小、HTTP body大小、消息签名长度都不是完整握手线上通信量。未采集TLS内部KEM/认证CPU时间、完整握手线上字节或TCP重传字节。

在PowerShell通过原生命周期启动/停止/查看：

```powershell
wsl -d Ubuntu-24.04 -- bash -lc 'cd /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS; .runtime/tools/just --justfile deploy/phase1/Justfile operate start'
# 将start替换为restart、stop或status执行对应操作
```

WSL内也可直接执行`./experiment.sh start`、`restart`、`stop`或`status`。健康实例重复start直接复用；组件提前退出时先安全停止，再启动一次。restart用于安全停止后部署当前源码，构建过期时自动更新并保留旧构建。worker取得执行锁并完成恢复后才接收新实验；stop先取消活动组并等待明确终态，保留结果。重启WSL后的失效基准网关记录会在进程、配置、监听端口及Unix socket归属核验通过后保留归档；不会按PID盲目结束进程或删除结果。存在活进程、被复用PID或归属变化时仍阻止启动并保留现场。

受控启动会通过已安装的固定helper恢复`/run/ngcc-network-lab`，并仅在内核、模块SHA256和source version匹配时加载已安装的netem模块；不更换启动内核或主机路由。首次安装或更新已审核helper时使用：

```powershell
wsl -d Ubuntu-24.04 --user root -- bash -lc 'cd /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS; .runtime/tools/just --justfile scripts/network_lab/Justfile install-reviewed'
```

`PQC_PAYMENT_ENABLED/PQC_LEGACY_HISTORY_ENABLED`控制后端可选装配；对应前端构建变量为`VITE_PQC_PAYMENT_ENABLED/VITE_PQC_LEGACY_HISTORY_ENABLED`。关闭后需用原受控流程构建和启动同一组设置，不能只隐藏菜单。独立运行的真实导入阻断和bundle检查记录在F02/F04 handoff。

开发验收脚本在WSL仓库根目录通过项目uv运行；使用原私有虚拟环境：

```bash
export UV_PROJECT_ENVIRONMENT="$(jq -r .runtime_data_root .plan/repo_binding.local.json)/framework/venv"
export UV_NO_SYNC=1 PYTHONPATH="$PWD"
.runtime/tools/uv run --offline python tests/benchmark/run_f04_live.py --group-id 2ea2202d-0d7c-4b8d-8faa-7da160e4b69b
```

已完成的30轮和60轮组、命令及限制见[F03交接](F03-handoff.md)和[F04交接](F04-handoff.md)。这些记录使用真实结果，不覆盖先前失败组或旧P10验收摘要。
