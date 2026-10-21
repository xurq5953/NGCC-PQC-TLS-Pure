# F03 环境准备（已授权并加载）

已加载：Microsoft 5.15.167.4 对应提交 6ac7abbd97a07d5b0bc4bbdb0f3b364f8eb2a22b 的 sch_netem.ko。
模块vermagic与当前内核一致，MODVERSIONS保留；没有构建或安装新启动内核。
使用GCC11并保留运行内核完整配置；split BTF引用`/sys/kernel/btf/vmlinux`，禁用旧内核不支持的enum64编码。
模块SHA256：c28f61da348b3b1f8fca3408abd9f054bfd9f8700f98341caa91b99f861472ca。
最初使用重建vmlinux作为BTF基准被拒载；去掉BTF配置又改变module布局，均未强制加载。最终修复生成基准和编码后正常加载。

受控入口：scripts/network_lab/launcher.c + helper.sh。
安装位置：/usr/local/libexec/ngcc-network-lab；root拥有脚本，固定setuid入口仅允许UID1000。
操作仅为本组namespace创建、固定preset施加、状态、清理和登记的Nginx/curl启动。
2026-10-21补充固定`prepare-runtime`操作：由受控start显式调用，校验当前内核、已安装模块SHA256及source version，恢复WSL重启后丢失的模块加载与私有`/run/ngcc-network-lab`目录。它不安装、编译或接受其他模块路径；capabilities/status保持只读。更新后helper.sh的SHA256为42be6f1c43d4d30dc9cb0748aab6cd5a63366766c19ce03de4a7abd277c24653。
Nginx与curl在namespace内永久降权为UID/GID1000，API和worker继续普通用户运行。
不接收shell、接口、IP、任意路径或命令，不修改主机默认路由或全局转发。

确切安装入口：`just --justfile scripts/network_lab/Justfile install-reviewed`（WSL root）。
随后接入profiles/tls/benchmark_gateway.py的私有Unix receiver入口，以及原生命周期的组网络清理。
最后通过原Just构建登记和experiment入口受控重启，执行30轮及取消检查。
独立网络诊断已通过：local/delay20/limited平均RTT为0.135/41.002/102.211ms；实际router r0/r1的delay、rate和loss均符合固定预设，诊断namespace已清理。此诊断不含正式HTTPS预热。

匹配源码：[Microsoft linux-msft-wsl-5.15.167.4](https://github.com/microsoft/WSL2-Linux-Kernel/releases/tag/linux-msft-wsl-5.15.167.4)。
参数语义：[tc-netem 手册](https://www.man7.org/linux/man-pages/man8/tc-netem.8.html)。
