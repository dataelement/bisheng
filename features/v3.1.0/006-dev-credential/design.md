# Design: 云端工作台 —— 本机调试的开发凭据（F006）

## 1. 目标与非目标

- 目标：本机试用时客户端替员工申请一把短效凭据注入本机云端服务，服务用和线上同一套接口（OpenAI 兼容模型面、`/api/v2` 知识库检索）、同一套范围规则（声明 ∩ 本人权限）。
- 非目标：客户端、命令行、管理界面。

## 2. 关键约束

- C1：`dsh` 接口层只做鉴权与参数，签发逻辑放在 `app_publish` 领域服务（能力总线所在），由 `app_publish/composition.py` 登记解析器 —— 和托管应用运行凭据完全同构。
- C4 / F055 AC-52：能力总线之外的开放接口路由默认拒绝这个主体。
- F055 INV-28：失效靠凭据缓存 TTL（≤ 5 秒）+ 解析器每次重查主体状态，不加轮询。
- 不改 `OpenApiPrincipal` 的使用方式：新主体仍是一个 `OpenApiPrincipal`，`actor_kind` 多一个取值。

## 3. 方案对比与选定

### 决策 1：新主体种类，还是伪装成托管应用

- 备选 A：复用 `hosted_app` 主体，`subject_ref` 指向一个假应用。少改分支，但 `load_effective_declaration` 从已上线版本读声明、访问者令牌按 `app_id` 核对、台账的 `app_id` 都指向 `app` 表，处处要「如果是假应用则例外」，而且审计里分不出开发调试。
- **选定 B：新主体 `dev_credential`**（前缀 `bs-dev-`）。在 `model_range_policy`、能力总线、`access_context` 范围闸门、检索门面、开放端点工具这几处把「托管应用」的判断改成「能力总线主体」集合 `{hosted_app, dev_credential}`，再在声明来源上分流：托管应用读上线版本，开发凭据读 `dev_credential_subject.declaration`。

### 决策 2：声明怎么存、怎么解析

- 签发时把请求体的 `capabilities` 用清单同一个 `CapabilityDeclaration` 校验，知识库引用用能力总线已有的 `_resolve_knowledge_refs` 解析成 id（解析不到 / 歧义 → 16202 带原因，和发布预检一致）；模型只存名字，调用时按名字落在「声明范围」里再由模型面解析。
- `dev_credential_subject`：`id`、`tenant_id`、`user_id`、`dsh_session_id`、`session_reference`（可空 JSON，记录签发会话权威来源）、`slug`、`declaration`（JSON：`models: [name]`、`knowledge: [{label, knowledge_id, knowledge_name}]`）、时间戳。同一 `(tenant_id, user_id, dsh_session_id, slug)` 一行，重复申请更新声明和会话引用。
- 开发主体在能力总线里的 `app_id` 写成 `dev:{subject.id}`（`capability_call_record.app_id` 是 String(64)，无外键），`EffectiveDeclaration(app_id="dev:…", version_id="dev", app_name=slug)`。

### 决策 3：代表谁

- `OpenApiPrincipal(actor_kind="dev_credential", actor_id=subject.id, actor_name=slug, subject_ref="dev:{id}", resource_owner_user_id=user_id, authorization_subject=("user", user_id), effective_user_id=None)` —— `effective_user_id` 留空和托管应用一样，让非能力总线的路由走默认拒绝。
- 模型面：`resolve_range_and_subject` 对开发主体的访问者头可选：带了就核对是同一人（令牌的 `app_id` 声明为 `dev:{id}`），不带按员工本人；主体一律是 `user / user_id`。`assert_hosted_model_binding` 对开发主体不做绑定核对（声明只有名字）。
- 知识库：`filelib.retrieve_chunks` 的能力总线分支对开发主体用 `access_user_id = 访问者（核对同一人）或员工本人`。

### 决策 4：访问者凭据从哪来

- 线上由入口代理签 OBO 令牌；本机没有入口。签发接口顺手用同一个 `_issue_obo_token(app_id="dev:{id}", user_id, tenant_id, subject_kind="user")` 签一把给客户端，让本机云端服务收到的请求头和线上一样。OBO 未配置（`obo_secret` 缺）时响应里没有 `access_token`，不影响其他字段 —— 开发主体不带头也能按本人判。

### 决策 5：失效

