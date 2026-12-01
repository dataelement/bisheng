# F087 个人令牌按用途分位：设计

状态：已实现，待评审。更新：2026-12-01。依据：[spec.md](./spec.md)；核对基线：`upstream/feat/cofco-1125-3.0.0-beta1`（2026-11-24，`d94205accd`）。

## 1. 怎么改

个人令牌从"一个持有人一把"放宽成"一个持有人按用途各一把"。用途只有两个：`self`（员工自签）与 `mcp`（外部连接器代签）。

改动落在四个层次，**没有一处碰到令牌类型、权限位或表结构**：

| 层 | 改什么 | 文件 |
|---|---|---|
| 服务层 | 签发 / 查询 / 吊销多带一个 `purpose`；作废时按用途收窄 | `open_api/domain/services/personal_token_service.py` |
| 仓储层 | 查询与吊销支持按 `name` 过滤 | `open_api/domain/repositories/credential_repository.py` |
| 接口层 | 新增 `/me/mcp-token` 三个接口；令牌响应补 `no-store` | `open_api/api/endpoints/personal_token_self.py` |
| 前端 | 员工页多一块「千问办公连接」；管理端台账多一列「用途」 | `client/.../AiAccessPane.tsx`、`platform/.../PersonalToken/index.tsx` |

## 2. 用途放在哪里

**放在凭据表已有的 `name` 字段，不加列、不加迁移。**

`api_credential` 表本来就有 `name`，当前个人令牌把它固定写成 `Personal access token`，只有显示价值。现在让它承担"这把令牌是干什么用的"：

- `Personal access token` → 用途 `self`
- `MCP access token` → 用途 `mcp`

理由：

1. **不加迁移**。中粮现场部署知源升级时不需要跑数据迁移，没有"迁移失败导致令牌失效"的风险。存量令牌的 `name` 已经是 `Personal access token`，天然落在 `self` 位上，升级后照常可用。
2. **不改令牌类型**。两把都是 `natural_person` 主体、`bs-pat-` 前缀、`knowledge:read` 权限位，因此权限判断、持有人停用检查、删除类拒绝、级联吊销、管理员台账这一整套既有机制一行都不用改。新造一个"MCP 令牌"类型就要把这一整套逐处再实现一遍，漏一处就是权限漏洞——这正是本次刻意避开的路。
3. **`name` 是自由文本字段，本来就是展示名**。给它一个稳定取值不破坏任何现有语义。

代价：用途是靠字符串约定的，不是数据库约束。因此服务层用 `TokenPurpose = Literal["self", "mcp"]` 做静态约束，并在两个常量表（名称、审计前缀）里集中登记，避免散落的魔法字符串。

## 3. 签发与吊销

### 3.1 签发

`PersonalTokenService.issue()` 原来无条件作废该持有人的全部活跃令牌。现在它按用途收窄：

```
签发用途 P 的令牌
  → 吊销该持有人 name == P 对应名称的活跃令牌（reason = regenerated）
  → 用 name = P 对应名称签发新令牌
```

自签那把与代签那把因此互不干扰（AC-02）。

### 3.2 吊销

| 入口 | 范围 | 说明 |
|---|---|---|
| 员工吊销自签那把 | 仅 `self` | 原有接口 `/me/api-token`，语义不变 |
| 员工吊销代签那把 | 仅 `mcp` | 新增接口 `/me/mcp-token` |
| 管理员按 id 吊销 | 单条 | 不变；审计前缀按该行 `name` 反查用途（AC-06） |
| 管理员按持有人吊销 | 该持有人全部 | 不变，仍覆盖两把 |
| 级联吊销（离职 / 停用） | 该持有人全部 | 不变，仍覆盖两把 |

### 3.3 跨租户迁移

持有人换租户时，令牌跟着迁移，审计动作按用途分前缀（`open_api.pat.tenant_migrate` / `open_api.mcp_token.tenant_migrate`），元数据带 `purpose`。

### 3.4 已知缺陷（本次不修）

`issue()` 的"吊销旧的 → 签发新的"是两次独立写，不在同一事务里。极端并发下可能同时存在两把同用途的有效令牌。

这是**改动前就有的行为**，自签路径与代签路径完全一样，不是本次引入的。调用侧（我方网关）用"每用户一把 `asyncio.Lock` + 跨进程租约"把同用户的代签串行化，实测未出现重复令牌。本次不扩大范围去改知源的签发原子性——那会牵动 `CredentialService.issue()` 的公共路径，收益与风险不成比例。若后续要修，两处路径应一起改成"先签发、再吊销旧的（按用途）"的顺序，并让新旧两把短暂共存。

