# 核查来源与使用边界

本包是执行规格，不是已经完成的实现或测试报告。编写时通过GitHub连接读取了项目master及相关源码，并读取了前一版快速计划文件。

## 项目与旧计划

- 仓库：`xurq5953/NGCC-PQC-TLS`，核对HEAD为`8456cbe28bc788f67b9e648efa50611b3f064d6e`。实际执行时应尊重当前工作区，不回滚到该HEAD。
- 旧文件：`NGCC_PQC_TLS_Quick_Delivery_Plan.md`及其F01–F04任务包。旧版中F04可选、通用runner边界宽泛、网络/采样范围不统一，本版已替代其相关内容。
- 重点源码：`worker/pqc/engine.py`、`profiles/tls/gateway.py`、`app/business/pqc/transport/client.py`、`app/business/pqc/experiments/control.py`、`.plan/environment.lock.json`；前面讨论中已读取的设置组件、experiment-store、模型和AGENTS约定也作为路径依据。
- 文件锁中声明的版本只是构建目标，不能当作实际正在运行的进程已加载该版本的证明。

## 官方技术说明

1. curl APPCONNECT计时是从传输开始到握手完成的累计时间；本包只在明确新连接条件下使用与CONNECT的差值。
   https://curl.se/libcurl/c/CURLINFO_APPCONNECT_TIME_T.html
2. OQS Provider说明区分密码算法可用、TLS启用和OpenSSL原生支持。算法列在liboqs里不表示已完成TLS认证；OpenSSL 3.5+下尤其应检查原生实现与Provider实际启用情况。
   https://github.com/open-quantum-safe/oqs-provider
3. NetEm支持delay/rate/loss，但应用方向、TCP测试位置和内核定时影响结果。三个固定预设的数值是本项目的设计取值，不是来自某个公共网络的实测。
   https://man7.org/linux/man-pages/man8/tc-netem.8.html

这些资料用于解释计量和集成边界，不授权Agent安装任意最新软件或扩大本次范围。具体API/命令选项应先检查锁定版本的help与源码。
