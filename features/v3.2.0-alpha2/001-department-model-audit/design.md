# Design：部门模型审计配置

**关联**：[spec.md](spec.md) · [接口说明](api-draft.md) · [版本契约](../release-contract.md)

**版本**：v3.2.0-alpha2。**更新**：2026-12-15。

**状态**：规格已获用户确认；本文已完成设计评审并获用户确认（2026-12-15），本工作区后端实现已完成。§4 保留基线事实并说明当前实现；尚未部署，任务与 QA 参考用例见 tasks.md / test-cases.md。

## 1. 目标与非目标

扩展既有企业审计设置，保存稀疏的部门独立选择，并在模型请求及既有标题、反馈写入中按账号主部门计算生效模式。企业根节点 OFF 优先于所有部门；企业开启后，最近的部门显式设置生效，部门之间不封顶。

只实现后端。沿用现有权限和模型调用协议，不引入解除保护、客户端策略版本握手、多部门合并、缓存、推送或独立预览服务；敏感词检查、正文授权及保留期不变。

## 2. 关键约束与宪章核对

基线为 `feat/3.2.0-alpha2@944a640b65f279e1813a707d45e4f8c09c0b630e`，独立分支 `codex/alpha2-department-audit`。全局规则引用 [constitution](../../../docs/constitution.md) C1/C2/C3/C4/C5/C6/C8，不复制全局条文。

| 约束 | 本期落点 |
|---|---|
| C1 分层 | Endpoint 只解析请求、认证和格式化；Service 编排授权及阻塞边界；ORM 只在 Repository。组织事实通过 department.application，不新增 DAO 入口 |
| C2 双数据库 | 新表用普通关系列、唯一约束、CheckConstraint；载荷使用 dialect_helpers.JsonType，时间使用现有通用类型。无 JSON 路径查询、递归 CTE 或数据库专属 SQL |
| C3 隔离 | 审计设置与覆盖都以业务租户隔离，读写使用严格租户上下文。批量更新/删除按 apply_strict_tenant_filter；隐藏子查询使用 build_tenant_filter_clause。组织挂载由组织 application 接口核验，不在 DSH 放宽 tenant filter |
| C4 权限 | 复用现有 authorize_admin 及 change_admin 的 instance scope 限制；不新增角色、授权对象或 OpenFGA tuple，不直接导入 OpenFGA 客户端 |
| C5 错误 | 复用已有参数错误、权限拒绝、操作冲突及 26135 加密不可用；没有本功能新增的客户端版本错误 |
| C6/C8 | 不保存令牌或正文到配置历史，不增加本地共享文件及进程内权威状态 |

部门覆盖最多每次修改 100 项；树每页最多 100 项。模型请求只读取本人主部门路径相关设置，不扫描全员或全树。配置读取失败的运行时降级与“没有主部门”的业务回退必须分开。

## 3. 方案对比与选定

### 决策 1：企业原表 + 部门覆盖，不复制继承结果

- **备选**：给每个部门复制一份最终模式；或只保存显式覆盖。
- **选定**：保留现有企业 `DshModelAuditSetting`，在同一 model 文件增加部门覆盖表。
- **原因**：spec AC-04 要求同值显式覆盖保留，AC-06 要求部门移动即时重新继承。复制结果会混淆显式与继承并需要批量重算；稀疏覆盖只需删除某一行即可恢复继承。
- **重新考虑条件**：产品改为历史时点策略查询或大规模离线影响分析；本期不预计算最终模式。

### 决策 2：新增批次明细，与现有操作历史同事务保存

- **备选**：只比较企业 after_mode；修改原历史表列；或另存完整变更载荷。
- **选定**：保留原历史表，增加同操作的批次明细表，记录规范化请求、部门 before/after 和原保存结果。企业行 version 仍为整批配置修订。
- **原因**：原 Repository.change 仅比较 actor、expected_version、after_mode，无法识别“相同企业模式、不同部门变更”的幂等冲突。附表支持完整比较且无需改旧表；事务同时更新企业版本、覆盖项和两份历史。
- **重新考虑条件**：后续统一操作历史模型提供完整载荷能力，再迁入统一模型；本期不回填旧历史。

