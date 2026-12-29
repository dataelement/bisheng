# 1207 双登录本地集成候选

目标分支为 `feat/cofco-1207-3.0.0-beta1`。此候选用于 1207 后端代码审查与本地验证。

## 连接诊断增量

本地 1207 候选复用 1130 已验证的连接诊断增量。移植前确认三个原有认证和 MCP 文件的语法树与 1130 回退候选一致。移植后逐字节核对三个原有文件、新诊断模块与诊断测试，保留 1207 的托管只读、模拟 TLS 和解析链路。本地组合回归通过 205 项，0 失败、0 错误、0 跳过。使用隔离身份服务与环回环境，真实千问接管及现场环境不在本次本地验证范围内。

## 认证阶段回退增量

把 PR175 同一工作树的回退候选移植到了本地 1207 联调组合。移植前校验三个生产文件和原复用测试的 Python 语法树与回退前 PR175 相同。移植后逐字节核对 `open_mcp/auth.py`、`open_mcp/server.py`、`qwenwork_exchange_service.py` 及两个测试文件与本地 PR175 候选一致。1207 原解析进度、OCR 和依赖保持原状。

主线程实际复跑双登录、换票、旧托管、模拟 TLS、身份上下文和 MCP 服务组合。`fallback-auth-1207.xml` 记录 **184 项通过、0 失败、0 错误**，33.23 秒，2 条既有依赖警告。该证据属于本地验证。网关最终增量、105 HTTPS 与部署、真实千问注入仍待核验。

以下 128 项及 lint 记录属于回退增量之前的集成快照。当前文件摘要以本目录 manifest 为准。

基线：`8d92a1335ee369ab65675576b0a4264ec99f9a95`。其父ddf为1207 `246b67ee7c` 与1130 merged80组合，8d92仅增加PDF/图片解析进度。本候选不回退整个1207树，知识空间服务、解析调度、PDF ETA、OCR及依赖锁保持基线字节。

补丁来源：PR175固定头 `078516ebc73c89669771b8e37638e43356561267`。生产仅 credential_validator、qwenwork_exchange_service、open_mcp/auth、contracts、tools/file五文件；另将已有mcp_enabled的一行说明从只读更新为租户个人访问策略，默认false、schema和运行配置均不变。逐文件摘要见同目录 `dual-auth-1207-source-manifest.json`。

## 测试与证据

| 阶段 | 结果 | 原始本地证据（根目录ignored） |
| --- | --- | --- |
| 未修改生产的1207 + 新双登录测试 | 15 FAIL / 33 PASS，0 ERROR | `.scratch-backup/dual-auth-1207/red-175.xml`、同名log |
| 五文件移植 | 48 PASS | `green-dual.xml`、同名log |
| 新生产 + 尚未迁移的旧1207托管测试 | 21 FAIL / 12 PASS，0 ERROR | `red-legacy-1207.xml`、同名log |
| 双登录、换票、迁移托管及本地TLS组合 | 128 PASS，0 FAIL/ERROR/SKIP，25.21秒 | `green-auth-combined.xml`、同名log |
| 最终格式化与配置说明同步后，同一128项复跑 | 128 PASS，0 FAIL/ERROR/SKIP，24.35秒，2条相同警告 | `frozen-auth-128.xml`、同名log |

两条警告是LangChain旧导入和jieba/pkg_resources弃用。测试使用实际MCP ASGI传输、SQLite员工/租户记录、模拟IAM及外部业务边界；本地TLS用例使用合成凭据。既有无PAT签发、IAM错误、删除/歧义/租户停用、上下文隔离断言保留。旧测试改为显式read范围，写范围行为改由租户策略决定，不删除读入口拒写断言；TLS无效票据保留合法read头，避免在IAM前返回401冒充IAM实际拒绝。

Ruff对10个变更Python文件完成格式化，格式化前后AST一致，六个生产文件最终AST与固定PR175一致。完整lint未通过：31项（RUF001 24、RUF003 3、C408 2、I001 2），按路径/规则/消息与固定PR175诊断完全一致，无新增；未改中文公开描述或扩大补丁以清除此上游债务。证据为ignored `format-proof.json`、`lint-baseline.json`。不能把此结果称为lint或CI通过。

只在本地以既有Python3.11环境运行，不安装依赖。精确命令从此worktree根执行：

```powershell
& ../bisheng-upload-token-1130/src/backend/.venv/Scripts/python.exe -I -B -X utf8 .scratch-backup/dual-auth-1207/run.py --artifact-stem green-auth-combined test/open_api/test_dual_mcp.py test/open_api/test_qwenwork_exchange.py test/open_api/test_managed_mcp.py test/open_api/test_managed_mcp_tls.py
```

runner使用ignored空YAML，预载真实config/BaseService/AssistantUtils，仅为worker提供可导入包路径，未mock认证/授权上下文本体；阻断非回环socket连接，保留本地TLS。该runner和日志不入提交，独立复核可读取。最终字节下同一128项复跑通过；字节/AST核对见manifest，不据此宣称完整仓库/DM/105通过。

## 发布阻塞，不在本候选中修复

1. 实际PKI、105 HTTPS依赖尚缺。后端transport当前没有入站TLS/mTLS限制；IAM的HTTPS只保护出站UserInfo，Host/Origin不替代入站保护。不得用真实员工票据走HTTP验收。
2. entrypoint未显式固定Uvicorn forwarded trust。本地源码默认proxy headers开启，allow-ips取环境变量、缺省回环；运行容器实际命令/环境与可信代理覆盖须主侧另核。仅检查scheme不等于证实TLS/mTLS。
3. 独立托管网关旧源码 `McpTokenExchangeFilter.java:70` 覆盖范围为read，wiring测试断言read；现场cfdac1镜像revision未知，仍需镜像/JAR源码绑定。合成现场负例须证明覆盖伪造范围头、read可用、write拒绝、缺头在IAM前拒绝，保持该网关只读。
4. 本候选不改后端配置、网关、套件、账号/权限、数据库或部署文件。主线程批准前无提交/推送；构建须使用最终审查合并的1207提交及精确现有镜像摘要，不能用1130头整体覆盖API/worker/OCR。

首次checkout发现12个partial-clone缺失blob；已按8d92精确树对象通过GitHub API取回，并逐个验证Git blob SHA。之后Git禁用隐式lazy fetch；未借其他ref、占位源码或业务模拟替代缺失文件。
