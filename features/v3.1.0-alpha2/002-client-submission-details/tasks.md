# Tasks：客户端提交事件双字段与明细查询

**关联规格**：[spec S2](./spec.md)；**设计**：[design D1](./design.md)，2026-12-03 用户“确认”批准。
**版本**：BiSheng v3.1.0-alpha2 / 客户端 V1.4.0。

## 状态

| 步骤 | 状态 | 备注 |
| --- | --- | --- |
| spec.md | ✅ 已评审 | S2 为用户直接修正，保留 28 AC ID |
| design.md | ✅ 已评审 | D1 经用户确认，按原事件两个字段实施 |
| test-cases.md | ✅ 已生成 | 八列 24 条 QA 参考，仍待 QA 执行，不作为 tasks 或自动测试输入 |
| tasks.md | ✅ 已拆解 | 按现行 21 项清单审查，见 tasks-review.md |
| 实现 | ✅ 已完成本地开发 | 32/32 项复核；七维 PASS_WITH_WARNINGS，既有全仓门禁问题及真实验收边界见 validation |

## 开发模式与边界

单 agent 顺序推进依赖 Wave，不创建或派发子 agent。新功能测试以 spec/D1 为 oracle；后端每个测试先于配对实现。QA 文档仅供测试工程师参考，不参与自动任务/测试生成。

无新 ORM、错误码、依赖、配置开关或 Worker；复用现有 tenant 参数及 ContextVar 生产方式，无新 Worker headers。无 SQL 数据迁移/回滚；ES 仅追加两个字段，撤回版本不删除已有数据。

客户端是独立 Desktop/Headless 企业插件，既非 BiSheng Platform 页面也非 BiSheng client SPA。允许改企业 JS/声明/测试和企业文档；不改底座或补丁，不增加正文能力协商或旧端降级。新增 API 的唯一 Web 产物是现有生成的请求范围注册表。

每个源码任务 ≤2 文件。任务表、任务审查、验证记录属于全程流水；追加发现的回归样本或修复须以独立任务登记。不会为了过测试放宽 DTO、租户、旧指标或边界门禁。

## Wave 1：采集与原 T+1 字段

- [x] **T001**：提交 DTO 与大小边界测试
  **类型**：测试
  **文件**：`src/backend/test/telemetry/test_client_usage_schema.py`
  **逻辑/验证**：准备有效完整正文、纯附件空串、null 正文；缺字段/伪造身份/错误布尔/UTF-8 与大小边界拒绝，并验证同租户用户提交存储 ID 不受正文影响。
  **覆盖 AC**: AC-01, AC-02, AC-08, AC-11, AC-13, AC-23, AC-24, AC-28
  **依赖**：无

- [x] **T002**：提交 DTO 增加两个必带字段
  **类型**：实现
  **文件**：`src/backend/bisheng/common/schemas/telemetry/client_usage.py`
  **逻辑/验证**：在 UserSubmissionEventData 增加 query_text（可 null、UTF-8 不超过 64 KiB）及严格 has_attachment，保留原身份与其他事件拒绝规则；通过 T001。
  **覆盖 AC**: AC-01, AC-02, AC-08, AC-11, AC-13, AC-23, AC-24, AC-28
  **依赖**：T001

- [x] **T003**：接受钩子的正文与附件行为
  **类型**：测试
  **文件**：`客户端仓库 test/enterprise-usage-harness.test.mjs`
  **逻辑/验证**：验证当前输入原文、段落顺序、前后空白、纯文件/图片、混合、超限 null；保留 retry/内部输入、主会话及账号切换行为。
  **覆盖 AC**: AC-01, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-23, AC-27, AC-28
  **依赖**：无

- [x] **T004**：接受点直接投影两个字段
  **类型**：实现
  **文件**：`客户端仓库 packages/dsh-desktop-enterprise/usage-harness.js`, `客户端仓库 packages/dsh-desktop-enterprise/usage-harness.d.ts`
  **逻辑/验证**：在原 inbox 插入事件同步获取完整文本及 file/image 布尔值，按 D1 字节预算失败置 null，不修改提交 ID、owner 或执行跨度；通过 T003。
  **覆盖 AC**: AC-01, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-23, AC-27, AC-28
  **依赖**：T003