### 决策 3：复用组织权威事实，按请求解析并固定模式

- **备选**：客户端提交部门/版本；按所有兼属合并；按 Department.tenant_id 直接过滤；或使用组织 application 的主部门及祖先事实。
- **选定**：认证租户/账号为输入，只取主部门；复用 `membership_policy_facts_sync` 的业务归属与祖先边界。主部门事实查询在组织 Repository 内补足并由 application 导出，不新增 DAO，也不在 DSH 查询整棵组织树。
- **原因**：用户已明确主部门及服务端执行。`PolicyScopeRepository._resolve` 已处理 storage/business tenant 和挂载边界，直接按存储 tenant_id 会错排有效部门。
- **重新考虑条件**：真实测量证明路径读取成为瓶颈，再优化批量路径查询；不得先增加有失效风险的策略缓存。

### 决策 4：配置写入串行，运行时读取不锁住企业行

- **备选**：所有模型请求都锁企业行；或不加锁读取并校验配置及组织事实是否稳定。
- **选定**：写入使用现有企业行锁；模型请求使用短事务读取，检查前后修订与组织事实一致，有限重试一次，仍不稳定则按读取失败降级 OFF。标题/反馈原有写入事务继续使用现有企业行锁。
- **原因**：模型审计是可降级的旁路，不能让整个租户的模型请求竞争一个独占锁。双读校验避免在读提交环境混合企业旧值与部门新值；已有标题/反馈锁还承担保留期顺序，不能移除。
- **重新考虑条件**：真实测量显示重试频繁，再调整读快照策略；本期不引入共享锁方言差异或分布式锁。

## 4. 系统现状与实现结构

### 4.1 已核对的源码现状

| 位置 | 基线事实 |
|---|---|
| `dsh/api/endpoints/model_audit_admin.py` | GET settings 返回 mode/version/content_available，PUT settings/{tenant_id} 接收 operation_id/expected_version/mode |
| `dsh/domain/services/model_audit_setting.py` | 读管理设置调用 authorize_admin，修改另要求 instance scope；运行时读取有超时，异常返回带 read_failed 的 OFF |
| `dsh/domain/repositories/model_audit_setting.py` | read 是企业模式；change 用企业行锁和操作历史；lock_retention 还供其他审计写入使用 |
| `dsh/audit_runtime.py` | capture 已接收 principal，但 read_mode 没有账号参数；每轮返回独立 AuditCapture |
| 标题、反馈 Endpoint / Service / Repository | 服务读取模式且写事务内再次读取企业行；不能只改服务层或 capture |
| `department/application/business_scope.py` | 已提供业务部门目录、membership_policy_facts_sync；内部 `_resolve` 检查组织链、租户挂载及投影状态 |
| `core/database/model_discovery.py`、`tenant_filter.py` | schema 工具发现 SQLModel，运行时过滤只覆盖已发现模型；建表与注册过滤是不同步骤 |

以上为源码事实，未执行真实 MySQL/DM8 或业务环境验证。

### 4.2 当前数据流

管理：`认证 → 原管理权限及目标租户 → Service → 同一 SQL 事务 → 企业行锁 → 幂等/修订/部门事实校验 → 原子保存 → 返回原企业快照`。

本人查询及采集：`认证 principal → 当前业务租户/账号 → 组织主部门事实 → 企业及相关祖先覆盖快照 → 生效模式`。本人查询失败报错；采集失败 OFF + 尽力记录 MODE_READ_FAILED，不阻断模型调用。

标题/反馈：`原认证及请求解析 → Service 读取模式 → 原写事务企业行锁 → 按本人主部门重新解析 → 原有记录存在性/敏感词条件 → 更新`。事务内读到 OFF 时保留当前仅限有效敏感词记录的条件；不得只凭预读放行。

