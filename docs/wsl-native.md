# pure 在 WSL 中原生运行

在已准备原项目的 Ubuntu 24.04 WSL2 中，从 `NGCC-PQC-TLS-PURE` 根目录首次执行：

```bash
original="$(realpath ../NGCC-PQC-TLS)"
export UV_PROJECT_ENVIRONMENT="$original/.venv" UV_OFFLINE=1
"$original/.runtime/tools/uv" run --offline --no-sync python -m deploy.wsl.prepare \
  --original "$original" \
  --runtime-package "$original/dist/NGCC-PQC-TLS-complete-20261110-f1bfbc2/ngcc-portable-linux-amd64.tar.gz"
```

准备器校验归档清单和公开 TLS 运行产物，使用锁定的 Python / 前端依赖构建工作台。Redis 可执行文件单独复制并核对摘要。现有 provider 编译产物中的 NGCC 模块路径仍引用原项目的公开算法文件。请保留原项目已验证的构建产物。

在 Windows PowerShell 7 或 WSL 中使用原有命令：

| 操作 | PowerShell | WSL |
| --- | --- | --- |
| 启动 | `./experiment.ps1 start` | `./experiment.sh start` |
| 查看 | `./experiment.ps1 status` | `./experiment.sh status` |
| 重启 | `./experiment.ps1 restart` | `./experiment.sh restart` |
| 停止 | `./experiment.ps1 stop` | `./experiment.sh stop` |

工作台使用 [127.0.0.1:19538](http://127.0.0.1:19538)。API 和 Redis 只绑定回环地址，端口分别为 20989 和 16389。TLS 监听使用原有注册端口加 21000。数据库、Redis 数据、证书、实验文件和监督进程日志位于 `~/.local/state/ngcc-pure/`。首次启动生成的用户名和密码存放在该目录的 `instance/login.json`。本地绑定为 `.plan/repo_binding.local.json`，公开产物校验记录为 `.runtime/wsl/environment.lock.json`。

## 受限网络预设

本地传输使用普通 WSL 用户权限。延迟与受限网络实验使用独立的 root 所有网络助手。该助手将实验命名空间和状态放在本实例的资源中，使用原 WSL 安装中已有的校验过的 netem 内核模块。以普通 WSL 用户准备助手：

```bash
.runtime/tools/just --justfile deploy/wsl/Justfile network-helper
```

用已获授权的 WSL 管理员账户安装。以下命令只写入 `/usr/local/libexec/ngcc-pure-network-lab/`，沿用准备器要求的 UID 和 GID 1000。安装前应结束当前 pure 实验。

```bash
stage="$HOME/.local/state/ngcc-pure/network-helper"
target=/usr/local/libexec/ngcc-pure-network-lab
sudo install -d -o root -g root -m 0755 "$target"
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

`capabilities` 应返回 `available: true` 和 `topology: namespaces-v1`。当前助手校验 WSL 内核版本 `5.15.167.4-microsoft-standard-WSL2` 和原安装提供的 `sch_netem.ko`。助手的状态目录为 `/run/ngcc-pure-network-lab`，实验命名空间前缀为 `ngbp-`。重新加载工作台的算法与网络目录即可选择两个预设。助手不可用时仍可运行本地基线。监督进程日志位于 `~/.local/state/ngcc-pure/supervisor.log`。

## WSL 原生实测

在 Ubuntu 24.04 WSL2 上，通过已登录的 pure 工作台 API 各提交一次协议与阶段计时实验。两组均使用 OpenSSL + OQS 的 hybrid 模式，实际协商为 TLS 1.3 与 `X25519MLKEM768`，认证配置为 ML-DSA-65。客户端完成了证书和主机名校验。

| 预设 | 每方向生效的 netem 配置 | TLS 执行结果 |
| --- | --- | --- |
| `delay20` | 20 ms 延迟，不限速，0% 丢包 | 一次通过，确认 100/100 条消息 |
| `limited` | 50 ms 延迟，10 Mbit/s，1% 随机丢包 | 一次通过，确认 100/100 条消息 |

两个方向的配置均从路由命名空间的 `r0` 和 `r1` 队列核对，表中列出的是内核队列参数。两组实验的客户端、路由和服务端命名空间均已回收。验收后从 Windows 访问工作台返回 HTTP 200，原项目的助手文件摘要和监听状态与验收前一致。
