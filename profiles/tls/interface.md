# TLS 实验网关接口

- `reference_bindings` 提供实验证明的组合和试验绑定。
- `reference_materials` 根据 TLS 库和身份认证方案提供证书及信任锚。
- `benchmark_gateway` 负责绑定解析、网关生命周期、接收端认证和连接观测。
- `runtime.credential_files()` 提供发送端和网关各自的受控凭据文件。初始化由部署流程完成。
- `benchmark.transport` 和 `benchmark.persistent_transport` 分别执行协议计时与传输周期测量，共用实验接收端。

当前采样策略与指标说明见 [实验使用说明](../../docs/benchmark/USAGE.md)。
