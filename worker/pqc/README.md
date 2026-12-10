# TLS 实验 Worker

受管服务通过 `worker.pqc.engine` 执行统一 TLS 实验队列。Worker 取得独占租约后恢复中断的实验，并按组配置执行目标成功轮次或计划传输周期。停止信号通过当前租约跟踪仍在运行的传输进程。

启动、停止和查看状态使用 [WSL 部署](../../docs/wsl-native.md)或[便携部署](../../docs/portable-deployment.md)提供的入口。采样方式见 [实验使用说明](../../docs/benchmark/USAGE.md)。
