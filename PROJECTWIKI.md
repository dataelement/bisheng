# PROJECTWIKI

本文档记录中粮定制功能。仓库级文档见 `docs/` 和 `features/`，变更记录见 [CHANGELOG.md](./CHANGELOG.md)。

## 1207 MCP 双登录集成与本地增量

已提交的诊断快照固定为 `a577b619a09824cd1ad6b5b65130e6423faeb1ee`。其后仅本地补充取消/断开测试及工具层 `CancelledError` 诊断分支：取消仍传播，已进入写调用标记结果未知且不重试；读取取消不标记为写入未知。传输发送失败分支原已覆盖，无需修改认证层。原业务审计的 result/error_code 语义保留，诊断字段按未知结果补齐。该增量未提交、推送或部署；历史128/184/205项证据属于各自原快照，新增证据见[集成记录](docs/dual-auth-1207-integration.md)。

本轮旧205项加6项合成断开/取消测试共 **211 PASS、0 FAIL/ERROR/SKIP（46.61秒，2条既有warning）**；改动两Python文件的Ruff检查、格式检查及diff检查通过。源/测试摘要与实际XML摘要见[manifest](docs/dual-auth-1207-source-manifest.json)的 `cancellation_local_delta`；不把合成ASGI断开等同现场TCP/客户端验收。

1207 连接诊断候选沿用 1130 的请求编号、认证阶段、MCP 就绪和 503 归因。记录写入结果未知，不触发重试。[集成记录](docs/dual-auth-1207-integration.md)

本地候选新增同一请求携带两种凭据的处理。网关使用后端无业务体的认证回执判定 SSO 是否明确失效，OAuth 回退保留原授权范围。有效 SSO 下的业务拒绝、身份服务故障和写入结果未知均不触发回退或重发。1207 后端组合回归 184 项通过，覆盖实际 ASGI 传输及模拟身份服务。

基线固定为 `8d92a1335ee369ab65675576b0a4264ec99f9a95`，保留1207 PDF/图片解析进度及此前ddf组合；移植PR175头 `078516ebc73c89669771b8e37638e43356561267` 的五个生产文件。现有 `mcp_enabled` 描述由“只读”同步为租户个人访问策略，只有说明变化，字段和默认关闭值不变。未整树回退到1130、未改运行配置、依赖、迁移或OCR。

普通OAuth MCP个人凭据逐请求复核账号/当前租户，HTTP普通凭据与服务账号缓存保留。托管SSO复用同一授权上下文、实际权限和工具；严格要求单个合法 `X-Bisheng-Scope-Limit`，缺失/重复/未知范围在IAM前拒绝。租户关闭写权限时仍只读；独立只读网关必须继续覆盖为 `knowledge:read`，不扩大它的权限。上传凭证仅托管请求返回经过格式校验的 `upload_origin`，后续上传、替换、取消沿用已有接口与一次性凭证规则。

真实本地测试（实际MCP ASGI传输、SQLite员工目录、模拟IAM和业务外部边界）：原1207生产代码新增双登录测试15 FAIL/33 PASS；移植后48 PASS。旧1207托管测试未迁移时21 FAIL/12 PASS，迁移显式只读范围头后四模块组合128 PASS，0 FAIL/ERROR/SKIP，25.21秒，2条依赖弃用警告。既有身份隔离、无PAT签发、IAM/TLS和原件/确认快照断言保留；这不是105、真实企业SSO或真实桌面客户端验收。复现方法、逐文件SHA和未完成门禁见[集成记录](docs/dual-auth-1207-integration.md)。

真实SSO发布仍阻断：后端没有可证明的入站TLS/mTLS限制，出站UserInfo HTTPS与Host/Origin检查不构成入站保护。Uvicorn转发头信任的实际运行值、PKI和105 HTTPS链路尚未核实；禁止用真实员工票据验证HTTP。独立托管网关旧源码显式添加只读范围头，但现场镜像revision未知，仍须镜像/JAR来源绑定及合成只读/拒写/缺头负例，不能仅据源码判现场兼容。

