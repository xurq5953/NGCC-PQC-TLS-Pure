# 四命令实验入口交付记录

日期：2026-10-09。范围：用户要求简化实验启动，并在项目内提供详细使用说明。

## 交付

- 根目录 `experiment.sh`、`experiment.ps1` 仅接受 start/restart/stop/status；Windows 转发至绑定的 Ubuntu-24.04，WSL 通过现有 Just/uv 工具链执行。
- `deploy/phase1/operator.py` 统一 Redis 就绪检查、首次资源准备和 provision、幂等启动、健康状态、安全停止与重启。正常运行或明确停止返回 0；所有权不明或健康失败返回非零。
- `deploy/phase1/recovery.py` 核验失效 owner/PID/socket 记录、进程身份、锁及端口后归档；不删除业务数据，不终止身份不明的进程，不删除锁。缺少 manager marker 但残留 UI PID、服务 owner 或 active-worker 记录时拒绝误报 stopped。
- 框架 Justfile/manage.sh 增加独立 redis-start；不启动 19527 开发页面。既有 target 语义保持不变。
- README、`docs/phase1/OPERATIONS.md` 链接到详细手册 `docs/phase1/USAGE.md`。手册涵盖前置、四命令、19528 入口、账号、工作台/驾驶舱、历史、取消、日志和恢复。
- `.plan/repo-map.json` 将两个根目录入口纳入 release 源码范围。

## 执行与验收证据

1. Windows `./experiment.ps1 status/stop/start/restart` 实际执行成功；重复 start 前后四项服务 PID 均保持 17935/17933/18053/18056，未重复启动。
2. WSL `experiment cycle` 经根目录脚本顺序执行 stop → status → start，整体退出 0；停止状态的 status 退出 0。最终启动 PID：API 23170、TLS 23165、worker 23288、UI 23291。PID 仅为本次观测，不作为未来清理依据。
3. Bash 语法检查通过；operator/recovery 的 Ruff 格式、lint 和语法检查通过。最后一次 quality 在最终残留记录检查修改后再次执行，退出 0。
4. 5 项隔离恢复测试通过（0.052 秒）：归档保留原内容和锁 inode/数据哨兵、占用锁拒绝、活动 worker 拒绝、错误 profile/命令摘要拒绝、活 PID 拒绝。成功路径的进程组与端口探针使用 mock，不等同于真实 WSL 重启恢复全链路测试。
5. 真实冻结 Python/Nginx 绑定校验通过；此前归档的 9 份真实 owner 记录全部通过新身份校验器，只读检查，无移动或信号操作。
6. 重启后经 19528 代理的真实认证读取通过：登录、capabilities、runs?limit=1 均 HTTP 200 / code 0000。见 `.plan/changes/PQC-ui-5001-main-readcheck-20261009.json`，验证时间 2026-10-09T02:56:45.972010+00:00。未输出账号、token 或业务行内容，未创建新 Dataset/Run。
7. GPT-6-luna xhigh 子智能体独立只读复核：已修复 Python 摘要索引、静态 UI PID 身份关联和无 marker 残留检测；最终未发现新的阻断项。文档及隔离测试也由子智能体参与完成，主 Agent 整合验收。

## 限制与后续

- 当前服务运行，入口 http://127.0.0.1:19528。只管理 main；共享 Redis 与运行数据保留。
- 新入口依赖已完成的绑定环境准备，不是全新机器安装器。首次空 main provision 本次未重新执行，避免重建现有实例；沿用既有准备流程。
- 按用户减少不必要测试的要求，本次未运行项目全量 check 或全套 P01–P10 实验；未提交或推送 Git。
- 只读 Plan 路由退出 0：P01 为 STALE（源码/注册快照变化），P02–P10 为 WAITING_DEPENDENCIES，next_plan=P01，recommended_action=REVALIDATE_BEFORE_EDIT。旧正式 PASS 证据及发布归档未修改，也不宣称覆盖当前源码。
- 若需要发布当前源码的正式验收包，下一步从 P01 复验开始，按依赖顺序刷新证据，最终重建 P10 发布包；无需默认重做业务实现。
