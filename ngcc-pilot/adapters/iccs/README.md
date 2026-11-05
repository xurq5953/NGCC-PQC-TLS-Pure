# NGCC 官方 ICCS Reference C 适配

本目录覆盖 51 项候选：此前因 ICCS 路径排除的 48 项，加上 Mithril、Octarine 的 Reference ICCS 路径和 DKEM 的原始 ICCS 路径。22 项签名、29 项 KEM 均已完成模块构建、描述符加载和字节 ABI 映射。原始归档、参数目录和源码摘要见 `catalogue.json`、`result.json` 与 `evidence/`。

算法主体保持原始提交内容。适配层转换 `sig_*` / `kem_*` 或原包 NIST 风格 API 的参数顺序、长度与返回值，隔离内部符号，以系统熵初始化原有 ICCS DRNG，并序列化原包的共享状态。签名保留实际输出长度；KEM 共享秘密不截断、不补齐、不额外散列。所有 C 构建与运行均在 WSL 中完成，使用基线 x86-64 编译参数，不启用 AVX2/NEON/算法汇编。

构建适配包括官方 Makefile 源码清单、参数宏、共享目录、C 链接声明和计数器等接口兼容项。CS 的声明顺序由外部兼容头处理；Octarine 的测试计数器由桥接文件提供；SQIsign2D2、SQIsignTriangle、CTL 链接已有的无汇编 GMP；SQIsignTriangle 使用原包 `ref` 目标；DKEM 使用原包 `DKE_FORCE_SCALAR` 与 `DKE_HASH=0`。DOVE 从原始 ZIP 的 Reference RAR 解包，当前使用 Windows 7-Zip 解包，C 编译仍全部在 WSL。

运行诊断单独保存：当前 45 项通过、6 项失败。失败项为 CS、DOVE、SQIsign2D2、Tins、TSUOV、UVW signature，涉及截断签名检查、签名/验签、篡改拒绝和上游断言等。它们仍保留 `adaptation_status=pass`；没有将失败结果改写成通过，也不因这些结果撤销实验接入。

MORNING-ATLAS 的官方 `sig_sign` 返回长度包含消息长度，`sig_verify` 还会写入消息缓冲区。通用适配器曾按 detached 签名长度和只读消息处理，造成非空消息签名被适配层判错。这是接口转换问题，不能归为官方算法缺陷。当前通过该算法专属编译宏转换输出长度，并给验签提供“签名 + 消息”及独立可写缓冲区；原始算法源码不变。修正后原语、证书生成和实际 TLS/HTTPS 验证通过。

登记明确提供 `uses_iccs=true`、`hash_backend=ICCS`、`experimental=true`，页面显示 ICCS。`euf_cma` / `ind_cca` 为 false。ICCS 项不宣称安全类别；provider 必需的内部强度桶与官方安全声明分开。接口适配、运行结果和安全性质不是同一状态。

从仓库根目录执行：

```sh
.runtime/tools/just --justfile ngcc-pilot/adapters/iccs/Justfile discover
.runtime/tools/just --justfile ngcc-pilot/adapters/iccs/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/iccs/Justfile check
.runtime/tools/just --justfile ngcc-pilot/Justfile collect-reference --write
.runtime/tools/just --justfile ngcc-pilot/Justfile audit-adaptation
```

`candidate '<算法原名>'` 只构建自己的目录，`merge` 合并候选结果；`remaining` 继续构建未完成项。`discover` 保留原始候选范围，发布新注册表后仍能重现全部 51 项。下载包和源码解压目录不提交 Git，来源与 SHA-256 由清单保留。

更新 TLS provider 前先停止使用该前缀的服务。公共 TLS 构建入口见 `native/tls_reference/Justfile`。`materials` 在独立进程中准备 NGCC 签名证书，逐项保留成功、失败或超时；未准备成功的实验签名不占用服务监听器，其他算法可以正常启动。页面仍允许选择已登记的实验算法，具体失败由实验进度和结果报告。
