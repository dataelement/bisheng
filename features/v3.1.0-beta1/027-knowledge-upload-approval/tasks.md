# Tasks: 知识空间查看者申请上传（上传审批）

**关联规格**: [spec.md](./spec.md) · **设计**: [design.md](./design.md)
**版本**: v3.1.0-beta1
**分支**: `feat/3.1.0-beta1/027-knowledge-upload-approval`

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | 🔄 修订待确认 | 2026-11-30 复审后修订 AC-07/12/18/19/23/26，新增 AC-33…AC-37（共 37 条） |
| design.md | 🔄 修订待确认 | 2026-11-30 复审后新增决策 9–12、改写决策 5/6/7、坑 #15–#21 |
| test-cases.md | 🔄 已同步修订 | TC-UPA-001…028（28 条） |
| tasks.md | 🔄 已重拆 | 28 个任务 / 6 个 Wave；AC-01…AC-37 全部有任务覆盖 |
| 实现 | 🔲 未开始 | 0 / 28 完成 |

---

## 开发模式

**按 Wave 组织**：Wave 1 无依赖可并行；后续 Wave 依赖前序任务。

**后端 Test-First**：业务任务成对出现——先写测试并确认失败，再实现。基础设施任务（ORM/迁移、场景 seed 配置）允许无测试配对，文中另行给出验证方式。

**前端**：本期「手动验证」（Playwright 未落地），每个前端任务附可复现 URL 与步骤。

**Worker**：审批执行发生在既有 `execute_approval_outbox`（默认 `celery` 队列）内，沿用其 tenant 恢复方式。新增一个 Beat 定时任务清理过期草稿（T010）。

**DB 回滚**：迁移提供 `downgrade()`（删除新表与索引）。该表只承载审批期中间状态，删除不影响既有业务数据。

**跨 Feature 副作用**：T006 修改 F025 审批中心的 registry/seed/factory（新增一个场景，不改引擎）；T013/T014 给 `add_file` / `upload_folder_items` 新增仅关键字参数 `_approved_upload`（**不动** `skip_approval`，旧系统仍在用）。两者均需在 PR 说明影响面并跑 T028 回归。**现有上传接口与 `SpaceUploadApplication._admit_destination` 不改。**

---

## Wave 1 — 基础设施（可并行）

- [ ] **T001**: 暂存表 ORM 模型 + 迁移（基础设施，无测试配对）
  **文件**: `src/backend/bisheng/knowledge/domain/models/knowledge_upload_approval.py`（新）、
  `src/backend/bisheng/core/database/alembic/versions/v3_1_0b1_f027_upload_approval.py`（新）
  **逻辑**: 按 design §4.3 建表与五个索引；只用通用列类型（双 DB）。`downgrade()` 删表。
  **验证**: `alembic upgrade head` 后 `SHOW COLUMNS` 核对；`downgrade -1` 后表不存在
  **覆盖 AC**: AC-03, AC-26
  **依赖**: 无

- [ ] **T002**: 暂存仓储测试
  **文件**: `src/backend/test/knowledge/test_f027_upload_approval_repo.py`（新）
  **逻辑**: `acreate` / `afind_by_batch_key` / `afind_by_instance` / `abind_instance` / `acas_status` /
  `amark_item` / `acount_active_by_applicant` / `alist_backlog` / `alist_expired_drafts`；
  断言 `(tenant, applicant, batch_key)` 唯一冲突、状态 CAS 失败、跨租户不可见（C3）、backlog 按 create_time 升序。
  **覆盖 AC**: AC-03, AC-04, AC-06, AC-26, AC-34, AC-36
  **依赖**: T001

- [ ] **T003**: 暂存仓储实现
  **文件**: `src/backend/bisheng/knowledge/domain/repositories/upload_approval_repository.py`（新）
  **逻辑**: 实现 T002 列出的方法，全部带 tenant 过滤；`amark_item(id, index, state, file_id)` 只更新 manifest 单项。
  **测试**: T002 全部通过
  **覆盖 AC**: AC-03, AC-04, AC-06, AC-26, AC-34, AC-36
  **依赖**: T001, T002

