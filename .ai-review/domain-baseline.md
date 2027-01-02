# 业务规则基线（domain-baseline）

> 对齐提交：`feat/3.2.0-beta2` @ `ca1e7a26c7af9e10f0e8b773269ef26ce9548d7e`（单仓，不涉及跨仓）。
> 权威来源：架构法则以 [`docs/constitution.md`](../docs/constitution.md) 为准，仓库级约定以 [`AGENTS.md`](../AGENTS.md) 为准。本文件只做评审索引与摘录，不复制、不改写这些规则；如有出入，以原文为准。
> 只记录本次只读体检中从仓库文件核实的事实。未核实或尚未确定的规则标为“待定”，不臆测。

## 1. 角色权限与数据隔离边界

- **权限统一入口（C4）**：具体资源动作经 `bisheng.permission.application` 导出的应用协议（如 `require_business_action`）授权。业务模块不得直接查询 `role_access`、OpenFGA 或旧 relation 模板做资源授权，也不得导入 OpenFGA 客户端或构造 transport tuple（RULE-8 / RULE-9）。来源：`docs/constitution.md` C4。
- **资源动作判定顺序**：`super_admin` → 租户不匹配拒绝 → 租户管理员 → Catalog/动作门禁 → OpenFGA。菜单 RBAC 只控制页面入口与平台能力，不能在 OpenFGA 拒绝或异常时作为兜底放行。来源：`docs/constitution.md` C4、`docs/architecture/10-permission-rbac.md` §1.3、§2.2。
- **失败闭合**：OpenFGA 超时或不可用、Store/model 不匹配、CURRENT Catalog 数量不为 1、动作未注册等情况下一律拒绝；禁止恢复旧 Config、creator、RoleAccess 或 relation 模板作为兜底。来源：`docs/architecture/10-permission-rbac.md` §12。
- **业务侧先核实目标**：业务 Service 先核实资源存在性、租户、状态、父级与版本，再构造 `VerifiedPermissionTarget`；权限模块不查询业务 ORM。来源：`docs/architecture/10-permission-rbac.md` §1。
- **多租户（C3）**：普通 ORM 读依赖对已登记租户表的自动过滤；子查询、`UNION` 等隐藏租户表的场景需补 `build_tenant_filter_clause()`；批量 UPDATE/DELETE 使用 `apply_strict_tenant_filter()`；原生 SQL 需显式限定租户。`multi_tenant.enabled=false` 时等同单租户（默认 `tenant_id=1`）。来源：`docs/constitution.md` C3。
- **三层管理员**：全局超管、Root 管理员、子租户管理员的边界见 `docs/architecture/12-multi-tenant.md` §13。跨租户授权在授权接口被硬性拒绝；同一租户内成员默认看不到彼此资源，需显式授权。
- **路由请求范围**：`src/backend/bisheng/api/router.py` 为各路由声明 `request_scope`，取值为 `tenant`、`personal`、`identity`、`platform`、`credential`、`public`（定义于 `src/backend/bisheng/common/request_scope.py`）。新增或修改路由时需核对声明的范围是否与预期访问者一致。
- **匿名公开通道**：`/api/v3` 由 `src/backend/bisheng/public_endpoints/api/router.py` 以固定白名单挂载（workflow、assistant、flow、chat、llm）；该文件说明公开请求始终以配置的操作者身份执行，调用方凭据与身份头既不授予访问也不阻止匿名访问。
- **开放接口**：`/api/v2` 在路由层统一依赖 `verify_open_api_access`。来源：`src/backend/bisheng/api/router.py`。
- **单租户部署不展示租户概念**：`multi_tenant.enabled=false` 时页面不得出现租户措辞或租户专属控件。来源：`src/frontend/AGENTS.md`。
- 待定：各业务资源的具体动作清单与产品侧授权策略，以对应 PRD 与 Catalog 为准，本文件不展开。

## 2. 核心主流程与幂等底线

