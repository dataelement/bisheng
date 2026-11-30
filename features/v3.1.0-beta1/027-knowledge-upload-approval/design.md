# Design: 知识空间查看者申请上传（上传审批）

> **本文档定位 — 现状快照（Why this How）**
>
> - `spec.md` 回答 **做什么**（目标、AC、边界）
> - `design.md`（本文）回答 **为什么这么实现**：关键决策、运行时不直观的事实、对外契约
> - `tasks.md` 是 **流水账**：拆了哪些任务、做了什么改动

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md)
**版本**: v3.1.0-beta1
**最后更新**: 2026-11-30

---

## 1. 目标与非目标

- **目标**：让知识空间的"查看者"（可见、无 `upload_file`）通过**审批中心**提交一次上传批次；审批通过后由系统自动入库，全链路可审计、可治理，且不给查看者发放持久的 `upload_file` 权限。
- **非目标**：
  - 不修改 F048 权限目录（`upload_file` 仍 level 2、`viewer` 仍 level 1）
  - 不新增"知识空间级上传审批开关"字段（开关 = 审批场景是否启用）
  - 不改造已废弃的旧部门上传审批（`approval_request`），其 `skip_approval=True` 调用保持原样
  - 不改变开放 API / MCP / 频道 / 现有界面直传接口对查看者的行为（仍 18040，spec AC-37）
  - 不要求 WeKnora 侧任何新能力
  - 不做审批中文件的预览 / 编辑 / 重命名
  - 不做已提交申请的暂存自动过期（spec AC-26）；只有**未提交草稿**有 TTL（spec AC-34）

---

## 2. 关键约束

遵循 `docs/constitution.md` C1–C8 与 `features/v3.1.0-beta1/release-contract.md`。本特性特有的硬约束：

1. **C8（本地文件系统不得承载共享状态）决定暂存载体**：审批是异步的（outbox 由 Celery 进程执行，见 `worker/approval/tasks.py`），API 进程写下的本地临时文件对 worker 不可见 → 暂存**必须**落对象存储（MinIO），不能依赖 `PreparedUpload.local_path` 跨进程存活。
2. **WeKnora 上传是"请求流转发"而非"先存后发"**：`provider_upload_quota.py:111 forward_provider_stream` 把 `request.stream` 直接交给上游 `port.send`。因此审批前**必须先落 bisheng 侧暂存**，否则审批通过后无字节可重放。
3. **配额与可见性在审批期间会变**：提交时预检一次（AC-35），执行阶段必须再重校（用户/租户配额、空间与目录存在性、外部绑定 generation），失败落 `execute_failed` 异常。
4. **只走默认 Celery 队列**：审批 outbox 任务不配路由（`worker/config.py`），部署必须有 worker 消费默认 `celery` 队列，否则审批通过后不会执行。
5. **双 DB（MySQL + DM8）**：新表只用通用列类型（BIGINT / VARCHAR / INT / TEXT），不依赖 MySQL 方言。
6. **C4 不得被绕过**：执行阶段仍走统一鉴权入口——先经 `_require_action(..., "visible")` 复核申请人对目标空间/目录的可见性，再由"已批准的审批单"替代 `upload_file` **这一个**动作的判定；证据只在 worker 内构造，不能从 HTTP 请求传入。
7. **执行身份 = 申请人**（决策 11）：worker 以申请人的系统身份构造 `KnowledgeSpaceService`，文件署名与 owner 都归申请人；审批人只作为审计中的"批准人"出现，不作为执行 actor（审批人来源含 `direct_user` / `department_admin` / `tenant_admin`，他们在该空间不一定有 `upload_file`）。

---

## 3. 方案对比与选定

### 决策 1：审批粒度 —— 每批次一单（选定）vs 审批"上传资格" vs 一次性上传窗口

- **备选**：
  - A. **每批次一单**：申请时选文件 → 暂存 → 通过后自动入库。优点：语义严格"必须经过审批"，审批人能看到具体文件；缺点：需要暂存与执行编排。
  - B. **审批"上传资格"**：通过后给申请人写一条 `upload_file` 授权，之后再自己上传。缺点：一次审批 = 长期提权，与需求相反。
  - C. **一次性上传窗口**：通过后发一个带次数/过期的小授权。缺点：用户要传两次；审批人看不到具体文件。
- **选定**：A
- **原因**：客户口径是"查看者上传必须经过审批"，被审批对象应是**文件**而不是**人**；A 也是旧部门上传审批当年的产品形态。
- **何时该重新考虑**：若客户改为"审批一次后允许自由上传"，切 B/C 可省掉暂存与执行编排。