- [x] **T005**：严格事件字段及字节组批
  **类型**：测试
  **文件**：`客户端仓库 test/enterprise-usage-telemetry.test.mjs`
  **逻辑/验证**：验证必带字段、错误值、32 条/256 KiB 双边界、超限转换、未选事件下一批、原 ID 重试及旧连接迟到隔离。
  **覆盖 AC**: AC-02, AC-08, AC-23, AC-24, AC-27, AC-28
  **依赖**：无

- [x] **T006**：队列和传输 DTO 字节组批
  **类型**：实现
  **文件**：`客户端仓库 packages/dsh-desktop-enterprise/usage-telemetry.js`, `客户端仓库 packages/dsh-desktop-enterprise/usage-telemetry.d.ts`
  **逻辑/验证**：扩展两个必带字段的严格校验；flush 按完整 JSON 字节及事件数选批，原 TTL、队列预算、重试和总体开关不变；无正文专用能力或降级；通过 T005。
  **覆盖 AC**: AC-02, AC-08, AC-23, AC-24, AC-27, AC-28
  **依赖**：T005

- [x] **T007**：Desktop bearer 正文传输
  **类型**：测试
  **文件**：`客户端仓库 test/enterprise-usage-transport.test.ts`
  **逻辑/验证**：更新原合成提交为新版双字段，验证 broker 正文原样、原 bearer、401 重试、额外身份字段拒绝及注销后的响应隔离；不更改 broker 协议。
  **覆盖 AC**: AC-02, AC-11, AC-24, AC-27, AC-28
  **依赖**：T006

- [x] **T008**：原始正文 mapping 及可信身份
  **类型**：测试
  **文件**：`src/backend/test/common/test_telemetry_thread_context.py`, `src/backend/test/telemetry/test_submission_storage.py`
  **逻辑/验证**：更新既有线程合成事件；验证原始两字段正确映射、query_text 不索引、可信 tenant/user、重复 ID 行为及基础事件前缀。
  **覆盖 AC**: AC-02, AC-11, AC-13, AC-28
  **依赖**：T002

- [x] **T009**：原始埋点 mapping 扩展
  **类型**：实现
  **文件**：`src/backend/bisheng/common/services/telemetry/telemetry_service.py`
  **逻辑/验证**：只在原 mapping 追加两个前缀字段，query_text text index=false、has_attachment boolean；保留 create 去重与原异步日志，不扩展采集事件或计费；通过 T008。
  **覆盖 AC**: AC-02, AC-11, AC-13, AC-28
  **依赖**：T008

- [x] **T010**：T+1 双字段及活动表测试
  **类型**：测试
  **文件**：`src/backend/test/telemetry/test_submission_sync.py`, `src/backend/test/telemetry/test_usage_mid_tables.py`
  **逻辑/验证**：验证同一 tenant/day 原任务复制正文、附件和原身份；活动表不索引正文；capture 行无正文，迟到补跑替换稳定，接受时间/组织口径保持。
  **覆盖 AC**: AC-02, AC-03, AC-09, AC-10, AC-11, AC-16, AC-17, AC-22, AC-23, AC-25
  **依赖**：T002

- [x] **T011**：活动表追加两个字段
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry/domain/mid_table/client_usage.py`
  **逻辑/验证**：原活动表 mapping 加两个字段，不增表或任务、保留租户日期替换；通过 T010 mapping 用例。
  **覆盖 AC**: AC-16, AC-17, AC-23
  **依赖**：T010

- [x] **T012**：原活动同步复制正文附件
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry/domain/services/client_usage_sync.py`, `src/backend/bisheng/telemetry/domain/repositories/client_usage_raw.py`
  **逻辑/验证**：sync_client_activity 复制必带两字段；活动原始页大小为 100，span 保持原大小；不增加新字段历史兼容、投影或消费水位；通过 T010。
  **覆盖 AC**: AC-02, AC-03, AC-09, AC-10, AC-11, AC-16, AC-17, AC-22, AC-23, AC-25
  **依赖**：T009, T011

