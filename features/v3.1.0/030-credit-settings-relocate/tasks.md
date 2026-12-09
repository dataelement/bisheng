# Tasks: 积分设置移入模型菜单、按用户组分配与授权

**关联规格**: [spec.md](./spec.md)
**版本**: v3.1.0

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-08 用户确认（含按角色作废、可见范围改用户组两次修订） |
| design.md | ✅ 已评审 | 2026-12-08 用户确认 |
| tasks.md | ✅ 已拆解 | |
| 实现 | ✅ 已完成 | 9 / 9 完成，待 /task-review 与 E2E |

---

## Tasks

### Wave 1：后端（Test-First）

- [x] **T001**：主体类型与计算函数的单测
  **文件**：`src/backend/test/dsh/test_unified_policy.py`
  **逻辑**：
  - 把现有用例里的 `roles=` 换成 `groups=`。
  - 新增用例：GROUP 规则命中；USER、DEPARTMENT、GROUP 规则同时存在时取最高额度；ROLE 规则行不命中；`PolicySubject(kind="ROLE")` 校验失败；可见范围的 GROUP 授权命中。
  **覆盖 AC**：AC-26、AC-30、AC-32、AC-34、AC-36
  **依赖**：无

- [x] **T002**：主体类型与计算函数实现
  **文件**：`src/backend/bisheng/dsh/domain/schemas/unified_policy.py`
  **逻辑**：
  - `PolicySubject.kind` 改为 `Literal["DEPARTMENT", "GROUP", "USER"]`。
  - `permits()` 和 `effective_token_limit()` 的参数 `roles` 改为 `groups`。
  - 理由见 design 决策 2、3。
  **覆盖 AC**：同 T001
  **依赖**：T001

- [x] **T003**：仓储层单测（真实会话，SQLite）
  **文件**：`src/backend/test/dsh/test_unified_policy_groups.py`（新建）
  **逻辑**：
  - 组管理员不算成员。
  - 删除组后规则和授权都不再命中。
  - 非本租户的组被 `_validate_subject` 拒绝（26101）。
  - `rules()` 不返回 ROLE 行。
  - `subject_options()` 返回 GROUP，不返回 ROLE。
  - 库里留一条含 ROLE 条目的可见范围时：`visible_model_ids` 不报错，ROLE 条目不生效；`visibility()` 不返回 ROLE 条目。
  **覆盖 AC**：AC-27、AC-28、AC-29、AC-31、AC-35、AC-36、AC-37
  **依赖**：T002

- [x] **T004**：仓储层与接口实现
  **文件**：
  - `src/backend/bisheng/dsh/domain/repositories/unified_policy.py`
  - `src/backend/bisheng/dsh/api/endpoints/unified_policy.py`
  **逻辑**：
  - 新增 `_group_ids(user_id)`：查 `usergroup` 中 `is_group_admin = 0` 的行，并 join `group` 表，只取仍存在的组。
  - `_validate_subject` 支持 GROUP。
  - `subject_options` 用组替换角色。
  - `rules` 过滤 ROLE 行。
  - `visibility_payload` 丢弃 ROLE 条目（design §5 坑 1）。
  - `effective`、`preview_user_limit`、`visible_model_ids` 传入 groups。
  - 接口：`save_credit_rule` 的路径参数改为 `Literal["DEPARTMENT", "GROUP", "USER"]`。
  **覆盖 AC**：同 T003，以及 AC-32
  **依赖**：T003

- [x] **T005**：后端其余引用 ROLE 的地方
  **文件**：用 grep 查 `dsh/` 下 `PolicySubject`、`"ROLE"` 的调用方（不含已退役的 `subject_policy.py`），以及现有测试中构造 ROLE 主体的用例
  **逻辑**：同步修正类型，或删除对应用例；跑 `test/dsh`、`test/llm` 两个目录的用例
  **覆盖 AC**：AC-30、AC-35
  **依赖**：T004

### Wave 2：前端

- [x] **T006**：入口迁移
  **文件**：
  - `layout/HeaderMenu.tsx`
  - `layout/MainLayout.tsx`
  - `routes/index.tsx`
  - `contexts/userContext.tsx`
  - `pages/DshPage/{index.tsx,sections.ts}`
  - `pages/SystemPage/dsh/index.tsx`
  - 对应测试 `dshPageNavigation.test.tsx`、`dshSettings.test.tsx`
  **逻辑**：
  - 切换器增加第三项「积分设置」，显示条件为 `canManageModelSettings && credit_billing_enabled`。
  - 新增路由 `/model/credits`；`/dsh?tab=credits` 重定向到这里。
  - 客户端页删除 credits 页签。
  **覆盖 AC**：AC-01～05
  **依赖**：无（可与 Wave 1 并行）

