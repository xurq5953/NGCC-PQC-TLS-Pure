# 第一阶段本机演示

项目复用 FastSoyAdmin，提供模拟付款工作台和实验驾驶舱。真实计算路径是 C 签名 → OQS curl → TLS 1.3 → OQS Nginx → 原后台银行路由 → C 验签 → 模拟指令受理。浏览器负责控制与展示，不直接执行付款链路。

在 `Ubuntu-24.04` 的绑定仓库 `/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS` 执行 `./.runtime/tools/just --justfile deploy/phase1/Justfile start-demo`，打开 `http://127.0.0.1:19528`。这依赖已准备并校验的本机环境；首次初始化步骤见 OPERATIONS.md。

正式验收结果以 `.plan/evidence/P10.json` 和当前只读路由为准。FIRST_STAGE_ACCEPTANCE.md 列明证据入口，KNOWN_LIMITS.md 说明范围。运行包不包含演示口令、私钥、业务数据库或 Windows 字体字节。
