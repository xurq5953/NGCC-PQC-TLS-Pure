# 离线范围与来源

本机环境绑定 Windows 工作区与 Ubuntu-24.04 WSL。交付包含不同的构建源码清单和已准备运行物料清单；清单为显式文件、实际 SHA-256 和许可证映射。完整归档及库存由 P10-G06 生成，准确路径由 `.plan/evidence/P10.json` 给出。

G03 在独立 user/network namespace 中启用 loopback，保持当前 UID，只启动本项目服务和独立的认证 Redis。它核对外部 TCP 443 不可达、loopback 可达，再通过真实浏览器执行完整 TLS/C/受理演示。宿主与其他应用的网络不变。没有 CDN 脚本、在线字体或外部测试服务器；九份 Iconify collection 从锁定的本地包提供。

浏览器中文字体使用本机已有 `/mnt/c/Windows/Fonts/msyh.ttc` 的固定受控引用和摘要。字体字节不复制到源码、证据或归档，浏览器 Fontconfig 只引用当前授权机器；新机器若没有同等合法本地字体，需要单独准备并验证。Playwright、Chromium 和 ALSA 依赖均使用已锁定本地缓存。

源版本由 `.plan/environment.lock.json` 与 `.plan/source-selection.json` 指明。FastSoyAdmin、OpenSSL、liboqs、oqs-provider、curl、Nginx、Redis、PQMagic 及工具链保留实际许可证与上游 notices。无根许可证的 oqs-demos 仅为参考，排除运行与分发。

已准备环境断网运行的证明不等于离线从零编译，也不证明任意新机器可直接解包运行。应用库、Run、随机 JWT secret、CA/服务器私钥和 actor 文件本地生成并留在私有 Linux 数据根，不进入运行包。
