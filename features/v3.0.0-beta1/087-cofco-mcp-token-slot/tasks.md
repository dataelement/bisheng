# Tasks — F087 个人令牌按用途分位

**关联规格**: [spec.md](./spec.md) · 设计: [design.md](./design.md)
**版本**: v3.0.0-beta1（中粮 1125 分支）

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已写 | 2026-12-01，依 issue #2836 与中粮交付需求写成 |
| design.md | ✅ 已写 | 2026-12-01，含分位取舍、接口、审计、界面、回滚 |
| tasks.md | ✅ 已拆解 | 2026-12-01 |
| 实现 | ✅ 17 / 17 | T001–T017 全部闭环（后端 18 个用例、前端 6 个用例全绿） |
| e2e | ⏳ 待现场 | 105 环境随知源发版后执行，见 [e2e-checklist.md](./e2e-checklist.md) |

AC 编号来源：AC-01～AC-10 = spec §验收标准。

---

## Tasks

### Wave 1 · 后端分位（Test-First 配对）

- [x] **T001**: 用途常量与映射表
  **文件**: `src/backend/bisheng/open_api/domain/services/personal_token_service.py`
  **逻辑**: 新增 `TokenPurpose = Literal["self", "mcp"]` 与 `TOKEN_PURPOSE_SELF` / `TOKEN_PURPOSE_MCP`；`PURPOSE_TOKEN_NAMES`（用途 → 凭据 `name`）、`PURPOSE_AUDIT_PREFIXES`（用途 → 审计前缀）、`TOKEN_NAME_PURPOSES`（名称 → 用途，反查用）。自签沿用既有的 `PERSONAL_TOKEN_NAME`，不新建常量。
  **覆盖 AC**: AC-03
  **依赖**: 无

- [x] **T002**: 仓储层按用途过滤
  **文件**: `src/backend/bisheng/open_api/domain/repositories/credential_repository.py`
  **逻辑**: `list_by_subject()` 与 `revoke_natural_person()` 增加可选 `name: str | None = None`；为 `None` 时行为不变。过滤条件加在 `subject_kind == "natural_person"` 之后，服务账号碰不到。
  **覆盖 AC**: AC-02, AC-09
  **依赖**: T001

- [x] **T003**: 签发只作废同用途
  **文件**: `src/backend/bisheng/open_api/domain/services/personal_token_service.py`
  **逻辑**: `issue()` 增 `purpose` 参数；`_revoke_active()` 传 `name=PURPOSE_TOKEN_NAMES[purpose]`；签发时 `KeyIssueRequest.name` 用同用途名称；审计动作 `f"{audit_prefix}.regenerate"` / `f"{audit_prefix}.create"`。
  **覆盖 AC**: AC-01, AC-02
  **依赖**: T001, T002

- [x] **T004**: 吊销按用途收窄
  **文件**: 同 T003
  **逻辑**: `revoke_self()` 增 `purpose`；`_revoke_active()` 的 `purpose=None` 表示"该持有人的全部个人令牌"（管理员按持有人吊销、级联吊销走这条）。`revoke_by_holder()` 审计动作 `open_api.pat.revoke_holder`，`purpose=None`。
  **覆盖 AC**: AC-02, AC-06
  **依赖**: T003

- [x] **T005**: 管理员按 id 吊销的审计按用途落
  **文件**: 同 T003
  **逻辑**: `revoke_by_id()` 从被吊销行的 `name` 反查用途，审计前缀随之取 `open_api.pat` 或 `open_api.mcp_token`，元数据带 `purpose`；查不到用途时退回自签前缀（存量凭据）。
  **覆盖 AC**: AC-06
  **依赖**: T003

- [x] **T006**: 跨租户迁移的审计按用途落
  **文件**: 同 T003
  **逻辑**: `migrate_tenant()` 逐行反查用途，审计动作 `f"{audit_prefix}.tenant_migrate"`，元数据带 `purpose`。
  **覆盖 AC**: AC-06
  **依赖**: T003

- [x] **T007**: 台账报用途
  **文件**: `src/backend/bisheng/open_api/domain/schemas/personal_token.py`、`personal_token_service.py`
  **逻辑**: `PersonalTokenLedgerItem` 增 `purpose: str | None` 与 `name: str`；`_ledger_item()` 用反查表填 `purpose`、原样填 `name`。
  **覆盖 AC**: AC-07
  **依赖**: T001

### Wave 2 · 接口层

- [x] **T008**: `/me/mcp-token` 三个接口
  **文件**: `src/backend/bisheng/open_api/api/endpoints/personal_token_self.py`、`src/backend/bisheng/open_api/api/router.py`
  **逻辑**: 新增 `mcp_router = APIRouter(prefix="/me/mcp-token", tags=["PersonalToken"])`，GET 查状态、POST 签发、DELETE 吊销；`router.py` 里 `management_router.include_router(personal_token_mcp_router)`。鉴权与租户判定与自签一致，租户关掉个人令牌能力时签发报 `PersonalTokenDisabledError`。
  **覆盖 AC**: AC-04
  **依赖**: T003, T004

