"""Derive P08's root-owned handoff only from its completed formal evidence."""
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
evidence = json.loads((ROOT / ".plan/evidence/P08.json").read_text(encoding="utf-8"))
assert evidence["status"] == "PASS" and all(gate["status"] == "PASS" for gate in evidence["gates"])
total = sum(gate["assertions"] for gate in evidence["gates"])
rows = "\n".join(f'|{gate["id"]}|PASS|{gate["assertions"]}|`{gate["log"]}`|' for gate in evidence["gates"])
text = f"""# P08 正式交接

当前源码上的六项必需门禁全部 PASS，共 {total} 项断言；测试时间 {evidence['tested_at']}。唯一正式状态来源为 `.plan/evidence/P08.json`，其源码、P07 依赖证据和真实产物 SHA-256 由统一运行器绑定；未提交或推送 Git。

|门禁|结果|断言|真实日志|
|---|---|---:|---|
{rows}

范围为 `web/src/views/pqc/`、`web/src/service/pqc/`、`tests/ui/pqc/` 及已经批准并完成上游 C08 复核的菜单/角色、生成路由与接口接入。三个菜单与 self 范围 R_PQC_OPERATOR 的 14 个既有控制/产物 API 种子已获用户明确批准；没有自动给既有用户分配业务角色。共享文件由 root 统一修改。

真实验收使用原登录表单、Playwright 1.59.1/Chromium、原连续 worker、C 签名验签、OQS curl、两种 TLS 网关与持久化 Acceptance/Attempt/RunResult。G01 为 100 笔成功运行；G02 为 1000 笔刷新恢复、远端第 2 页（每页最多 50 行）和同 Run 认证取消；G03 为实际不可用算法注册发现与真实 NATIVE_UNAVAILABLE 预检拒绝；G04 为 23 个精简前端用例及额外边界断言；G05 对照同 Dataset 的经典与混合 TLS 两个真实 Run，并核对精确绑定与证书公开事实；G06 完成原 Just 类型检查、构建及 1440×900 / 1280×720 页面截图。

验收实际修复了 Naive UI 选项语义、输入提交、URL 恢复竞态、服务端分页及 terminal/history 同 Run result 重复并发读取。浏览器入口逐用例同步当前源码；Guard 窗口自然到期后才进入独立场景，未删除限流键、修改安全策略或降低每秒 summary 轮询。新增并发缺陷回归包含在已通过的 23 用例中，独立审查见 `.plan/reviews/P08-result-singleflight-review.json`。

子智能体使用用户指定 GPT-6-luna / xhigh 进行实现与独立验收审查；执行环境最多提供 root 加 3 个并发工作槽，因此采用多轮复用。原始失败记录与严格身份验证后的恢复报告均保留。最终门禁结束后自己的浏览器、Vite 与 worker 已回收，阶段及测量占用已释放。

已知限制：合成付款指令受理不表示到账；混合密钥建立仍使用经典 ECDSA 证书；缺测值保持 UNKNOWN/null。Dataset generate/freeze/restore 使用有界完整 DTO，明细显示与高频读取分页为 50。当前只验收绑定的 WSL/CPU/浏览器环境。系统字体仅以私有配置引用，不导出字体字节。

下一个可执行主 Plan 为 P10（P08、P09 已通过）：固化项目启动/停止/健康检查/受控重置、准备离线材料、执行一次隔离网络完整演示并整理第一阶段交付。P10 准备稿不构成正式 PASS。
"""
(ROOT / ".plan/handoffs/P08.md").write_text(text, encoding="utf-8", newline="\n")
changes = ROOT / ".plan/changes/P08-final-ui-repairs.json"
value = json.loads(changes.read_text(encoding="utf-8"))
value.update(status="FORMAL_PASS", formal_pass=True, evidence=".plan/evidence/P08.json", tested_at=evidence["tested_at"], assertions=total)
changes.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
print(json.dumps({"plan": "P08", "status": "PASS", "assertions": total, "handoff": ".plan/handoffs/P08.md"}))
