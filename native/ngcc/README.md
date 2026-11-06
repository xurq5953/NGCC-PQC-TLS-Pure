# NGCC Reference C 参数接入

当前覆盖官方签名/KEM 目录中的 75 个算法族、376 个参数集。75 个旧标识保持兼容；DTRU、ZEN 的同参数参考目录已合并。9 个独立密钥交换协议仍保存在独立目录中，不混入 KEM。

`ngcc-pilot/registry.json` 保留原有参数基线；`ngcc-pilot/parameter-registry.json` 是扩展后的参数清单，锁定三个适配分组报告、官方原包摘要、模块摘要和稳定标识。三个分组位于 `ngcc-pilot/adapters/parameters/{signatures,kems,iccs}/`，分别记录来源路径、构建配方、原语结果和原始安全参数。

376 个参数集均完成原生模块构建。原语检查中 340 项通过、21 项失败、15 项超时；失败与超时保留原始证据。各参数自己的安全参数、经典/量子位数与模型数值按原包保留，NIST 最低类别筛选只作用于 NIST 目录。

## 构建与验证

全部 C 构建、执行和测试在 WSL/Linux 中进行。在仓库根目录执行：

```sh
just ngcc-parameters inventory        # 源码目录普查，仅列候选目录
just ngcc-parameters build            # 三个适配分组构建及合并
just ngcc-parameters merge            # 只合并已完成的分组证据
just ngcc-parameters provider         # 构建统一 Reference Provider
just ngcc-parameter-runtime           # 逐参数 EVP 与独立 TLS 验证
just ngcc-parameter-validation        # 发布真实结果，再做 curl/Nginx 验证
```

原生构建、EVP、TLS、应用请求结果分别记录。超出 TLS 长度限制的参数继续注册 EVP 原生接口，TLS 能力关闭；其他原实现失败保留简短原因并允许实验重试。不会修改算法核心、采样、哈希、编码或拒绝语义。

完整运行报告位于 `.runtime/ngcc-parameters/runtime/report.json`，每项保留命令、退出状态、耗时与日志路径。验证进程最多 4 个并发，每项总预算 90 秒；独立测试监听器在结束后关闭。Provider、握手、curl/Nginx 三份报告在 `.runtime/tls-reference/` 下以摘要关联，只有真实通过的结果进入验证清单。

构建与独立验证不会自动重启已有应用服务。重建前应检查是否有进程正在使用该 Provider 前缀。

## 适配与回归

`ngcc-pilot/include/ngcc_adapter.h` 是模块字节 ABI。适配层只处理系统随机数、容量、长度、返回值转换与符号隔离。变长签名保留真实长度。算法源码清单明确选择官方 Reference C 路径，不使用 AVX2/NEON/算法汇编版本。

参数私用码点在签名与 KEM 各自命名空间分配，旧码点与 OID 保留。新参数分配记录保存在扩展清单中。

```sh
just ngcc-format
just ngcc-parameter-unit
just ngcc-parameter-provider-unit
just --justfile tests/benchmark/Justfile reference-check
```

历史单参数阶段的来源与报告仍位于 `ngcc-pilot/reports/` 和原适配目录；当前参数覆盖与运行状态以扩展清单及上述运行报告为准。