敏感词事件接收、历史正文读取及异步 writer 保持现有流程；writer 使用请求捕获时的模式，不在落库时用新策略否决在途记录。

### 4.3 持久化与升级

新增模型均放在现有 `dsh/domain/models/model_audit_setting.py`，保证现有导入链加载；已通过模型发现和运行时 tenant-filter 注册测试验证新表，不能仅依赖测试手动注册 tenant 表。

| 表/模型 | 列与约束 |
|---|---|
| 原 DshModelAuditSetting | 完全保留；mode 为企业模式，version 是企业与所有部门设置的统一修订；保留 cleanup/watermark 列 |
| 原 DshModelAuditSettingChange | 保留；每次成功保存仍记录企业 before_mode/after_mode，即使只改部门也记录相同企业模式和递增版本 |
| 新 DshModelAuditDepartmentSetting | UUID id；非空 tenant_id、department_id；mode 限 OFF/METADATA/CONTENT；updated_by、create_time/update_time；唯一 (tenant_id, department_id)；不存 INHERIT 行 |
| 新 DshModelAuditPolicyBatch | UUID id；tenant_id、operation_id、actor_user_id；request_payload、department_changes 为 JsonType；result_mode/result_version；生命周期时间；唯一 (tenant_id, operation_id) |

request_payload 只包含期望修订、是否提交企业 mode 及其值、按 department_id 排序的部门变更。区分省略 mode 与显式提交；null 不代表省略。department_changes 历史包括 before/after 的显式值，继承用 INHERIT 表示。不保存正文、会话标题或认证凭据。

两张新表遵循 backend AGENTS 的 whole-table creation：升级时由模型发现 create_all 创建，不增加只建新表的 Alembic revision。无旧表 DDL、无数据回填。空覆盖自然维持升级前的企业策略。部署必须先按现有标准升级 schema 再切 API/worker；旧后端二进制看不到部门覆盖，功能启用后不能直接降回旧代码并继续处理采集。

### 4.4 配置保存事务

1. Service 复用 authorize_admin 和 instance scope 限制，进入目标业务租户 `profile_scope`，开启 repository_scope。
2. 获得企业行锁；不存在时使用现有 lock_retention 的创建/flush 方式，竞争失败返回操作冲突，回滚后重试需要新事务。
3. 在锁内先按操作键查批次/旧历史：新批次比较完整规范化载荷和 actor，匹配返回首次 result；不匹配冲突。旧历史无附表时，只允许原三字段请求按旧语义重放，不接受借用旧键新增部门变更。先处理重放，再判版本，避免同请求重试因修订已增而失败。
4. expected_version 必须等于当前企业 version。组织 application 核验全部目标有效、属当前业务租户；校验重复 ID、数量和 CONTENT 加密准备。显式 CONTENT 即使根 OFF 也要求加密能力，避免隐藏无效选择。
5. mode 省略保留企业值；部门显式值 upsert，INHERIT 删除对应覆盖。ORM 修改及显式 tenant_id 与当前严格作用域一致；若使用 bulk DML 必须套 apply_strict_tenant_filter。
6. 企业 version 加一；企业、覆盖、原历史、批次明细一次提交。冲突和任何校验失败整批回滚，不改变 cleanup/watermark。

同值显式提交允许保存，首次成功增加修订，幂等重放不增加。保留原历史 operation_id 作为全局主键的既有约束，不扩大其幂等键可用范围。

组织成员/层级变更不通过审计配置锁，本次采用校验时已确认的组织事实；保存后部门若移动出当前业务租户，旧覆盖仍属于原租户且不参与新租户计算，不自动迁移或清除历史。元数据中部门改名不会改写配置主键。

### 4.5 运行时解析与一致性