## Wave 2：明细与原查询回归

- [x] **T013**：明细查询与响应 DTO
  **类型**：测试
  **文件**：`src/backend/test/telemetry_search/test_submission_details_schema.py`
  **逻辑/验证**：验证 aware 时间、毫秒半开范围、31 天和已结束日、user_ids、submission_id、limit/cursor 边界及 PageData 字段；拒绝客户端 tenant/任意 DSL。
  **覆盖 AC**: AC-09, AC-12, AC-17, AC-19, AC-21
  **依赖**：无

- [x] **T014**：明细 DTO 与界限
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry_search/domain/schemas/submission_details.py`
  **逻辑/验证**：实现 D1 固定请求和字段白名单，正文 null 与空串不同，响应继承 PageData；通过 T013。
  **覆盖 AC**: AC-09, AC-12, AC-17, AC-19, AC-21
  **依赖**：T013

- [x] **T015**：明细 ES 查询隔离与分页
  **类型**：测试
  **文件**：`src/backend/test/telemetry_search/test_submission_details_repository.py`, `src/backend/test/fixtures/submission_details.py`
  **逻辑/验证**：用受控 ES 响应验证固定 activity 索引、submission 过滤、tenant-1 分支、用户/提交筛选、双排序、字段白名单及超时/失败/不完整 sort/total 拒绝。
  **覆盖 AC**: AC-12, AC-13, AC-15, AC-17, AC-18, AC-21, AC-22, AC-25
  **依赖**：T014

- [x] **T016**：明细 ES 仓储
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry_search/domain/repositories/submission_details.py`
  **逻辑/验证**：只对活动表做同 scope 的 track_total_hits 精确计数与 search_after，复用 tenant mapping 检查，核对来源租户与 sort/total，异常映射原错误；通过 T015。
  **覆盖 AC**: AC-12, AC-13, AC-15, AC-17, AC-18, AC-21, AC-22, AC-25
  **依赖**：T015

- [x] **T017**：明细服务分页状态及预算
  **类型**：测试
  **文件**：`src/backend/test/telemetry_search/test_submission_details_service.py`
  **逻辑/验证**：用合成事实验证同毫秒多页完整、游标绑定读取人/tenant/筛选/limit及过期、2 MiB 完整响应预算、null/空文本、旧目录缺失与已知失败/未知同步说明。
  **覆盖 AC**: AC-02, AC-08, AC-09, AC-10, AC-12, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-21, AC-22, AC-23, AC-28
  **依赖**：T014

- [x] **T018**：明细服务固定分页
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry_search/domain/services/submission_details.py`
  **逻辑/验证**：实现 query(scope,reader_user_id,query)，共用 common.cursor 定位、24 小时有效期、每行白名单与身份复验、已有 sync 说明和真实序列化响应预算；不新建一致性屏障；通过 T017。
  **覆盖 AC**: AC-02, AC-08, AC-09, AC-10, AC-12, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-21, AC-22, AC-23, AC-28
  **依赖**：T016, T017

- [x] **T019**：明细 HTTP 权限与错误
  **类型**：测试
  **文件**：`src/backend/test/dsh/test_submission_details.py`
  **逻辑/验证**：用真实 router 验证管理员读取、普通成员、未认证、受限凭证、tenant 参数与跨租户游标拒绝、错误包裹及 no-store；原聚合管理资格不变。
  **覆盖 AC**: AC-11, AC-12, AC-14, AC-17, AC-19, AC-21, AC-28
  **依赖**：T018

- [x] **T020**：应用组装与新明细路由
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry_search/application/submission_details.py`, `src/backend/bisheng/dsh/api/endpoints/usage_analytics.py`
  **逻辑/验证**：组装新服务及原同步说明；原管理授权提取为共用 helper 并取得读取人；新增 POST /dsh/usage-analytics/submissions/query，沿用 TENANT 和 DshRoute，有限 JSON 读取，无权限分叉；通过 T019。
  **覆盖 AC**: AC-11, AC-12, AC-14, AC-17, AC-19, AC-21, AC-28
  **依赖**：T019

