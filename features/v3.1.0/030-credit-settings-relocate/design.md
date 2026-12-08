# Design: 积分设置移入模型菜单、页面重设计、按用户组分配

> 本文是现状快照。需求见 [spec.md](./spec.md)，执行流水见 [tasks.md](./tasks.md)。

---

## 1. 目标与非目标

**目标**：

- 积分设置的页面入口从 `/dsh?tab=credits` 移到 `/model/credits`，挂在模型菜单顶部切换器上（AC-01～05）。
- 积分设置页改成「换算摘要 + 换算弹窗 + 分配表格 + 分配弹窗」，覆盖 AC-06～25。
- 积分分配规则和模型可见范围都增加 GROUP 主体；ROLE 主体在两处都不参与计算、不展示、不可写入（AC-26～37）。

**非目标**：

- 不改积分换算的保存接口和校验规则，前端只换外观。
- 不删除、不迁移 `dsh_credit_rule` 中已有的 ROLE 行，也不改写 `dsh_model_visibility.subjects` 中已有的 ROLE 条目。
- 不改额度计算的口径：取已启用规则的最高额度，没有匹配的规则就不限额度。

---

## 2. 关键约束

| 约束 | 来源 | 本特性的落点 |
|---|---|---|
| 双数据库（MySQL / DM8） | constitution C2 | 不改表结构，不加迁移。`subject_type` 是 `String(16)`，没有 CHECK 约束，可以直接写入 `GROUP` |
| 租户隔离 | constitution C3 | 读规则和组成员关系都在 `strict_tenant_filter()` 里执行。`group` 和 `usergroup` 两张表已登记在 `tenant_filter.py` |
| 总开关关闭时隐藏积分入口 | INV-6 | 积分设置这一项的显示条件包含 `credit_billing_enabled` |
| 额度规则写入权限 | 现有 `get_management` + `authorize` | 不变：管理员（admin、全局超管、子租户管理员）才能写 |
| 错误码段 `261` | release-contract | 不新增错误码。非法用户组沿用 `26101 DshInvalidRequestError`；积分规则的 ROLE 由 FastAPI 路径参数校验拒绝，可见范围的 ROLE 由请求体校验拒绝，均返回 422 |
| 前端组件 | `src/frontend/AGENTS.md` | 只用 `@bisheng/ui` 已落地组件（`Modal`、`Segmented`、`Input`、`Button`、`Select`、`toast`），新文件不超过 600 行，三语文案 |

---

## 3. 方案对比与选定

### 决策 1：入口放在模型菜单顶部切换器，而不是模型管理页内的 tab 或按钮

- **备选 A**：在模型管理页右上角加「积分设置」按钮，做法同「系统模型设置」。
- **备选 B**：在模型管理页内容区顶部新加一层 tab。
- **选定**：在 `HeaderMenu` 的「模型管理 / 模型微调」`Segmented` 中增加第三项，路由为 `/model/credits`。
- **原因**：
  - 积分设置是和模型列表同级的工作区，不是对模型列表的操作，所以不用按钮（备选 A）。用户 12-08 已确认用 tab 形式。
  - 备选 B 会在「模型管理」切换器下面再出现一层含「模型管理」的 tab，层级重复，设计规范也禁止嵌套 tab。
  - 顶部切换器已经承担模型菜单的二级导航（`build` 菜单的 `client` 项也是这种做法），加一项是最小改动。
- **何时推翻**：模型菜单下的二级页面超过 5 个，`Segmented` 放不下的时候。

### 决策 2：ROLE 作废放在计算函数里，不改数据

- **备选**：写迁移脚本删除 ROLE 数据，或者把 ROLE 转换成 USER。
- **选定**：
  - `PolicySubject.kind` 改为 `Literal["DEPARTMENT", "GROUP", "USER"]`。积分和可见范围的写接口都因此拒绝 ROLE。
  - 积分：`effective_token_limit` 的成员关系里不再包含 ROLE；`rules()` 过滤掉 ROLE 行。
  - 可见范围：`visibility_payload()` 读出 `subjects` 时丢弃 ROLE 条目。之后 `permits()`、管理端读取、再次保存都看不到它们；管理员下次保存时，ROLE 条目随之从库里消失。
  - `UnifiedPolicyRepository` 不再查询用户的角色（`_role_ids`）。