已提供 `DshModelAuditSettingRepository.read_effective(user_id)`，返回仍为 AuditModeSnapshot；管理 `read()` 不变。领域 Service 的 `read_effective(user_id)` 要求本人 ID，运行时各调用方传认证本人 ID，不能漏传后静默沿用企业模式；相应 read_snapshot 注入函数一并接收 user_id。现有无参调用方及测试都需更新，管理读取仍使用独立的 read_admin/read 接线。

解析规则：

1. 读企业 mode/version，不存在视为 OFF/0。根 OFF 可直接返回 OFF，不需要读取组织。
2. 组织 application 读取本人主部门关系；没有关系、可证实已删除/归档、可证实为其他业务租户，返回“无适用主部门”，回退企业默认。无法确认路径、暂存投影、查询失败、组织链异常属于不可用，不能当成无主部门。发现多条主部门关系也视为不可用，不随意取兼属或第一条。
3. 适用主部门的 ancestor_ids 从当前业务租户边界开始，只查询这些 ID 的当前租户覆盖；由叶至根找第一个显式值，没有则企业默认。使用组织权威祖先列表，不从部门名称猜测路径，也不继承挂载边界之外的父租户配置。
4. 同一短事务中，读取企业前修订、主部门关系及其事实签名、相关覆盖，再重新读取事实签名与企业修订。签名包括主部门关系 ID、部门 ID、祖先 ID、组织版本；不能只比较最终模式。SQLModel/SQLAlchemy 复读必须刷新已缓存对象，避免 identity map 返回旧值。MySQL 快照读可得到同一事务快照；DM8 读提交场景由前后校验发现交叉变化。
5. 修订或事实变化则退出事务，最多新事务重试一次。仍变动或查询异常时，采集路径按 AC-20 降级 OFF；本人查询返回既有 DshInternalErrorError，不能伪造正常 OFF。
6. 返回值在本轮独立捕获对象固定。配置保存发生在最终读取之后时，已确定模式的请求按原模式完成，后续请求重新读取。

组织事实 helper 将“可证实无适用主部门”与“事实不可用”分别返回/抛出，不能把既有 RolePolicyUnavailableError 全部转成企业默认。新增 helper 由组织模块 Repository 实现、application 导出，必要时复用原 `_resolve`，无新权限判定。

此校验不向客户端暴露组织或策略版本，不在不同请求间缓存。标题和反馈在已持有企业锁的写事务内复用解析算法，保留原有事务重试和保留期锁序；模型 capture 及本人查询不写入或创建企业配置行。

### 4.6 目录、分页与模块职责

管理目录复用 `business_departments_sync` 获取目标业务租户的可配置范围，包含挂载租户部门、排除其他业务租户。企业根 Department 不重复作为可覆盖业务部门，显示企业配置行；其内部 ID 不接受 department_changes，根只能通过 mode 更新。主部门为该根时直接用企业默认。业务树顶层 parent_id 对企业根归一为 null。

一次目录读取批量取得本租户覆盖，使用父链计算当前返回节点结果，不逐节点查数据库。parent_id 指向的目录节点必须在范围内；keyword 与 parent_id 互斥。按 department_id 升序游标分页，limit+1 判断更多，搜索 `%`、`_` 按字面量转义。path 使用业务边界以下的路径，搜索不泄漏外租户祖先。

目录可能有不同读取时刻的数据；version 用于保存冲突，不作为组织版本。预览由平台基于已加载节点展示，保存后重新读取。无全员影响计数和独立预览接口。

| 模块/文件 | 做什么 | 不做什么 |
|---|---|---|
| model_audit_admin.py / 新本人策略 Endpoint | 参数、认证、现有响应格式 | 不写 ORM，不跨模块 API import |
| model_audit_setting.py Service | 原权限、租户作用域、阻塞线程和失败降级 | 不写 ORM，不扩大权限 |
| model_audit_setting.py Repository | 企业锁、配置/批次事务、有效模式查询 | 不决定管理员身份 |
| department application / policy_scope_repository.py | 主部门及业务归属事实，区分不存在与不可用 | 不读审计覆盖，不配置审计 |
| audit_runtime.py | 用本人 ID 解析、固定模式、异常证据 | 不信任客户端采集模式 |
| title/feedback Repository 与接线 | 写事务内使用主部门模式 | 不移除保留期锁，不绕过敏感词限制 |

