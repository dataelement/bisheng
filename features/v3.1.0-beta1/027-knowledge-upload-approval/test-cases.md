# 知识空间查看者申请上传（上传审批）测试用例（测试工程师参考）

设计确认后、任务拆解前，从本模板生成用例。交付前对照模板检查主表列名和顺序，确认每条用例有八个单元格，再核对用例与 AC 的映射。

## 依据与范围

- 已确认规格：[spec.md](./spec.md)，2026-11-30（AC-01 … AC-37；复审修订 AC-07/12/18/19/23/26，新增 AC-33 … AC-37，待用户确认）。
- 设计复查：[design.md](./design.md) 2026-11-30 复审修订：申请改走独立三段式接口（决策 9）、先暂存后建单（决策 10）、执行身份与文件归属=申请人（决策 11）、失败续传（决策 12）；受影响用例：TC-UPA-007/010/011/018，新增 TC-UPA-023 … 028。
- 目标版本与构建：v3.1.0-beta1 / **待实现**（分支 `feat/3.1.0-beta1/027-knowledge-upload-approval`）。
- 其他依据：无提测说明；审批中心既有用例见 `src/backend/test/approval/`。
- 代码核对：ref `main`（2026-11-30）；已核实 `permission_action.upload_file.level=2`、`viewer.derived_level=1`、原生上传入口各自先查 `upload_file`（`knowledge_space_service.py:4079 / 4370 / 3796`）、`space_upload.py:284 _admit_destination` 被多个入口共享、`provider_upload_quota.py:111` 为流转发、文件 owner 取自文件行 `user_id`（`knowledge_space_service.py:835`）。未实现项按「规格推导，待实现」标注。
- 覆盖范围：主链路（申请→审批→自动入库）、角色边界（viewer / 直传用户）、两种空间（本地 / WeKnora）、异常与恢复（审批人缺失、执行失败、目录消失）、幂等与清理、积压治理。**不覆盖**：审批中心自身的多节点/会签流转（属 F025 既有用例）；旧部门上传审批系统仅做一次回归（TC-UPA-020）。

## 环境、账号与测试数据

| 代号 | 角色或数据 | 准备方法 | 确认方式或待确认项 |
| --- | --- | --- | --- |
| S1 | 本地（native）知识空间「测试-本地」 | 由空间所有者创建；成员里放入 A-Viewer（无任何动作权限，仅 visible） | 空间详情可见；A-Viewer 的 `my-permissions` 不含 `upload_file` |
| S2 | WeKnora 外部知识空间「测试-WeKnora」 | 已有 provider 绑定且 state=ready，成员同上 | `capabilities` 返回 `provider_key=weknora`、`upload=supported` |
| A-Viewer | 普通用户，S1/S2 的查看者 | 通过「空间设置 → 成员权限」授予 viewer 模型（只读） | 该用户能看到空间与文件列表，但**看不到**原生「上传文件」 |
| A-Editor | 拥有 `upload_file` 的成员（editor 及以上） | 授予 editor | 能看到「上传文件」并能直传成功 |
| M-Owner | S1/S2 的空间所有者 | 创建者即 owner | 审批中心「我的审批」有待办 |
| ADM | 租户管理员 / 平台超管 | 既有账号 | 可进入平台管理后台审批配置与异常列表 |
| CFG-SCEN | 「知识空间上传审批」场景已启用 | 平台管理后台 → 审批 → 场景，确认 `enabled` 且有一条启用路由、单据节点审批人来源为 owner+manager | 管理后台可见场景与路由；审批人解析非空 |
| CFG-OFF | 同场景被禁用 | 关闭该场景的 `enabled` | 场景列表显示未启用 |
| CFG-EMPTY | 场景启用但节点审批人来源被清空 | 编辑节点，移除全部审批人来源与指定人 | 场景启用、节点无审批人 |
| F-DOC | 1 个 ~50KB 的 .docx | 本地准备 | — |
| F-SET | 3 个文件（.md/.txt/.png）合计 < 10MB | 本地准备 | — |
| F-DIR | 目录树 `demo/a/x.md`、`demo/a/y.txt`、`demo/b/z.md` | 本地准备 | 目录上传一次可选整棵树 |
| F-BIG | 单个超过租户剩余配额的 .docx | 把租户/用户配额调到小于该文件 | 配额校验会失败 |
| T-STG | 暂存检查方法 | 查看 MinIO 前缀 `approval-staging/{tenant_id}/{instance_id}/` | 待研发确认：本地 MinIO 控制台地址与桶名 |

