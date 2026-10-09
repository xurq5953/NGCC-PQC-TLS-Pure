# P10 服务生命周期草稿说明

> 仅为 prep 草稿。文件尚未并入 `deploy/phase1/`，不得运行；P08/P09 未正式 PASS，P10 服务、离线隔离、启停和真实健康检查均未验收。

## 草稿文件

- `lifecycle.py`：由 root adapter 管理固定角色 `p07-api`、`p05-gateway`，本模块直接拥有 `serial-worker`、`static-ui`。本模块直接进程按 PID、start time、UID、PGID、session、executable、cwd、命令行 SHA-256 与 `/proc/<pid>/ns/net` inode 登记和复核；只对选中的 profile、同一网络 namespace 的精确 owner 组发信号。
- `web.conf.template`：仅用锁定项目 Nginx 服务固定私有 release dist；绑定 `127.0.0.1:19528`，将 `/api/` 原样代理到 `127.0.0.1:20999`，对 `/` 使用 SPA fallback。没有接入 P01 `19999` 或 Vite `19527`。
- `INTEGRATION.md`：依赖、实例适配点和当前未验证事项。

## 固定路由和素材

P08 原框架构建使用 private STAGE 下的 `project/web`，不会产出 repo 内 `web/dist`。P10 应使用固定 release build 参数 `VITE_SERVICE_BASE_URL=/api/v1`、`VITE_ICONIFY_URL=http://127.0.0.1:19528/iconify`，然后将构建产物复制到 `gateway.RUNTIME/p10-assets/dist/`；本目录由 main/clean profile 共享且服务只读。生命周期只接受这一固定路径，按相对路径排序后用 `relative_path + NUL + SHA256(file_bytes) + LF` 计算树摘要；摘要必须绑定该次真实 release build/source evidence。草稿没有生成该 build，也没有登记其 digest。

前端 `web/src/plugins/iconify.ts:3-9` 通过 `VITE_ICONIFY_URL` 配置 Iconify provider；生产构建应设置 `VITE_ICONIFY_URL=http://127.0.0.1:19528/iconify`。`web/package.json:102` 已锁定 `@iconify/json` `2.2.472`。模板以准确 URI map 到 release instance 的私有 Iconify JSON 文件，query 不参与匹配；只有 root 在 release manifest 中冻结的 9 个 collection 可返回，其余 prefix 为 404。准备步骤只把这 9 个集合复制为 mode `0600` 文件，目录 `0700`，不把整个 `@iconify/json` 包公开。

静态 Nginx config 必须在实例目录中独立生成并以锁定 Nginx `-t` 检查。静态区不暴露 `.plan`、`.runtime`、源码、数据库、私钥、日志、`/static/` 或 `/__radar/`；Nginx 的 document root 只能是 release 的 `gateway.RUNTIME/p10-assets/dist`，不能设成仓库或 staging 根。`deploy/web.conf` 现将 API/Radar 发往旧 `app:9999`，不是 P10 config。

## Owner 与隔离边界

`.plan/environment.lock.json` 锁定 Ubuntu-24.04 WSL、仓库根、DATA 私有根和 project-local Nginx 路径/hash。固定 `main` 或 `clean` profile 的 lifecycle owner 文件分别放在 DATA 根下的 `tls-payments/p10-main/` 或 `tls-payments/p10-clean/`；API application 与 Run 数据由 `deploy.phase1.config.configure(profile=...)` 分别绑定到 `tls-payments/application-p10-{profile}` 和 `tls-payments/runs-p10-{profile}`，两者都是 `gateway.RUNTIME` 的直接子目录。profile owner marker 位于 P05 `gateway.RUNTIME/p10-active-profile.json`，由持有部署锁的控制父进程原子写入；生命周期只接受精确 schema、存活且身份完全匹配的 owner，调用进程还须是它的后代。P10-local Redis 按 profile 固定为 main → DB 12、clean → DB 13，由独立 Redis adapter 管理。目录需要当前用户所有、mode `0700`，owner/config/log 文件 `0600`，不得经 symlink。普通启动不能调用会隐式迁移的 `worker.pqc.runtime.start()`；数据库初始化只属于显式 provision 步骤。