### 决策 2：开关放在审批场景上（选定）vs 空间字段 vs 租户配置

- **备选**：
  - A. **审批场景即开关**：`approval_scenario.enabled` + 至少一条启用路由；按空间类型/角色分流用 `match_config`。
  - B. `knowledge` 表加 `upload_approval_enabled` + 设置页开关（需迁移 + UI）。
  - C. `initdb_config` 租户级开关（缓存 100s，且与审批配置两处口径）。
- **选定**：A
- **原因**：审批中心本来就有"场景未启用 = 不可申请"的完整语义；再加一个开关会产生两个真相。`approval_gate._match_first_route` 支持任意 `payload_snapshot` 字段，未来要按空间维度细化时不必改表。
- **配套**：
  - 本场景声明 `mandatory_approval=True` → 管理端不渲染"免审分支"（`useApprovalController.ts:126`），接口层 `_assert_route_type_allowed` 拒绝（18119），网关 `approval_gate.py:104` 把库里已存在的 pass 行降级为 `route_missing` 异常。**因此本场景不存在 pass 决策**，提交流程不需要"免审直传"分支。
  - `space_type` 分支条件取值 **`public` / `department`**：payload 由 `spaceKind` 映射（`department` → `department`，其余 → `public`）。`team` 本期不产生——管理员若选它，该分支永不命中（落 `route_missing`），需在管理端文案注明。
  - `approver_source_types` 追加 `tenant_admin`：seed 仍只用 owner∪manager，只是让管理员日后可配置兜底。
- **何时该重新考虑**：出现"同一租户内部分空间需要、部分不需要"的真实诉求时再加 B；若客户改为允许免审，才把 `mandatory_approval` 改回 `False`。

### 决策 3：暂存载体 —— MinIO staging + 独立暂存表（选定）vs 直接登记待审 `knowledgefile` vs 本地临时文件

- **备选**：
  - A. **MinIO staging + 独立暂存表**：审批前只写对象与清单，不碰 `knowledgefile`。
  - B. 先登记 `knowledgefile`（新状态"待审批"）+ 解析不入队。缺点：污染列表/检索/计数/统计的全部查询。
  - C. 本地临时文件 / 复用 `PreparedUpload.local_path`。缺点：违反 C8。
- **选定**：A
- **原因**：`knowledgefile.status` 1–7 各有语义，加"待审批"会打穿列表、检索、配额统计与相似去重；A 同时满足 C8 与 AC-21。
- **何时该重新考虑**：若审批流程缩短到秒级同步，可回到 B。

### 决策 4：执行阶段复用既有上传管线（选定）vs 直接写库

- **备选**：
  - A. **复用 `add_file` / `upload_folder_items` + `SpaceUploadApplication`**：以"已批准证据"替换 `upload_file` 判定，其余（后缀/大小、重复文件、配额、注册、blob、FGA、解析派发、审计）全部走既有路径。
  - B. 在 handler 里自己 insert `knowledgefile` + 建 mapping + 派发解析。
- **选定**：A
- **原因**：`SpaceUploadApplication.acreate_file`（`space_upload.py:338`）已经把"注册→写对象→建权限记录→派发"的顺序和失败回滚做完了；B 会复制一套极易漂移的逻辑。旧系统 `approval/application/legacy_upload.py` 是现成先例：替换 `service.upload_application_factory` 为 `_ApprovedUpload` 子类（覆盖 `_new_upload_file` 改署名、覆盖 `_check_identity` 插入复核 guard），再用 `service._upload_accounting_user` 把配额记到申请人。
- **何时该重新考虑**：若 `upload_folder_items` 的建树逻辑无法在无 HTTP 上下文下调用，先抽一个不依赖 request 的入口，而不是分叉第二套实现。

### 决策 5：已批准证据 = 新增仅关键字参数（选定）vs 改造 `skip_approval` vs 并行分支

- **备选**：
  - A. `add_file` / `upload_folder_items` 新增仅关键字参数 `_approved_upload: ApprovedUploadEvidence | None`；有证据时把入口处的 `_require_action(..., "upload_file")`（`knowledge_space_service.py:4079` / `4370`）替换为 `visible` + `evidence.verify()`；`SpaceUploadApplication` 子类 `_ApprovedSpaceUpload` 以同样方式替换 `_admit_destination` 里的 `upload_file`。
  - B. 把 `skip_approval` 改名为证据参数。
  - C. 在上传入口里新写 `if approved: ... else: ...` 两条路径。
