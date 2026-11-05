# OPS Digital Signature Algorithm 的 TLS 名称适配修复

后续全算法、证书自动准备与网络适配的检查见 [全算法审计](all-algorithm-tls-audit.md)；下文保留 OPS 修复当时的验证记录。

问题属于中间适配层，原始 OPS 算法代码和字节 ABI 未修改：

- 生成 CA 时把完整算法 ID 拼进 CN，超过 OpenSSL 的 64 字符限制。现用固定长度的标识摘要生成短 CN。
- 原内部注册名有 51 字符，超过 X509 公钥解码器的 50 字节缓冲区；TLS `-sigalgs` 入口又要求名称少于 40 字符。现对超长名字生成带摘要的短别名，OPS 名称为 `ngcc_ops_digital_sig_3e7bffa301c2551a`，共 37 字符。
- 页面原名、算法 ID、模块文件、密钥与签名大小、TLS code point 均保持不变；OID 仍为 `2.25.280050856047542936736878447307821755521`，已有证书仍可由新别名正确解码。

验证记录：

- 5 项登记边界检查通过，覆盖短名称、超长名称区分和原 OID 保留。
- 44 项接口与 TLS 策略检查通过，覆盖超长标识的 CN 和测试证书复用时必须执行当前 provider 的证书验证。
- 当前运行时实际完成 93/101 个 TLS 组合；另外 8 项保留各自失败记录。握手通过的组合全部通过 HTTPS，共 93/93。
- OPS 本身完成了 PQC CA、服务器证书、主机名验证、TLS CertificateVerify 和应用数据验证。[正式证书记录](ops-certificate.json)。

本轮完整握手检查复用了此前生成的证书作为输入材料，并使用当前 provider 重新验证证书链、建立全新 TLS 连接及执行 HTTPS；没有复用此前的握手通过结果。运行时报告在本地 `.runtime/tls-reference/`，命令日志为 `.runtime/ops-handshake-final.log`、`.runtime/ops-application-final.log`。

页面验收完成：[真实页面记录](ops-ui-regression.json)。实验组 `77c82675-8b1f-4492-a186-af8f18f2cd6d` 使用纯 PQC TLS、OPS 身份认证和 Amoeba KEM，确认 100/100 条模拟消息，状态为 `completed`，无页面异常。菜单响应 175 ms，提交 574 ms。服务已通过正式生命周期重启并保持运行。
