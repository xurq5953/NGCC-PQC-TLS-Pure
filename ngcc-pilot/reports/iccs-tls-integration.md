# NGCC ICCS Reference C 集成与启动修复（2026-10-23）

此前工作已提交为 `d06e1fd`。本轮补齐 51 项 ICCS Reference C 路径：此前排除的 48 项，以及 Mithril、Octarine、DKEM 的原始 Reference ICCS 路径。22 项签名与 29 项 KEM 全部完成构建、描述符加载、字节 ABI 和 provider 登记；加上原有 24 项，共 75 项 NGCC 签名/KEM。原清单中的另外 9 项独立密钥交换协议不属于这 75 项签名/KEM ABI。

算法主体保留官方原始内容。适配边界与逐项构建证据见 [适配说明](../adapters/iccs/README.md)、[结果](../adapters/iccs/result.json) 和 [ABI 审计](adaptation-audit.json)。75 个模块可以同时加载，回调与导出检查全部通过；其中 51 项明确标为 ICCS。构建使用 WSL 的 Reference C 路径，未启用 AVX2/NEON/算法汇编。DKEM 使用原包 `DKE_FORCE_SCALAR`、`DKE_HASH=0`。

页面保留全部 34 项 NGCC 签名和 41 项 NGCC KEM 的实验选择，ICCS 项显示简短标签。构建适配状态与原始实现的运行诊断分别记录；失败诊断不再成为 NGCC 实验登记门槛，也没有把失败结果改成通过。

| 检查 | 实际结果 |
| --- | --- |
| NGCC 模块构建及 ABI | 75/75；其中 ICCS 51/51 |
| NGCC 原语诊断 | 67 通过、8 失败；其中 ICCS 45 通过、6 失败 |
| Reference provider | 98 项算法：75 NGCC + 23 NIST |
| 原生 TLS 握手诊断 | 93/101 组合通过；其余 8 项保留失败记录 |
| 握手通过组合的 HTTPS | 93/93 通过 |
| NGCC 正式证书准备 | 30 通过、3 失败、1 超时；逐项见 [证书记录](iccs-materials.json) |
| 重启后页面实验 | cedrus+c + BW-KEM，纯 PQC TLS，100/100 模拟消息确认，无页面异常 |
| 重启后混合 TLS 实验 | 4 种组合各 100 条，共 400/400 确认；见 [完整链路记录](reference-hybrid-fullchain.json) |

[页面回归记录](iccs-ui-regression.json) 保留真实登录、独立签名/KEM 选择、ICCS 标识、首次渲染的“模拟生成”、延后准备、实验进度和实际消息确认。算法菜单响应 245 ms，实验提交 610 ms。实验组 `0692d412-f92d-4c64-9101-78ba923f7889` 全部使用模拟生成数据。桌面与移动端截图分别为 [桌面](iccs-menu-desktop.png)、[移动端](iccs-menu-mobile.png)。

## `experiment.sh restart` 启动超时

扩充目录后产生 2,256 个监听组合。原配置为每个组合重复创建证书上下文；按签名、TLS 模式、密码套件复用后，缩减为 92 个上下文。各组合仍有自己的端口和 profile 映射，纯 PQC 与混合模式分开；客户端仍指定唯一 KEM，并核对实际协商结果。

实测 Nginx 配置检查能够成功，但耗时 27.24 秒，超过旧的 15 秒限制。配置检查与实际进程就绪等待统一设为 60 秒，超时转为明确的网关错误；同时为网关子进程按监听数调整文件句柄上限。失败实验签名的证书不阻塞其他监听器启动。所有算法选项仍保留。

通过正式命令完成冷启动与再次重启：

- 冷启动服务阶段：09:16:07—09:18:01，全部服务就绪。
- `./experiment.sh restart`：09:18:31—09:20:22，安全停止后重新启动成功。
- 重启后 `./experiment.sh status`：API、TLS、benchmark TLS、serial worker、static UI 均为运行状态，Redis 就绪。
- 回归检查：38 项 Reference 选择检查与 37 项现有 benchmark 检查通过。上下文复用测试覆盖端口映射和纯 PQC/混合模式隔离。
- 实际混合组覆盖 `X25519MLKEM768`、`SecP256r1MLKEM768`、`SecP384r1MLKEM1024`，分别验证 PQC 签名及经典签名路径；全部由同一管理 worker 和实验引擎执行。
- 最终项目级 `just check` 通过：后端 673 通过、1 跳过、22 个 subtest 通过；前端类型检查通过，11 个测试文件的 78 项测试通过。保留既有 8 条前端 lint 警告，0 错误。

运行日志保留在本地忽略目录 `.runtime/restart-fixed-start.log`、`.runtime/restart-verified.log`、`.runtime/restart-iccs-ui.log`；生命周期凭据输出已过滤。

## 后续接口纠正与失败重试

MORNING-ATLAS 原先的 CA 签名失败属于外部适配器对输出长度和可写消息缓冲区的解释错误，不能归为官方实现缺陷。修正后重新通过原语、CA/服务器证书、TLS 握手和 HTTPS；上表为更新后的结果。MORNING-ATLAS / Amoeba 的真实页面实验组 `7b0db41d-9331-499a-9fb7-8e5142aaeb13` 确认 100/100 条模拟消息。新的成功次数与失败重试统计方式见 [重试说明](tls-retry-statistics.md)。当前前端 79 项测试通过，重试统计相关 24 项、Reference 选择及协议 43 项、启动生命周期 63 项检查通过。

OPS 的 CA CN 与内部注册名长度限制已修正；原算法模块与 OID 未改变。实际页面实验组 `77c82675-8b1f-4492-a186-af8f18f2cd6d` 使用 OPS / Amoeba，确认 100/100 条模拟消息，无页面错误。参见 [OPS 修复记录](ops-tls-integration.md)。
