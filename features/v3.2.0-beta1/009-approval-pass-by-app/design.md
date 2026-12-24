# Design: 应用发布按应用免审，审批分支支持多条件

> 对应 [spec.md](spec.md)。本文只写 How。后端路径相对 `src/backend/bisheng/`，前端路径相对 `src/frontend/platform/src/`。

## 1. 结论

无新表、无迁移。改动是 `approval_route_rule.match_config`（JSON 列）的两种新格式、网关的匹配与免审判据、管理端校验、一个应用选项接口和分支弹窗。上线流程、审计、延后投递沿用 F004，不改。

## 2. 条件格式

```jsonc
{"field": "publish_app", "app_ids": ["…"], "app_names": ["…"]}   // 指定应用
{"field": "all_of", "conditions": [{单条件}, {单条件}]}            // 两个及以上条件同时满足
```

- 单个条件仍存原有的单条件格式，无条件仍是 `{}`，所以存量分支不变（AC-16）。
- 匹配只读 `app_ids`。`app_names` 只用于展示，保存时由后端按数据库重写。
- **组合必须带 `field: "all_of"`。** 旧网关把没有 `field` 的配置当作无条件命中。带上它以后，旧网关会去申请快照里找名为 `all_of` 的字段，找不到即不命中，不会放行（AC-18）。`publish_app` 同理，所以没有取名 `app_id`（申请快照里有同名字段）。

| 备选 | 不采用的原因 |
|---|---|
| `{"conditions": [...]}`，不带 `field` | 回滚或混跑时，旧网关会把它当作无条件分支放行 |
| 新增关系表存条件 | 需要迁移；条件只随分支整体读写，没有单独查询的需求 |

**何时重新考虑**：需要在一个分支内表达「或」或嵌套时，重新设计条件结构和编辑界面；需要按应用反查它命中哪些分支时，再考虑关系表。

## 3. 网关（`approval/domain/services/approval_gate.py`）

- `all_of_conditions()`：取出组合的子条件。空、非列表、缺 `field`、嵌套一律返回 `[]`，调用方按「不命中」处理（AC-10）。不能直接用 `all()`，因为 `all([])` 为真。
- `_match_first_route()`：逐个判断条件，遇到不满足即停止。身份标签在一次匹配中只查一次。`publish_app` 比较 `business_resource_type == "app"` 和 `business_resource_id`，不读申请快照。
- `pass_route_is_unconditional()`：非空 `publish_app` 合规；组合中任一条件合规即整体合规，因为其它条件只会缩小范围（AC-12）。管理端、网关兜底、异常重试共用此函数（AC-13）。

## 4. 管理端

- `ApprovalScenarioAdminService._normalize_match_config()`：
  - 组合：至少两个条件、字段不重复、不嵌套，再逐个校验。
  - 指定应用：名单非空，且都属于当前租户。已删除的应用允许保留，否则名单里有应用被删后该分支无法再编辑（AC-05）；已删除的应用不能再发布，没有放行风险。
  - 账号：沿用 F004，错误报 18121。
  - 其它条件：必须有值。
- **18122** `ApprovalRouteConditionIncompleteError`「分支条件不完整，或包含无效的应用」。文案不提租户，因为单租户部署不显示租户概念。
- 只改启用状态时请求不带 `match_config`，不触发条件校验。

### 应用选项接口

`GET /api/v1/approval/admin/app-options?keyword=&page=1&limit=50` → `{data: [{id, name, slug, kind}], total}`

- 权限与租户沿用审批管理页的 `_ensure_admin` 和 `_tenant`。查询显式带 `tenant_id` 条件，因为超级管理员所管理的租户可能不是其归属租户。
- 不复用 `GET /apps`：它按单个应用的管理权限过滤，审批管理员看到的列表可能不全。
- 不复用 `GET /audit/apps`：它使用审计权限，且包含已删除应用。

`approval_registry.py` 中只有 `app_publish_request` 的 `condition_fields` 含 `publish_app`（AC-01）。

## 5. 前端（`pages/ApprovalPage/`）

| 文件 | 职责 |
|---|---|
| `RouteDialog.tsx` | 维护条件列表。一个条件输出单条件格式，多个输出 `all_of`。每种条件只提供一次。 |
| `components/RouteConditionRow.tsx` | 单个条件的字段、值、删除按钮和未填提示。 |
| `components/PublishAppPicker.tsx` | 应用远程搜索多选，显示「名称 (slug)」。搜索结果没有的已选项仍可见、可移除。 |
| `approvalMetadata.ts` | `splitConditions`、`isConditionComplete`、`limitsExemption`（与后端判据一致）、`conditionLabel`。 |

## 6. 已知坑

| 坑 | 不知道会怎样 | 处理位置 |
|---|---|---|
| 组合缺 `field` 会被旧网关当作无条件 | 回滚后免审放大到所有申请 | §2 |
| `all([])` 为真 | 损坏的组合变成无条件命中 | `all_of_conditions()` |
| `role_2` 是内置普通用户角色 | 单独使用等于全员免审 | `pass_route_is_unconditional()`、`limitsExemption()` |
| 应用首次提交发布后才有记录 | 管理员以为搜不到应用是故障 | spec §3 |

## 7. 对外契约与依赖

- **对外提供**：`match_config` 的 `publish_app`、`all_of` 两种格式；`GET /approval/admin/app-options`；错误码 18122；`list_presets` 中应用发布场景的 `condition_fields` 现为 `["publish_app"]`。
- **依赖**：`app` 表的 `id`、`name`、`slug`、`kind`、`state`、`tenant_id`；应用发布提交审批时 `business_resource_type="app"`、`business_resource_id=app_id`（`publish_approval_service.submit()`）。后者改动会使「指定应用」条件失效。

## 修订历史

| 日期 | 改动 | 原因 |
|---|---|---|
| 2026-12-18 | 初稿，与实现同步 | F009 立项；用户授权后续步骤不再逐项确认 |