- **分层调用链（C1）**：`Router → Endpoint → Service → Repository → DB`，不得跨层；后端不得导入容器编排 SDK 或访问 docker socket（RULE-10），编排经独立的 `src/runtime-manager/`。来源：`docs/constitution.md` C1。
- **迁移拓扑**：迁移图必须只有一个 head；新迁移的 `down_revision` 必须是当前唯一 head，文件名前缀不代表拓扑顺序。并行分支产生多个 head 时用显式 merge revision 合并，不改已发布迁移。来源：`src/backend/bisheng/core/database/alembic/AGENTS.md` §0～§4。
- **迁移只含 DDL**：迁移中唯一允许的数据效果是新增列的 `server_default` 回填；回填、去重、清理等数据操作放到 `scripts/` 运维作业或 DBA 手册，在部署前单独执行。来源：同上 §5、`src/backend/AGENTS.md`。
- **建表与改表分工**：新整表由 SQLModel `create_all(checkfirst=True)` 创建；已有表的结构变更由 Alembic 负责，迁移需对已存在的列或索引保持幂等。来源：`src/backend/AGENTS.md`。
- **启动失败即停**：`src/backend/entrypoint.sh` 在 `alembic upgrade head` 失败时 `exit 1`，拒绝在旧结构上启动 API。
- **权限变更的持久投影与幂等**：资源创建/移动/复制/删除、授权变更、模式切换、Catalog 发布，须在修改 OpenFGA 前先记录持久操作/投影账本；重试与前向修复使用同一幂等键与冻结计划。来源：`docs/constitution.md` C4。
- **双库（C2）**：新功能必须同时支持 MySQL 与 DM8，使用 `dialect_helpers`，避免 MySQL 专有语法。来源：`docs/constitution.md` C2。
- **共享状态（C8）**：多进程共享的数据以 MySQL/DM8、Redis 或 MinIO 为准，本地文件系统只作可丢弃缓存；启动初始化需在每个需要它的进程角色中注册。来源：`docs/constitution.md` C8。
- **异步任务**：Celery 分为 knowledge、workflow、default 队列，Beat 按任务遍历活跃租户；Linsight 为独立 Worker，经 Redis 队列取任务。来源：`AGENTS.md`、`src/backend/AGENTS.md`。
- 待定：各业务流程（工作流执行、知识入库、审批等）的具体幂等键与重试语义，需在相关 PR 中按对应模块代码与设计文档核实。

## 3. 已下线入口与多端差异

- **已下线的租户切换**：`POST /api/v1/user/switch-tenant` 返回 410 Gone，且故意不挂鉴权依赖；`TenantService.aswitch_tenant` 无调用方；前端 `TenantSelect.tsx` 已是墓碑页；`GET /api/v1/user/tenants` 仍保留，仅用于展示。来源：`docs/architecture/12-multi-tenant.md` §10“已废弃”。
- **旧 RBAC 资源回调**：F048 后 `LegacyRBACSyncService` 只同步身份关系，RoleAccess 的业务资源回调为显式空操作。来源：`docs/architecture/10-permission-rbac.md` §2.2。
- **两个前端应用不得混用**：`src/frontend/platform/`（管理台，Zustand）与 `src/frontend/client/`（用户端，Recoil，基路径 `/workspace`）。来源：`AGENTS.md`。
- **接口分面**：`/api/v1` 面向前端，`/api/v2` 为开放 RPC，`/api/v3` 为匿名公开通道。来源：`AGENTS.md`、`src/backend/bisheng/main.py`。
- **部署形态差异**：同一组件可能有源码、Docker Compose、Helm 等多种部署形态，一种形态可用不代表其他形态可用；容器内外路径需区分。来源：`src/backend/AGENTS.md`“Config & Packaging Contracts”；`docker/deployment-topology.md` 描述了 Compose 与 Kubernetes 拓扑。
- **路由路径不得包含 `config`**：客户 WAF 会拦截含 `config` 的 URL；规则之前的路由冻结在 `test/api/test_route_path_naming.py`，只减不增。来源：`src/backend/AGENTS.md`。

## 4. 跨端配置与合入顺序（单仓）

- 本项目为单仓（`dataelement/bisheng`），不涉及跨仓合入顺序；仅关注仓内跨端（前端、后端、CLI、部署模板）的同步与兼容约束。
- **错误码与前端文案同 PR**：新增或修改错误码时，三语文案须在同一改动中落到 `src/frontend/packages/locales` 的 `api_errors`；生成产物不手改。来源：`docs/constitution.md` C5、`src/frontend/AGENTS.md`。
- **用户可见文案三语同步**：新增或修改的用户可见文案在同一 PR 中补齐 zh-Hans / en / ja。来源：`src/frontend/AGENTS.md`。
- **配置兼容**：共享部署模板中新引入的配置键保持注释状态，以兼容旧镜像；未知顶层 YAML 键会被忽略并告警。来源：`src/backend/AGENTS.md`。
- **CLI 构建产物**：`src/bisheng-cli/dist/` 下的 wheel 是提交进仓库的构建产物，修改 CLI 源码需同时重新构建并提交 wheel。来源：`src/backend/AGENTS.md`。
- **发布线分支**：`docs/SDD-Guide.md` 规定发布线分支是唯一事实来源，非派生分支专属的改动先落当前发布线，再向下合并；跨版本线只做 cherry-pick。
- **部署凭据升级顺序**：Helm 从更早版本升级时，需先用凭据工具生成密钥环并创建 Secret 再升级，详见 `docker/helm/README.md`；Compose 侧的凭据迁移见 `docker/README.md`。评审只核对顺序与兼容性，不记录任何密钥内容。
