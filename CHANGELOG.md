# 变更日志（Changelog）
所有重要变更均记录于此文件。

本文件格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，并遵循 [语义化版本号](https://semver.org/lang/zh-CN/) 规范。

## [Unreleased]

- WorkBuddy MCP 应用免登按已验票员工的 `alias_id` 匹配指定租户内已同步的企微账号，移除 `employee_bindings` 的依赖。见[项目知识库](PROJECTWIKI.md)和[测试接入说明](docs/dual-auth-1207-integration.md#workbuddy-企业连接器接入补充)。
- 补 WorkBuddy 旧配置缺少租户时的升级测试，确认请求在联系 OneID 前被拒绝。

### Added（1207双登录本地集成候选，PR175）

- 在已提交快照 `a577b619a0` 上本地补充合成 ASGI 断开/取消覆盖，保留取消传播、单次业务调用和既有审计结果字段；仅修工具层取消时的诊断结果未知分类，未提交/推送/部署。历史205项为原快照证据，增量验证见[集成记录](docs/dual-auth-1207-integration.md)。
- 本轮有效RED为1 FAIL/4 PASS，最小修复后5 PASS；增加读取取消对照后，旧205项加6项共211 PASS（46.61秒、2条既有warning），无失败/错误/跳过。两改动Python文件Ruff及diff检查通过；无实际网络断连或105验收。

- 移植连接诊断到本地 1207 候选，沿用原认证与工具权限，同时覆盖请求关联、上游 503 和写入结果未知。

- 补充双凭据认证回执与 SSO 优先策略。仅在 SSO 明确无效或过期时允许 OAuth 回退，原只读授权继续只读。1207 本地后端组合回归 184 项通过。

- 在1207固定基线8d92a1335e上移植PR175的MCP个人凭据实时复核、托管范围头收窄和上传origin返回；保留PDF ETA/解析调度、权限/租户和一次性上传语义。五生产文件加现有配置字段的一行说明，无新开关、依赖或迁移。原独立只读托管入口仍须固定read范围。
- 测试先行：双登录15 FAIL/33 PASS后48 PASS；旧托管兼容21 FAIL/12 PASS后，双登录/换票/托管/TLS共128 PASS（25.21秒，2条依赖弃用警告）。无105或真实员工SSO验收；实际PKI、HTTPS及独立网关镜像来源门禁仍阻断。未提交/推送/部署。见[PROJECTWIKI](PROJECTWIKI.md)及[固定资产与复现](docs/dual-auth-1207-integration.md)。
- 最终字节同一128项复跑通过（24.35秒，2条相同警告）；完整lint仍有与PR175相同的31项诊断，无新增，非lint/CI通过声明。

### Fixed（候选，Issue172）

- 仅审批rename manifest原名变化映射现有18074并指定消息、目的占用映射目录18012/文件18023，进入既有worker永久失败路径；不改worker或其他拒绝条件。冻结9项真实MySQL GREEN，扩展29项通过；整个build_rename_manifest行15/15、分支12/12覆盖100%，既有saga/worker/暂态/重试70项通过。main独立全部88真实DB通过（150.97秒、63条既有警告）及709组合通过（54.84秒、3条既有警告）；双轮独立Codex各45/50无阻塞；合并及105 DM门禁另行记录；无原queued恢复、无新public endpoint。见[GREEN报告](docs/approval-rename-172-green.md)与[PROJECTWIKI](PROJECTWIKI.md)（ref #172）。

### Fixed（1207 OAuth 成功页）

- 让授权回跳独立于工作台路由，保留手动返回，并为 React 和静态成功页加入连接诊断编号和事件。配套后端见 #178，网关见 dataelement/bisheng-gateway#36。
- 增加采集 404／429、断连和重复手动返回用例。见[连接诊断说明](docs/mcp-connection-events.md)。
- 增加测试前端可选的同源采集反代，复用网关 #36 的采集路由模板。见[配置与回滚步骤](docs/mcp-connection-events.md#测试前端的同源采集路由)。

### Added（仅RED检查点候选，Issue172）

- 新增真实独占MySQL的审批rename manifest→executor→worker协调回归：真实原名变化/目的占用触发4项预期terminal失败RED，最终5项暂态/未知ValueError及APPLYING对照通过（63.45秒，setup/teardown错误0）；原件、审批关联及token/steps保护保留。生产未修改，main独立复核与checkpoint待完成。main已确认A+B映射到现有18012/18023/18074，预期仅repository两分支，worker不改；旧ValueError调用者静态审计完成，最终9项RED仍待独立review/checkpoint和另行GREEN授权。最小typed方案与旧queued合法恢复门槛见[方案](docs/approval-rename-172-plan.md)和[PROJECTWIKI](PROJECTWIKI.md)（ref #172）。不是105根因逐请求关联证明或修复完成声明。

### Fixed（候选，Issue170）

- 两个direct rename在同一空间行锁和session内完成当前资源读取、原范围判重与更新/commit；文件重建及更新时间留在锁释放后。审批executor未接入direct helper，公开参数、后缀和网页标题metadata规则不变。固定真实MySQL核心6项GREEN，最终边界/互斥共59项通过，五个变更函数行62/62及分支24/24覆盖；原709组合重新运行全部通过，3条既有警告；两轮独立Codex各45/50。完整外部审批saga、合并及105 DM验证仍待完成；不是部署完成声明。见[GREEN候选](docs/atomic-rename-170-green.md)、[计划](docs/atomic-rename-170-plan.md)及[PROJECTWIKI](PROJECTWIKI.md)（ref #170）。

### Added（测试检查点，Issue170）

- 新增真实共享 Service／Repository 与独占临时 MySQL 的并发重命名回归，固定唯一目标、一完成一既有重名错误、原资源保留及锁／提交证据。主线程独立实跑两项预期 RED、四项对照通过，未修改生产实现，不代表 CI 或105并发通过；默认未选门禁不启动 Docker 或修改网络。见[实施计划](docs/atomic-rename-170-plan.md)、[RED证据](docs/atomic-rename-170-red.md)及[PROJECTWIKI](PROJECTWIKI.md)（ref #170）。

### Fixed（本地候选，Issue 166）

- 原生知识空间工具以独立普通异步闭包替代partial绑定，兼容真实ToolNode的类型提示检查；工具schema、身份、权限与业务服务不变。真实框架RED后新增26项、局部组合32项通过；尚未双轮审查、提交或部署，模型401未解决。详见[专项说明](docs/native-toolnode-166.md)及[PROJECTWIKI](PROJECTWIKI.md)（ref #166）。

### Deployment verification（105 验证）
- Issue152：PR153／154／155 合并后，按 `174e993330` 在 105 切换 API、worker 及 client。575 项本地回归、实际 OAuth 6／17 工具发现、8 项核心协议检查、merged 套件三项混合目录上传和 Chromium 可见性／类型规则对照通过；不支持样本正式记录为零。保留上游 503 的解析失败样本及完整验收未完成状态，不代表正式发布；对应 [PROJECTWIKI](PROJECTWIKI.md) 和 [105 核对](docs/105-suite-feature-deployment.md)。

### Fixed（修正）
- Issue165 复核 delta：重命名新入口仅 `name` 设置 strict string，拒绝 Python 进程内 bytes/bytearray 绕过 trim/长度校验；6 项 RED 后修复，并补 JSON 字符串兼容测试，`expected_name` 不变。见 [专项说明](docs/rename-gui-name-165.md)，修后 delta 待主线程两轮复核，未提交或部署。
- 本地候选（ref #165）：仅新 MCP/原生助手共用重命名 `name` 对齐 GUI JS trim 与 UTF-16 加权 50 上限，保留完整后缀及 `expected_name` 原样快照；不改历史 HTTP、GUI、mutation、权限审批。RED/GREEN、测试限制与待主线程审查项见 [专项说明](docs/rename-gui-name-165.md) 和 [PROJECTWIKI](PROJECTWIKI.md)，未提交或部署。
- 候选（ref #163）：embedding 文档调用增加每批 32 条及保守 ASCII JSON 输入预算，保持正文、向量顺序和整次失败语义；纠正 105 失败样本归属。先观察 167 条整批 RED，再补数量、转义、顺序、遥测及异常回归；审查、合并和原资源现场重试状态见 [专项说明](docs/105-embedding-input-limit.md) 与 [PROJECTWIKI](PROJECTWIKI.md)。不改共享模型配置或正式环境。
- 候选修正（Issue 152）：内部无网络客户端的 Request 使用空审计来源，避免原生助手重命名在真实命令构建处失败；保留网络请求原行为。已补保留真实构建器的失败回归，独立复核及 105 仍未完成。

### Added（新增）
- [105 托管 MCP 独立网关运行配置](./docker/managed-mcp-105/README.md#4-105-实际启用验证与回滚)：补充仅内部网络的独立 Redis 与空 MySQL 网关库、后端命名空间回环的 UserInfo TLS 代理、不编辑共享配置的后端启用增量，独立网关的托管开关增量，以及普通网关、前端 nginx、旧专用网关三个旧入口的去头增量；预检放行两个核准的离线官方镜像内容 ID，并按最后生效的指令核对 Redis 配置、按路径核对后端副本内容。
- [105 托管 MCP HTTPS 联调配置包](./docker/managed-mcp-105/README.md)：独立、默认关闭的测试入口及 TLS 代理，提供证书信任、旧入口隔离增量和回滚说明，不改变默认部署。
- 千问办公：新增[平级租户并发列库回归](./src/backend/test/open_api/test_managed_mcp.py)，核对各自的知识库结果及审计主体。
- 千问办公：[托管 MCP 只读免登](./PROJECTWIKI.md#托管-mcp-只读免登)默认关闭。开启后逐请求验证企业凭据，从员工已有权限中取只读范围，不签发或替换个人令牌。共享的 IAM 校验拒绝非 2xx 响应，账号匹配日志不再记录员工标识。
- PR154 已合入 PR153 基础，原两功能分支整合的 517 项回归与 28 项合并守卫证据保留于 [历史整合复核](docs/suite-upload-types-151.md#153154-历史整合复核)；助手集成继续保留已复核的额外身份绑定与可空审计来源修正（ref #152）。
- Issue 152：按用户本次明确授权，以 Codex 已关闭 High/Medium 的 45/50 复核继续合并和 105 验证；补充 [合并源码部署与回滚核对](docs/105-suite-feature-deployment.md)。不改写 Claude 未完成记录，不部署正式环境；索引见 [PROJECTWIKI](PROJECTWIKI.md)。
- 集成候选（Issue 152）：统一服务端与助手类型预检的原始来源取名，修复 URL 尾斜杠误报能力不可用；原始空白后缀保持拒绝。组合回归 573 项及客户端生产构建通过，既有 10 项类型诊断和审查/105 未完成状态见 [助手接入说明](docs/suite-assistant-integration.md)。
- 候选（Issue 152）：内部助手的已选知识空间接入文件及文件夹重命名、文件定位和上传能力查询；上传沿用既有 MCP 入口并增加同连接类型预检。身份、空间及版本边界见 [助手接入说明](docs/suite-assistant-integration.md)。尚未完成双轮审查及 105 验收。
- 专家套件文件/文件夹共用 MCP 重命名能力 `bisheng_knowledge_file_rename`（ref #150，源码基线 `b6a1f06e`）：以可信调用员工与当前租户接入 GUI 相同服务，校验确认快照，区分直接完成、待审批及结果不明；不新增数据库操作、锁、HTTP endpoint 或撤销流程。契约、验证及未验证项见 [实现说明](docs/suite-resource-rename.md) 与 [PROJECTWIKI](PROJECTWIKI.md)。原生助手、双轮独立审查及合并后 105 验收由主线程统一完成。
- 专家套件：新增 [重命名与上传类型能力 OpenAPI 源码](docs/api/expert-suite-rename-upload-types.openapi.yaml)，仅记录新增 HTTP 能力查询和两个新 MCP 工具页；字段、scope、HTTP/JSON-RPC 外层及六种改名状态按 `e5805768cb` / `7d793d973a` 核实，状态 developing。已完成本地校验，未导入 Apifox、未发布、未触及运行环境（ref #151）。
- 中粮专家套件：新增只读 `bisheng_knowledge_upload_capabilities` 及对应 HTTP 查询；统一 GUI/正式上传的类型来源，在内联、直接上传、上传凭证、目录注册、审批正式建档和替换路径按当前规则校验。未知配置返回明确错误，有效零支持保留独立语义；不支持项不创建正式文件或解析任务。仅本地候选，独立审查及 105 验收待主线程完成，见 [实现说明](docs/suite-upload-types-151.md)（Issue 151）。
- 中粮：个人令牌写开关，千问办公里的员工可以建库、上传文件、改名称。
  - 租户级开关 `pat_write_enabled`，默认关；只有 MCP 专用位在开关打开时签发读加写，员工自签的令牌始终只读；开关每次调用都检查，关闭后已签发的写令牌立即失去写权限。
  - 个人令牌可用的写入工具恰好是创建、更新、上传，HTTP 与 MCP 两条路径一致；删除类 4 个工具无论令牌带什么权限位都不开放。
  - 个人令牌通过 HTTP 上传时只能传文件本身，带 `file_url` 或 `callback_url` 返回 400。
  - 迁移 `f279_pat_write_switch` 只加一列，默认 0。
- 中粮：千问办公授权完成页 `/mcp-authorized`，显示成功提示并把授权码交给千问本地回调；回调地址只接受本机回环地址，补充中、英、日三种语言包。
- 中粮：大文件上传令牌改为一次性上传凭证，签发时绑定空间、目录和文件大小。
  - `upload_token` 签发时接收 `knowledge_id`、`parent_id`、`file_size`，凭证只对这一个空间的这个目录有效，用过一次即作废，不能再签发新的凭证。
  - 上传凭证的权限范围是「上传一次」这一个位，只能调上传接口，调用别的接口一律拒绝。
  - 凭证只能用员工本人的令牌兑换确认；上传凭证用完后作废，员工本人的另一把令牌可以兑现同一次确认。
  - 上传大小上限改为以系统配置为准，默认普通文件 50MB、音视频 1024MB。
- 中粮：千问办公免登换票。员工用企业统一认证登录千问后，知源网页与专家套件都不再需要单独登录或授权。
  - 新增 `POST /api/v1/open-api/qwenwork/exchange`：拿千问转交的统一认证令牌向 userinfo 核实身份，按员工号匹配已有账号（不开户），签发短时只读令牌（`grant=pat`）或网页会话（`grant=session`）。
  - 员工号按数据库的比较方式匹配：比较交给数据库做，一个员工号命中几行以数据库的答案为准，数据库认为相等的两行不会被拆成两组，接口也不会在两行里挑一行。
  - 配置项 `open_api.qwenwork_sso`，默认关闭；错误码 26060 至 26063。
  - 换票按业务码回执（平台 v1 约定，HTTP 状态恒为 200），这个接口的每个应答都带 `Cache-Control: no-store`；被拒的换票另写审计 `open_api.qwenwork.exchange_refused`（只写「关于账号的决定」：知源没有这个账号、账号没有有效租户归属、应答指向多个账号三类，带机器可读的原因码，按错误的类型判而不是认消息文本），日志写明命中了几行、员工号对不对得上；这两个审计动作在运维审计页可见，模块筛选叫「开放平台」，拒绝行写在根租户、由全局超管查。
  - 个人令牌新增第三个用途位「千问免登」，有效期默认 12 小时，换票只作废本位旧令牌。
  - client 新增 `/qwenwork/sso` 落地页：在千问内嵌应用里用 jsBridge 取令牌、完成网页登录，并把只读令牌写进千问的知源连接器。
- 中粮：个人令牌按用途各占一个位置，网关代签不再顶掉员工自签的那把。
  - 每名员工最多两把个人令牌：员工自签一把、外部连接器（千问办公）代签一把；签发只作废同用途的旧令牌，两把互不吊销。
  - 新增 `/api/v1/me/mcp-token` 的查询、签发、吊销三个接口；令牌明文所在的响应带 `Cache-Control: no-store`。
  - 用途放在凭据表已有的 `name` 字段，不改表结构、不加数据迁移，存量令牌仍被识别为自签那把。
  - 审计动作按用途分前缀：自签沿用 `open_api.pat.*`，代签用 `open_api.mcp_token.*`，元数据带 `purpose`。
  - 管理员台账多一列「用途」；员工侧「AI 助手接入」页另列「千问办公连接」，吊销其中一把不影响另一把。
- 中粮：深度思考中的知识库检索改为逐条独立展示，保持检索与思考的真实顺序，不合并。
  - 收起态显示“检索：{检索词} · N 条 [知识库标签]”；检索词按空格拆分并去重，不可读的检索词显示为“第 N 次检索”。
  - 展开态显示文档名标签（最多 3 个，其余折叠为 +K），无命中时显示“未命中相关文档”，失败时显示“检索失败”。
  - 仅前端改动，不增加后端字段；补充中、英、日三种语言包。

### Changed（变更）
- `ToolCallDisplay` 的知识库类型判断提取为 `isKnowledgeToolCall`，与新的检索行共用。

### Fixed（修复）
- MCP 工具 `bisheng_knowledge_upload_token` 没有把请求上下文和空间、目录、文件大小传给签发函数，调用直接报内部错误；现在按入参透传，空间根目录和指定目录都能签发一次性上传凭证。
- [105 托管 MCP 运行说明](./docker/managed-mcp-105/README.md#4-105-实际启用验证与回滚)里的重建命令会连带重建共享后端：文件链要取被重建容器自己的标签、命令要加 `--no-deps`、主项目要同时带自己的 `.env`，并写明 18088 的 `JAVA_OPTS` 须整体加引号、转发容器须随后端重建；验证步骤写明强制写工具用对外名与毕昇原名各试一次。
- 没有返回内容的知识库，检索行拿不到它的名称，标签数量少于实际检索的知识库；现在先用聊天输入框已选知识库的名称，再按 id 在选择器用的列表里查询（文档知识库查组织列表，知识空间查我的、加入的、部门的空间列表）补全，重新打开旧对话同样生效；分享页不查询。
- 单个知识库失败时后端会给整次调用打上 `error` 标志，检索行因此被误判为整体失败而消失；现在只要有知识库返回结果，就保留检索行并显示“部分知识库检索失败”。
- 深度思考里工具行的 key 在 `tool_call_id` 重复或缺失时可能冲突，改为带序号的 key。
- 检索词不可读时，悬停提示补充模型原始检索词。