## 具体测试用例

| ID | 功能点 | 优先级 | 前置条件 | 步骤 | 预期结果 | 测试结果 | 结果说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| TC-UPA-001 | 查看者看到「申请上传」，直传用户不受影响 | P0 | S1；A-Viewer、A-Editor；CFG-SCEN | 1. A-Viewer 打开 S1。<br>2. A-Editor 打开 S1。 | 1. A-Viewer 头部/工具栏显示「申请上传」，无「上传文件」。<br>2. A-Editor 显示「上传文件」且不显示「申请上传」。 | 待执行 | — |
| TC-UPA-002 | 提交后不产生知识文件 | P0 | S1；A-Viewer；CFG-SCEN；F-SET | 1. A-Viewer 选 F-SET 三个文件提交。<br>2. 刷新文件列表。<br>3. 在空间内搜索其中一个文件名。 | 1. 提示「已提交，等待审批」。<br>2. 列表仍只有原有文件，无新增、无占位行。<br>3. 无搜索结果；`knowledgefile` 无新行。 | 待执行 | — |
| TC-UPA-003 | 审批详情完整 | P0 | 已由 TC-UPA-002 产生一单 | 1. M-Owner 打开「我的审批」该待办。 | 显示空间名、目标目录（根显示为根）、文件数量 3、总大小、以及 3 个文件的名称与大小。 | 待执行 | — |
| TC-UPA-004 | 通过后自动入库（本地空间） | P0 | S1；承接 TC-UPA-002 | 1. M-Owner 同意。<br>2. 等待执行完成，刷新 A-Viewer 的文件列表。<br>3. 用文件内容关键词搜索。<br>4. 查 A-Viewer 站内信。 | 1. 审批状态变为通过。<br>2. 三个文件出现在列表且可打开。<br>3. 可检索到，解析状态最终为成功。<br>4. 申请人先收到「通过」，再收到「已入库」通知，点开可见本批文件。 | 待执行 | 解析耗时取决于文件类型，允许等待 |
| TC-UPA-005 | 通过后自动入库（WeKnora 空间） | P0 | S2；A-Viewer；CFG-SCEN；F-DOC | 1. 在 S2 提交 F-DOC。<br>2. M-Owner 同意。<br>3. 在空间列表与 WeKnora 侧分别查看。 | 1. 提交成功且 WeKnora 侧此时**没有**该文件。<br>2. 通过后两处都出现该文件并可解析。<br>3. 过程中无上游 4xx/5xx 报错。 | 待执行 | — |
| TC-UPA-006 | 拒绝不落库且清理暂存 | P0 | S2；承接 TC-UPA-005 前的新单 | 1. M-Owner 拒绝并填原因。<br>2. 查看空间列表与 T-STG。 | 1. 空间与 WeKnora 侧均无该文件。<br>2. 暂存前缀下该批次对象已删除。<br>3. 申请人收到拒绝通知并可见原因。 | 待执行 | — |
| TC-UPA-007 | 撤回仅限待审 | P1 | S1；A-Viewer 已提交一单；另有一张处于审批异常的单（见 TC-UPA-009） | 1. A-Viewer 在「我的申请」撤回待审单。<br>2. 对已通过的单调用撤回接口（Postman/接口工具）。<br>3. 查看异常单的「我的申请」页，并对其调用撤回接口。<br>4. ADM 从异常列表取消该异常单。 | 1. 撤回成功，状态为已撤回，暂存被清理，审批人收到通知。<br>2. 返回 **18118**，状态不变。<br>3. 页面无撤回按钮；接口返回 **18118**。<br>4. 取消成功，暂存被清理。 | 待执行 | — |
| TC-UPA-008 | 场景未启用时仍然无权限 | P0 | S1；A-Viewer；CFG-OFF | 1. A-Viewer 尝试上传（接口直调或前端入口，若入口已隐藏）。 | 返回错误码 **18040**；不创建审批单；不产生暂存对象；不自动通过。 | 待执行 | 前端在未启用时是否隐藏入口：待研发确认 |
| TC-UPA-009 | 审批人为空 → 异常且不静默通过 | P1 | S1；A-Viewer；CFG-EMPTY | 1. A-Viewer 提交 F-DOC。<br>2. 查审批中心异常列表。<br>3. 管理员补齐审批人后处理。 | 1. 申请人看到「已提交、等待处理」，**不是**已通过。<br>2. 异常列表出现 `approver_empty`，可指派审批人。<br>3. 补齐后可正常审批并按通过路径执行。 | 待执行 | — |
| TC-UPA-010 | 重复提交幂等 | P1 | S1；A-Viewer；CFG-SCEN | 1. 选 F-SET 提交，在逐文件写入过程中断网，恢复后继续。<br>2. 提交后重复点击提交（或用同一 batch_key 重复调用三个接口）。 | 1. 恢复后只补传未完成的文件，最终只有一条申请。<br>2. 只有一条审批单；暂存对象不重复；返回值指向同一 `instance_id`。 | 待执行 | batch_key 由前端在同一次选择内生成并复用 |
| TC-UPA-011 | 执行失败后续传 | P1 | S1；A-Viewer；F-SET；把剩余配额调到只够放下前两个文件 | 1. 提交 F-SET。<br>2. M-Owner 同意。<br>3. 查空间列表、审批异常与暂存。<br>4. 调大配额后，ADM 在异常列表重试。 | 1. 执行失败，落 `execute_failed` 异常，**不**报告成功。<br>2. 已入库的文件保留在空间中，未入库的不出现。<br>3. 只有未入库文件的暂存对象保留。<br>4. 重试后只补入剩余文件，已入库的不重复出现；全部入库后申请显示成功，暂存清空。 | 待执行 | 配额造数方式待研发确认 |
| TC-UPA-012 | 目标目录在审批期间被删 | P1 | S1；A-Viewer 提交到子目录 D1 | 1. 提交后由 M-Owner 删除 D1。<br>2. 再同意该申请。 | 执行失败并落异常；文件**不会**被写入根目录或其它目录；暂存保留。 | 待执行 | — |
| TC-UPA-013 | 目录批次通过后按原结构建树 | P0 | S1；A-Viewer；F-DIR | 1. 提交整个 F-DIR 目录。<br>2. M-Owner 同意。<br>3. 展开目录树。 | 出现 `demo/a/`、`demo/b/` 两级结构，文件分别落在对应目录；过程中审批中空间里**不出现**空目录。 | 待执行 | — |
| TC-UPA-014 | 申请人在审批期间失去空间可见性 | P1 | S1；A-Viewer 提交后 | 1. 移除 A-Viewer 的成员资格或撤销可见。<br>2. M-Owner 同意。 | 执行失败并落异常；不产生文件；不出现越权写入。 | 待执行 | — |
| TC-UPA-015 | 通知矩阵 | P2 | S1；A-Viewer；M-Owner | 1. 提交。<br>2. 通过一单、拒绝一单、撤回一单。<br>3. 等待通过的那单执行完成。 | 1. 提交后审批人收到待办通知。<br>2. 通过/拒绝后申请人收到结果通知。<br>3. 撤回后审批人收到通知。<br>4. 执行完成后申请人另收到「已入库」通知（`knowledge_space_upload_ingested`，AC-16），深链打开该申请详情。 | 待执行 | 通知 action_code：`approval_task_pending` / `approval_instance_approved` / `approval_task_rejected` / `knowledge_space_upload_ingested` |
| TC-UPA-016 | 长期未处理保持待审且可治理 | P2 | S1；A-Viewer 提交后不处理 | 1. 放置超过 1 天（或用造数改 `create_time`）。<br>2. 管理员查看积压视图。 | 1. 申请仍为待审，未自动取消、暂存未被删除。<br>2. 管理端可看到该单的等待时长与占用字节。<br>3. 管理员显式取消后暂存被清理。 | 待执行 | 积压视图入口：待研发确认（审批管理页页签） |
| TC-UPA-017 | 审计六类事件 | P2 | 覆盖 TC-UPA-002/004/006/007/011 | 1. 依次执行提交、通过、拒绝、撤回、执行成功、执行失败。<br>2. 查审计日志。 | 六个事件各有审计记录；记录含操作者、对象、结果；**不含文件正文**。 | 待执行 | — |
| TC-UPA-018 | 有上传权用户不经审批 | P1 | S1；A-Editor；CFG-SCEN | 1. A-Editor 直传 F-DOC。<br>2. 用 A-Editor 直接调用申请接口创建草稿。 | 1. 直接上传成功；不产生审批单；不写暂存。<br>2. 被拒绝并提示直接上传；不建草稿、不写暂存。 | 待执行 | — |
| TC-UPA-019 | 三语文案 | P2 | 界面语言分别切 zh-Hans / en / ja | 1. 分别查看入口文案、待审批状态、异常提示、审批场景名。 | 三种语言均无缺失 key、无中英混杂、无原始占位符。 | 待执行 | — |
| TC-UPA-020 | 旧部门上传审批不受影响 | P2 | 存量部门空间环境（如有） | 1. 走旧 `/approval/requests` 流程完成一次上传审批。 | 行为与改造前一致；本特性代码路径未被触发。 | 待执行 | 无存量环境时可标注「不适用」 |
| TC-UPA-021 | 必审场景禁止免审分支 | P1 | ADM；CFG-SCEN | 1. 管理后台「知识空间上传审批」场景新增分支，查看类型下拉。<br>2. 用接口工具直接提交 `route_type=pass` 的分支。<br>3. 手工把某条已存分支改成 pass（模拟旧备份恢复）后再提交一次上传。 | 1. 下拉中**没有**「无需审批」选项。<br>2. 返回错误码 **18119**，分支未创建。<br>3. 该次上传落 `route_missing` 异常（管理端可见），**不会**被直接放行。 | 待执行 | 第 3 步需要库改动权限 |
| TC-UPA-022 | 按空间类型分流的取值口径 | P1 | ADM；S1（普通空间）、SD（部门空间）；CFG-SCEN | 1. 配两条分支：`space_type=department` → 流程 A（审批人为部门管理员），`space_type=public` → 流程 B（审批人为空间负责人）。<br>2. 在 S1 提交一次。<br>3. 在 SD 提交一次。<br>4. 对照管理端分支条件选项。 | 1. 管理端可选值为「公共 / 部门」两项（`team` 若被选中则永不命中）。<br>2. S1 的申请进入流程 B，审批人与预期一致。<br>3. SD 的申请进入流程 A。<br>4. 两次均无 `route_missing`。 | 待执行 | 部门空间构造方式待研发确认 |
| TC-UPA-023 | 入库文件归申请人，但不提权 | P0 | 承接 TC-UPA-004 | 1. A-Viewer 对入库的一个文件做重命名、删除。<br>2. A-Viewer 对空间里其它成员的文件尝试重命名。<br>3. A-Viewer 刷新空间页。 | 1. 本批次文件可重命名、可删除，文件署名为 A-Viewer。<br>2. 被拒绝（无权限）。<br>3. 仍只有「申请上传」，没有「上传文件」。 | 待执行 | — |
| TC-UPA-024 | 审批期间出现同名文件 | P2 | S1；A-Viewer 提交 F-DOC 到根目录 | 1. 审批前 A-Editor 向根目录直传同名 F-DOC。<br>2. M-Owner 同意。 | 执行成功（不落异常）；该文件按普通上传口径显示为"重复文件"，可由有权者选择覆盖。 | 待执行 | — |
| TC-UPA-025 | 未提交草稿自动清理 | P2 | S1；A-Viewer | 1. 创建草稿并写入部分文件后关闭页面。<br>2. 把草稿 `create_time` 改到 TTL 之前（或等待 TTL），触发清理任务。 | 1. 「我的申请」与审批中心均无该申请。<br>2. 草稿行与暂存对象被删除；已提交的待审单不受影响。 | 待执行 | 需库改动或缩短 TTL 配置 |
| TC-UPA-026 | 提交时即校验 | P1 | S1；A-Viewer；准备一个不支持的格式（如 .sh）、一个超过单文件上限的文件、F-BIG | 1. 分别提交这三类文件。 | 每次都被拒绝，错误码与普通上传相同；不建申请、不写暂存。 | 待执行 | — |
| TC-UPA-027 | 在途申请数上限 | P2 | S1；A-Viewer；把上限调小（如 2） | 1. 连续提交 3 个批次，不审批。<br>2. 撤回其中一个后再提交。 | 1. 第 3 次被拒绝并提示先等待处理或撤回。<br>2. 撤回后可再次提交。 | 待执行 | 上限配置方式待研发确认 |
| TC-UPA-028 | 非界面入口行为不变 | P1 | S1；A-Viewer；CFG-SCEN | 1. 以 A-Viewer 身份调用现有 `/files`、`/folders/upload` 接口。<br>2. 以 A-Viewer 的开放 API 凭证与 MCP 上传。 | 均返回 **18040**，响应结构与改造前一致；不建申请、不写暂存。 | 待执行 | — |