- **原因**：用户 12-08 拍板积分「不使用、不展示」，评审 design 时又拍板可见范围与积分一致。不要求清理数据。不动数据，DM8 没有风险，回滚时只需回退代码。
- **代价**：
  - 库里留着永远不会被读取的 ROLE 规则、ROLE 授权条目和对应的审计记录。
  - 只靠角色看到某个受限模型的用户，升级后会失去这个模型（AC-35）。这一条要写进升级说明。
- **何时推翻**：如果之后要恢复按角色分配，只需恢复成员关系里的 ROLE，历史规则会原样生效。因此在确认不会恢复之前，不要删除这些行。

### 决策 3：积分和可见范围共用同一套主体类型和成员关系

- **备选**：只给积分加 GROUP，可见范围继续用角色。初版 design 就是这样设计的，评审时被用户否决。
- **选定**：`PolicySubject` 一处定义 DEPARTMENT / GROUP / USER。积分的 `effective_token_limit` 和可见范围的 `ModelVisibilityInput.permits` 都接收同一组 `departments` 和 `groups`。
- **原因**：用户希望「谁能用哪个模型」和「谁有多少积分」用同一套人群划分。两边共用一套主体类型，就不会出现「积分能选用户组、可见范围只能选角色」的不一致。
- **何时推翻**：如果某一侧需要另一侧没有的主体类型，再拆成两个类型。

### 决策 4：用户组选项走 `policy-subjects`，不走 `/group/list`

- **备选**：前端用 `getUserGroupsApi`（`/api/v1/group/list`）作为用户组选择器的数据源。
- **选定**：`subject_options()` 增加 `kind: "GROUP"` 的条目。分配弹窗和分配列表的名称都从这里取。
- **原因**：
  - 选项和后端校验 `_validate_subject` 来自同一个查询，前端能选的组，后端一定接受。
  - `/group/list` 会按「当前用户能管理的组」过滤，口径不同。
  - 分配列表本来就靠 `subject_options()` 给部门、角色起名，GROUP 加进来就能复用。
  - 模型可见范围的授权弹窗 `ModelPermissionRoster` 在「用户组」页签里本来就用 `SubjectSearchUserGroup` 加自定义 `fetchPage` 读取 `policy-subjects`。现在它过滤的是 `ROLE`，改成 `GROUP` 就能接上真实的用户组。积分分配弹窗也复用同一个组件。
- **何时推翻**：如果租户里的用户组多到上千个，`subject_options()` 整表返回影响加载速度，就改为分页搜索接口。

### 决策 5：组成员只算普通成员，并要求组仍存在

- **选定**：
  - 用户所属组 = `usergroup` 中 `user_id = 该用户`、`is_group_admin = 0`，并且 `group_id` 仍存在于 `group` 表中。
  - 查询时 join `group` 表。
- **原因**：
  - `UserGroup.is_group_admin` 字段注释写明「Admin does not belong to this user group」。组成员列表 `aget_members` 和 `UserGroupDao.get_user_group` 也都按 `is_group_admin == 0` 取成员，口径保持一致。
  - join `group` 表是为了 AC-29：即使删除组时有残留的成员关系行，已删除的组也不会参与计算。
- **何时推翻**：如果产品决定组管理员也算组成员，就去掉 `is_group_admin = 0` 条件，并同步修改用户组页面上成员的口径。

### 决策 6：换算设置和分配编辑都放进弹窗，页面只留摘要和表格

- **备选**：保留现有常驻表单，只删掉「已保存」字样。
- **选定**：
  - 换算改为一行摘要加「修改」，点开 `Modal`（600 宽）编辑。
  - 分配的新增和编辑都改用 `Modal`，不在表格行内编辑。
  - 停用和启用直接在行上操作。
  - 去掉「刷新」按钮，靠 react-query 在窗口重新获得焦点时自动刷新。
