# TLS 实验网关

统一 TLS 后端根据所选 TLS 库、密钥交换、身份认证和网络配置构建绑定。网关将受控请求转给实验接收端，由 Worker 执行采样并记录观测结果。

证书由 `reference_materials.py` 按后端生成和管理。安装流程提供接收端凭据，实验结果和数据集存放在项目的私有运行目录。运行入口和依赖见 [WSL 部署](../../docs/wsl-native.md)和[便携部署](../../docs/portable-deployment.md)。

```bash
just --justfile profiles/tls/Justfile prepare-benchmark-leaves
just --justfile profiles/tls/Justfile qualify-benchmark-bindings <实验组 ID>
```

准备命令生成当前登记后端的测试证书材料。验证绑定使用目标实验组，要求受管 Worker 和对应网关已经就绪。
