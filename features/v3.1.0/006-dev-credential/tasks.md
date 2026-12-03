# Tasks: 云端工作台 —— 本机调试的开发凭据（F006）

## 状态

- 分支：`feat/3.1.0-006-dev-credential`，叠在 F005 之后。
- 2026-11-27 01:00：立项。
- 2026-11-27 01:10：Wave A / B / C 代码完成，本机验收 `verify_f006.py` 11 / 11；迁移在本机 MySQL 升级 → 回滚 → 再升级通过。

## Tasks

### Wave A 主体与数据

- [x] A1 `api_credential`：`SUBJECT_KIND_DEV_CREDENTIAL = "dev_credential"`、`DEV_CREDENTIAL_TOKEN_PREFIX = "bs-dev-"`、`CREDENTIAL_SUBJECT_KINDS`、CHECK 约束四值；`credential_validator._SUBJECT_KIND_PREFIXES` 加前缀；`OpenApiPrincipal.actor_kind` 加取值；`scopes.py` 增加 `DEV_CREDENTIAL_ACTOR_KIND` 与 `CAPABILITY_BUS_ACTOR_KINDS`。覆盖 AC-04 / AC-06
- [x] A2 新表 `dev_credential_subject`（模型 + DAO）与 Alembic 迁移（建表 + 放宽 `api_credential` CHECK，down_revision = `f005_cloud_workbench_publish_columns`）。覆盖 AC-01

### Wave B 签发与解析

- [x] B1 `app_publish/domain/services/dev_credential_service.py`：`DevCredentialService.issue(actor, principal, slug, capabilities)`（门槛复用 F005 `_is_administrator` / `_holds_cloud_menu`；知识库解析 `_resolve_knowledge_refs`；主体 upsert；吊销多余旧凭据；`CredentialService.issue`；OBO；环境变量）；`resolve_dev_credential` / `assert_dev_credential_executable`；`load_dev_declaration(ref)`。覆盖 AC-01 / AC-02 / AC-03 / AC-07 / AC-08 / AC-09
- [x] B2 `app_publish/composition.py` 登记解析器与守卫。
- [x] B3 `POST /dsh/apps/dev-credential`（`dsh/api/endpoints/apps.py`），请求体 `{slug, capabilities}`；请求范围清单重新生成。覆盖 AC-01

### Wave C 范围判定

- [x] C1 `model_range_policy`：开发主体分支（声明来源 `dev:` 分流、访问者可选并核对同一人、主体为员工本人；绑定核对跳过）。覆盖 AC-04
- [x] C2 能力总线：`load_effective_declaration` 对 `dev:` 引用读开发主体；`hosted_app_access_user` 对开发主体缺头回退本人；`filelib.retrieve_chunks`、`retrieval_facade`、`open_endpoints/utils`、`access_context` 闸门改用 `CAPABILITY_BUS_ACTOR_KINDS`。覆盖 AC-05 / AC-06

### 验证

- [x] E1（2026-11-27 01:10）单元测试：`test_dev_credential.py` 17 条、`test_model_range_policy.py` +3、`test_capability_knowledge.py` +3，相关选集 132 条通过；`test/open_api test/open_endpoints test/knowledge` 与干净基线对比新增失败 0；本机 `tools/f002-local/verify_f006.py` 11 / 11（门槛 16234、解析不到的知识库 16202 带标签、非法 slug、签发响应与环境变量、非能力总线路由 26052、续期旧凭据仍可用、桌面退出登录 6 秒后两把凭据都 26002）。**未验到**：模型面（本机 `open_platform` 未开，模型网关未挂载，带模型声明的申请被作用域策略拒 26023 —— 这是部署配置问题，与托管应用发布一致）、知识库检索走能力总线的真实调用（单测覆盖）、达梦。B3 的请求范围清单：`export_request_scopes.py --check` 通过，无变化（`/dsh/apps/*` 已按路由器登记）。
