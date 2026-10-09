# P08 布局准备交接（不是阶段验收）

P02 后允许的布局准备已由两个 GPT-6-luna xhigh 子任务返回：payment/workbench.vue 和 dashboard/cockpit.vue、modules/acceptance-curve.vue、comparison-panel.vue、processing-chain.vue、observed-run-details.ts。纯props和emits，未接API、未造假实验数据，未注册路由，未产生P08 PASS。主Agent静态审阅，待P07当前PASS后继续正式P08集成与类型/浏览器验收。

已知后续事项：private frontend copy无root contracts sibling；应在P08 service/pqc 中镜像P02生成边界且逐字节校验，将页面import统一接该边界，避免更改冻结Vite配置。P08 prep锁由持有者释放，正式阶段重新取锁。