- **原因**：
  - 换算是低频设置，分配是高频操作。常驻表单占据首屏，保存按钮大多数时候是灰的。
  - 行内编辑时选人控件挤在表格行里，一次也只能加一个对象。
- **代价**：改换算要多点一次。
- **何时推翻**：如果换算设置变成高频操作（例如汇率需要每天调整），再把它放回页面上常驻展示。

### 决策 7：多对象保存逐个调用现有接口，不新增批量接口

- **选定**：前端按顺序对每个对象调用 `PUT /dsh/admin/credit-rules/{type}/{id}`，汇总失败项。
- **原因**：现有接口带乐观锁和审计，逐个调用不改契约。分配对象一般是几个到几十个，逐个调用的耗时可以接受。
- **何时推翻**：如果出现一次选几百个对象的场景，再加批量接口。

---

## 4. 系统现状（接手必读）

### 4.1 数据流

```
管理员在 /model/credits 页
  ├─ 换算摘要/弹窗 ── useCreditSettings ── GET/PUT /api/v1/dsh/admin/credit-settings（不变）
  └─ 分配表/弹窗
       ├─ GET /api/v1/dsh/admin/credit-rules      → repo.rules()，过滤 ROLE
       ├─ GET /api/v1/dsh/admin/policy-subjects   → repo.subject_options()，含 DEPARTMENT / ROLE / GROUP
       ├─ PUT /api/v1/dsh/admin/credit-rules/{USER|DEPARTMENT|GROUP}/{id}
       └─ GET /api/v1/dsh/admin/users/{id}/credits（余额与预览，不变）

用户每次调用模型 / 工具
  → read_policy(user_id) → repo.effective(user_id)
      → 部门祖先 id、所属组 id、全部规则、全部可见范围
      → effective_token_limit(user, departments, groups, rules)  # ROLE 行不匹配
      → permits(user, departments, groups)                        # ROLE 条目已在读出时丢弃

工作台 / 客户端列出可选模型
  → read_visible_model_ids → repo.visible_model_ids(user_id, model_ids)
      → 只对受限模型查部门祖先 id、所属组 id → permits(...)
```

`read_policy` 每次都直接查数据库，没有缓存。所以组成员变动对下一次调用立刻生效（AC-27）。

### 4.2 关键数据结构 / 字段约定

- 规则主体和可见范围主体的类型：`USER` / `DEPARTMENT` / `GROUP`。`ROLE` 只可能存在于历史数据中。
- `policy-subjects` 返回的条目：`{kind, id, name, depth}`，`kind` 为 DEPARTMENT 或 GROUP，不再返回 ROLE。GROUP 条目的 `depth` 恒为 0。
- `GET /admin/models/{id}/visibility` 返回的 `subjects` 中不再出现 ROLE。
- `credit-rules` 返回的条目：`{subject_type, subject_id, version, enabled, monthly_credits, name}`。
  - 如果主体已经不存在（例如组被删除），`name` 为 `null`。前端把这种情况显示为「用户组已删除」（AC-29）。
- 前端路由：`/model/credits`；`/dsh?tab=credits` 重定向到这里。
- 错误提示：保存 GROUP 规则时如果返回 26101，前端显示「用户组不存在或不属于当前租户」（AC-28）。其他错误走现有的 `showApiError`。

### 4.3 关键模块职责

