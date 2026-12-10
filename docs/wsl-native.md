# pure 在 WSL 中原生运行

在 Ubuntu 24.04 WSL2 中使用独立的 `pure` 仓库。首次部署准备好 `uv`、`just`、Node.js、`pnpm`、Redis、`jq`，以及本地的公开 Linux amd64 TLS 运行包 `ngcc-portable-linux-amd64.tar.gz`。安装网络助手和部分阶段计时还需要 C 编译器。

在仓库根目录执行：

```bash
install -d -m 0700 "$HOME/.local/state/ngcc-pure"
export UV_PROJECT_ENVIRONMENT="$HOME/.local/state/ngcc-pure/python" UV_LINK_MODE=copy
uv sync --frozen --python 3.12.15
uv run --no-sync python -m deploy.wsl.prepare --runtime-package /path/to/ngcc-portable-linux-amd64.tar.gz
```

准备器核对公开归档的文件摘要，安装 TLS 和算法模块，在 `pure` 的状态目录构建 Web 工作台。Redis 使用 WSL 中的 `redis-server`，也可通过 `--redis-server /path/to/redis-server` 指定。重新准备已有实例前，先运行 `./experiment.sh stop`。

公开归档中的 ELF、配置和链接器文件有固定的构建路径。安装时将这些路径替换为 `~/.local/state/ngcc-pure/repo` 的等长路径，别名指向当前仓库。发布的构建与验证报告保持原样。验证器检查本地安装摘要，并将等长路径反向替换后核对报告中的原始摘要。

在 Windows PowerShell 7 或 WSL 中使用原有命令：

| 操作 | PowerShell | WSL |
| --- | --- | --- |
| 启动 | `./experiment.ps1 start` | `./experiment.sh start` |
| 查看 | `./experiment.ps1 status` | `./experiment.sh status` |
| 重启 | `./experiment.ps1 restart` | `./experiment.sh restart` |
| 停止 | `./experiment.ps1 stop` | `./experiment.sh stop` |

终端显示运行状态、数据目录和日志位置，运行中会显示 [TLS 实验工作台地址](http://127.0.0.1:19538/pqc/benchmark)。重启会检查前端源码，发生变化时先构建新版，再重启服务。构建日志在 `~/.local/state/ngcc-pure/frontend-build.log`。

`start` 和 `restart` 会先初始化并验证已安装的网络助手。对运行中的工作台再次执行 `start` 也会恢复网络环境。初始化失败时，启动命令会返回错误。首次启动前请按下文安装助手。

API 和 Redis 只绑定回环地址，端口分别为 20989 和 16389。TLS 监听使用原有注册端口加 21000。数据库、Redis 数据、证书、实验文件和监督进程日志位于 `~/.local/state/ngcc-pure/`。账户登录页面仍可通过 `/login` 访问，首次启动生成的用户名和密码存放在该目录的 `instance/login.json`。本地绑定为 `.plan/repo_binding.local.json`，公开产物校验记录为 `.runtime/wsl/environment.lock.json`。

## 受限网络预设

本地传输使用普通 WSL 用户权限。延迟与受限网络实验使用独立的 root 所有网络助手。该助手将实验命名空间和状态放在本实例的资源中，从 pure 的安装目录加载校验过的 netem 内核模块。以普通 WSL 用户准备助手：

```bash
.runtime/tools/just --justfile deploy/wsl/Justfile network-helper
```

用已获授权的 WSL 管理员账户安装。以下命令只写入 `/usr/local/libexec/ngcc-pure-network-lab/`，沿用准备器要求的 UID 和 GID 1000。安装前应结束当前 pure 实验。准备与本机 WSL 内核匹配的已审核 `sch_netem.ko`，下述命令会校验该文件。

```bash
stage="$HOME/.local/state/ngcc-pure/network-helper"
target=/usr/local/libexec/ngcc-pure-network-lab
module=/path/to/sch_netem.ko
printf '%s  %s\n' c28f61da348b3b1f8fca3408abd9f054bfd9f8700f98341caa91b99f861472ca "$module" | sha256sum --check
sudo install -d -o root -g root -m 0755 "$target"
sudo install -o root -g root -m 0444 "$module" "$target/sch_netem.ko"
sudo install -o root -g root -m 0644 "$stage/helper.sh" "$target/helper.sh"
sudo install -o root -g 1000 -m 4750 "$stage/enter" "$target/enter"
cmp "$stage/helper.sh" "$target/helper.sh"
cmp "$stage/enter" "$target/enter"
stat -c '%u:%g %a %n' "$target/enter" "$target/helper.sh"
```

确认入口为 `0:1000 4750`，脚本为 `0:0 644`。回到普通 WSL 用户执行：

```bash
/usr/local/libexec/ngcc-pure-network-lab/enter prepare-runtime
/usr/local/libexec/ngcc-pure-network-lab/enter capabilities
```

`capabilities` 应返回 `available: true`、`topology: namespaces-v1` 和 `helper_version: network-lab-3`。助手会校验 WSL 内核版本 `5.15.167.4-microsoft-standard-WSL2` 和专用安装目录内的 `sch_netem.ko`。WSL 重启后，`./experiment.sh start` 会重新加载模块并创建状态目录 `/run/ngcc-pure-network-lab`。实验命名空间前缀为 `ngbp-`。监督进程日志位于 `~/.local/state/ngcc-pure/supervisor.log`。

## WSL 原生实测

在 Ubuntu 24.04 WSL2 上，通过已登录的 pure 工作台 API 各提交一次协议与阶段计时实验。两组均使用 OpenSSL + OQS 的 hybrid 模式，实际协商为 TLS 1.3 与 `X25519MLKEM768`，认证配置为 ML-DSA-65。客户端完成了证书和主机名校验。

| 预设 | 每方向生效的 netem 配置 | TLS 执行结果 |
| --- | --- | --- |
| `delay20` | 20 ms 延迟，不限速，0% 丢包 | 一次通过，确认 100/100 条消息 |
| `limited` | 50 ms 延迟，10 Mbit/s，1% 随机丢包 | 一次通过，确认 100/100 条消息 |

两个方向的配置均从路由命名空间的 `r0` 和 `r1` 队列核对，表中列出的是内核队列参数。两组实验的客户端、路由和服务端命名空间均已回收。验收后从 Windows 访问工作台返回 HTTP 200，原项目的助手文件摘要和监听状态与验收前一致。

## 独立仓库复验

在独立仓库中重新准备 TLS 产物并启动后，Windows 访问工作台返回 HTTP 200。OpenSSL + OQS、铜锁和 openHiTLS 分别使用 Aigis-Enc-Plus-I-SHA3 与 Aigis-Sig-Plus-I-SHA3 完成 TLS 1.3 实验，各确认 100/100 条消息，证书与主机名校验通过。上表两种预设使用 pure 自己安装的助手再次运行，均在首次尝试确认 100/100 条消息并回收实验命名空间。