- [x] **T021**：原聚合排除正文回归
  **类型**：测试
  **文件**：`src/backend/test/telemetry_search/test_usage_source_repository.py`, `src/backend/test/telemetry_search/test_usage_component_adapter.py`
  **逻辑/验证**：验证旧事实扫描明确排除 query_text，原指标/组件的结果与接口不混入正文；不添加正文维度枚举。
  **覆盖 AC**: AC-26, AC-28
  **依赖**：T012

- [x] **T022**：原聚合事实投影不带正文
  **类型**：实现
  **文件**：`src/backend/bisheng/telemetry_search/domain/repositories/usage_analytics.py`
  **逻辑/验证**：仅增加 `_source` 排除 query_text，原过滤、预算、完整性和 reducer 不变；通过 T021。
  **覆盖 AC**: AC-26, AC-28
  **依赖**：T021

- [x] **T023**：既有接收与读取合成样本升级
  **类型**：测试
  **文件**：`src/backend/test/dsh/test_usage_telemetry.py`, `src/backend/test/telemetry/test_incomplete_usage_reads.py`
  **逻辑/验证**：原合成提交补齐两个必带字段，新增合法 Query 入站且错误不回显断言；保留缺字段拒绝用例，不为旧端添加兼容。
  **覆盖 AC**: AC-11, AC-21, AC-23, AC-24, AC-28
  **依赖**：T002, T012

- [x] **T024**：路由范围产物更新
  **类型**：实现
  **文件**：`src/frontend/packages/api-client/src/requestScopeRoutes.json`
  **逻辑/验证**：用后端现有 export_request_scopes.py 生成，新增明细维持 tenant scope；生成器同时补齐目标分支尚未登记的 F001 原接收及聚合路由，不手工裁剪生成内容，并运行注册表验证。
  **覆盖 AC**: AC-12, AC-14
  **依赖**：T020

## Wave 3：E2E、质量与交付

- [x] **T025**：跨仓接受事件到明细 API 端到端
  **类型**：测试
  **文件**：`src/backend/test/e2e/test_e2e_client_submission_details.py`
  **逻辑/验证**：依据 spec/D1（不消费 QA 用例）串联真实采集 DTO、普通写入、T+1、明细 router；隔离外部依赖，覆盖两租户、重复、正文附件、分页和日期重读，标明真实中间件边界。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-05, AC-06, AC-07, AC-09, AC-11, AC-12, AC-13, AC-14, AC-16, AC-17, AC-18, AC-20, AC-22, AC-23, AC-24, AC-25, AC-27, AC-28
  **依赖**：T004, T006, T007, T012, T020, T022

- [x] **T026**：原 F001 E2E 合成提交升级
  **类型**：测试
  **文件**：`src/backend/test/e2e/test_e2e_client_usage.py`, `src/backend/test/e2e/helpers/client_usage.py`
  **逻辑/验证**：将原 F001 端到端中的输入样本升级为未发布新版事件，保留所有原指标及租户断言，不更改原 AC 或引入旧版采集。
  **覆盖 AC**: AC-24, AC-25, AC-26
  **依赖**：T002, T012

- [x] **T027**：后端组合回归与架构检查
  **类型**：验证
  **文件**：`features/v3.1.0-alpha2/002-client-submission-details/validation.md`
  **逻辑/验证**：运行新测试及 telemetry/telemetry_search、DSH 管理/接收与原 E2E 回归，逐文件 Ruff 和 arch-guard，记录跳过与依赖边界；不修改生产环境。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-21, AC-22, AC-23, AC-24, AC-25, AC-26, AC-27, AC-28
  **依赖**：T023, T024, T025, T026