- **选定**：A
- **原因**：`skip_approval` **不是**死代码——函数体不读它，但旧系统 `legacy_upload.py:158` 仍传 `skip_approval=True`，改名会破坏 AC-27。A 不动旧参数；证据对象只能在 worker 内由暂存行 + 审批实例构造，HTTP 层无法传入（参数以下划线开头且不出现在任何 endpoint schema 中）。C 会让后续上传改动要同步两处。
- **何时该重新考虑**：旧系统彻底下线时，可一并删除 `skip_approval`。

### 决策 6：错误码不新增（选定）vs 新增"需要审批"码

- **选定**：
  - 场景未启用 → **18040**。注意网关在场景未启用时抛的是 `ApprovalScenarioDisabledError`（18106，`approval_gate.py:99`），提交应用层**必须在调网关前**自查场景状态并直接返回 18040，或捕获 18106 转为 18040。
  - 提交成功 → 200 + 申请信息；配置不可用由审批中心异常机制表达（`approver_empty` / `route_missing`）。
  - 提交期校验失败（格式、大小、数量、配额，AC-35）→ 复用普通上传的既有错误码。
  - 在途申请数超限（AC-36）→ 复用审批中心"重复/超限申请"既有码（实现时在 `common/errcode/approval.py` 选取；若无合适码再按 C5 新增，届时回写本节）。
- **原因**：提交成功不是错误；少一个错误码 = 少一份三语文案与 C5 登记负担。
- **何时该重新考虑**：若产品要求"审批不可用"与"无权限"在 UI 上给出不同引导。

### 决策 7：审批配置不可用时"已提交但异常"，不清暂存（选定）vs 直接失败清理

- **选定**：网关返回 exception 时，申请以异常实例存在，保留暂存，申请人显示「已提交、等待处理」；管理员补齐审批人后继续，或从异常入口取消（`approval_exception_service.cancel_exception_api` 会回调 handler `on_cancelled`，由其清暂存）。
- **注意**：异常状态的实例**申请人不能撤回**（`approval_center_service.py:461` 只接受 `PENDING`，否则 18118），spec AC-12 / AC-26 已据此写明。
- **何时该重新考虑**：若异常单长期无人处理导致存储积压（AC-26 治理指标持续上涨）。

### 决策 8：目录批次 —— 审批通过后才建树（选定）vs 申请时建空目录

- **选定**：申请只记录相对路径清单；通过后调用 `upload_folder_items`（带证据）按 `relative_path` 重建目录树并入库。
- **原因**：`provider-folder-uploads/prepare` 和 `upload_folder_items` 都会**真的建目录**；审批中建空目录会对其它成员可见，且拒绝路径要变成"删树"。

### 决策 9：独立的申请接口（选定）vs 在现有上传链路里分流

- **备选**：
  - A. **新增独立的上传申请接口**（三段式，见 §6.1）：创建草稿 → 逐文件把字节写入暂存 → 提交。现有上传接口一行不改。
  - B. 在 `SpaceUploadApplication._admit_destination` 权限失败时分流到审批。
- **选定**：A
- **原因**（B 的三个硬伤，均已对照代码核实）：
  1. **原生上传到不了 `_admit_destination`**：`add_file`（`knowledge_space_service.py:4079`）、`upload_folder_items`（4370）、`import_web_link`（3796）在调用上传应用**之前**各自先查 `upload_file`，查看者在这里就拿到 18040。
  2. **服务端没有"批次"**：WeKnora 上传每个文件是一个独立 HTTP 请求（目录上传 = `prepare` + 逐文件请求），`_admit_destination` 也是每文件调用一次 → 在这里分流等于**一个文件一张审批单**，违背决策 1。
  3. **`_admit_destination` 被多个入口共享**：开放 API（`open_endpoints/api/endpoints/filelib.py:152`）、MCP（`open_mcp/application.py:84`）、频道（`channel_service.py:2795`）、`legacy_files.py:25` 都经过它；在这里分流会让这些入口的查看者调用悄悄变成审批单，违背 AC-37。
- **三段式的理由**：目录批次最多 1000 个文件（`MAX_FOLDER_UPLOAD_FILES`），单个 multipart 请求承载整批不现实；逐文件写入与现有 WeKnora 逐文件上传的前端编排一致，且每个文件可单独重试。批次键由**客户端生成**，同一批次的重试复用同一键（AC-06）。
- **何时该重新考虑**：若以后要让开放 API 也支持申请上传，在开放 API 层显式接入本申请接口，而不是改共享的 `_admit_destination`。

### 决策 10：先暂存、后建审批单（选定）vs 先建单、后暂存

