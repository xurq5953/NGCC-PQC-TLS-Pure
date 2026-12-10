# F04 handoff

- 基线沿用F01–F03；未改变旧P10的20443/21443、冻结二进制、历史Profile或验收摘要。
- 新材料：`profiles/tls/benchmark_materials.py`；网关/注册：`benchmark_gateway.py`、`benchmark_profiles.json`。
- 复用现有OpenSSL3.5.9原生ML-DSA-65，不新建密码栈；规则来源见[oqs-provider 0.11说明](https://github.com/open-quantum-safe/oqs-provider/blob/0.11.0/README.md#using-with-openssl-350)。
- 实际curl为8.14.0-DEV（libcurl8.14.0-DEV，OpenSSL3.5.9），Nginx1.28.3；default/oqsprovider0.11.0已加载。
- `_runtime_facts`检查锁定二进制、所有已登记库及实际版本/链接；缺少库或加载前缀不同即拒绝。
- ML-DSA-65公钥OID为2.16.840.1.101.3.4.3.18，实际TLS方案mldsa65；ECDSA为ecdsa_secp256r1_sha256。
- 两个新叶子保存在私有`benchmark/gateway/certificates/`，普通启动只验证并复用，不重新生成。
- 两者共用原ECDSA P-256 CA、SAN、365天有效期策略、serverAuth/digitalSignature；发送一个叶子，根仅作信任锚。
- 因此标明“ML-DSA叶子认证 + ECDSA CA”，不声称完整后量子信任链。
- ECDSA绑定：bench-ecdsa-x25519:22443、bench-ecdsa-x25519mlkem768:23443。
- ML-DSA绑定：bench-mldsa65-x25519:24443、bench-mldsa65-x25519mlkem768:25443。
- 每个监听只配置自己的一个叶子，保持相同TLS1.3/HTTP1.1/cipher/信任与新连接策略。
- 登记诊断使用显式CA/hostname验证、trace中CertificateVerify实际方案和实际叶子DER指纹；不在正式组前预热。
- `benchmark/registration.py`仅为显式本地资格登记，通过同一Store、托管worker和唯一engine运行4Case×1轮。
- 资格组`7142d28b-5049-4fa0-8e6d-7eb803867251`确认400条；只有诊断及100条完整链路均通过才公开available。
- 历史验收复核：`uv run --offline python tests/benchmark/run_f04_live.py --group-id 2ea2202d-0d7c-4b8d-8faa-7da160e4b69b`（私有uv环境设置见USAGE）。
- 正式组`2ea2202d-0d7c-4b8d-8faa-7da160e4b69b`：12Case/60轮/6000条确认，全部成功，runtime_id只有一个。
- 全部使用F03的namespaces-v1与三个固定预设；结束后网络lease关闭，未补跑或替换失败样本。
- 错误CA夹具对四个绑定全部返回curl60；它不是公开故障注入功能。
- F03组`8bac57fd-9ed1-4ebe-9013-dad61d680d18`的30轮/3000确认及全部历史统计保持不变。
- 实际叶子/发送链DER大小：ECDSA468 B、ML-DSA-65 2352 B；不是整个握手线上流量。
- 结果分离configured、probe和observed；正式curl未单独采集完整CertificateVerify，observed=null、reason=not_exposed_by_transport。
- 锁定curl源码只取得peer signature type NID；没有把它或登记probe冒充每连接完整TLS方案实测。
- 认证多选仍默认只选ECDSA；总体/阶段/详细沿用同一结果，认证比较固定其他维度，CSV/JSON保留认证与证书字段。
- 最终浏览器通过认证默认/多选、认证比较、1366/820布局、两种只读下载及手动基线；分析写请求为0。
- 当前纯模式验证命令：`uv run --offline python tests/benchmark/pure_f02_live.py --authentication-id auth-nist-mldsa65`。
- 纯模式组`8ecda84d-a722-472b-8e4f-0759ce5f5f8e`确认100条；worker/receiver导入阻断器均为0违禁模块，未重绑定密码栈。
- 纯前端关闭两个VITE装配开关并生成sourcemap后，`check_pure_bundle.py`验证1823个源码条目、0支付/旧历史模块。
- 相关21项核心/统计/配对测试、前后端及扩展类型检查通过，前端40项测试通过；保留9项原有lint warning。
- 启动修复包括Unix socket与TLS端口共同就绪；安全状态检查依据已登记配置端口，不受待部署注册表修订影响。
- 通用/付款页读取同一60轮组统计相等；旧历史可读，F03历史网络分析再次验证0写请求。
- `.gitignore`为两份实际修改的Vite插件源码添加精确例外，保证可选页面排除逻辑可审阅。
- 未采集TLS内部KEM/认证CPU时间、完整握手线上字节及TCP重传字节；未自动提交或推送。

2026-10-21启动恢复修复：WSL重启后，旧manager恢复未覆盖benchmark网关的owner/socket，导致部分启动。新增网关恢复仅在旧PID及进程组消失、配置摘要和socket归属吻合、端口与Unix端点均无活动时保留归档，不发送进程信号或更改实验结果。受控start显式恢复已安装固定helper的易失运行状态，内核及模块校验失败仍拒绝启动。

本次验证：模拟私有`/run`目录缺失后原`experiment.sh start`成功，restart、重复start及status均成功，Windows登录HTTP200；四个TLS绑定可用，三个网络预设实测RTT约0.049/40.099/100.279ms，诊断namespace已清理。原F03组仍为30轮/3000确认。新增9项恢复测试；`just check backend`最终572通过、1跳过（18项子测试通过，1项依赖弃用警告），生命周期21项通过，扩展类型检查零错误。旧回归测试引用已跟随既有legacy worker与共享传输模块拆分，保留原断言。