P10 network namespace 支持预检已确认 `unshare user/net`、`ip` 和 loopback-only namespace 可用；lifecycle 本身仍仅校验当前控制进程和服务的 network-namespace inode 相等，不创建 namespace，也不能把预检当作 offline gate 或证明业务运行时 egress 已禁止。start/stop/status 必须由同一个 namespace 内的固定 helper 调用。P10 offline worker/API/Nginx/浏览器使用仅 loopback 的 namespace-local 服务；外部既有 Redis `16379` 继续运行，不能被本模块停止或冒用。P10-local Redis 生命周期需要 root 另行适配。

API 与 TLS gateway adapters 必须在对应 owner metadata 中一并保存 netns inode，并对当前 `/proc` 身份做同字段核验。静态 UI 和 worker 通过 `Popen(start_new_session=True)` 形成独立服务组；start/stop 的每个角色有私有 advisory lock。命令是源码中固定角色参数，调用方不可注入 argv、URL、端口、cwd、binary 或原始环境。API 端口 `20999`、TLS 端口 `20443/21443` 只有在 adapter 证明本 instance 拥有服务时才能复用；否则必须对本 namespace 的固定 loopback 端口探测并拒绝占用。

当前 lifecycle 只有固定的 start/stop 函数，尚未实现持有整次部署锁的常驻 control manager、start-demo 返回后的管理 IPC 或 manager health endpoint。正式入口必须让独立且可追踪的 manager 存活到 stop；该 manager 持有部署锁并写 active-profile marker，API/worker/UI 是它启动的后代。短命 CLI 不可成为 marker owner 或直接执行 start 后退出。root 还需实现私有 Unix socket 或等价固定控制接口，供短命 start/health/stop 命令与 manager 通信；不能仅依赖父 CLI 的 context 生命周期。

停机先关闭静态入口，再由 P07 adapter 给出安全 Run 边界；未能确认 Run/Attempt 状态时保留其余服务并要求恢复检查。固定 API 入口为 `deploy.phase1.entrypoint:app`，固定 worker 入口为 `deploy.phase1.worker`；两者使用同一固定 profile 配置接口。worker wrapper 必须直接配置并运行现有 `worker.pqc.engine` serial loop 及其 TERM handler，不新增队列、执行器或调度逻辑。PID 身份不匹配、leader 已消失而组内仍有进程、或结果/lease 不明时，不扩大 kill 范围。

## 必需的上游适配和已知限制