| 模块 | 职责 | 本次变化 |
|---|---|---|
| `dsh/domain/schemas/unified_policy.py` | `PolicySubject`、`effective_token_limit`、`permits` | kind 改为 DEPARTMENT / GROUP / USER；两个计算函数都改用 `groups`，去掉 `roles` |
| `dsh/domain/repositories/unified_policy.py` | 规则和可见范围的读写、生效额度、可见模型 | 新增 `_group_ids`；`_validate_subject` 支持 GROUP；`subject_options` 用组替换角色；`rules` 过滤 ROLE；`visibility_payload` 丢弃 ROLE 条目；`effective`、`preview_user_limit`、`visible_model_ids` 传入 groups |
| `dsh/api/endpoints/unified_policy.py` | 接口 | `save_credit_rule` 路径参数改为 `Literal["DEPARTMENT","GROUP","USER"]` |
| `layout/HeaderMenu.tsx` | 模型菜单顶部切换器 | 增加「积分设置」项，带显示条件 |
| `pages/ModelPage/credits/` | 新页面 | 新增：`index.tsx`（权限守卫与布局）、`CreditConversion.tsx`（摘要与弹窗）、`CreditAllocations.tsx`（视图切换与分配表）、`CreditAllocationDialog.tsx`（新增/编辑弹窗，选择器复用权限弹窗的 `PermissionSubjectTabs` 与三个 `SubjectSearch*`）。`UserMonthBalance`、`CreditRulePreview` 从 `SystemPage/dsh/` 移入此目录 |
| `pages/ModelPage/manage/dsh/ModelPermissionRoster.tsx`、`modelPermissionSubjects.ts` | 模型可见范围授权弹窗 | 第三个页签的名称从「角色」改为「用户组」；`user_group` 映射为 `GROUP`；数据过滤 `GROUP`。删除未被引用的 `PolicyScopePicker.tsx` |
| `pages/DshPage/`、`pages/SystemPage/dsh/` | 客户端页 | 删除 credits 页签；删除 `CreditSettingsPanel.tsx`、`CreditRulesView.tsx` 及其测试；`/dsh?tab=credits` 重定向到 `/model/credits` |

旧的 `DshSubjectPolicyRepository`（`subject_policy.py`）里的角色逻辑服务于已退役的 `dsh_subject_policy` 表，本次不动。

---

## 5. 已知坑 / 反直觉事实

1. **库里的可见范围 JSON 还存着 ROLE 条目，而 `ModelVisibilityInput` 是 `strict=True`。** `PolicySubject.kind` 去掉 ROLE 以后，`visible_model_ids` 和 `effective` 用 `ModelVisibilityInput(**payload)` 构造时，遇到 ROLE 条目会直接抛校验异常，所有人列模型和调用模型都会失败。必须在 `visibility_payload()` 里先丢弃 ROLE 条目，再交给模型构造。这一点要有单测：库里留一条含 ROLE 的可见范围，列模型不报错。
2. **可见范围弹窗原来的「用户组」页签实际是角色。** `modelPermissionSubjects.ts` 把 `user_group` 映射为 `ROLE`，页签名写的是「角色」。只改映射、不改页签名，或者反过来，管理员都会看到名不副实的选项。
3. **`DshSubjectPolicyRepository._validate_subject` 不认识 GROUP**，遇到时会直接抛 `DshInvalidRequestError`。GROUP 必须在 `UnifiedPolicyRepository._validate_subject` 中先处理，不能下放到它。
4. **升级后有两类用户会受影响，都是用户已接受的结果。** 只靠角色获得额度的用户会变成不限额度（AC-30）；只靠角色看到受限模型的用户会失去这个模型（AC-35）。两者都要写进升级说明，提醒管理员在升级前改用用户组。
5. **`is_group_admin = 1` 的行不代表组成员。** 如果直接用 `aget_user_visible_group_ids`（它包含管理员行），组管理员会错误地拿到组的额度。
6. **`HeaderMenu` 根据路径白名单决定是否渲染切换器。** 新路径 `/model/credits` 必须同时加进 `HeaderMenu` 的路径判断和 `MainLayout.INSET_PAGE_PATHS`，否则页面没有切换器或者布局错位。
7. **回退到 3.1 之前的版本前，必须先清掉可见范围里的 GROUP 条目。** 旧版本的 `PolicySubject` 不认识 GROUP，而 `ModelVisibilityInput` 是严格解析的。只要有一条可见范围含 GROUP，旧版本列模型和调用模型都会抛异常，所有人都受影响。操作步骤写在 [upgrade.md](./upgrade.md) §5。
8. **停用一条分配时不校验分配对象。** `save_rule` 原来每次保存都先校验分配对象是否存在，用户组删除后它的分配就停不掉了（违反 AC-29）。现在先读出已有的分配：只有新建分配或启用分配时才校验分配对象，停用已有分配时跳过校验。已删除用户组的分配不能再启用，也不能修改额度。