- [x] **T028**：客户端质量、打包与分发核验
  **类型**：验证
  **文件**：`客户端仓库 docs/bisheng-client-submission-details.md`
  **逻辑/验证**：运行企业相关测试、边界、typecheck、Desktop build、Web pack及要求的完整回归；核对分发 JS/声明来自本次源码；记录平台和真实运行未覆盖项。
  **覆盖 AC**: AC-01, AC-02, AC-04, AC-05, AC-06, AC-07, AC-08, AC-10, AC-11, AC-23, AC-24, AC-26, AC-27, AC-28
  **依赖**：T004, T006, T007

- [x] **T029**：SDD 特性级复评
  **类型**：审查
  **文件**：`features/v3.1.0-alpha2/002-client-submission-details/code-review.md`
  **逻辑/验证**：执行 sdd-code-review 对照 spec/design/tasks，重点租户、字段及原看板、确认无新旧端兼容；发现问题按影响修复并复测，记录真实结论。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-21, AC-22, AC-23, AC-24, AC-25, AC-26, AC-27, AC-28
  **依赖**：T027, T028

- [x] **T030**：同步实际设计与任务状态
  **类型**：文档
  **文件**：`features/v3.1.0-alpha2/002-client-submission-details/design.md`, `features/v3.1.0-alpha2/002-client-submission-details/tasks.md`
  **逻辑/验证**：设计覆盖为实际状态，记录细节偏差和已验证边界；本表如新增小修复任务追加流水，不篡改 spec 已确认口径。
  **覆盖 AC**: AC-26, AC-28
  **依赖**：T029

- [x] **T031**：同步交付状态
  **类型**：文档
  **文件**：`features/v3.1.0-alpha2/002-client-submission-details/discovery.md`, `features/v3.1.0-alpha2/release-contract.md`
  **逻辑/验证**：登记两仓本地提交、测试与限制，区分实现、推送及部署；当前授权完成开发，不自动合入或发布。
  **覆盖 AC**: AC-26, AC-28
  **依赖**：T030

## 实际偏差记录

没有范围或架构偏离；实现细节及首屏短页修正已覆盖 design §4–§6，实际结果见 validation。两仓实现已本地提交；本表完成不代表全仓门禁、QA 或真实部署验收全部通过。

## 审查修正

- [x] **T032**：首屏短页完整性
  **类型**：实现
  **文件**：`src/backend/test/telemetry_search/test_submission_details_repository.py`, `src/backend/bisheng/telemetry_search/domain/repositories/submission_details.py`
  **逻辑/验证**：复核发现首屏有部分 hits 但少于精确 total/请求大小时也应拒绝，避免误报末页；先验证合成短页失败，再收紧现有完整性检查，不增加快照或新机制。
  **覆盖 AC**: AC-18, AC-21
  **依赖**：T016

## 2026-12-03：TXT 附件复现与修复

- [x] 确认 Desktop 非图片文件在输入阶段已成为 @文件引用；原 file/image-only 假设错误。
- [x] 企业采集字段提取去除规范文件引用、标记附件；保留业务消息、提交 ID、可信身份和引用外空白。
- [x] 原实现 8 项红测；专项 82 通过、完整客户端最终（4 worker）5286 通过/11 跳过/0 失败。
- [x] 真实客户端连接 109，U07/U09 两条提交在原始 ES 中核对为正文无路径且附件 true。
- [x] design 已知坑、客户端交付说明及 QA 实际 Desktop 场景/TC-CSD-025 同步；QA 状态不冒充研发实测。
- [x] 七维差异复核完成；生产 T+1、旧数据兼容、tenant/权限逻辑未修改。

客户端修复提交：91f230cea5326b76e7aaf105de8d5ff9b04dbc9b。详细失败分类及恢复证据：docs/reviews/dsh109-client-usage-txt-fix-20261203.md。