## 5. 已知坑及处理

| 已核对事实 | 忽略的后果 | 设计处理位置 |
|---|---|---|
| 部门存储租户不等于挂载后的业务归属 | Child 目录缺失或继承到 Root 的配置 | §4.5，组织 application facts |
| 标题和反馈在事务内重新读取企业模式 | 只改 capture 会使部门 OFF 后继续写附加信息 | §4.2，两个 Repository 内替换为主部门判定 |
| lock_retention 同时保护清理水位 | 将配置逻辑全盘替换可能使历史记录复活 | §4.4 保留原企业行和锁序 |
| 异步 writer 会在关闭后落库旧请求 | 用当前开关拦截写入会破坏已确认的在途规则 | §4.2/4.5，捕获时固定模式 |
| 原幂等比较不包含部门载荷 | 相同操作键不同部门改动可能被误当重试 | §4.4，新增批次明细 |
| SQLModel identity map 可保留读取对象 | 二次读取修订看似相同却未真正刷新 | §4.5，复读刷新并加并发测试 |
| 单独建表不等于被运行时 tenant filter 注册 | 本地 fixture 通过但线上读到其他租户覆盖 | §4.3，验证 discovery 和 API/worker 注册 |

## 6. 对外契约与依赖

### 6.1 提供的契约

完整示例及字段在 [api-draft.md](api-draft.md) 维护，设计确认后作为实施契约同步，不复制另一份完整 JSON。

| 契约 | 字段/返回 | 消费者与兼容性 |
|---|---|---|
| GET /api/v1/dsh/admin/model-audit/settings | 原 mode/version/content_available | 平台原 getAuditMode；结构不变 |
| GET …/settings/departments | tenant_id/parent_id/keyword/cursor/limit；version/items/next_cursor | 新平台树；每项 department_id/parent_id/name/has_children/configured_mode/effective_mode/inherited_from/path |
| PUT …/settings/{tenant_id} | 原 operation_id/expected_version；mode 可省略；department_changes 最多 100 | 平台原 saveAuditMode 继续工作；返回原企业快照 |
| GET /api/v1/dsh/model-audit/policy | 原生 JSON effective_mode；无目标账号参数 | 桌面提示；与模型发送解耦，无 policy_version |
| Service.read_current(user_id) / read_effective(user_id) | 前者查询失败抛错，后者为采集降级 OFF | 本人查询 / 采集，不将读取失败伪装为正常 OFF |
| Repository.read_effective(user_id) | AuditModeSnapshot，带企业配置修订供内部一致性使用 | capture、本人查询、标题/反馈；不替代管理 read() |
| 组织 primary_membership_policy_facts_sync | 适用事实/无适用主部门/不可用异常 | 审计 Repository；签名可供同事务复核，不对桌面公开 |

新管理目录复用原审计管理权限依赖和 authorize_admin。新本人查询路由使用 DshRoute/desktop_principal，注册 S.CREDENTIAL，不能从管理 token 或 query 构造任意账号。所有设置/本人模式响应 no-store。模式值、ID 使用现有严格 DTO；未知字段及 null mode 拒绝。

无效部门、父节点/游标/重复项等沿用管理 26131（DshAuditQueryInvalidError）；保存冲突用已有 DshOperationConflictError；加密准备不足用 26135；权限用现有拒绝；本人查询不可用用 DshInternalErrorError。管理响应保持业务封装，桌面保持 DSH 真实 HTTP 错误。无新错误码或三语言文案变更需求。

### 6.2 依赖的契约

