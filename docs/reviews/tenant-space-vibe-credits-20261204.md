# 租户部门知识空间与 Vibe 预览积分修复记录

日期：2026-12-04。基线：`origin/feat/3.1.0`，`e4ed8d886ec365c687da16dc2f53b1bb6a86d2fb`。

分支：`codex/fix-tenant-space-vibe-credits-20261204`。采用 SDD hotfix 流程，修复既有权限入口，无 API、数据库或计费契约变更。

## 部门知识空间入口

实际入口为 `/build/client` → 知识空间 → 部门知识空间管理。路由挂载 `DialogueWork`，知识空间页签挂载 `KnowledgeSpace`，管理弹窗为 `DepartmentKnowledgeSpaceManagerDialog`。

根因：`KnowledgeSpace.tsx` 对绑定列表读取、管理区块和弹窗挂载都使用 `isGlobalSuperUser`。同页工作台配置准入已使用 `canManageWorkbenchConfig`，支持 `is_child_admin`；后端 `DepartmentKnowledgeSpaceService._ensure_tenant_admin` 也已允许当前租户管理员。前端限制比后端更窄。

修复：三处统一复用 `canManageWorkbenchConfig`。普通成员和只有部门管理员身份的用户仍不显示入口；后端继续验证当前租户管理员、部门目录范围和已有绑定。创建人仍为真实操作者，三语提示同步改为“创建者为所有者”。管理租户切换继续沿用 `HeaderTenantScope` 的整页刷新，没有增加页面独立租户选择器。

## Vibe 管理预览积分

技术结论：管理预览和审批预览有不同的责任人。管理预览按经过实时验证的预览人记账，审批预览按应用负责人记账。全局超管跨租户管理预览时，用量以真实超管用户 ID 记录在应用所属租户。

`ModelGatewayService._instantiate` 使用已验证的 `preview_capability_user_id`，`chat_credits.start/finish` 保留应用租户和真实用户。超管的 `unmetered` 只跳过个人额度比较，仍按价格和实际 token 结算。

`/api/v1/dsh/me/credits` 为 `IDENTITY` scope；`personal_credits` 和 `DshSelfService` 按账号归属租户查询。Root 个人页面不汇总其他租户的账本，因此不能只凭该页面未变化判断子租户调用漏记账。各租户积分单价也可不同，不能直接跨租户累加或转记微积分。

本次保留计费逻辑，补充管理预览的用户路由与非零计费回归，修正 F001 设计文档把两类预览混为一谈的描述。

## 验证

- 后端：`pytest test/department/test_managed_department_spaces.py test/open_api/test_gateway_credit_billing.py test/dsh/test_chat_credits.py -q`，21 passed。覆盖租户管理员创建的业务租户、目录边界、普通 OBO / 无令牌 / 审批预览 / 管理预览的计费用户路由，以及超管管理预览仍产生非零结算事件。
- 前端：`vitest run src/test/departmentKnowledgeSpaceDialogs.test.tsx src/pages/BuildPage/bench/DialogueWork.test.tsx`，7 passed。覆盖真实页签入口、租户管理员打开弹窗并提交创建、普通成员和仅部门管理员身份隐藏入口，以及原有创建列表与隐藏操作。
- 复现对照：同一新增“租户管理员创建”用例在基线 `KnowledgeSpace.tsx` 上因找不到管理按钮而失败，恢复修复后通过。
- 平台 lint：0 errors；仅 `BatchTagDraftDialog.tsx` 一条既有 unused suppression warning。
- 平台类型检查：1495 个严格检查文件通过。
- `pnpm check-i18n`、修改文件的架构守卫、Python Ruff、`git diff --check` 均通过。

## Code Review Report

Review scope：本次 hotfix 的 9 个文件；目标分支 `feat/3.1.0`。按 `sdd-code-review` 七个维度检查，现有 F001 spec AC-23/AC-24 与设计为预览计费审查依据。

| 维度 | High | Medium | Low | 结论 |
| --- | --- | --- | --- | --- |
| 边界条件 | 0 | 0 | 0 | PASS：沿用现有管理员判定及创建校验 |
| 权限与认证 | 0 | 0 | 0 | PASS：前端与后端租户管理员准入对齐，普通成员及仅部门管理员身份不放开 |
| 并发安全 | 0 | 0 | 0 | PASS：无新增写入链路，保留现有业务租户、目录围栏与绑定校验 |
| 信息泄漏 | 0 | 0 | 0 | PASS：无凭据、新响应字段或权限范围扩大 |
| 测试覆盖 | 0 | 0 | 0 | PASS：新增正反权限回归、基线复现和计费结算覆盖 |
| 代码风格 | 0 | 0 | 0 | PASS：复用现有判定，无新依赖或抽象，三语及静态检查通过 |
| 文档同步 | 0 | 0 | 0 | PASS：校正两种预览的扣费主体和个人查询范围，未修改 spec |

Overall：**PASS**。部署后验收范围见下文。

## 验收边界

- 本地回归不能代替部署后的租户管理员真实页面创建和 OpenFGA 默认授权验收。
- 现场排查仅做只读核对，未新增真实模型调用、修改账本或重新扣费。
- 如果产品要求跨租户管理预览消耗 Root 个人额度，需另行确定计费租户、价格、配额和历史用量口径。本次不改变该契约。