---

## 6. 对外契约与依赖

### 6.1 我提供给别人的（Outgoing）

| 契约 | 变化 | 影响 |
|---|---|---|
| `PUT /api/v1/dsh/admin/credit-rules/{subject_type}/{id}` | 接受 GROUP；ROLE 返回 422 | 平台前端是唯一调用方，同步修改 |
| `GET /api/v1/dsh/admin/credit-rules` | 不再返回 ROLE 行 | 同上 |
| `GET /api/v1/dsh/admin/policy-subjects` | 用 GROUP 条目替换 ROLE 条目 | 平台前端的积分弹窗和可见范围弹窗 |
| `GET/PUT /api/v1/dsh/admin/models/{id}/visibility` | 接受 GROUP；读出时不含 ROLE；提交 ROLE 返回 422 | 同上 |
| 额度计算 | ROLE 规则不再生效，GROUP 规则生效 | Chat、Work、任务模式、助手、工作流、工具、桌面端：所有通过 `read_policy` 的扣费路径 |
| 可选模型 | ROLE 授权不再生效，GROUP 授权生效 | 工作台和客户端的模型列表（`read_visible_model_ids`），以及桌面端模型网关的模型准入 |

### 6.2 我依赖别人的（Incoming）

- `group`、`usergroup` 表（v2.5 F003 用户组），以及 `is_group_admin` 的语义。
- `useCreditSettings` / `creditPricingErrorKey`（F016），`USER_CREDITS_QUERY_KEY`、`UserMonthBalance`、`CreditRulePreview`。
- `useDshBrowserConfig().config.credit_billing_enabled`（F001 总开关）。

---

## 7. 测试与可观测

- **后端单测**（`test/dsh/`）覆盖以下场景：
  - GROUP 规则命中；同时存在用户、部门、用户组规则时取最高额度。
  - ROLE 规则被忽略。
  - 组管理员不算组成员。
  - 组被删除后，规则不再命中。
  - 跨租户的组被拒绝（26101）。
  - 写入 ROLE 返回 422。
  - 可见范围：GROUP 授权生效；库里含 ROLE 条目的可见范围不报错且 ROLE 不生效；提交 ROLE 返回 422。
- **前端单测**（vitest）覆盖以下场景：
  - 切换器第三项的显示条件。
  - 新页面的权限守卫和跳转。
  - 换算弹窗保存后弹出 toast、处理冲突。
  - 分配弹窗的多选、部分失败、关闭前确认。
  - 表格的千分位、停用 / 启用、空状态。
- **手动验证**：在 116:3001 上，分别用超管和子租户管理员按 spec 的 AC 走一遍。审计记录可以在 `dsh_unified_policy_audit` 中按 `resource = 'credits:GROUP:<id>'` 查到。

---

## 8. 后续改进 / 不打算做的事

- 删除积分分配（现在只能停用）：停用已经能让规则失效，而删除会丢失审计上下文。本次没有这个需求。
- 积分总开关的界面化：F001 把它定为配置型开关，改动属于 F001 的范围。

---

## 修订历史

| 日期 | 内容 |
|---|---|
| 2026-12-08 | 初版 |
| 2026-12-08 | design 评审：模型可见范围也改为按用户组授权，角色授权作废（决策 2、3，坑 1、2、4） |
| 2026-12-08 | 实现完成：§4.3 按实际文件更新（分配弹窗复用权限主体选择器）；新增坑 7（回退前清 GROUP 授权）、坑 8（停用分配不校验分配对象，L1 审查发现的 AC-29 缺陷） |