- 解析器 `resolve_dev_credential(row)` 每次（缓存过期后）重查：主体行存在；有 `session_reference` 时通过平台会话 `validate_reference` 校验并核对人 / 租户 / session id，无引用的历史行仍检查 DSH 会话；员工在职、仍在该租户（`current_runtime_person`）；仍持 `plugin_workbench_cloud` 或是管理员（`effective_web_menu_contains` / `_is_administrator`）。身份失效 → 26002，平台服务不可用保留 503。
- 执行守卫 `assert_dev_credential_executable` 使用同一会话校验，通过现有 `run_async_safe` 桥接，注销后的排队任务同样拒绝。
- 续期：每次签发前吊销该主体除最近 2 把之外的凭据（`REVOKE_REASON_REISSUED`），新签一把 → 同时有效 ≤ 3 把。

### 决策 6：有效期与审计

- 8 小时（常量 `DEV_CREDENTIAL_TTL_SECONDS`），`KeyIssueRequest.expires_at` 落到 `api_credential.expires_at`，`is_valid_at` 已有。
- `CredentialService.issue(created_by=user_id, audit_operator=员工本人)`，凭据名 `dev:{slug}`；模型调用记录 `actor_kind="dev_credential"` 本身就是「开发调试」的标注。

## 4. 系统现状（接手必读）

- 凭据底座：`open_api/domain/models/api_credential.py`（前缀、主体种类、CHECK 约束）、`credential_validator.py`（前缀 ↔ 主体 pin、`SUBJECT_RESOLVERS`）、`execution_context.SUBJECT_EXECUTION_GUARDS`。
- 托管应用运行凭据：`app_publish/domain/services/app_credential_service.py`（签发 / 解析范式）、`hosted_app_subject` 表。
- 能力总线：`capability_bus_service.py`（`EffectiveDeclaration`、`load_effective_declaration`、`HostedAppDeclarationAdapter`、`CapabilityBusService.retrieve`、`hosted_app_access_user`、`derive_scopes`、`model_face_base_url`）。
- 模型面：`open_api/domain/services/model_range_policy.py`（`resolve_range_and_subject`、声明端口、访问者校验端口）、`model_gateway_service.py`。
- 范围闸门：`open_api/domain/services/access_context.py`（`marker.hosted_app`）；检索门面 `knowledge/domain/schemas/retrieval_facade.py`；开放端点 `open_endpoints/domain/utils.py`。
- 访问者令牌：`app_runtime/domain/services/entry_authz_service._issue_obo_token` / `verify_obo_claims`。
- 桌面会话：`dsh/domain/repositories/local_session.DshSessionRepository.get`、`dsh/operations_runtime.repository_scope`。

## 5. 已知坑

- `access_context` 的闸门和 `scopes.py` 的 `HOSTED_APP_ACTOR_KIND` 是叶子模块里的字面量，不能从凭据模型导入；新常量同样写在 `scopes.py`。
- `model:invoke` 是开放平台扩展作用域，`open_platform.enabled=false` 的部署签不出带模型能力的凭据（`validate_scopes` 会拒）——和托管应用发布一致，错误直接返回。
- `_resolve_knowledge_refs` 要在租户上下文里跑（`tenant_execution_scope`）。

## 6. 测试

- 单元：签发（门槛、知识库解析失败、空声明、续期上限）、解析器（会话吊销 / 员工停用 / 菜单收回 / 到期 → 26002）、模型范围（声明范围、访问者核对、未声明拒绝）、知识库检索分流、范围闸门拒绝、执行守卫。
- 本机：`tools/f002-local/verify_f006.py` 走真实接口（签发 → 模型列表 → 未声明模型拒绝 → 退出登录后失效）。

## 7. 3.2 合并修订（2026-12-09）

- PR #2868 交付目标改为 `feat/3.2.0-alpha1`，保留原文档路径。`v320_merge_cloud_workbench` 合并迁移分叉，`v320_dev_credential_session_ref` 用既有 `JsonType` 与双库列检测添加可空列；历史凭据保持原会话来源。
- `test/dsh/test_dev_credential_platform_session.py` 以真实持久化平台会话覆盖解析器及同步执行守卫的可用 / 注销拒绝；迁移测试覆盖已有行、重复升级和降级。真实 MySQL / DM8 与 Desktop 设备验收另行执行。