- `worker/pqc/runtime.py:57-114` 用 Granian 在 `127.0.0.1:20999` 启动 ASGI app，但 `start()` 当前在启动前调用 `initialize_database()`；其默认 configure 绑定 `deploy/pqfin-tls/bank_runtime.py` 的既有路径。P10 固定 wrapper 应由 `deploy.phase1.config.configure(profile=PQFIN_DEMO_PROFILE)` 设置新的 application/Run 根，再以 `deploy.phase1.entrypoint:app` 启动同一个业务 ASGI app；API 子进程环境固定 `PQFIN_DEMO_PROFILE=main` 或 `clean`，adapter 对其 argv/cwd/身份/namespace 作核对。普通 start 不调用会迁移的 `runtime.start()`；只有显式 provision 才初始化数据库。API adapter 必须显露实际 Granian process identity，现有 API status 的 status/pid 不足以独立证明进程所有权。
- `worker/pqc/engine.py:18-20,348-356` 运行现有 serial engine 并安装 TERM/INT handler。P10 worker 入口 `deploy.phase1.worker` 负责按 `PQFIN_DEMO_PROFILE=main|clean` 调用同一 profile configure，再进入原 `worker.pqc.engine --serve` 生命周期；不得建第二执行器。worker 子进程环境固定带该变量，owner 检查确认真实进程的 module argv 和 profile。`worker/pqc/run.sh:85-90` 是原 P07 最终 engine 参数来源。配置适配与离线环境尚待 root 整合/验收，不能以此草稿声称 Run 已写入新 SQLite。
- `profiles/tls/gateway.py:464-489,534-589` 以锁定 Nginx 管理 P05 TLS gateway。20443/21443 是本项目持有的服务；离线验证时先在父 namespace 精确停掉当前 P05 owner，再在 P10 loopback-only namespace 用同一 locked Nginx、配置和 TLS 私钥/证书材料启动 gateway，退出时先在该 namespace 停掉并复核，再恢复父 namespace 服务。无需新 CA、TLS key 或独立配置根；adapter 仍必须按实际 namespace 身份验证 PID/config/端口，不覆盖 P05 owner metadata。外部 P01 baseline 16379/19999/19527/18443/19443 需要保留，P10-local Redis 的 DB 12/13 由独立 adapter 管理。
- `scripts/bootstrap/framework/manage.sh:452-471` 启的是开发后台 `19999` 与 Vite `19527`；`web/vite.config.ts:20-33` 的代理也是开发期配置。二者均不属于此 release UI/API 路径。
- `worker/pqc/run.sh:23-65,85-90` 是 P07 现有锁定 offline 环境入口。草稿执行 frozen venv Python 的固定 `-B -m deploy.phase1.worker` 包装入口；包装入口必须调用原 engine，使用同一套固定离线环境变量，不安装或同步依赖。正式整合前由 root 对照实际 adapter 环境逐项核验。
- P07 API 的真实认证健康检查、Capabilities、两种 TLS profile 和一笔真实合成 Run 必须由之后的 health gate 完成。这里的 TCP/身份状态只证明进程身份，不是服务 PASS。生命周期模块不会替代 P09 的浏览器实测或 P10 offline egress assertion。

`PQFIN_DEMO_PROFILE=main|clean` 是 P10 固定 wrapper 的 profile 选择接口；main 映射到 `application-p10-main`、`runs-p10-main` 和 Redis DB 12，clean 映射到 `application-p10-clean`、`runs-p10-clean` 和 Redis DB 13。API 与 worker 从 repo cwd 启动，让 `configure(profile=...)` 校验绑定后再切换到 profile 的 application cwd；lifecycle 等到稳定 cwd 后才登记 identity。marker 路径、字段及 owner 身份按 P05 `gateway.RUNTIME` 的 active-profile contract 校验。marker `schema_version` 固定为 `1.0.0`，`project_id` 固定为 `75254d37-4d73-4381-a770-e906c23fa76c`，`profile_id` 必须匹配环境变量；`owner_identity` 精确字段为 `pid/start_time/pgid/command_sha256/executable/cwd/uid`。文件须为当前用户所有、0600、单硬链接 regular file；owner 必须存活且全部身份字段与 `/proc` 相等，wrapper 进程须是 owner 的后代，owner 与调用进程必须在同一 network namespace。marker 不含 netns inode；每个服务进程的 netns 仍由 lifecycle 按独立 `/proc` identity 检查。

## 还没有做的事情

没有写 `deploy/phase1/`、源码或 gates，没有调用 `Popen`、Nginx、API、worker、Redis、`unshare`、Just、构建器或下载。P08/P09 证据与 P10 常驻 control manager/IPC、namespace helper、P07/P05 namespace adapters、Redis-local owner、Iconify 9-prefix 实际名单和 Vite tree digest 都待 root 冻结后实现；网络 namespace 支持预检已做但实际离线 gate 未跑，也未证明该部署运行时的 egress 已隔离；未声称启动成功、离线、健康或可发布。