- [x] **T007**：积分设置新页面
  **文件**：`pages/ModelPage/credits/`（`index.tsx`、`CreditConversion.tsx`、`CreditAllocationTable.tsx`、`CreditAllocationDialog.tsx` 及各自的测试）
  **逻辑**：
  - 按 design 决策 6、7 实现。
  - 复用 `useCreditSettings`、`UserMonthBalance`、`CreditRulePreview`、`UsersSelect`、`TreeDepartmentSelect`、`SubjectSearchUserGroup`。
  - 删除旧的 `CreditSettingsPanel.tsx`、`CreditRulesView.tsx` 及其测试。
  - `dshUnified.ts` 的 `PolicySubject` 类型改为 `'DEPARTMENT' | 'GROUP' | 'USER'`。
  **覆盖 AC**：AC-06～25、AC-29、AC-31
  **依赖**：T006；联调依赖 T004

- [x] **T008**：模型可见范围弹窗改为用户组
  **文件**：`pages/ModelPage/manage/dsh/{modelPermissionSubjects.ts,ModelPermissionRoster.tsx}`；删除未被引用的 `PolicyScopePicker.tsx`
  **逻辑**：`user_group` 映射为 `GROUP`；页签名改为「用户组」；数据过滤 `GROUP`。见 design §5 坑 2。
  **覆盖 AC**：AC-33、AC-36
  **依赖**：T004

- [x] **T009**：文案、升级说明与 helm 注释
  **文件**：
  - `public/locales/{zh-Hans,en-US,ja}/bs.json`
  - 本特性目录下新建 `upgrade.md`
  - `docker/helm/bisheng/values.yaml`
  **逻辑**：
  - 三语文案。
  - 升级说明：写明 design §5 坑 4 的两类受影响用户，以及升级前的检查 SQL。
  - helm 中关于 `bs_client.enabled` 的过时注释改成 `credit_billing.enabled`。
  **覆盖 AC**：AC-38
  **依赖**：T007、T008

---

## 验证

- 后端：在 116 上用 `~/.claude/scripts/bisheng-remote-pytest.sh` 跑 `test/dsh` 和 `test/llm`。
- 前端：platform 的 vitest（相关目录）、类型检查、lint、`scripts/arch-guard.sh`。
- 端到端：合入后在 116:3001 上按 [test-cases.md](./test-cases.md) 走 P0 用例。

## 实际偏差记录

1. **T007 选择器**：没有用 `UsersSelect`、`TreeDepartmentSelect`，改用模型可见范围弹窗已有的 `PermissionSubjectTabs` 和 `SubjectSearchUser/Department/UserGroup`。理由：两个弹窗选的都是同一类主体，用同一套控件，管理员只需学一次；`SubjectSearch*` 自带多选、已选列表和 `disabledIds`（已有分配的对象置灰），省掉自己拼。
2. **T007 文件名**：分配表文件叫 `CreditAllocations.tsx`（含视图切换和表格），不是 `CreditAllocationTable.tsx`。`UserMonthBalance.tsx`、`CreditRulePreview.tsx` 随页面移入 `pages/ModelPage/credits/`。
3. **T009 升级说明**：在 design 坑 4 之外，补写了回退限制（design 坑 7）：回退前要先清掉可见范围里的 GROUP 条目。
4. **已知的既有失败**：`test_unified_policy_repository.py` 的 `test_nested_…` 和 `test_conflict_…` 在基线上同样失败，不是本次引入。`test_nested_…` 的期望值已经过时：共享 fixture 后来把 12 号部门挪到了 10 号部门下面。本次未改它的断言。
5. **测试修复（T005 范围）**：
   - `test_tool_billing_ledger.py`、`test_usage_repository.py` 的测试库补建了 `group` 和 `usergroup` 表，因为生效额度现在要读用户组成员。
   - `test_policy_repository.py` 的 `sql_store` 原来在注册租户过滤之后才取外部库。没有外部库时测试在这一步被 skip，清理代码不执行，导致同一进程里后续测试的租户过滤失效。现在改为先取外部库再注册。
6. **验证结果（12-08，116）**：`test/dsh`、`test/llm` 和模型共享相关测试，分支 271 failed，基线 287 failed。分支独有的失败有 3 个，在本机串行跑时分支和基线结果一致，不是本次引入。前端 vitest 全量，分支 108 failed，基线 109 failed，没有新增失败。
7. **L1 审查修复（12-08）**：用户组被删除后，管理员无法停用它的分配（违反 AC-29）。修复：`save_rule` 停用已有分配时不再校验分配对象（design 坑 8），并补了测试。另外，弹窗里写死的全角冒号改为用排版分隔，英文和日文界面不再出现「：」。
