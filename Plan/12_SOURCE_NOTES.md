# 官方来源与核查边界

以下为本次编制实际检索的官方来源。它们证明现有组件的接口/集成能力，不证明用户本地已经构建成功。实施时必须以 P01 冻结的 commit/版本为准；本包不把上游 main 的当前结构当永恒不变。

|编号|来源|仅用于核查的事实|
|---|---|---|
|S01|https://github.com/sleep1223/fast-soy-admin|现成全栈框架、业务模块结构、代码生成与实际分支；当前main是骨架，web由独立前端维护，不能保证历史首页文件存在|
|S02|https://github.com/open-quantum-safe/oqs-provider|算法可用与TLS可用的区别、OpenSSL 3.5+原生PQC对注册的影响|
|S03|https://github.com/open-quantum-safe/liboqs|原生C接口、示例和测试；具体参数/实现以冻结头文件为准|
|S04|https://github.com/open-quantum-safe/oqs-demos|curl/nginx现成集成；仓库部分支持，不保证所有子工程可用|
|S05|https://nginx.org/en/docs/http/ngx_http_ssl_module.html|ssl_curve为协商group观察点，ssl_curves为客户端支持列表；具体变量有版本限制|
|S06|https://curl.se/docs/manpage.html|time_appconnect/time_total/num_connects等口径，以及请求与证书校验选项|
|S07|https://openquantumsafe.org/liboqs/api/doxygen/options-for-configuring-liboqs-builds.html|OQS_DIST_BUILD和CPU特性调度；不能仅凭CPU支持就宣称实际命中AVX2|
|S08|https://github.com/open-quantum-safe/oqs-demos/blob/main/nginx/USAGE.md|OQS Nginx使用方式；端口和镜像示例不是用户环境已存在的资源|

本计划中的数据模型、目录scope、签名字节协议、状态机、门禁ID、执行顺序、fresh_per_packet策略和安全边界，是针对本项目制定的设计，不是假称上述开源项目已提供的现成功能。

没有引用本机用户的第三方私有源代码；实际国产候选版本待P01/P04从授权路径确认。未向用户仓库提交修改、未安装依赖、未执行任何真实PQC/金融原型测试。本次实际执行的检查仅包括计划包文本/索引/路由脚本测试与写入校验，见审查报告。