- [ ] **T004**: 暂存对象模块测试
  **文件**: `src/backend/test/knowledge/test_f027_staging.py`（新）
  **逻辑**: `put_item`（流式写入，size/sha256 不符拒绝并删除）/ `open_item` / `delete_batch`；
  键名 sanitize（中文名、空格、`/`）、删除幂等、前缀为 `request_id` 而非 `instance_id`。
  **覆盖 AC**: AC-04, AC-24, AC-25
  **依赖**: 无

- [ ] **T005**: 暂存对象模块实现
  **文件**: `src/backend/bisheng/knowledge/application/upload_approval_staging.py`（新）
  **逻辑**: 对象键 `approval-staging/{tenant_id}/{request_id}/{index}-{sha256[:8]}-{safe_name}`；
  复用 `get_minio_storage_sync()` 与知识对象同 bucket。
  **测试**: T004 全部通过
  **覆盖 AC**: AC-04, AC-24, AC-25
  **依赖**: T004

- [ ] **T006**: 审批场景注册（基础设施，无测试配对）
  **文件**: `src/backend/bisheng/approval/domain/services/approval_registry.py`、
  `approval_seed_service.py`、`approval_runtime_handler_factory.py`
  **逻辑**: preset `knowledge_space_upload_request`（`mandatory_approval=True`，
  `condition_fields=["applicant_role","space_type"]`，
  `approver_source_types=["knowledge_space_owner","knowledge_space_manager","direct_user","department_admin","tenant_admin"]`）；
  seed 一条（owner ∪ manager，OR 节点，catch-all flow 路由）。
  **验证**: 新建租户后有该场景；重复 seed 不覆盖已改配置；管理后台「新增分支」不出现免审选项；
  直接调 `POST /approval/admin/scenarios/{id}/routes` 配 `route_type=pass` 返回 **18119**
  **覆盖 AC**: AC-08, AC-13, AC-31
  **依赖**: 无

## Wave 2 — 申请（独立接口，design 决策 9 / 10）

- [ ] **T007**: handler 测试
  **文件**: `src/backend/test/approval/test_f027_upload_handler.py`（新）
  **逻辑**: 各方法逐项；审批人并集与去重；解析为空返回 `[]`；`build_detail` 字段（含 >200 项截断）；
  `on_rejected` / `on_withdrawn` / `on_cancelled` 调清理并置对应终态；暂存行缺失时不抛未捕获异常。
  **覆盖 AC**: AC-05, AC-08, AC-09, AC-11, AC-12, AC-14, AC-24
  **依赖**: T003, T005, T006

- [ ] **T008**: handler 实现
  **文件**: `src/backend/bisheng/approval/domain/services/knowledge_space_upload_scenario_handler.py`（新）
  **逻辑**: `resolve_approvers` 显式转调 `resolve_approvers_from_sources`（坑 #7）；`on_approved` 委托 T016；
  终止回调委托 T005 清理。
  **测试**: T007 全部通过
  **覆盖 AC**: AC-05, AC-08, AC-09, AC-11, AC-12, AC-14, AC-24
  **依赖**: T007

- [ ] **T009**: 提交应用测试
  **文件**: `src/backend/test/knowledge/test_f027_submit.py`（新）
  **逻辑**:
  - 草稿：不可见 → 拒绝（AC-22）；已有 `upload_file` → 拒绝并引导直传（AC-07）；场景未启用 / 无启用路由 → **18040** 且网关零调用（AC-13 / AC-28，坑 #18）；
    格式/单文件大小/文件数/层级/配额预检任一失败 → 普通上传同码、不建行（AC-35）；在途上限（AC-36）；同 batch_key 重试返回同一行（AC-06）。
  - 写入：size/sha256 不符拒绝；重复写同一 index 幂等。
  - 提交：manifest 未全部 staged → 拒绝；flow → 行 `pending` + 回填 `instance_id` + 首节点通知一次（坑 #6）；
    exception → 行 `exception` 且暂存保留（AC-09）；网关失败 → 行 `discarded` + 暂存删除；重复提交返回同一 `instance_id`（AC-06）。
  - payload：`space_type` 对部门空间 / 普通空间分别为 `department` / `public`（AC-32）。
  - 调用顺序：网关调用发生在全部暂存写完之后（决策 10）。
  **覆盖 AC**: AC-03, AC-04, AC-06, AC-07, AC-09, AC-13, AC-14, AC-22, AC-28, AC-32, AC-35, AC-36
  **依赖**: T003, T005, T006, T008