- **备选**：
  - A. 草稿阶段写完全部暂存对象与暂存行（`status=draft`）→ 提交时校验清单完整 → 调网关建单 → 回填 `instance_id`、置 `pending` / `exception`。网关失败（含 18106）则行置 `discarded` 并删暂存。
  - B. 先调网关拿 `instance_id`，再写暂存。
- **选定**：A
- **原因**：网关在 flow 决策时**同步**创建实例与首节点待办（`approval_gate.py:216-254`）；B 会让审批人可能在字节写完前就点同意（outbox 读不到对象），暂存失败还会留下没有文件的孤儿单。因此暂存对象路径以**批次 id** 而非 `instance_id` 为前缀。
- **何时该重新考虑**：无。

### 决策 11：执行身份与文件归属 = 申请人（选定，2026-11-30 用户确认）vs 审批人 vs 空间负责人

- **备选**：
  - A. **申请人**：worker 以申请人系统身份执行（`ApprovalService._build_system_login_user` 构造），文件行 `user_id` = 申请人 → `knowledge_space_service.py:835` 以其为 `owner_user_id` → `authorize_created`（`knowledge_permission_service.py:1255`）给申请人写该文件的 owner 授权。
  - B. 最终审批人（旧系统做法：`legacy_upload.py` 以审批人为 executor 并复核其 `upload_file`）。
  - C. 空间负责人。
- **选定**：A
- **原因**：与普通上传一致（谁传的文件归谁，申请人能管理自己这批文件）；B 在本场景不成立——审批人来源可能是 `direct_user` / `department_admin` / `tenant_admin`，他们在该空间未必有 `upload_file`，而且或签/多节点下"最终审批人"是谁取决于操作顺序。申请人获得的 owner 授权只作用于本批次入库的文件，不涉及空间、目录或其它文件（spec AC-23）。
- **何时该重新考虑**：若客户要求"查看者传的文件不能被其本人改删"，改为 C，并把署名另存审计。

### 决策 12：批次失败按清单续传（选定）vs 整批原子回滚

- **备选**：
  - A. **续传**：暂存行 manifest 逐项记录入库结果（`file_id` / `state`）；任一文件失败则本次执行失败（outbox FAILED + `execute_failed` 异常），已入库的保留；重试只处理 `state != done` 的项。
  - B. 整批原子：失败时回滚已入库文件。
- **选定**：A
- **原因**：`SpaceUploadApplication` 是逐文件提交（`acreate_file` 内每文件 `session.commit()`，`space_upload.py:266`），且入库后立即派发解析；B 需要跨文件的补偿删除（含 FGA 与解析任务撤销），复杂度与风险都远大于续传。spec AC-18 / AC-19 已改为续传口径。
- **重复文件**：执行期遇到同名/同内容文件，走 `add_file` 既有 `stage_prepared_duplicate` 口径（`knowledge_space_service.py:4251`，登记为重复文件、可覆盖），该项记为 `done`，不使整批失败（spec AC-33）。
- **何时该重新考虑**：若客户要求"批次要么全进、要么全不进"。

---

## 4. 系统现状（接手必读）

### 4.1 现状：今天上传怎么走

```
原生（native）
  前端先把文件传到临时存储 → 拿到 file_path
  POST /api/v1/knowledge/space/{id}/files            → add_file(file_path[])
  POST /api/v1/knowledge/space/{id}/folders/upload   → upload_folder_items(items[])
  POST /api/v1/knowledge/space/{id}/...web-link      → import_web_link
        │  ← 每个入口先 _require_action(target, "upload_file")   (4079 / 4370 / 3796)
        ▼
  SpaceUploadApplication.acreate_file / acreate_web_link
        │  ← _admit_destination 再查一次 upload_file              (space_upload.py:284)
        ▼
  注册 KnowledgeFile → 写 MinIO → authorize_created（owner = 文件行 user_id）→ 派发解析

WeKnora（provider）
  POST .../provider-folder-uploads/prepare   （目录：先建 DIR + mapping）
  POST .../provider-uploads/{key}            （每个文件一个请求，请求流直接转发上游）
        │  ← upload_admission（能力/租户/端口校验，不查动作权限）
        ▼
  SpaceUploadApplication.acreate_provider_file
        │  ← _admit_destination 查 upload_file
        ▼
  forward_provider_stream → port.send
```