## 用例依据与待确认项

| 用例 ID | 需求依据 | 设计或代码依据 | 待确认项或差异 |
| --- | --- | --- | --- |
| TC-UPA-001 | AC-01, AC-02 | design §4.1（`useKnowledgeFilePermissions.ts:76` 现状）、§3 决策 6；spec AC-28 | 入口在未启用场景时是否隐藏，待实现确定 |
| TC-UPA-002 | AC-03, AC-21 | design §3 决策 3、§4.2 申请流程 | 规格推导，待实现 |
| TC-UPA-003 | AC-05 | design §4.3 payload 契约 | 待实现 |
| TC-UPA-004 | AC-15, AC-16 | `upload_approval_execution.execute_approved_upload`、`_notify_ingested`（`knowledge_space_upload_ingested`） | 已实现；真实中间件联调待环境 |
| TC-UPA-005 | AC-20, AC-15 | `provider_upload_quota.py:111 forward_provider_stream`、design 坑 #1/#2 | 待实现；WeKnora 侧观察方式待研发确认 |
| TC-UPA-006 | AC-11, AC-24 | design §4.2 执行流程、§3 决策 7 | 待实现 |
| TC-UPA-007 | AC-12 | `approval_gate.py` 18118 终态守卫（F025 既有） | 已核实 18118 来源；撤回入口待实现 |
| TC-UPA-008 | AC-13, AC-28 | `space_upload.py:284` 现状（18040） | 已核实现状；新分流待实现 |
| TC-UPA-009 | AC-09 | `approval_gate.py` `approver_empty`（F025 既有）、design 决策 7 | 待实现 |
| TC-UPA-010 | AC-06 | `approval_gate.py:82 find_duplicate_active_instance`（按 tenant+scenario+business_key+applicant） | 批次键生成位置待实现 |
| TC-UPA-011 | AC-18, AC-19 | design §2 约束 3、§4.2 步骤 3 | 配额造数方式待研发确认 |
| TC-UPA-012 | AC-17 | design 决策 8、坑 #9 | 待实现 |
| TC-UPA-013 | AC-15 | `provider_folder_upload.py` 建树逻辑（既有） | 待实现 |
| TC-UPA-014 | AC-17, AC-22 | `space_upload.py` `_check_identity` 复核模式 | 待实现 |
| TC-UPA-015 | AC-14, AC-16 | 网关 `approval_task_pending` + 审批中心通过/拒绝通知 + 执行完成通知 | 已实现；`knowledge_space_upload_ingested` 三语文案已补 |
| TC-UPA-016 | AC-26 | design §7 积压治理 | 管理端入口待实现 |
| TC-UPA-017 | AC-30 | design §7 审计六类 | 待实现 |
| TC-UPA-018 | AC-02, AC-07 | design 决策 9（现有上传接口不改）、§4.2 申请第 1 步 | 待实现 |
| TC-UPA-019 | AC-29 | `client/src/locales/*/translation.json` 三语约定 | 待实现 |
| TC-UPA-020 | AC-27 | `approval/application/legacy_upload.py`（仅兼容） | 存量环境可能缺失 |
| TC-UPA-021 | AC-31 | `useApprovalController.ts:126`、`_assert_route_type_allowed`（18119）、`approval_gate._forbids_pass` | 已核实三处闸门；本场景 `mandatory_approval=True` 待 T006 实现 |
| TC-UPA-022 | AC-32 | `approvalMetadata.ts` 的 `CONDITION_FIELD_META.space_type`、`approval_gate._match_first_route`（payload 条件） | payload 映射待 T010 实现；`team` 本期不产生 |
| TC-UPA-023 | AC-23 | design 决策 11；`knowledge_space_service.py:835` owner 取文件行 `user_id`；`legacy_upload._ApprovedUpload._new_upload_file` | 待 T014 实现 |
| TC-UPA-024 | AC-33 | design 决策 12；`knowledge_space_service.py:4251 stage_prepared_duplicate` | 待 T016 实现 |
| TC-UPA-025 | AC-34 | design §4.2 草稿 TTL | 待 T010 实现；TTL 默认 24h |
| TC-UPA-026 | AC-35 | design §4.2 申请第 1 步 | 待 T010 实现 |
| TC-UPA-027 | AC-36 | design §4.2 申请第 1 步、决策 6 | 待 T010 实现；错误码待选定 |
| TC-UPA-028 | AC-37 | design 决策 9、坑 #15/#16 | 现有接口不改，回归 T028 |
