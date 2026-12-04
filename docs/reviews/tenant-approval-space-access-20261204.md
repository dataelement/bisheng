# 应用发布审批同租户、知识空间管理读取与弹窗修复

日期：2026-12-04。基线：`feat/3.1.0@8112adf5a4`。分支：`codex/fix-tenant-space-vibe-credits-20261204`。

用户已评审并授权实施第 2、3、4 项；第 1 项模型配置/模型接口问题排除。本次不修改模型、Worker 上下文、积分或现场业务数据。更新已有 F114/F118 的规格、设计和任务，不新增接口、表、配置或依赖。

## 已实现行为

### 应用发布审批

候选 SQL 在分页和 COUNT 前只保留未删除、有效且唯一当前主属租户等于实例租户的人员。删除 `global_ids` 越界资格，所有全局管理员也须满足同租户；同租户全局管理员仍可正常入选，Root 仍使用现有全局管理员来源，但只统计主属 Root 的有效人员。

搜索、异常指定、正常节点及同意任务复核共用 `AppCandidatePolicy`。保存重新读取当前成员关系和管理员全集；历史 active 成员行不能覆盖当前主属。负责人/实际提交人排除、真实单管理员自审例外、管理员异常管理资格保持原范围。未改通用 approver_resolver 或其它审批场景，不改通知收件人策略。

### 知识空间管理内容

空间入口已允许同租户管理员，但文件列表使用精确个人 visible 批量入口，造成空间可见、文件被过滤。目录/文件列表、搜索及版本历史/关联候选读取改用业务动作批量入口，与单项业务鉴权使用相同判据：完整数据范围、当前租户管理员、目标属于该租户。

保留已验证资源和租户边界、受限凭据检查及原失败处理。普通成员仍须具有真实授权；个人发现/加入、AI 问答和引用披露等精确可见查询继续使用原入口。不新增成员、Grant 或管理员身份替代值。

### 弹窗

管理后台与工作台同步移除批量操作、删除确认弹窗的“重新检查”按钮。打开仍自动预检，提交仍校验冻结计划、权限和业务状态；计划失效时禁止旧提交，三语提示关闭再重新打开。回复未知的已派发操作继续按原幂等键重试，跳过和危险确认仍绑定原计划。

客户端 Jest 为源码形式的 `@bisheng/knowledge` 增加与现有 workspace 一致的映射，使真实共享表格/弹窗测试可运行；不更改生产依赖。

## 验证

- 后端最终混合回归：**462 passed / 55 failed**。相同选择的修复前基线为 **446 passed / 55 failed**（原基线 438 通过，加版本读取基线 8 通过）。55 个失败测试 ID 完全一致，无新增失败；未把基线失败算作通过。
- 新增 16 个后端参数化用例，覆盖跨租户超管搜索及提交拒绝、分页计数、Root 正例、同主属超管、主属迁移和历史成员行、单管理员自审、管理员文件/目录及版本读取、普通成员/跨租户/受限身份拒绝。既有单项与批量权限用例同时扩展，验证个人精确可见没有扩大。
- 管理端交互：**31 passed**；客户端交互：**25 passed**。覆盖自动预检、旧结果禁止提交、关闭重开取得新计划、签名与幂等参数、显式跳过确认和未知回复重试。
- 两端 lint 无错误；管理端仅 `BatchTagDraftDialog.tsx` 一项既有 unused suppression warning。管理端类型检查 **1498 strict files passed**。
- 客户端类型检查：修复树和干净的 `8112adf5a4` 临时工作区使用同一份现有依赖，均为 **68 个错误**；按文件、错误码和消息比较完全一致。包括本地共享包旧导出/模块解析问题，无新增错误；不宣称客户端全量类型检查通过。
- `pnpm check-i18n` 无新增漂移；修改 Python 文件的 Ruff format/check、架构守卫、`git diff --check` 通过。

后端范围：`test/approval/`；应用发布 handler、租户读取与 F114 actor；单项/批量业务权限及管理范围测试；知识文件列表、搜索、游标、容器、失败文件、v2 读取，以及版本读取/相似候选测试。基线和最终选择完全一致，最终多出的 16 个用例为本次新增。

前端命令从 `src/frontend` 运行：

```bash
pnpm --filter bisheng exec vitest run src/pages/KnowledgePage/hooks/useKnowledgeBatch.test.tsx src/pages/KnowledgePage/hooks/useKnowledgeDeletion.test.tsx src/pages/KnowledgePage/components/KnowledgeDeletionDialog.test.tsx
pnpm --filter bishengchat exec jest --runInBand --watch=false --coverage=false src/pages/knowledge/hooks/useKnowledgeBatch.test.tsx src/pages/knowledge/hooks/useKnowledgeDeletion.test.tsx src/pages/knowledge/SpaceDetail/KnowledgeDeletionDialog.test.tsx
```

本机客户端 Jest 的可选 canvas 包缺少原生绑定，按项目已知问题在该测试子进程通过临时 preload 使其不可解析，让 jsdom 使用无 canvas 模式；未修改共享 node_modules 或生产代码，也未模拟核心权限/预检逻辑。该组测试不验证 canvas 渲染或真实浏览器布局。

## Code Review Report

Feature：用户确认的租户审批与空间管理修复。目标分支：`feat/3.1.0`。范围：本轮 36 个文件。依据：F114 AC-52，F118 AC-12、AC-28、AC-84，以及 constitution C1–C8。

| 维度 | High | Medium | Low | 结论 |
| --- | --- | --- | --- | --- |
| 边界条件 | 0 | 0 | 0 | PASS：无效/迁移主属、Root、单管理员例外与旧计划均有覆盖 |
| 权限与认证 | 0 | 0 | 0 | PASS：查询/提交/审批共用同租户规则；业务读取保留租户及受限身份围栏，不改变个人精确可见 |
| 并发安全 | 0 | 0 | 0 | PASS：提交重读人员资格，沿用原事务和幂等协议，计划变化不自动重发新操作 |
| 信息泄漏 | 0 | 0 | 0 | PASS：不新增响应身份字段、真实凭据或现场审批 payload；保留引用披露控制 |
| 测试覆盖 | 0 | 0 | 0 | PASS：真实 SQL 候选及真实权限业务判断有正反例，两端交互通过，已对照后端和客户端类型基线 |
| 代码风格 | 0 | 0 | 0 | PASS：复用现有资格仓储及业务权限入口，删除跨租户分支，不新增配置/表/依赖 |
| 文档同步 | 0 | 0 | 0 | PASS：同步两个 Feature 的 spec/design/tasks、审批 skill、测试及上线处理范围 |

Overall：**PASS**。基线失败和真实环境边界明确保留，不等同于全套环境验收通过。

## 上线处理与验收

本轮未部署测试环境。上线前按实例租户只读核对仍 pending 的应用发布审批任务及审批人的唯一当前主属；不符者通过既有应用业务撤回或有权业务取消后重提，选择同租户有效人员。使用真实操作者和已有业务 API，不直接 UPDATE 审批人，不重开或改写终态审批。

发布前确认不合规在途任务已处理；撤回后原待办及审批预览资格应失效。部署后验证超管仍能管理子租户异常但不能跨租户入选审批人，租户管理员能列出并打开本租户目录、文件及版本，普通成员/外租户保持拒绝；确认两端弹窗无手动检查按钮，失效后重开可重新预检。真实 Gateway/OpenFGA、MySQL/DM8 与浏览器验收仍待部署后执行。
