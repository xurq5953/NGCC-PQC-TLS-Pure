# P10 运行状态恢复 — 2026-10-09

结果：`main` 演示实例已恢复运行。本次处理运行状态，没有修改正式产品源码，也没有重跑 P01–P10 验收或创建新实验。

用户报告的 `provision-main` 拒绝启动，是因为旧 `p10-active-profile.json` 和控制 socket 仍存在。现场确认旧管理器 PID `1903056` 及记录的全部子服务 PID 不存在，四个发布端口无监听、socket 无内核端点，七个已有锁可取得。不能仅凭这些现象确定之前退出的具体原因。

主 Agent 持有七个原锁后重新核对完整快照；把精确九个失效记录移入私有运行目录下 `p10-recovery-private/restart-00a405a33c744e77a5d2fbcd3958b1a2`，保留原 inode、字节、权限及 SHA256。未删除锁文件，未向进程发送信号，未改数据库、密钥或实验结果。GPT-6-luna xhigh 子智能体验收了归档范围和核对步骤。

通过官方 Just 入口恢复基础服务，已有数据库初始化被跳过；重跑用户失败的 `provision-main` 得到 `already_provisioned`、`actor_created=false`、exit 0；随后 `start-demo` 和 `status` 均返回 `running`。管理器 PID `4398`，API `4719`、TLS `4717`、串行 worker `5171`、静态 UI `5174` 的完整进程身份验证通过，TLS `20443`/`21443` 的监听归属验证通过。

轻量验收：API `GET /health` 与 UI `GET /login` 均为 HTTP 200，响应符合预期；重新核对九个归档文件与七个锁 inode，通过。证据探针初次因带连字符的脚本文件名导入失败，改为固定路径加载后 exit 0。没有读取业务表，也没有调用可能首次创建 Dataset/Run 的 P10 `health-check`。

证据：

- `.plan/changes/P10-runtime-recovery-20261009-inspect.json`
- `.plan/changes/P10-runtime-recovery-20261009-retired.json`
- `.plan/changes/P10-runtime-recovery-20261009-completed.json`

当前演示入口：`http://127.0.0.1:19528/login`。

后续正常操作使用 `./.runtime/tools/just --justfile deploy/phase1/Justfile start-demo` / `stop-demo` / `status`。`provision-main` 本次已经成功；它取得独占部署锁，因此服务运行期间再次调用会被锁拒绝。需要结束会话或 WSL 时，先 `stop-demo`，让管理器清理自己的运行记录。

本次 `.plan` 恢复脚本限定于这次精确快照，是一次性操作。未来遇到失效状态，必须重新核对实际进程、监听、锁和状态文件身份；不要沿用本次 PID、修改快照以强行通过，或删除部署锁。

遗留限制：本次检查服务身份和基础 HTTP 响应，没有重新执行浏览器业务流程、密码算法实验或完整验收。原正式交付和证据保持原样。