- [ ] **T010**: 提交应用 + 草稿清理实现
  **文件**: `src/backend/bisheng/knowledge/application/upload_approval_submit.py`（新）、
  `src/backend/bisheng/worker/knowledge/upload_approval_cleanup.py`（新，Beat 任务）
  **逻辑**: design §4.2 申请三步；`business_key = "upload:{request_id}"`；提交期校验复用普通上传的后缀/大小/数量/层级/配额函数，不另写一套；
  草稿 TTL 默认 24h，清理只处理 `status=draft`。
  **测试**: T009 全部通过；另加一条草稿清理测试（过期 draft 被删、pending 不被删，AC-34 / AC-26）
  **覆盖 AC**: 同 T009 + AC-34
  **依赖**: T009

- [ ] **T011**: 申请接口测试
  **文件**: `src/backend/test/knowledge/test_f027_upload_request_api.py`（新）
  **逻辑**: 三段式接口的请求/响应结构；明细接口仅申请人/审批人/管理员可读，其它成员 403（AC-21）；
  backlog 接口仅租户管理员（AC-26）；现有 `/files`、`/folders/upload`、`/provider-uploads/*` 对查看者仍 18040 且响应结构不变（AC-37）。
  **覆盖 AC**: AC-01, AC-05, AC-21, AC-26, AC-37
  **依赖**: T010

- [ ] **T012**: 申请接口实现
  **文件**: `src/backend/bisheng/knowledge/api/endpoints/knowledge_upload_request.py`（新）、路由注册
  **逻辑**: design §6.1 五个接口；写入接口按请求流写暂存，不落本地文件（C8）。
  **测试**: T011 全部通过
  **覆盖 AC**: AC-01, AC-05, AC-21, AC-26, AC-37
  **依赖**: T011

## Wave 3 — 执行

- [ ] **T013**: 已批准证据通道测试
  **文件**: `src/backend/test/knowledge/test_f027_approved_evidence.py`（新）
  **逻辑**: 证据不匹配（instance 非 APPROVED / 行状态不符 / 空间目录不符 / 申请人不符）→ 拒绝；
  有证据时 `add_file` 与 `upload_folder_items` 不再查 `upload_file` 但仍查 `visible`（C4）；
  文件行 `user_id` 与 FGA owner = 申请人，申请人对空间仍无 `upload_file`（AC-23）；
  `skip_approval=True` 的旧调用行为不变（AC-27）；HTTP 层无法传入证据。
  **覆盖 AC**: AC-15, AC-22, AC-23, AC-27
  **依赖**: T003

- [ ] **T014**: 已批准证据通道实现
  **文件**: `src/backend/bisheng/knowledge/domain/services/knowledge_space_service.py`（`add_file` / `upload_folder_items` 新增 `_approved_upload`）、
  `src/backend/bisheng/knowledge/application/upload_approval_execution.py`（`ApprovedUploadEvidence`、`_ApprovedSpaceUpload`）
  **逻辑**: design 决策 5 / 11；`_ApprovedSpaceUpload` 参照 `legacy_upload._ApprovedUpload`（覆盖 `_new_upload_file` 署名、`_check_identity` 插入 guard、admit 中 `upload_file` → visible + 证据）。
  **测试**: T013 全部通过
  **覆盖 AC**: AC-15, AC-22, AC-23, AC-27
  **依赖**: T013

