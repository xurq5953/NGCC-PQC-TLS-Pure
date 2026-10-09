# 本机运行操作

所有命令在已绑定的 WSL 仓库执行：

```bash
./.runtime/tools/just --justfile deploy/phase1/Justfile prepare-assets
./.runtime/tools/just --justfile deploy/phase1/Justfile provision-main
./.runtime/tools/just --justfile deploy/phase1/Justfile provision-clean
./.runtime/tools/just --justfile deploy/phase1/Justfile start-demo
./.runtime/tools/just --justfile deploy/phase1/Justfile health-check
./.runtime/tools/just --justfile deploy/phase1/Justfile status
./.runtime/tools/just --justfile deploy/phase1/Justfile reset-demo --yes-test-data
./.runtime/tools/just --justfile deploy/phase1/Justfile stop-demo
```

前三条用于显式准备：从已经锁定的本地依赖构建静态前端，分别初始化两份隔离演示库、原迁移与随机账号。普通 start-demo 只校验并启动，不能安装依赖、迁移或删除数据。clean profile 用于正式离线与重置验收；公开 start-demo 选择 main。

浏览器入口为 `http://127.0.0.1:19528`。main 的本地随机凭据在 `/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/tls-payments/application-p10-main/actor.json`，权限为 0600。使用其中的账号通过原登录表单登录。现有用户没有自动获得新增角色。

health-check 首次通过真实控制 API 创建单笔经典与混合 TLS Run，验证实际 C 签名验签、受理、真实握手及产物；以后读取同一已保存结果。stop-demo 先停止页面接入，通过认证接口取消非终态 Run 并等待明确终态，再停止自己的 worker、API 和网关。未知状态或所有权变化会报告 BLOCKED。

reset-demo 必须提供 --yes-test-data，只处理固定 profile 的明确合成 Dataset/Run。它保留源码、证据、依赖缓存、账号及非演示数据。部署管理器持有全生命周期锁，记录 PID、启动时间、进程组、命令摘要和命名空间；不要删锁或进程记录代替恢复审查。

reset-demo 需要运行中的管理器；先 start-demo，再显式 reset-demo，最后 stop-demo。

后台为 20999，静态界面为 19528，两种真实 TLS 为 20443/21443。原基线 16379、19999、19527、18443、19443 的监听进程在验收中核对保持不变。