- [x] **T009**: 令牌响应不可缓存
  **文件**: 同 T008
  **逻辑**: 自签与代签两条路径的 GET、POST 响应统一带 `Cache-Control: no-store`——签发响应体里有令牌明文，代理与浏览器不得留存。
  **覆盖 AC**: AC-05
  **依赖**: T008

### Wave 3 · 前端

- [x] **T010**: 接口封装
  **文件**: `src/frontend/client/src/api/personalToken.ts`（+ `personalToken.test.ts`）
  **逻辑**: 新增 `getMcpTokenStatusApi()` / `deleteMcpTokenApi()`，路径 `/api/v1/me/mcp-token`，与既有封装同风格。
  **覆盖 AC**: AC-08
  **依赖**: T008

- [x] **T011**: 「千问办公连接」区块
  **文件**: `src/frontend/client/src/pages/settings/sections/AiAccessPane.tsx`
  **逻辑**: 新增独立 `useQuery` 查代签状态（`enabled: entryVisible && !!user?.id`，白名单关掉时不发请求）；区块放在租户开关分支之外，租户关停时代签那把仍可吊销；状态文案复用既有四态键；吊销按钮二次确认后调 `deleteMcpTokenApi()`，成功后刷新状态并弹提示。
  **覆盖 AC**: AC-08
  **依赖**: T010

- [x] **T012**: 双击闸门
  **文件**: 同 T011
  **逻辑**: `disconnectingRef` 在等确认之前置位。`ConfirmContext` 只存一个 `resolveRef.current`，两个确认框会互相覆盖 resolver、让前一个 promise 永远挂起。用 `useRef` 而非 `useState`：状态要到下一次渲染才生效，连续两次点击会读到同一个旧值。
  **覆盖 AC**: AC-08
  **依赖**: T011

- [x] **T013**: 三语文案
  **文件**: `src/frontend/client/src/locales/{zh-Hans,en,ja}/translation.json`
  **逻辑**: `com_ai_access` 下新增 5 个键（mcp_title / mcp_desc / mcp_disconnect / mcp_disconnect_confirmation / mcp_disconnected_toast），三语同 PR，`check-i18n` 无漂移。
  **覆盖 AC**: AC-08
  **依赖**: T011

- [x] **T014**: 管理端台账「用途」列
  **文件**: `src/frontend/platform/src/pages/SystemPage/components/PersonalToken/index.tsx`、`src/frontend/platform/src/types/api/openApi.ts`、`public/locales/{zh-Hans,en-US,ja}/bs.json`
  **逻辑**: 台账在「持有人」后插一列「用途」，取值自签 / 代签 / 未知；空行 `colSpan` 8 → 9；`PersonalTokenLedgerItem` 前端类型补 `purpose` / `name`。
  **覆盖 AC**: AC-07
  **依赖**: T007

### Wave 4 · 测试与文档

- [x] **T015**: 后端用例
  **文件**: `src/backend/test/open_api/test_personal_token_service.py`、`test_personal_token_endpoints.py`（新增）
  **逻辑**: 覆盖分位签发互不吊销、吊销只作用本用途、按 id 吊销与迁移的审计前缀按用途落、台账报用途、两个路径的接口行为与 `no-store` 响应头。
  **覆盖 AC**: AC-01, AC-02, AC-05, AC-06, AC-07
  **依赖**: T003–T009

- [x] **T016**: 前端用例
  **文件**: `src/frontend/client/src/pages/settings/sections/AiAccessPane.test.tsx`（新增）、`src/frontend/platform/src/test/personalTokenSettingsInteraction.test.tsx`
  **逻辑**: client 覆盖白名单门控、租户关停时代签区块仍可达、无令牌时不显示吊销按钮、双击只弹一次确认、吊销后弹提示；platform 台账夹具补字段。
  **覆盖 AC**: AC-07, AC-08
  **依赖**: T011, T014

- [x] **T017**: 变更日志
  **文件**: `CHANGELOG.md`
  **逻辑**: `## [Unreleased]` → `### Added（新增）` 记一条，条目以「中粮：」开头，说明分位、接口、无迁移、审计前缀、台账列。
  **依赖**: T015, T016

---

## 实际偏差记录

> 只留一行指针，论证在 design.md。

- 用途载体 → 用已有 `name` 字段而非新增列：理由见 design §2（不加迁移、中粮现场无升级风险、既有令牌机制不用改），代价是字符串约定，用 `Literal` 与两张映射表兜住。
- T011 偏离初版设想 → 代签区块初版放在租户开关分支**内**，评审时改到分支**外**：租户关停只该关自签那把，已经发到外部的连接令牌必须留一条能撤的路径，否则这把令牌只能等管理员动手。
- 签发原子性 → `issue()` 的"吊销旧的 + 签发新的"仍是两次写、不是同一事务，双击并发下理论上可能同时有两把同用途令牌。这是**改动前就有的行为**，自签与代签路径一样；调用侧（网关）已用每用户锁 + 跨进程租约串行化。design §3.4 记录了后续要一起改的方案，本次不扩大范围。