- **权限校验有多处，不是单点**：原生三个入口各有一次入口校验 + 上传应用内一次；WeKnora 只在上传应用内一次。本特性**一处都不改**（决策 9），只在执行阶段经证据替换。
- `SpaceUploadApplication` 的注入点：`knowledge/api/dependencies.py:162`，另有开放 API / MCP / 频道 / `legacy_files` 各自注入（共享同一个 `_admit_destination`）。
- 前端入口判定：`useKnowledgeFilePermissions.ts:76` 直接看 `upload_file`。
- 权限推导：`model_policy.py:16` 的 `STANDARD_MODEL_DEFINITIONS` + action level 决定 viewer 不含 `upload_file`（现场库 `permission_action.upload_file.level = 2`）。
- `capabilities`（`knowledge_space.py:452`）：原生分支只返回 preview/download/bbox/listing，**没有** `upload` 字段；provider 分支 `upload` / `folder_upload` 由 `upload_admission` 决定。

### 4.2 目标数据流

**申请（新接口，决策 9 / 10）**

```
1. POST /upload-requests  {batch_key, parent_id, items:[{index,name,size,sha256,relative_path}]}
     ├─ _require_action(target, "visible")；有 upload_file → 409，引导走直传（AC-07）
     ├─ 场景未启用 / 无启用路由 → 18040（AC-13；不调网关，避免 18106）
     ├─ 校验格式、单文件大小、文件数、目录层级、用户+租户配额预检（AC-35）
     ├─ 在途申请数上限（AC-36）
     └─ 按 (tenant, applicant, batch_key) 幂等：已有行直接返回（AC-06）
        → 建暂存行 status=draft，返回 {request_id, missing_items}
2. PUT  /upload-requests/{request_id}/items/{index}   （请求流写入暂存对象，校验 size/sha256）
3. POST /upload-requests/{request_id}/submit
     ├─ 校验 manifest 全部 staged
     ├─ ApprovalGate.request_or_pass(business_key="upload:{request_id}", payload=§4.3)
     │     ├─ flow      → 行置 pending，回填 instance_id；补发首节点站内信（坑 #6）
     │     └─ exception → 行置 exception，回填 instance_id（决策 7）
     └─ 返回 {request_id, instance_id, status, file_count}
未提交的 draft：create_time 超过 TTL（默认 24h）由定时任务删除暂存与行（AC-34）
```

**审批**：`ApprovalCenterService.decide_task` → 最后节点通过 → `instance=APPROVED` + `approval_outbox(PENDING)` → Celery `execute_approval_outbox` → `handler.on_approved()`。

- **默认审批人**：该空间有效的 `knowledge_space_owner` ∪ `knowledge_space_manager` 直连用户，单节点 OR 或签；由 seed 写入，管理员可在管理后台改。
- **可配置面（管理后台，无需改代码）**：分支（条件 `applicant_role` / `space_type`）、流程、节点（`or` / `and`）、审批人来源。**不可配置**：谁能发起申请（由权限模型决定）、通过后执行什么（handler 固定）、暂存策略、免审（必审场景）。
- **通知归属**：网关只建 task 不发首节点站内信（skill §8），"提交 → 审批人"由提交应用在网关返回 flow 后补发；"通过/拒绝 → 申请人""撤回/取消 → 审批人"由审批中心既有逻辑发出。

**执行**（handler → `upload_approval_execution`）

```
on_approved(instance_id, payload)
  1. 按 instance_id 锁暂存行；校验 instance=APPROVED、行状态 ∈ {pending, failed}；CAS 置 executing
  2. 以申请人系统身份构造 KnowledgeSpaceService（决策 11），恢复 tenant ContextVar
  3. 复核：申请人 active 且对目标空间/目录 visible；空间/目录仍存在；provider generation 未变
  4. 构造 ApprovedUploadEvidence(row, instance)；注入 _ApprovedSpaceUpload
  5. 对 manifest 中 state != done 的项：
       native   单文件 → add_file(..., _approved_upload=evidence)
                目录   → upload_folder_items(..., _approved_upload=evidence)
       provider        → 重建 upload_admission 端口，acreate_provider_file(chunks=暂存字节)
     每项完成即写回 manifest.state=done + file_id（续传，决策 12）
  6. 全部 done：行置 executed，删暂存对象，通知申请人
     有失败：行置 failed + error_summary，保留未完成项暂存，raise
             → outbox=FAILED + execute_failed 异常；重试从第 5 步续传
```

### 4.3 关键数据结构

**审批单 payload（`payload_snapshot`，同时用于路由条件匹配）**

| 字段 | 说明 |
|---|---|
| `request_id` | 暂存行 id |
| `space_id` / `space_name` | 目标空间 |
| `parent_id` / `parent_name` | 目标目录（根为 null / ""） |
| `file_count` / `total_bytes` | 批次规模 |
| `files` | `[{name, size, relative_path}]`（仅展示；执行以暂存行 manifest 为准，超过 200 项时截断并标注总数） |
| `applicant_role` | 由网关身份标签提供，供路由条件分流 |
| `space_type` | 由 `spaceKind` 映射：`department` → `"department"`；其余 → `"public"` |