最终格式化与配置说明同步后，同一128项复跑仍全部通过（24.35秒、2条相同警告）。Ruff格式化AST等价；完整lint保留与PR175完全相同的31项诊断，未声称lint或CI通过。

## WorkBuddy MCP 应用免登

WorkBuddy MCP 先验证员工令牌，再核对同一企业、同一员工的用户信息。账号匹配采用企微来源与 `alias_id` 对应的 `external_id`，仅允许配置租户中的有效员工。 [接入配置](docs/dual-auth-1207-integration.md#workbuddy-企业连接器接入补充) · [变更日志](CHANGELOG.md)

## 托管 MCP 免登（原只读配置继续保持只读）

千问办公服务端托管连接器按当前员工注入 SSO 凭据，毕昇仅为本次请求建立身份。不同于旧版换票，该方式不创建或轮换 PAT、不签发网页登录会话，也不依赖桌面 Skill 继承环境变量。无数据库迁移。

### 认证与权限

[传输认证](src/backend/bisheng/open_mcp/auth.py)仅在 MCP 的 POST 请求中接收单个 `X-Qwenwork-SSO-Token` 裸值及单个合法范围头。与 `Authorization`、代办身份或终端用户头混用时拒绝，不回退到其他账号。认证头与 Cookie 不交给下游工具。仅带原有 Bearer 的MCP请求复核当前个人身份。

[员工身份校验](src/backend/bisheng/open_api/domain/services/qwenwork_exchange_service.py)对每个托管请求访问一次 HTTPS UserInfo，不使用原换票的身份缓存。仅接受成功的 2xx JSON 响应，按已配置来源和同步标识匹配唯一账号。已删除的候选账号也参与歧义判断，不作为登录主体。校验当前租户绑定、租户状态和 Redis 停用标记，不自动建号。不能仅凭员工编号或邮件地址授权。

[授权上下文](src/backend/bisheng/open_api/domain/services/access_context.py)执行全局与租户个人令牌开关、数据范围和实际用户权限检查，并取凭据权限与范围头的交集。原独立只读网关仍固定发送 `knowledge:read`，即使租户开放写权限也无法通过该只读入口发现或调用写工具；其他读写连接器仍须租户策略与实际权限均允许。工具审计保留实际用户和租户，`credential_id=0` 表示本次没有持久化凭据。请求结束后清理上下文。

### 配置与回滚

新增开关默认关闭。以下为合并到已有配置的脱敏示例，不替换整个配置文件。`enabled` 同时控制原换票入口，若原来关闭，启用前须评估该入口的暴露范围。`user_source` 必须非空，`user_id_field` 应选择与组织同步一致的稳定字段，示例值不能直接当作现场映射。

```yaml
open_api:
  qwenwork_sso:
    enabled: true
    mcp_enabled: true
    userinfo_url: https://<IAM域名>/<UserInfo路径>
    user_id_field: <已核实的员工标识字段>
    user_source: <已核实的同步来源>
    allow_session: false
```

保留原有的 MCP 与个人令牌策略，不要为了联调放开租户权限。网关需启用 `bisheng.mcp-oauth.managed-sso-enabled`，并通过受保护链路转发到后端。接入层应校验托管服务来源、限制请求频率、禁止直连后端及记录敏感请求头。UserInfo 校验不等于验证请求来自千问。逐请求校验增加 IAM 调用量，发布前需验证容量和延迟。

回滚时停用新增连接器，关闭网关托管开关和后端 `mcp_enabled`，按原部署流程使各实例生效。原换票及 OAuth 配置保持原值。确认托管请求被拒绝，原有单凭据调用仍可用。

### 105 联调配置包

[配置包](docker/managed-mcp-105/README.md)提供独立的测试网关及后端、模拟 IAM TLS 代理，采用回环测试入口，专用于合成测试凭据。两个新增开关均默认关闭，不修改常规部署文件。启动前必须验证实际网络、证书、旧入口头部阻断、后端直连防护和资源余量；不能将配置包视为已完成现场安全隔离。

105 实际运行补充（Issue #109）：模拟 IAM 在另一 Docker 网络，配置包增加 `compose.userinfo-tls.yml`，在后端命名空间回环提供 UserInfo TLS，不改现有容器网络、不发布端口；`compose.dependencies.yml` 提供仅内部网络的独立 Redis 和空 MySQL 网关库及内存上限；`backend-enable.override.yml` 挂载后端配置副本而不编辑共享配置；`compose.gateway-enable.yml` 只切换独立网关的托管开关。105 不能访问 Docker Hub，两个官方依赖按镜像配置内容 ID 离线核对，预检只放行这两个核准 ID 和仓库摘要。运行前检查扩为 9 项单测，语句覆盖率 90%，并核对数据库秘密、Redis 配置与后端副本内容。本地实际启动独立 MySQL、Redis，核对 8 张空表、匿名访问被拒和网络隔离；三份 Nginx 配置语法通过。实测普通网关 8087、前端 3001、旧专用网关 18088 都会把托管头转给后端（403/26060），因此增加 `compose.ordinary-strip.yml`、`compose.frontend-strip.override.yml` 和旧专用网关的重建步骤，启用前逐个复测到带与不带该头都是 401；真实千问 ACG 需要可达的受信地址和同一身份源，不在本入口范围内。

105 实际启用时的教训：在共享项目里重建单个服务，文件链必须取被重建容器自己的 `com.docker.compose.project.config_files` 标签，命令必须加 `--no-deps`，主项目还要同时带自己的 `.env`。同项目各容器的文件链可以不同（前端链缺 12 月 23 日的 rollback 与 registry 增量），用前端的链执行 `up -d frontend` 会把共享后端按旧镜像重建；转发容器 `qwenwork-userinfo-relay` 共享后端网络命名空间，后端重建后必须用它自己的文件链重建。运行说明已按此修订。

本地 Compose 渲染、配置增量合并及 Spring Cloud Gateway 4.1.2 TLS 字段校验通过。运行前输入验证脚本 5 项单测通过，语句覆盖率 95%，检查错误不输出实际值。使用本地隔离 Docker 网络命名空间、临时测试证书与无敏感内容的 HTTP 替身，对两个非特权 Nginx 代理进行 10 项 TLS、路径、客户端证书和白名单回归，全部通过。未测试真实网关容器启动、105 网络连接或千问 ACG；不得用于真实员工凭据。关闭状态准备不切换共用 UserInfo；测试网关必须使用独立 Redis 实例及测试数据库，实际启用需另行审批地址切换与旧入口隔离。

### 本地验证

2026-12-23 在 1207 交付线 `e21119eb3` 上应用补丁，四个后端生产文件与原方案一致。使用临时空配置运行 MCP 全套和选定的 Open API 认证、授权测试，最终共 351 项通过。其中托管认证 32 项，另有 1 项[本地 HTTPS 验证](src/backend/test/open_api/test_managed_mcp_tls.py)。

新增平级子租户并发列库测试：开启多租户模式，使用 SQLite 中的员工绑定、租户、知识库和租户策略，运行真实 MCP 工具及 ORM 租户过滤；使用权限服务替身提供候选范围和使用权。验证两个租户仅返回各自知识库，审计主体及租户正确。该测试不代表实际达梦或 OpenFGA 已验收；根租户共享权限不在本次变更范围内。

HTTPS 测试使用临时证书、合成凭据和 `userid`、`wecom` 映射。HTTP 回环被拒绝（403），未信任测试证书时拒绝（503），测试进程信任该证书后工具发现成功（200），写工具被拒绝，失效凭据返回 401。没有关闭证书校验或修改系统信任库。原 HTTP 模拟入口不能直接用于此通道。

[托管认证用例](src/backend/test/open_api/test_managed_mcp.py)通过模拟 IAM、SQLite 员工目录、内存 Redis 替身和真实 MCP 传输验证工具权限、凭据撤销、账号歧义、租户停用、并发身份隔离及脱敏。知识库列表用例模拟可见范围与操作授权，验证没有使用权的资源不返回。未连接真实 ACG、IAM、生产数据库或权限服务。现场仍需验证凭据持续注入及两个测试账号的实际资源边界。

## 知识库检索逐条独立展示（1125）

## Issue172：审批改名前置冲突本地GREEN候选

基于PR171合并780af955，RED checkpoint为8b09920164。main独立4 RED / 5 PASS并审查后授权A+B：仅repository三个已有异常导入和两个拒绝分支，目的占用目录18012/文件18023，原名变化18074并精确指定旧名变化msg；worker、executor、direct170、其他判重和异常路径不改。

冻结9项真实MySQL已9 PASS（52.03秒）；补真实失败原因/旧分支/无效token后29 PASS（86.52秒），整个build_rename_manifest行15/15、分支12/12均100%。既有审批rename/move saga26、worker33、暂态4、重试耗尽7，合计70 PASS（17.22秒）；原170真实59项另进程PASS（67.86秒），不是main全部88的替代。test172保持f6e09c6ab…，170冻结3文件未变；源码和两份172测试已冻结供main复核。见[GREEN证据与准确命令](docs/approval-rename-172-green.md)。

主线程已独立运行全部88真实MySQL通过（150.97秒、63条依赖/原DAO弃用警告）及709组合通过（54.84秒、3条既有警告），完整manifest覆盖仍为15/15行、12/12分支。这些本地结果不等于105 DM验收，双轮独立Codex各45/50、无阻塞；合并由主线程另行记录。现场精确request/task关联未完整证明；原queued恢复仍按[方案](docs/approval-rename-172-plan.md)另审，不执行、不扩public endpoint。未远程或部署；170尚未部署。下文历史RED/候选描述保留，最新状态以本节和GREEN报告为准。

## Issue170：并发重命名回归与修复准备（2026-12-29）

当前 105 API／worker 已为 `1539a8e6d483d71a71914839e7f9c13312d439ed`，名称与原生 ToolNode 修复已合并部署；709 项组合回归、真实工作台读及文件／文件夹改名与后代关系核对通过。下文165／166合并前描述保留为历史，不代表当前部署状态。完整67项仍未全部完成，正式环境未访问。

N20发现 direct rename 的判重和更新分离。真实导入 Service／Repository 的独占临时 MySQL 回归由主线程独立实跑：两项同名竞争 RED、四项串行及行锁释放对照通过，无 setup／teardown 错误；不以 AST、SQLite 或单人双连接观察代替。此检查点仅新增测试与计划，生产实现尚未改变；默认未选中门禁不启动 Docker 或修改网络。计划、证据及边界分别见[原子改名计划](docs/atomic-rename-170-plan.md)、[RED 证据](docs/atomic-rename-170-red.md)和[变更记录](CHANGELOG.md)。本地 MySQL 不能冒充105的DM验证，后续仍需固定行为回归、最小实现、覆盖、双轮复核、合并后仅105验证。

GREEN候选（RED检查点37aa5a0b9d之后）：仅两个direct rename经私有helper使用空间→资源→原判重谓词current read→同session更新/commit，副作用出锁后。审批executor调用链不变，未新增依赖、迁移、schema或名称限制。冻结核心6项真实MySQL测试通过（49.92秒），追加边界后59项通过（111.98秒）；五个变更函数行62/62、分支24/24（100%），含四项direct/审批准备及cutover原语双向行锁互斥。完整外部审批saga、相关组合、双轮独立审查和合并后105 DM验证尚未完成。详见[GREEN候选报告](docs/atomic-rename-170-green.md)。

## 本轮验收修复状态（2026-12-29）

Issue163 的 PR164 已合并，105 API／worker 当前为 `e7e3c7c06b`；原失败 152 KB 文件同 ID／同内容正常重试后解析完成，MCP 检索、标签读写及标签过滤检索通过。实际 v5 新大／小样本也均解析完成；新大样本约 407 秒，含一次 SDK 重试等待，未证实该等待的网络／上游内部原因，未改模型配置。

Issue165 的 PR167 已合并，683 项组合回归通过，独立 Codex 49／50、48／50；105 尚待更新名称校验。Issue166 已完成真实 ToolNode RED/GREEN、628 项原顺序组合及两轮 Codex 46／50、46／50，当前合并前准备；与165整合后再统一验证，不改正式环境。完整67项仍未全部验收，模型401及多用户前置分开保留。下文候选描述为开发时点记录，最新状态以本节及后续现场记录为准。

## 新入口重命名名称边界（Issue 165，本地候选）

复核 delta：`name` 单字段 strict string，拒绝 Python bytes/bytearray 在 before validator 之后隐式解码；6 项 RED，修后 80 项模型测试通过，JSON 字符串语义及 expected_name 不变。修后独立双轮结论待主线程补齐。

MCP 与原生助手共用的 `KnowledgeSpaceRenameInput.name` 按 GUI 执行 JS trim 与 UTF-16 加权 50 上限，包含完整后缀。`expected_name` 保留原有无长度上限、无裁剪的精确快照；历史 HTTP、GUI 与 mutation 不改。边界 RED/GREEN、surrogate 本地测试、覆盖率及既有 500 新名断言整合项见 [专项说明](docs/rename-gui-name-165.md)，对应 [CHANGELOG](CHANGELOG.md)。当前仅本地修改，双轮独立 Codex 由主线程执行，未提交、推送或部署，不能记为 105 N05 验收通过。

## Issue 166：原生ToolNode绑定修复（本地候选）

真实StructuredTool/ToolNode已复现partial类型提示检查TypeError；改为外层绑定adapter/工具名/schema的普通异步闭包，不改变身份、权限或Service。新增26项、含既有边界的局部回归32项通过；完整模块局部覆盖55%，闭包新增可执行语句全部覆盖。未提交、未推送、未部署，主线程双轮审查及105验收待完成；模型401独立保留。准确runner、RED/GREEN和覆盖边界见[专项说明](docs/native-toolnode-166.md)，对应[CHANGELOG](CHANGELOG.md)。

## 105 解析失败修复（Issue 163，候选）

真实失败资源是 152 KB 脚本样本，30 字节内联样本及 38 字节脚本样本解析成功；先前归因已纠正。原 167 分片聚合输入可复现供应方输入超限；同一内容按最多 32 条顺序调用，六批返回完整 167 向量。历史 502／503 的供应方内部机制没有直接证据，不与当前 400 混同。

候选在现有 embedding 调用内增加数量和保守 ASCII JSON 输入预算，不截断正文、不改模型配置，异常仍使整次调用失败。RED、回归、两轮独立 Codex、合并及 105 原资源正常重试依次执行；当前尚未部署或完成全部验收。边界与回滚见 [专项说明](docs/105-embedding-input-limit.md)，对应 [CHANGELOG](CHANGELOG.md)。

## 105 两项功能验证进度（2026-12-29，Issue 152）

PR153／154／155 已合并，105 API、worker 与 client 当前功能源码对应 `174e99333085b8846c32cb31e8388d8fc76674a8`；业务代码与 Codex 已复核树一致，组合回归再次 575 项通过。用户本次明确以 Codex 结论推进，不等待 Claude，不等于历史 Claude 首轮已经完成。

105 实际 OAuth 只读 6 项、读写 17 项，8 项核心协议检查通过；套件固定三个目录输入 uploaded／skipped／uploaded。真实 Chromium 中改名后的目录、文件及后代关系可见，上传输入与 MCP 当前 30 种支持类型一致；保留员工租户上下文的只读数据库核验中，不支持样本正式记录为零。完整 67 项、审批／并发矩阵及千问桌面客户端仍未全部验收。

三项已上传样本有两项解析成功，152 KB 脚本样本遇上游 503（原记录误归为内联样本，Issue 163 已按资源关联纠正），保留失败，不重传或修改模型。API／worker／client 使用版本化镜像，旧容器保留；普通／托管／OAuth 网关、OCR、机器人和授权成功页不变，正式环境未访问。部署方式见 [105 核对](docs/105-suite-feature-deployment.md)，阶段证据见 [助手说明](docs/suite-assistant-integration.md)与 [CHANGELOG](CHANGELOG.md)。下文候选阶段描述为历史记录。

## 专家套件两项能力的助手接入（候选，Issue 152）

详见[助手接入说明](docs/suite-assistant-integration.md)。私有助手及工作台对已选知识空间绑定实际操作者，复用 GUI 文件、文件夹重命名及权限审批服务；原有 MCP 上传在同一连接增加动态类型预检。匿名、开放 API 和机器人默认不增加原生管理工具。候选依赖任务 150／151，尚未合并或在 105 验收。

本地组合已完成 575 项相关回归；客户端生产构建通过，严格类型检查的 10 项诊断在隔离原始基线复现。共用类型判断取名函数见 `knowledge/domain/upload_file_name.py`；新增三个助手相关模块含分支覆盖合计 92%。用户明确本次以 Codex 复核结论推进，不再等待 Claude；该结论不替代 105 或真实客户端验证。合并源码、兼容核查、版本化镜像及回滚顺序见 [105 部署核对](docs/105-suite-feature-deployment.md)；变更记录见 [CHANGELOG](CHANGELOG.md)。

补充独立审查发现内部 Request 无 client 会使真实改名命令构建失败；已补真实构建器的 RED 回归，并使无网络来源返回可空审计 IP，不伪造来源，不改授权与审批。修正及待复核状态见助手接入说明。

### 设计决策与缺陷复盘（Issue 152）

- 根因：内部请求没有网络客户端，审计帮助函数却假定 client 必存在；工厂模拟遮蔽了实际命令构建链路。
- 修正与影响：保留真实构建器的失败测试；可空审计来源沿用既有变更命令，不伪造客户端，不改权限、审批或网络请求原行为。
- 预防：工具适配测试必须保留至少一个实际业务命令构建路径，不能只凭注册表或 Mock 工厂证明接线完成；经验见 [错误知识库](.Codex/memory/error-knowledge.md)。
- 当前验证：修正后组合 575 项通过；规定双轮审查、真实中间件和 105 仍未完成。
## 专家套件重命名接入（Issue #150，基线 b6a1f06e）

新增 `bisheng_knowledge_file_rename`，文件和文件夹共用可信 `Request/login_user` 的 `KnowledgeSpaceRenameService`，复用 GUI 的权限、直接改名与审批服务。MCP 包装仅取得已认证调用身份；原生助手接线由主线程另行集成。契约、调用图、测试及已知并发/撤回限制见 [后端重命名说明](docs/suite-resource-rename.md)，对应 [变更记录](CHANGELOG.md)。本地测试不代表 105 验收；PR 保持草稿，审查与部署由主线程统一执行。
## 专家套件上传类型共享规则（Issue 151）

本轮接口文档入口为 [重命名与上传类型能力 OpenAPI 源码](docs/api/expert-suite-rename-upload-types.openapi.yaml)：能力契约核对 `e5805768cb`，rename 契约核对 `7d793d973a`，仅包含 1 个新增 HTTP 查询和 2 个新 MCP 工具页，均标记 developing。此项只完成本地文档和验证，不表示已集成部署、已导入 Apifox 或已发布。

上传支持范围统一由知识领域 `upload_types.json` 与当前图片/音视频配置生成，GUI `/env.uns_support`、生成回退快照、MCP/HTTP 只读能力及正式注册/替换校验使用同源规则。能力只读不授予上传权限；未知规则与有效零支持严格区分。实现路径、冻结 schema、验证层级、回滚和未完成的主线程集成/105 验收见 [专项实现说明](docs/suite-upload-types-151.md)；变更记录见 [CHANGELOG](CHANGELOG.md)。普通聊天附件与个人临时知识库不扩入本次范围。

本文档记录中粮 1125 分支上“知识库检索逐条独立展示”功能的设计和实现，面向后续维护者。范围只限该功能，不覆盖整个毕昇仓库；仓库级文档见 `docs/` 和 `features/`。变更记录见 [CHANGELOG.md](./CHANGELOG.md)。

## 1. 项目概述

- 目标：深度思考中的每次知识库检索显示为独立的一行，让用户一眼看出检索了什么、命中多少条、搜了哪个知识库。
- 背景：原先知识库检索是普通工具调用，多次检索无法区分，也看不出命中的文档。
- 范围：仅前端（`src/frontend/client`），不增加后端字段。
- 非目标：不合并多次检索；不做会话级参考资料汇总；文档标签本期不可点击。
- 干系人：王洁（产品、实现）、庄婧瑶（设计）。
- PRD：《中粮知识库检索结果聚合展示优化PRD》。

## 2. 架构设计

```mermaid
flowchart LR
    SSE[useAiChatSSE 事件流] --> DTG[DeepThinkingGroup]
    DTG -->|planKnowledgeRows| KR[knowledgeRow.ts]
    DTG -->|知识库检索| KSR[KnowledgeSearchRow]
    DTG -->|其他工具 / 整次失败| TCD[ToolCallDisplay]
    KSR -->|describeKnowledgeCall| KR
    TCD -->|isKnowledgeToolCall| KR
```

| 节点 | 代码路径（`src/frontend/client/src/components/Chat/Messages/`） |
| --- | --- |
| DeepThinkingGroup | `DeepThinkingGroup.tsx` |
| KnowledgeSearchRow | `KnowledgeSearchRow.tsx` |
| knowledgeRow | `knowledgeRow.ts`，测试在 `knowledgeRow.test.ts` |
| ToolCallDisplay | `ToolCallDisplay.tsx` |

## 3. 架构决策记录

### ADR-1 每次检索一行，不合并

- 背景：最初方案把同一轮的多次检索合并成一张卡片。
- 取舍：合并会打乱“检索、思考、检索”的真实顺序，改为每次检索独立成行。
- 影响：行数随检索次数线性增加，靠检索词和知识库标签区分各行。

### ADR-2 只用后端已有字段

- 使用 `tool_call_id`、`args.query`、`args.knowledge_base_ids` 和结果里的标签串（`<knowledge_base_id>`、`<knowledge_base_name>`、`<file_title>`、`<retrieval_error>`）。
- 知识库名称的来源，优先级从低到高：按 id 在列表里查询（`useKnowledgeBaseNames`：文档知识库查 `/api/v1/knowledge` 组织列表，知识空间查 mine、joined、department 三个空间列表合并，均由 react-query 缓存）、聊天输入框已选知识库、检索结果里的名称。文档知识库与知识空间的 id 属于同一个 id 空间。
- 分享页（`shareToken`）不发起 id 查询，`KnownKnowledgeBaseNamesContext.lookupEnabled` 为 false。
- 不逐个调用 `/knowledge/space/{id}/info`：两个列表请求就能覆盖所有 id，请求数更少，来源也与聊天选择器一致。注意：该接口对无权限空间返回业务码 18040（HTTP 200），并不会触发请求层的 403 整页跳转；曾误判为会跳转，已更正。

### ADR-3 整次调用失败与部分失败的判定

- 后端对单个知识库失败也会给整次调用设置 `error` 和 `failure_info`，所以不能只看这两个标志。
- 规则：调用带错误标志且没有任何知识库结果，才交给 `ToolCallDisplay`；只要有知识库返回结果（含带 `<retrieval_error>` 的结果），就保留检索行并提示“部分知识库检索失败”。

## 4. 模块文档

### knowledgeRow.ts

| 函数 | 作用 |
| --- | --- |
| `isKnowledgeToolCall` | 判断是否知识库工具调用，`ToolCallDisplay` 与检索行共用 |
| `compactKnowledgeQuery` | 检索词按空白拆分，忽略大小写去重 |
| `isReadableKnowledgeQuery` | 空、含 AND/OR/NOT、`^*~`、成对括号、`field:value`、超过 40 字的检索词视为不可读 |
| `summariseKnowledgeBaseNames` | 知识库名最多显示 2 个，3 个及以上显示第一个加 `+N` |
| `describeKnowledgeCall` | 解析一次调用：知识库、检索词、命中条数、文档、是否出错 |
| `planKnowledgeRows` | 给每次检索编号，并收集 id 到名称的映射 |

### KnowledgeSearchRow.tsx

| 状态 | 表现 |
| --- | --- |
| 检索中 | “正在检索：{词}...”，旋转图标 |
| 收起 | `检索：{词} · N 条 [知识库] ⌄`，行首为放大镜图标 |
| 展开 | 文档名标签（最多 3 个，其余折叠为 `+K`）；0 命中显示“未命中相关文档” |
| 全部失败 | 红色图标和“检索失败”，默认展开 |
| 部分失败 | 条数后追加“部分知识库检索失败” |

## 5. 已知技术债务

| 项 | 说明 | 优先级 |
| --- | --- | --- |
| 解析逻辑重复 | `knowledgeRow.ts` 与 `ToolCallDisplay.tsx` 各有一份标签解析，正则不同 | 中 |
| 记忆化失效 | 事件每帧是新对象，`memo` 和 `useMemo` 基本不命中，每帧约多 0.9 ms 解析 | 低 |
| 缺组件测试 | 只有纯函数测试，没有 `KnowledgeSearchRow` 的组件测试 | 中 |
| 知识库标签来源 | id 取自模型传入的 `knowledge_base_ids`，模型传错 id 时可能显示未检索的库 | 低 |
| 标签数大于有命中文档的知识库数 | 展开态只显示文档，不按知识库分组，没返回内容的知识库有标签但没有文档，界面不另作提示；用户反馈看不懂时再考虑在展开态按知识库列出条数 | 低 |
| 名称缓存 | 空间名称缓存 5 分钟，改名后最多 5 分钟显示旧名；缓存键不含用户，同一标签页切换账号时可能短暂沿用上一个账号的空间名 | 低 |
| 查询请求未带全局错误处理开关 | 组织列表与空间列表沿用选择器同一批接口，未传 `skip403Redirect`、`skipServiceMaintenance`；当前接口按权限过滤后返回 200，没有触发风险，但这些接口若返回 403 或 500，会触发整页跳转或维护提示 | 低 |
| 组织列表缓存键 | 缓存键由 `page`、`page_size` 等拼成，与 `getKnowledgeInfo` 的默认值不一致时，同一个请求可能占用两份缓存 | 低 |
| 无法解析名称的知识库 | 用户看不到的知识库（无权限、已删除）在列表里查不到名称，其标签不显示；组织知识库列表只取前 200 个 | 低 |
| 无障碍 | 收起的面板中文档标签仍可聚焦 | 低 |
| 文档标签不可点击 | 需后端补文档标识 | 待产品确认 |

## 6. 测试

- 单元测试：`npx jest src/components/Chat/Messages/knowledgeRow.test.ts`，共 46 个用例。
- 代码审查：2026.11.23 完成 codex 审查，Gemini 外部分析因额度用尽未完成。结论见 CHANGELOG 的 Fixed 部分。

## 7. 变更日志

见 [CHANGELOG.md](./CHANGELOG.md)。

Issue170主线程复核增量：独立59项真实MySQL回归通过，五函数62/62行、24/24分支；两轮独立Codex各45/50。原709组合在仅修正runner真实类预载和五项旧单测repository端口后全部通过，保留3条既有警告。五项原业务断言保留，真实direct helper未被替换，固定RED三文件逐字未变。105仍1539；新候选未部署，真实DM与完整审批saga单列未验收。详见[GREEN报告](docs/atomic-rename-170-green.md)及[CHANGELOG](CHANGELOG.md)（ref #170）。

## MCP 授权成功页与连接诊断

1207 前端提供独立的 OAuth 成功页。React 与静态页面使用相同的回跳规则和短期诊断编号，并分别记录自动尝试与手动返回。后端诊断见企业仓 #178，网关采集和内置成功页见 dataelement/bisheng-gateway#36。页面细节见[连接诊断说明](docs/mcp-connection-events.md)。

测试前端可通过[可选 Compose 覆盖](docs/mcp-connection-events.md#测试前端的同源采集路由)，把成功页的同源采集请求转给测试网关。覆盖文件只读挂载已有站点配置的副本及网关 #36 的采集片段。

### 成功页review缺口本地补齐（df7a84c7）

仅增加测试与说明：Chrome/Windows WebKit及React/静态页覆盖两次原生手动返回、collector404/429和连接中断，20个浏览器/Origin检查通过；React入口60、静态27、metadata5项通过。生产发送器未改，网关/反代联调由主侧负责。WebKit仅网络失败、未观察JS回执的证据单列；不称真实Safari/千问接管成功。人工清单、复现及本轮限制见[原诊断说明](docs/mcp-connection-events.md)。未提交、推送或部署。
