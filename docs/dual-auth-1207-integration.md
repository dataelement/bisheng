# 1207 双登录本地集成候选

目标分支为 `feat/cofco-1207-3.0.0-beta1`。此候选用于 1207 后端代码审查与本地验证。

## 连接诊断增量

本地 1207 候选复用 1130 已验证的连接诊断增量。移植前确认三个原有认证和 MCP 文件的语法树与 1130 回退候选一致。移植后逐字节核对三个原有文件、新诊断模块与诊断测试，保留 1207 的托管只读、模拟 TLS 和解析链路。本地组合回归通过 205 项，0 失败、0 错误、0 跳过。使用隔离身份服务与环回环境，真实千问接管及现场环境不在本次本地验证范围内。

## 已提交205项快照之后：取消与断开本地增量

本轮父快照为 `a577b619a09824cd1ad6b5b65130e6423faeb1ee`，保留上述205项历史结果。生产仅修改 `open_mcp/server.py`：显式捕获 `asyncio.CancelledError` 设置安全诊断分类后立即重新抛出。写调用已进入时为 `unknown/write_outcome_unknown`，其余为 `unknown/response_delivery_unknown`。不改变认证、权限、租户、工具参数或业务执行逻辑；无重试，既有审计 result/error_code 保持原语义。`auth.py` 原有发送异常捕获、传播和传输结果未知分支无需修改。

新增6项使用现有真实 MCP SDK、ASGI认证链、SQLite合成员工及模拟IAM。只在业务执行外部边界和ASGI发送端注入合成行为：

- 读取/写入结果已生成但响应体尚未送达时，发送端分别抛出 `OSError` 或 `CancelledError`；连接一旦关闭，后续发送仍拒绝。断言异常传播、业务只调用一次、传输结果未知而非成功、既有工具成功审计保留。
- 读取/写入调用进入后，以事件同步取消真实请求任务；等待SDK生命周期清理，断言取消传播、执行协程清理、单次调用、工具与传输均记录未知，读取不误报写入未知。既有失败审计 result 为 failed、error_code 为 null，身份方式及关联字段保留。

证据均在 ignored `.scratch-backup/dual-auth-1207/`：首轮 `cancellation-red` 为3失败/2通过，其中两项是断开夹具未持续拒绝后续发送、另一项早于SDK清理做断言，不能作为生产缺陷证据。修正夹具后旧生产字节的 `cancellation-red-corrected` 为 **1失败/4通过/0错误（16.05秒）**，仅工具取消诊断分类断言失败；最小修复后的 `cancellation-green` 为 **5通过/0失败/0错误（12.05秒）**。随后补读取取消对照，完整旧205项加6项的 `cancellation-regression-211.xml` 为 **211通过、0失败/错误/跳过（46.61秒，2条既有依赖warning）**。改动两Python文件Ruff lint/format及diff检查通过；摘要以本轮manifest为准。

复现使用既有隔离runner，不读取运行环境凭据，不访问105或正式端点：

```powershell
& ../bisheng-upload-token-1130/src/backend/.venv/Scripts/python.exe -I -B -X utf8 .scratch-backup/dual-auth-1207/run.py --artifact-stem cancellation-regression-211 test/open_api/test_dual_mcp.py test/open_api/test_qwenwork_exchange.py test/open_api/test_managed_mcp.py test/open_api/test_managed_mcp_tls.py test/open_api/test_mcp_auth_probe.py test/open_api/test_mcp_diagnostics.py test/open_mcp/test_access_context.py test/open_mcp/test_auth.py test/open_mcp/test_server.py
```

范围限制：发送异常为合成ASGI边界，不是真实TCP断连、反代或桌面客户端验收；业务执行边界被隔离，不证明数据库已经提交，也不证明断开使后台业务立即停止。SDK任务可能到生命周期清理时才取消，因此审计断言在清理后读取。只标记写入结果未知，不自动重试、不宣称回滚。未扩展SDK自身的错误响应/全局日志策略；敏感标记不进入本次结构诊断或loguru消息的断言，不代表所有第三方日志均已审计。源字节与父快照差异以manifest的本地增量段为准，本轮未提交、推送或部署。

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

## WorkBuddy 企业连接器接入补充

新增的 `/api/v2/mcp/workbuddy` 与现有 `/api/v2/mcp` 共用工具实现及权限上下文，由独立鉴权处理。配置位于 `open_mcp.workbuddy`，默认关闭。联调时填写测试企业的 `enterprise_id`、自建应用 `client_id`、通过受控方式注入的 `client_secret`、目标知源 `tenant_id` 及测试 HTTPS `upload_origin`。

后端先向腾讯 `introspect` 验票，再用同一员工令牌查询 `userinfo`。只接受两处 `tid` 和 `sub` 一致时返回的 `alias_id`，并按现有网页登录的规则精确匹配已启用企微账号的 `external_id`，确认员工属于配置的知源租户。不再使用 `employee_bindings`。缺少别名、账号未同步或停用、租户不匹配时拒绝访问，验票服务不可用时返回 503。 [腾讯云 WorkBuddy 用户信息契约](https://cloud.tencent.com/document/product/1831/134453)

启用时必须显式填写 `open_mcp.workbuddy.tenant_id`。如果旧配置省略了该值，升级前应补上已核实的目标租户，否则 WorkBuddy MCP 会返回 503。其他入口可继续使用。

开通自动匹配前，须核对 WorkBuddy 企业字段映射，把受信企微目录的 `userid` 同步为 `alias_id`，并确认员工不能在 WorkBuddy 自行改写这一字段。使用同一员工的脱敏验票记录及知源目录记录核验企业、来源和字段对应关系。腾讯把这两个字段分别定义为企业别名和企微成员 ID，接口契约未保证它们的值自动相等。 [腾讯字段映射](https://cloud.tencent.com/document/product/1831/138259)

可以通过 `scripts/build-workbuddy-sso-suite.py <旧版 ZIP> <新测试 ZIP> --connector-source <测试连接器 source>` 派生免登测试版。安装原 OAuth 套件的员工可继续使用原连接器。中粮测试环境的请求头、签发方、密钥注入和验收步骤见 [WorkBuddy 双入口部署](cofco-workbuddy-1207.md)。