**新表 `knowledge_upload_approval`**

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | BIGINT PK | 即 `request_id`，也是暂存对象前缀 |
| `tenant_id` / `space_id` | INT | 多租户隔离（C3） |
| `parent_id` | INT NULL | 目标目录，NULL = 根 |
| `applicant_user_id` / `applicant_user_name` | INT / VARCHAR | 执行身份与署名（决策 11） |
| `batch_key` | VARCHAR(64) | 客户端生成；唯一 `(tenant_id, applicant_user_id, batch_key)` |
| `instance_id` | BIGINT NULL UNIQUE | 提交后回填 |
| `status` | VARCHAR(24) | draft / pending / exception / executing / executed / failed / rejected / withdrawn / cancelled / discarded |
| `file_count` / `total_bytes` | INT / BIGINT | 列表与治理展示 |
| `file_manifest` | TEXT(JSON) | `[{index,name,size,sha256,relative_path,staged_object,state,file_id}]`，`state` ∈ declared / staged / done |
| `error_summary` | TEXT NULL | 执行失败摘要 |
| `create_time` / `update_time` | DATETIME | 积压时长、草稿 TTL |

索引：`unique(tenant_id, applicant_user_id, batch_key)`、`unique(instance_id)`、`(tenant_id, space_id, status)`、`(tenant_id, status, create_time)`（治理与草稿清理）、`(tenant_id, applicant_user_id, status)`（在途上限）。

**暂存对象布局**（同一 bucket，避免新桶与策略）

```
approval-staging/{tenant_id}/{request_id}/{index}-{sha256[:8]}-{sanitized_name}
```

### 4.4 关键模块职责

| 模块 / 文件（新增或改动） | 职责 | 不做什么 |
|---|---|---|
| `knowledge/api/endpoints/knowledge_upload_request.py`（新） | 三段式申请接口 + 我的申请明细 + 管理端积压列表 | 不复制权限判定 |
| `knowledge/application/upload_approval_submit.py`（新） | 草稿/写入/提交编排、提交期校验、幂等、在途上限、调网关、补发首节点通知 | 不执行入库 |
| `knowledge/application/upload_approval_staging.py`（新） | 暂存对象写/读/删、草稿 TTL 清理、治理统计 | 不判断业务权限 |
| `knowledge/application/upload_approval_execution.py`（新） | §4.2 执行六步、续传、`_ApprovedSpaceUpload` 子类、`ApprovedUploadEvidence` | 不实现上传后段 |
| `approval/domain/services/knowledge_space_upload_scenario_handler.py`（新） | handler 方法：标题/详情/审批人/通过执行/拒绝·撤回·取消清理 | 不做提交编排 |
| `knowledge_space_service.py` `add_file` / `upload_folder_items` | 新增 `_approved_upload` 仅关键字参数（决策 5） | 不动 `skip_approval`；不做审批状态机 |
| `approval_registry.py` / `approval_seed_service.py` / `approval_runtime_handler_factory.py` | 场景注册与每租户 seed | 不改审批引擎 |
| `knowledge_space.py` `get_capabilities` | 两个分支都增加 `upload_approval` | 不改既有字段 |
| `SpaceUploadApplication._admit_destination` | **不改**（决策 9） | — |

---