- [ ] **T015**: 执行编排测试（本地空间）
  **文件**: `src/backend/test/knowledge/test_f027_execution.py`（新）
  **逻辑**: 单文件与目录树成功（目录按 relative_path 重建，审批中无空目录）；目录消失、申请人失去可见性 → 失败且不写入任何位置；
  配额不足 → 失败、已入库保留、未入库暂存保留；重试只处理未完成项、不重复入库；重名文件按重复文件口径登记且记 done；
  重复执行（outbox 重投）幂等；执行审计含批准人、不含正文。
  **覆盖 AC**: AC-15, AC-16, AC-17, AC-18, AC-19, AC-25, AC-30, AC-33
  **依赖**: T005, T008, T014

- [ ] **T016**: 执行编排实现（本地空间）
  **文件**: `src/backend/bisheng/knowledge/application/upload_approval_execution.py`
  **逻辑**: design §4.2 执行六步；每项完成即 `amark_item`；失败置 failed + error_summary 后 raise。
  **测试**: T015 全部通过
  **覆盖 AC**: 同 T015
  **依赖**: T015

- [ ] **T017**: WeKnora 分支测试
  **文件**: `src/backend/test/knowledge/test_f027_provider_execution.py`（新）
  **逻辑**: 申请阶段上游零调用；执行阶段每文件一次 `port.send`；目录批次先建 DIR + mapping 再逐文件；
  generation 变化失败；上游 4xx 归入执行失败并可续传。
  **覆盖 AC**: AC-17, AC-19, AC-20
  **依赖**: T005, T016

- [ ] **T018**: WeKnora 分支实现
  **文件**: `src/backend/bisheng/knowledge/application/upload_approval_execution.py`
  **逻辑**: 执行时 `upload_admission` 重建端口，`acreate_provider_file(chunks=暂存字节)`；目录批次复用
  `provider_folder_upload` 的建树函数（带证据）。**不改** `provider_upload_v1.py` 的现有上传入口。
  **测试**: T017 全部通过
  **覆盖 AC**: AC-17, AC-19, AC-20
  **依赖**: T017

## Wave 4 — 对外契约

- [ ] **T019**: capabilities `upload_approval`（测试先行，同一端点 2 文件）
  **文件**: `src/backend/test/knowledge/test_f027_capabilities.py`（新）、
  `src/backend/bisheng/knowledge/api/endpoints/knowledge_space.py`（`get_capabilities`）
  **逻辑**: **原生与 provider 两个分支都加**（坑 #21）；`supported` 当且仅当：场景启用且有启用路由、当前用户无 `upload_file`、
  provider 分支另需 `upload_admission` 通过；既有字段不变。
  **覆盖 AC**: AC-01, AC-02
  **依赖**: T006

## Wave 5 — 前端

- [ ] **T020**: Client 入口与权限派生
  **文件**: `src/frontend/client/src/pages/knowledge/SpaceDetail/useKnowledgeFilePermissions.ts`、
  `KnowledgeSpaceHeader.tsx`、`KnowledgeSpaceToolbar.tsx`
  **逻辑**: `canApplyUpload` 来自 capabilities 的 `upload_approval`（**不要**用 `actions.includes("visible")`，坑 #3）；
  有 `upload_file` 显示「上传文件」，否则 `canApplyUpload` 时显示「申请上传」。
  **手动验证**: viewer 打开 `http://localhost:4001/workspace/knowledge/space/{id}` → 「申请上传」；editor → 「上传文件」
  **覆盖 AC**: AC-01, AC-02
  **依赖**: T019

- [ ] **T021**: Client 申请提交编排
  **文件**: `src/frontend/client/src/api/knowledgeUploadRequests.ts`（新）、
  `src/frontend/client/src/pages/knowledge/hooks/useUploadRequest.ts`（新）
  **逻辑**: 生成 batch_key（同一次选择的重试复用）→ 创建草稿 → 逐文件写入（并发与重试沿用 `useProviderFileUploads` 的做法）→ 提交；
  成功提示「已提交，等待审批（N 个文件）」，不插入列表行；提交期校验错误按普通上传文案。
  **手动验证**: 提交 3 个文件 → 提示已提交；刷新列表无新增；上传中断网再恢复 → 同一申请继续，不出现第二张单
  **覆盖 AC**: AC-03, AC-06, AC-21, AC-35, AC-36
  **依赖**: T012, T020