| 依赖 | 风险及处理 |
|---|---|
| 组织主部门 is_primary 及 business_scope application | 挂载边界或事实签名语义变化会影响继承；只用组织导出接口 |
| authorize_admin、UserPayload、desktop_principal | 不同认证与 scope 不可混用；写入保留 instance 限制 |
| repository_scope / run_audit_blocking | 线程必须继承目标租户 ContextVar；超时线程结果不能在晚到后启动采集 |
| SQL / dialect_helpers / schema discovery | 无新系统二进制；Linux 中央回归验证 DM8，不能用 SQLite 证明锁行为 |
| 原 AuditCapture、队列、加密对象存储及 retention_guard | 无新增 MinIO/Redis协议；队列及存储故障沿用既有证据与容错 |

## 7. 测试与可观测

本地已执行分层验证，实际结果见 [code-review.md](code-review.md)。真实 MySQL/DM8、部署环境及真实身份授权验收未执行。

- 单元：继承、根 OFF、同值独立、主部门/兼属、确认无部门与读取异常区分；目录搜索/分页边界。
- Repository：扩展现有 `test/dsh/test_model_audit_setting.py` 和 fixtures，覆盖原子回滚、完整载荷幂等、旧操作重放、旧调用兼容、tenant registration。新增组织事实测试覆盖挂载和活动状态。
- 并发：MySQL 两个独立会话验证保存互斥及读取修订交叉；组织/配置变化测试证明不能混合旧企业模式与新覆盖。DM8 同类行为由 Linux 中央回归验证，macOS 本地不声称通过。
- 调用链：原标题/反馈与采集测试继续运行；验证部门关闭但企业开启时不会漏入口，敏感词独立记录及在途异步写入仍成立。
- API E2E：覆盖配置权限、跨租户拒绝、本人查询、两个模型接口及流式/非流式；使用原有模型测试适配器控制供应商返回，不访问真实客户数据。

可复跑的定向命令：在 src/backend 运行 `uv run pytest test/dsh/test_model_audit_setting.py test/dsh/test_model_audit_title.py test/dsh/test_model_audit_feedback.py`，另加入本期测试文件；按仓库要求运行 arch-guard、Ruff/F821 和 `/e2e-test`，最后 `/sdd-code-review --base feat/3.2.0-alpha2`。测试基线与改后使用同一选择；依赖故障与引入回归分别记录。

人工 API 验收准备：测试租户中配置管理员、仅有读取权限的原租户管理员、普通员工三个身份；创建财务部、核算组和显式 OFF 的薪酬组。管理员经第 6 节 GET 取得 version 后 PUT 部门配置；用员工 GET 本人模式，随后调用任一现有模型入口；查管理审计记录验证保存范围。关闭企业后再发请求应无新模型审计记录，关闭前阻塞的 CONTENT 请求完成后仍可落库。普通身份 PUT 及跨租户 department_id 必须拒绝。真实凭证只使用环境注入，不写文档。

可观测复用 mode_read_failed 指标和 MODE_READ_FAILED 证据；组织或修订持续变化归读取失败，记录错误类别而不打印输入、回复或 token。本人查询返回失败，capture 失败仍调用模型。无需新增监控服务。

## 8. 已知限制与不投入项

- 客户端盾牌在刷新前可能滞后，按用户决定不加发送握手或推送。
- 管理目录使用组织模块现有范围批量读取，返回分页；模型热路径不使用全树目录。只有实际测量目录规模成为瓶颈时再增加组织分页事实接口。
- 模型读与组织变化重叠时可短暂降级 OFF，这是已确认的读取失败边界，不用旧缓存继续采集。
- 不开放仅凭部门管理员身份修改策略；不新增预览服务、授权动作或策略复制迁移。

## 修订历史

| 日期 | 内容 | 依据 |
|---|---|---|
| 2026-12-15 | 设计初稿并同步当前实现，明确新表、原事务、主部门事实及 API/worker 调用链 | 用户确认设计后的实现与验证 |