## 5. 已知坑 / 反直觉事实

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 1 | WeKnora 上传是**请求流转发**（`forward_provider_stream`），不是"先存后发" | 审批通过后无字节可重放 | 审批前落暂存（决策 3） |
| 2 | 审批 outbox 在 Celery 进程执行，API 进程的本地临时文件不可见（C8） | 本地调试能过、真实部署必失败 | 暂存只放对象存储 |
| 3 | `visible` 是 OpenFGA **基础关系**，不出现在 `my-permissions` 的 actions 里 | 前端用 `actions.includes("visible")` 判断"可申请"，入口永远不显示 | 前端用 capabilities 的 `upload_approval` |
| 4 | `add_file(skip_approval=)` 函数体不读，但 `legacy_upload.py:158` **仍在传** | 当死代码改名，旧部门上传审批直接报 TypeError | 决策 5：新增独立参数，不动旧参数 |
| 5 | `approval_instance` 去重键含 `business_key`：同一 applicant 同一 key 只会有一单 | 若用 `space_id` 当 key，一个空间只能有一单在途 | `upload:{request_id}` |
| 6 | 网关**不发**首节点站内信，每个场景自己发（skill §8） | 审批人收不到待办，且无任何报错 | 提交应用在 flow 后补发 |
| 7 | `resolve_approvers` 必须显式转调 `resolve_approvers_from_sources` | 返回 `[]`，表现为"没配审批人" | 照 `knowledge_space_subscribe_scenario_handler.py:68` |
| 8 | `execute_failed` 状态下再次申请会被拒（18120） | 用户以为能"重新申请一次" | 前端引导去处理异常单 |
| 9 | `provider-folder-uploads/prepare` 与 `upload_folder_items` 会**真的建目录** | 申请时调用会留下可见空目录 | 决策 8：通过后才建树 |
| 10 | 撤回只有 `PENDING` 合法（`approval_center_service.py:461`，18118）；**异常状态的单也撤不回** | 申请人在异常单上点撤回报错 | 前端按状态隐藏撤回；异常单只能管理员取消 |
| 11 | `knowledgefile.status` 没有"待审批"值，1–7 各有语义 | 随手加状态会打穿检索与统计 | 决策 3：不进文件表 |
| 12 | 平台 `space_type` 下拉 `public`/`department`/`team`、后端 `auth_type`、前端 `spaceKind` **三套口径互不相同** | 分支永不命中，落 `route_missing` | 决策 2 配套映射 |
| 13 | 节点来源下拉**按 preset 的 `approver_source_types` 收窄** | preset 没写的来源界面上选不到 | T006：preset 含 `tenant_admin` |
| 14 | `applicant_role` 固定可选值没有 `regular_user` | 想配"仅普通用户走审批"时选不出来 | 本特性不需要：catch-all 分支等价 |
| 15 | 原生上传入口在调用上传应用**之前**就各自查 `upload_file`（4079 / 4370 / 3796） | 以为改 `_admit_destination` 就能分流，查看者实际在入口就 18040 | 决策 9 |
| 16 | `_admit_destination` 被开放 API / MCP / 频道 / `legacy_files` 共享 | 在这里分流会改变这些入口的行为 | 决策 9；AC-37 回归 |
| 17 | 网关 flow 决策**同步**建实例与待办 | 先建单后暂存，审批人可能在字节写完前同意 | 决策 10 |
| 18 | 场景未启用时网关抛 **18106** 而不是 18040 | 申请人看到审批中心错误码，违背 AC-13 / AC-28 | 提交前自查场景状态 |
| 19 | 文件 owner 取自文件行 `user_id`（`knowledge_space_service.py:835`），`authorize_created` 会给他写 owner 授权 | 以审批人执行时文件归审批人；以申请人执行时申请人可管理这批文件 | 决策 11（选申请人） |
| 20 | `acreate_file` 逐文件 commit 并立即派发解析 | 想做整批回滚需要撤销 FGA 与解析任务 | 决策 12：续传 |
| 21 | 原生 `capabilities` 分支**没有** `upload` 字段 | 只改 provider 分支，原生空间入口永不显示 | T019 两分支都加 |

---

## 6. 对外契约与依赖

### 6.1 我提供给别人的（Outgoing）

| 契约 | 形式 | 谁在用 |
|---|---|---|
| `POST /api/v1/knowledge/space/{id}/upload-requests` 创建草稿（幂等） | HTTP 新增 | client 空间详情页 |
| `PUT /api/v1/knowledge/space/{id}/upload-requests/{request_id}/items/{index}` 写入单个文件 | HTTP 新增（请求流） | client |
| `POST /api/v1/knowledge/space/{id}/upload-requests/{request_id}/submit` 提交 | HTTP 新增 | client |
| `GET /api/v1/knowledge/upload-requests/{request_id}` 申请明细（仅申请人 / 审批人 / 管理员） | HTTP 新增 | client「我的申请」/ 审批详情 |
| `GET /api/v1/knowledge/upload-requests/admin/backlog` 积压列表 | HTTP 新增（租户管理员） | platform 审批管理页 |
| `capabilities` 两分支增加 `upload_approval: supported \| unsupported` | HTTP 响应字段（向后兼容） | client 决定是否展示「申请上传」 |
| 场景码 `knowledge_space_upload_request` | 审批中心配置面 | 平台管理后台 |
| handler 协议（`validate` / `build_title` / `build_detail` / `resolve_approvers` / `on_approved` / `on_rejected` / `on_withdrawn` / `on_cancelled`） | 内部 Python 鸭子类型 | 审批引擎 |

现有上传接口（`/files`、`/folders/upload`、`/provider-uploads/*`、开放 API、MCP、频道）**响应结构与行为均不变**。