- [ ] **T022**: Client 我的申请 / 审批详情展示
  **文件**: `src/frontend/client/src/components/approval/ApprovalDetailPanels.tsx`、
  `src/frontend/client/src/components/approval/approvalPresentation.tsx`
  **逻辑**: 渲染空间、目标目录、文件数/总大小、文件清单（截断时显示总数）；执行后显示已入库结果；
  撤回按钮仅待审状态显示（坑 #10）；异常态显示「已提交、等待处理」。
  **手动验证**: `http://localhost:4001/workspace/settings` →「我的审批」/「我的申请」→ 打开该申请逐项核对
  **覆盖 AC**: AC-05, AC-09, AC-12, AC-16
  **依赖**: T008, T012

- [ ] **T023**: Platform 审批管理端积压视图
  **文件**: `src/frontend/platform/src/pages/ApprovalPage/index.tsx`、
  `src/frontend/platform/src/controllers/API/approval.ts`
  **逻辑**: 「上传申请」页签：待审/异常/执行失败列表（等待时长、占用字节、申请人、空间），支持显式取消；`space_type=team` 选项旁注明本场景不产生。
  **手动验证**: 管理后台 → 审批 → 上传申请；造 3 条待审单核对时长与合计占用；取消后暂存被清理
  **覆盖 AC**: AC-26, AC-32
  **依赖**: T012

- [ ] **T024**: 三语文案
  **文件**: client / platform 的 `locales/{zh-Hans,en,ja}`、后端场景名与通知文案
  **逻辑**: 入口、提交提示、待审/异常状态、积压页签、场景名、站内信。
  **手动验证**: 三种界面语言逐页核对
  **覆盖 AC**: AC-29
  **依赖**: T020, T021, T022, T023

## Wave 6 — 回归与端到端

- [ ] **T025**: 端到端（本地空间）
  **文件**: `src/backend/test/knowledge/test_f027_e2e_native.py`（新）
  **逻辑**: 申请 → 同意 → 入库 → 检索；拒绝清理；撤回；非待审撤回 18118；异常单撤回 18118 + 管理员取消清理；目录批次建树；
  失去可见性；库中人为写入 pass 行时提交落 `route_missing` 而非放行；执行失败后重试续传。
  **覆盖 AC**: AC-03, AC-05, AC-10, AC-11, AC-12, AC-15, AC-16, AC-18, AC-19, AC-21, AC-23, AC-24, AC-31
  **依赖**: T016, T012

- [ ] **T026**: 端到端（WeKnora 空间）
  **文件**: `src/backend/test/knowledge/test_f027_e2e_provider.py`（新）
  **逻辑**: 外部空间申请→通过→入库；拒绝清理；场景未启用回 18040。
  **覆盖 AC**: AC-13, AC-20, AC-24
  **依赖**: T018, T012

- [ ] **T027**: 审计六类事件
  **文件**: `src/backend/test/knowledge/test_f027_audit.py`（新）
  **逻辑**: 提交、通过、拒绝、撤回、执行成功、执行失败各一条审计；含操作者/对象/结果，不含正文。
  **覆盖 AC**: AC-30
  **依赖**: T016

- [ ] **T028**: 回归
  **文件**: 无新增
  **逻辑**: `pytest test/approval test/app_publish`；`pytest test/knowledge -k "f026 or upload or folder"`；
  旧部门上传审批 `test/approval/test_legacy_upload_execution.py`；开放 API / MCP 上传对查看者仍 18040；
  前端 `tsc-strict` + eslint + `check-i18n`
  **覆盖 AC**: AC-27, AC-28, AC-29, AC-37
  **依赖**: T020–T027

---

## 实际偏差记录

> 只留一行指针，论证在 design.md（决策 / 坑）。

（实现期填写）
