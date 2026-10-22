# 单算法适配任务

当前全量集成约束：只接受官方 Reference C 的非 ICCS 运行分支，不使用 AVX2、NEON 或算法汇编版本；不能自行将
`pseudoXOF`、`pseudohash`、`sm3hash` 或 ICCS DRNG 替换为其他算法。
官方算法核心有缺陷时记录 `blocked` 与源码证据，不应用历史 pilot 的算法修复补丁。
当前结果格式、复现入口和集成验收以 `native/ngcc/README.md`、
`ngcc-pilot/registry.json` 及 `adapters/*/result.json` 为准。

分派者填写所有尖括号后交给算法 Agent；未填写的身份或权限不是允许 Agent 自由选择的空间。先阅读同目录 `AGENTS.md` 和 `include/ngcc_adapter.h`。

## 已确定输入

```yaml
task_id: <唯一任务ID>
algorithm: <官方算法名>
kind: <signature或kem>
source_url: <已核验的官方压缩包URL>
archive_path: <本地压缩包相对路径>
archive_sha256: <64位十六进制>
upstream_path: <已解压的精确源码子目录>
parameter_set: <宏名和值、官方参数名称>
hash_backend: <官方运行分支及编译宏；不得只写default>
implementation: Reference C
algorithm_id: <统一分配的ID>
parameter_id: <含必要哈希身份的ID>
implementation_id: <精确实现版本ID>
getter: <统一分配的ngcc_*_get_v1>
write_scope: [<本任务独占目录>]
external_output_files: []
target_stage: primitive
```

默认目标到 `primitive`。EVP/TLS 由集成 Agent 继续处理；若本任务承担集成，分派者必须另行列出允许修改的共享文件及统一码点/OID，不能自行扩大写入范围。

## 本次要交付的内容

- `adapter.c`：容量安全的统一 ABI 包装，不改算法语义；必要的 RNG 桥独立文件保存。
- `build.py` 或等价单命令脚本，以及供父项目使用的 `CMakeLists.txt`；使用明确源码清单。
- `patches/`：确实需要的最小补丁及原因；无补丁时不用创建。
- `evidence.json` 和构建/原语日志：记录实际参数尺寸、入口、源文件与模块哈希，以及六阶段状态。测试随机材料不得落盘。
- `README.md`：精确重建命令、哈希实例、上游问题、包装行为、已验证范围和剩余阻塞。
- `registration-proposal.json`：仅提交名字、种类、尺寸、getter、实现依赖等注册建议，不写共享 registry。未分配的 TLS 码点/OID 留空并说明待集成。

沿 Inspect → Build → Wrap → Primitive 顺序执行。能编译但原语失败时继续定位本目录内可修复的适配问题；若是上游语义缺陷，保存最小复现并报告，不能修改参数使测试通过。构建正常后只做与风险对应的检查，不新增泛化测试框架。

## 交付给集成 Agent 的摘要

```text
算法 / 参数 / 哈希 / 实现：
源码 SHA-256：
模块路径 / SHA-256 / getter：
公钥、私钥、签名上界或密文、共享秘密长度（字节）：
重建命令：
Inspect / Build / Wrap / Primitive / EVP / TLS 状态：
证据文件：
上游及本地变更、阻塞：
```

集成 Agent 串行合并注册建议，复用现有私有 liboqs/oqs-provider，完成 EVP、证书和真实握手验证后再发布相应能力。不得把 `not_run` 改写成成功或用配置名称代替协商观测值。