## 4. 接口

新增 `/api/v1/me/mcp-token`，与 `/me/api-token` 同构：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/me/mcp-token` | 查代签那把的状态（未签发 / 有效 / 已吊销 / 已过期） |
| POST | `/api/v1/me/mcp-token` | 签发代签那把，返回明文一次 |
| DELETE | `/api/v1/me/mcp-token` | 吊销代签那把，返回吊销条数 |

鉴权走 `UserPayload.get_login_user`，租户与持有人判定走 `PersonalTokenService` 的同一套，租户关掉个人令牌能力时签发报 `PersonalTokenDisabledError`。

**`Cache-Control: no-store`**：签发响应体里有令牌明文，任何一层代理或浏览器缓存都不能留存。两个令牌接口的 GET 与 POST 都带这个头（AC-05）。

## 5. 审计

审计动作按用途分前缀，自签沿用历史前缀以免既有审计查询失效：

| 用途 | 前缀 | 动作 |
|---|---|---|
| `self` | `open_api.pat` | `create` / `regenerate` / `delete` / `revoke` / `revoke_holder` / `tenant_migrate` |
| `mcp` | `open_api.mcp_token` | 同上 |

元数据新增 `purpose` 字段（`"self"` / `"mcp"` / `null`——`null` 表示这条凭据在分位之前就存在、或不属于这两个位）。

「按持有人吊销」一条记录覆盖两把，因此它的 `purpose` 是 `null`（AC-06）。

## 6. 员工侧界面

「AI 助手接入」页（`AiAccessPane.tsx`）新增一块「千问办公连接」，显示代签那把的状态，提供吊销按钮。

两条边界，按次序说明为什么这么写：

1. **整个分区仍受白名单门控**。分区可见性由 `shouldShowAiAccessSection(deploymentEnabled, uiEnabled)` 决定，`uiEnabled` 来自服务端白名单。MCP 状态查询同样用 `enabled: entryVisible && !!user?.id`——白名单关掉时不发请求，不渲染任何内容。
2. **「千问办公连接」这块放在租户开关的分支之外**。租户关掉个人令牌能力只影响自签那把；已经发到外部的连接令牌，员工必须还留一条能撤的路径，否则这把令牌只能等管理员动手。

吊销按钮用 `disconnectingRef` 在**等确认之前**就置位：`ConfirmContext` 里只存一个 `resolveRef.current`，第二个确认框会覆盖第一个的 resolver，第一个 promise 永远不 resolve——双击会挂住。用 `useRef` 而不是 `useState` 做这个闸门，是因为状态更新要到下一次渲染才生效，连续两次点击会在同一个渲染周期内都读到旧值。

## 7. 管理端台账

台账多一列「用途」，取值：`self` → 自签、`mcp` → 代签、其余（含分位之前的存量凭据）→ 未知。空行的 `colSpan` 随之从 8 改 9。

按 id 吊销、批量吊销的按钮与逻辑不变。

## 8. 测试

**后端**（`src/backend/test/open_api/`）

- `test_personal_token_service.py`：分位签发互不吊销、吊销只作用于同用途、按 id 吊销的审计前缀按用途落、台账报用途、迁移的审计前缀按用途落。
- `test_personal_token_endpoints.py`（新增）：两个路径的查询与签发、吊销只影响本路径、令牌响应带 `no-store`。

**前端**

- `client/.../AiAccessPane.test.tsx`（新增）：白名单关掉时不渲染也不发请求、租户开关关掉时代签区块仍可达、没有代签令牌时不显示吊销按钮、双击只弹一次确认、吊销后弹提示。
- `platform/.../personalTokenSettingsInteraction.test.tsx`：台账夹具补 `purpose` / `name` 两个字段。

## 9. 风险与回滚

| 风险 | 处置 |
|---|---|
| 存量令牌被误判用途 | 存量 `name` 就是 `Personal access token`，落在 `self` 位，行为与改动前一致 |
| 网关侧尚未支持新接口 | 网关会先探测 `/me/mcp-token`，探不到就退回自签那个接口，发版前后都能用 |
| 回滚 | 回滚代码即可：无迁移、无新增列、无新增索引，旧逻辑对存量令牌照常工作（两把同存时旧逻辑会把两把一起作废，但那只发生在回滚瞬间） |

## 10. 验证结果

见 [e2e-checklist.md](./e2e-checklist.md)。代码层：后端 `test/open_api` 相关用例全绿，前端新增套件全绿，`check-i18n` 无漂移，`ruff`（仓库锁定版本 0.4.8）format 与 check 干净。
