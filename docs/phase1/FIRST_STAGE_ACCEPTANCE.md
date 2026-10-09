# 第一阶段验收记录入口

正式状态以仓库 `.plan/evidence/P10.json` 和当前只读路由为准。本文说明验收范围，不预填通过结果。运行器记录逐项退出码、实际断言数、源码快照、依赖摘要和原始证据；只有全部十份 Plan 的证据仍有效时，第一阶段才完成。

## 运行入口

- WSL distro: `Ubuntu-24.04`
- Bound repo root: `/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS`
- P10 entrypoint: `./.runtime/tools/just --justfile deploy/phase1/Justfile start-demo`。
- 健康/停止：同一 Justfile 的 `health-check`、`stop-demo`。
- 显式重置：`./.runtime/tools/just --justfile deploy/phase1/Justfile reset-demo --yes-test-data`。
- 浏览器入口：`http://127.0.0.1:19528`。凭据在所选固定演示 profile 的私有 `actor.json`，不会出现在本文或离线包。

## 必须读取的实际证据

|必需 Gate|核对内容|证据入口|
|---|---|---|
|P10-G01|当前 P01–P09 的源码、依赖及产物摘要|P10.json 的 G01 日志|
|P10-G02|实际两种 TLS、C 签名验签、受控取消、停止重启及相同历史结果|G02-restart.json|
|P10-G03|项目独立网络命名空间内完整演示、外连拒绝、缺本地资源明确失败|P10-G03-namespace.json|
|P10-G04|复核同一 G03 演示的 100/1000 笔结果、篡改、重复 GET、配置及截图|G04-same-demo-audit.json|
|P10-G05|实际演示重置与危险路径、非测试数据保护|G05-reset.json|
|P10-G06|实际归档、来源、许可证、秘密扫描及能力限制|G06-package-inventory.json|

不得因源码存在、历史证据文件内容或文档填充而把此表标成通过。全部必过 gate 必须由正式 runner 在当前冻结源码上以 assertions>0、skipped=0 实际执行，并保留日志/摘要。发生 source 或依赖变化时，root 按当前 repo-map/依赖图重跑闭包并更新所有失效引用。

原始文件位于 `.plan/evidence/raw/P10/<运行器生成的本轮 ID>/`，准确文件名与 SHA-256 由 P10.json 的 artifacts 列表给出。各 Plan 的 handoff 位于 `.plan/handoffs/`。不要依据目录存在、本文内容或旧报告自行认定通过。

P10 的规范原件保存在绑定 Linux runtime 的 `tls-payments/p10-evidence/<本轮 ID>/`，目录权限 0700、文件权限 0600。仓库 raw 目录接收经过扫描且字节、SHA-256 一致的公开证据副本；Windows drvfs 的模式位不作为私有权限证明。G04 重新读取 G03 规范原件并核对副本，reset-demo 保留该证据目录。

G03 与 G04 复用同一批真实演示数据，避免再次计算 2100 笔。重复历史 GET 保持 RunResult、Acceptance 和 Attempt 指纹不变；重复 POST 的幂等与冲突证据来自当前 P09。离线范围限于已冻结且预置依赖的本机 WSL 环境，离线从零编译和任意新机器移植未验证。
