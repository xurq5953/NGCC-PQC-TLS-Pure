# 金融业务设置

入口仍为 `/pqc/payment/workbench`（`PqcPaymentWorkbench`）。入口装配金融专用 Vue 3 / TypeScript 组件，不改动通用 Benchmark、TLS 设置、结果页、路由或后端契约。

设计依据：[参考 HTML](financial_business_settings.html)、[原始实施 Plan](Financial_Business_Settings_Plan.md)。这两个文件保留用户提供的参考版本；HTML 的本地存储与交接弹窗仅属于原型，正式页面通过现有 Dataset API 保存并直接导航到 TLS 设置。

## 实现对应

- P01：`web/src/features/financial-business/` 内的场景卡、业务表单、通信负载、报文预览、右侧摘要；仅替换原金融入口。
- P02：`payload.ts` 提供三类版本化 JSON 报文、有限模板、自动 seed、条目粒度、自然/固定 UTF-8 大小、旧付款与未知载荷展示。
- P03：`useBusinessDraft.ts` 和 `BusinessDatasetDrawer.vue` 调用现有 `createDataset`、分页 `dataset`、列表与删除接口。保存记录不可变，编辑使用新草稿；读取失败时阻止交接，不替换随机数据。
- P04：网络和目标轮次直接编辑原 experiment store；下一步保存当前 100 条报文并选择服务器返回的 ID，然后导航 `/pqc/benchmark`。本页不写入 TLS 模式、库、KEM、认证算法、安全等级或经典组。
- P05：样式和 SVG 来自原型，限定在 `.financial-business` 内。复用应用已有导航；窄屏摘要移至下方，表格仅在自身容器滚动。原型导航、顶栏、步骤条未重复渲染。

## 行为与限制

每份 Dataset 固定 100 条报文，每轮请求仍为 100 条；每条原文最多 3072 B。粒度只改变报文内部的业务条目。目标轮次 1–100，网络为 `local` / `delay20` / `limited`，逐轮新建连接并串行执行。

固定大小以 `test_extension` 字段中的 ASCII 补齐；字段无法容纳时提示增大档位，不截断业务数据。展示范围和总量均取自实际原文 UTF-8 字节；摘要按每个 TLS 算法组合、包含已选网络计算，不计协议开销或额外失败补采。

历史样本通过现有分页接口逐页读取并保留原始 Base64、字节数和 ID，不从报文反推完整生成参数。非 UTF-8 历史数据展示其 Base64，复制与导出保留原字节编码。新建编辑草稿使用当前场景保留的表单设置，不声称无损恢复历史生成配置。

本页不执行付款、清算、风控决策或 TLS 实验，也不增加 mTLS、并发、连接池或迁移评估。

## 复现检查

在项目的 WSL 环境运行：

```bash
export PATH="$PWD/.runtime/tools/node-v24.16.0-linux-x64/bin:$PWD/.runtime/tools:$PATH"
just --justfile tests/financial-business/Justfile check
just --justfile tests/financial-business/Justfile browser
```

`check` 将当前前端复制到 `/tmp/ngcc-financial-check.*`，复用现有依赖并执行项目 `just check frontend`，避免格式化其他 Agent 的源码。检查包含 Oxlint、ESLint、Oxfmt、vue-tsc 和全量前端 Vitest。

`browser` 在独立端口启动真实入口组件和现有 TLS 页面，使用真实 `benchmark-api.ts` 函数及隔离的合成 Dataset transport。覆盖三场景、粒度/容量、实际大小、JSON 弹窗/复制/导出、API 错误、保存/分页复用/删除、TLS 交接和通用业务组件。检查 1600、1440、1024、768、390 像素宽度，截图及结果保存在 `.runtime/financial-review/`。测试不会启动 TLS 或访问真实业务数据；不能据此声称完成了在线后端或真实 TLS 执行验证。

2026-11-05 前端门禁结果：13 个测试文件、101 项测试全部通过；类型检查通过，Oxlint 无警告和错误，ESLint 无错误。现有 cockpit / comparison / 旧 workbench 模块保留 8 条既有 ESLint 警告。日志：`.runtime/financial-check.log`。

2026-11-05 导航切换修复：工作区导航壳由 `BaseLayout` 持续挂载，业务、TLS、结果页面内的壳在已有父壳时只渲染内容，路由动画仅作用于右侧内容区。保留 TLS 页按内容宽度控制窄屏操作栏的行为。新增回归检查三页往返时侧栏、顶栏始终为同一 DOM 节点，文档没有重载。更新后的前端门禁为 13 个文件、106 项测试通过，浏览器回归及 TLS 窄屏按钮检查通过；日志为 `.runtime/navigation-check.log` 和 `.runtime/navigation-browser.log`。