### 6.2 我依赖别人的（Incoming）

| 依赖 | 形式 | 风险点 |
|---|---|---|
| `ApprovalGate.request_or_pass` 的 decision 语义（flow / exception；本场景无 pass） | 内部 API | 审批中心改分流时需回归本场景 |
| `resolve_resource_permission_role_users`（owner/manager 直连用户） | 内部 API | F048 roster 语义变化会影响审批人集合 |
| `add_file` / `upload_folder_items` / `SpaceUploadApplication` 的注册/blob/FGA/派发顺序 | 内部 API | 上传实现重构会破坏执行阶段 |
| `ApprovalService._build_system_login_user` | 内部 API | 执行身份构造 |
| WeKnora `port.send` 的 `identity/chunks` 契约 | provider 端口 | 上游收据语义变化影响重放 |
| `approval_outbox` 必须由默认 `celery` 队列消费 | 部署 | 缺 worker → 审批通过永不执行 |
| 草稿清理定时任务（Celery Beat） | 部署 | 缺 Beat → 草稿暂存只增不减 |

**无新增系统二进制 / 第三方服务**。

---

## 7. 测试与可观测

- **单元**：提交应用（未启用→18040 且不调网关、已有上传权→拒绝、校验失败不建行、幂等、在途上限、flow / exception 两种回填）；暂存（写入校验 size/sha256、删除幂等、草稿 TTL）；handler；`_approved_upload` 证据（不匹配拒绝、仍复核 visible、署名与 owner 归申请人）；执行（成功、三类失败、续传不重复入库、重复文件记 done）。
- **集成**：SQLite + 假 provider/AI 组件，native 单文件、native 目录、provider 各一条"申请 → 通过 → 入库"；拒绝/撤回/异常取消清理。
- **回归**：现有上传接口、开放 API、MCP 对查看者仍 18040（AC-37）；旧部门上传审批（AC-27）。
- **执行健康度**：`approval_outbox(pending/failed)` 与 `approval_exception(execute_failed)` 数量；failed 必须能在异常列表定位到具体批次。
- **积压治理（AC-26）**：管理端读取 `knowledge_upload_approval` 中 `status ∈ {pending, exception, failed}` 的分页列表（等待时长、`total_bytes`、申请人、空间），显式取消复用审批中心取消/异常取消。草稿数量与占用单独统计。
- **审计**：提交 / 通过 / 拒绝 / 撤回 / 执行成功 / 执行失败六类；不含文件正文。
- **手动验证路径**
  1. 查看者：`http://localhost:4001/workspace/knowledge/space/{space_id}` → 「申请上传」→ 选文件 → 提示已提交；列表里**不应**出现该文件。
  2. 审批人：`http://localhost:4001/workspace/settings` →「我的审批」→ 打开该申请（空间、目录、文件清单）→ 同意。
  3. 申请人：回到空间页 → 文件出现、可检索，且申请人可重命名/删除这批文件、但仍看不到「上传文件」。
  4. 异常路径：管理后台清空该场景审批人 → 再提交 → `approver_empty` 异常在管理端可见，**不得**静默通过；申请人侧无撤回按钮。
  5. 拒绝路径：审批人拒绝 → 文件不出现，暂存对象被清理。

---

## 8. 后续改进 / 不打算做的事

- **已提交申请的暂存自动过期**：本期不做（AC-26）；若积压指标持续上升，再引入 TTL + 自动取消（需通知申请人）。
- **审批前预览**：不做。
- **空间级开关**：见决策 2。
- **审批中"再加一个文件"**：不做，每次提交是独立批次。
- **开放 API / MCP 申请上传**：不做（AC-37）；需要时在其接口层显式接入本申请接口。
- **迁移旧 `approval_request` 存量**：不做。

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-11-30 | 初版 | Spec 确认后编写 |
| 2026-11-30 | 决策 2 增配套（必审、space_type 口径、tenant_admin 可配）；坑 #12–#14 | 用户确认"流程在审批场景里配置" |
| 2026-11-30 | 对照代码复审：改用独立三段式申请接口（决策 9）、先暂存后建单（决策 10）、执行身份与文件归属=申请人（决策 11）、续传（决策 12）；决策 5 改为新增 `_approved_upload` 参数（`skip_approval` 仍被旧系统使用）；决策 6 补 18106→18040；决策 7 补异常单不可撤回；§4.1 改正"唯一权限收口"；坑 #4 改正、新增 #15–#21 | 方案评审发现拦截点不可达、服务端无批次、共享入口、建单竞态、owner 归属与 AC-23 冲突 |
