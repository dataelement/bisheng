# 审计异常文件自动删除 · 技术设计

- Feature ID：`F088-abnormal-file-auto-delete`
- 文档版本：设计 v1（2026-12-03）
- 状态：**设计就绪，待确认**
- 依据：[需求 v1](requirements.md)；[F087 设计](../087-audit-unparseable-file-notice/design.md)
- 基线：`origin/feat/2.5.0-sg`，`35b6eebced`

> **做什么**：新增 hourly 定时任务，对到期且明确不可恢复的知识空间异常源文件执行软删除进回收站；历史异常记录不删。
>
> **关键风险**：删除会移出列表/空间，但回收站内仍可恢复；保留期到期后的物理清理不可逆。设计用「上线快照豁免＋结构化类别＋现有删除/恢复链＋审计」限制误删。
>
> **失败后怎么办**：删除失败时保留原记录并记录日志，不降级为强删；回收站保留期到期后的物理清理由现有任务负责。

## 1. 依据与决定

采用用户 D-01～D-04：软删除进回收站；四类＋归属已更新；自然 24 小时；只处理上线后新产生的终态记录。F087 的提示文案保持；F088 取代 F087 的「只提示不删除」缺口。

## 2. 关键正确性约束

| ID | 规则 | 机制 | 验证 |
|---|---|---|---|
| INV-088-1 | 只删除结构化证据命中的源文件类别 | 后端 helper 解析 status＋remark 码；不匹配不删 | 参数化单测 |
| INV-088-2 | 上线前已存在的异常记录永不自动删除 | 迁移给当时状态 3/6/7 的行写 `abnormal_auto_delete_exempt=1`；任务过滤 | 迁移测试＋任务测试 |
| INV-088-3 | 未满自然 24 小时不删 | `update_time <= now-24h` | 边界测试 |
| INV-088-4 | 不绕过现有删除保护 | 调用 `KnowledgeSpaceService.delete_file`（含版本/分发/收藏/纠错），进入回收站 | 服务层测试 |
| INV-088-5 | 失败不强删、不半删 | 删除失败跳过；回收站保留期/清理沿用现有任务 | 故障注入测试 |
| INV-088-6 | 租户隔离、幂等、可审计 | 每租户任务；`abnormal_auto_delete_claimed_at` 原子认领＋15 分钟 TTL；行锁复核；审计日志 | 多租户/并发/重复运行测试 |

## 3. 数据与迁移

### 3.1 新增列

`knowledgefile.abnormal_auto_delete_exempt BOOLEAN NOT NULL DEFAULT 0`。

迁移 `v2_6_0_f125_abnormal_auto_delete`：

1. `column_exists` 检查后加列。
2. `UPDATE knowledgefile SET abnormal_auto_delete_exempt=1, update_time=update_time WHERE status IN (3,6,7)`（上线时已有异常记录全部豁免；显式写回 `update_time`，避免 `ON UPDATE CURRENT_TIMESTAMP` 把历史失败时间改成部署时间）。
3. 回退删列；已删除数据不恢复。

迁移 `v2_6_0_f126_abnormal_auto_delete_claim`：新增 `abnormal_auto_delete_claimed_at DATETIME NULL`，用于并发认领；回退删列。

不新增表；不改变状态枚举、回收站表和现有索引。任务查询复用 `idx_kfile_tenant_status_deleted`，按 `update_time` 过滤。

> 说明：`update_time` 作为终态写入时间。若后续字段更新推迟了 24 小时窗口，属于保守延迟；不会提前删除。

### 3.2 历史与新记录

- 上线时已异常 → 豁免，永不自动删（即使再次终态）。
- 上线时成功/其他状态 → 不豁免；之后进入终态且到期可删。
- 上线后新上传文件 → 默认不豁免。

## 4. 候选与类别

Repository 新增 `list_auto_delete_candidates(now, limit)`：

- 状态 `3/7`、`deleted_at IS NULL`、`abnormal_auto_delete_exempt=false`、`update_time <= now-24h`、`file_type=FILE`。
- 复用 `_source_upload_filters()`：知识空间、未删除、入口为空或 MANAGER。
- 按 `update_time` 升序，limit（默认 200）。
- 租户由 SQLAlchemy 事件自动过滤；任务显式设置租户上下文。

后端 helper `abnormal_auto_delete_category(status, remark) -> str|None`：

| 条件 | 类别 |
|---|---|
| 7 + `reason=sensitive_check` | violation |
| 3 + `10958` + `data.reason=encrypted/damaged` | encrypted/damaged |
| 3 + `10913` | damaged |
| 3 + `10914` | unsupported |
| 3 + remark 含 `stale membership generation` | stale |
| 其他 | None |

JSON 不可解析、码缺失、未知码 → None。helper 放在 knowledge domain service，供任务与测试复用。

## 5. 删除流程

```mermaid
sequenceDiagram
  participant Beat
  participant TenantTask
  participant Repo
  participant Space as KnowledgeSpaceService
  participant Audit
  Beat->>TenantTask: fanout per tenant
  TenantTask->>Repo: list candidates (limit 200)
  loop each candidate
    TenantTask->>Repo: atomic claim (claimed_at, 15m TTL)
    TenantTask->>Repo: lock row + recheck status/category/exempt/time
    TenantTask->>Space: delete_file(skip_space_permission, require_statuses={3,7})
    Space-->>TenantTask: soft-delete into recycle bin
    TenantTask->>Audit: auto_delete result
  end
```

1. **复核**：`lock_abnormal_source_file(file_id)` 锁行；重新校验状态、豁免、类别、`update_time`。不匹配跳过。锁事务提交后调用删除；删除服务再用 `require_statuses={3,7}` 拒绝已被重试改变的状态。
2. **删除**：系统用户构造 `KnowledgeSpaceService(request=_worker_request(), login_user=UserPayload(user_id=0, user_name="system-auto-delete", tenant_id=tenant_id, is_global_super=True))`，调用 `delete_file(file_id, skip_space_permission=True, require_statuses={3,7})`。保留分发/版本/收藏/纠错保护；若返回分发处理或抛业务错误，记录并跳过。
3. **回收站**：删除路径把文件及必要版本关系移入回收站，保留现有恢复/保留期语义；本特性**不立即 purge**，不改变回收站保留期配置。对象存储/索引清理由现有回收站任务在保留期到期后处理。
4. **失败兜底**：删除失败（写冻结、分发/版本关系、权限/状态冲突）时不产生半删，记录并跳过，下轮再试；不得用强删绕过保护。
5. **审计**：`AuditLogDao.ainsert_v2(action="abnormal_upload.auto_delete", operator_id=0, operator_name="system-auto-delete", metadata={category,result})`；结果 `deleted_to_recycle` 或 `delete_failed`；审计失败只记应用日志。

**已知限制：** 任务在候选查询和复核中跳过带版本链、`reference_document_id` 或 MANAGER 分发入口的记录，不绕过现有关系保护；这些记录需人工处理。由于过滤在 SQL 中完成，受保护的老记录不会占满批次导致新记录饥饿。如业务要求自动覆盖，需另行扩展服务 DI 和关系清理测试。

## 6. 调度与租户

- 新 Beat 根任务 `fanout_abnormal_auto_delete`：取 `DEFAULT_TENANT_ID` ＋ `TenantDao.aget_children_ids_active(DEFAULT_TENANT_ID)`，为每租户投递 `auto_delete_abnormal_files(tenant_id)`。
- 根任务 hourly（`15 * * * *`）；子任务在 knowledge 队列，设置 `set_current_tenant_id(tenant_id)`。
- 子任务每次最多处理 200 条；处理完即结束，未处理的下轮继续。
- 并发/重复：先原子认领（`UPDATE ... WHERE claimed_at IS NULL OR claimed_at < now-15m`，只有一个任务 rowcount=1），再行锁复核并调用删除；删除成功/失败后释放认领。崩溃时认领 15 分钟后可被下一轮接管。同一文件不会重复回收，重复任务只产生跳过日志。
- 计数日志：`scanned/deleted/skipped/failed`，含 tenant_id、耗时；不记录正文。

## 7. 前端提示

- 不可重试记录的「重新解析」按钮增加 Radix Tooltip（不使用原生 `title`）：内容违规/归属已更新显示对应原因 + 1 个工作日删除说明 + 上传符合要求的文档；历史豁免只显示原因与上传建议；其他可重试记录不显示。
- 禁用按钮放在可接收鼠标事件的 `<span>` 包装内作为 TooltipTrigger，保证悬停可触发；不改变禁用和点击行为。
- 新增 `retryHintKey` helper 与中/英/日 `log.abnormalRetryHint*` 文案。
- **v1 设计取舍**：当时只禁用违规和归属已更新，加密／损坏／格式不支持仍可重试。
- **v2（2026-12-04）**：该取舍作废。审计页对加密、损坏、格式不支持、内容违规、归属已更新和没有可用文字都禁用重新解析。悬停用接口返回的 `failure_reason`。删除、认领和豁免仍按上文。规则见需求第 8 节。

- 异常列表响应新增只读字段 `auto_delete_exempt`（来自豁免列），用于区分历史豁免记录。
- 非豁免终态记录：列表/弹窗继续展示 1 个工作日删除说明；归属已更新类别新增 `stale` 与 `log.abnormalNoticeStale`。
- 历史豁免记录：列表原因保留“无法解析／无法重新解析，请上传合规文档”，**不展示** 1 个工作日删除说明；弹窗不展示删除提示。避免提示与实际不删除矛盾。
- `terminalFailureReason` 增加 `stale` 类别（状态 3＋`stale membership generation`）；三语言补充 `abnormalNoticeStale`、`abnormalCauseStale`（「归属已更新」）。
- 其余四类提示不变。

## 8. 验证安排

| REQ/AC | 开发验证（研发 test/） | 独立验收 |
|---|---|---|
| AC-01 类别/24h | 参数化 helper；候选查询；真实临时文件/服务层替身；边界 23h59/24h | 171 先造一条新终态记录，等待任务窗口核对移入回收站与审计 |
| AC-02 历史豁免 | 迁移 SQL/服务测试：迁移前异常行 exempt=1；任务不选 | 171 历史违规记录（11 条）保持 |
| AC-03 排除项 | 状态 6、10953、连接失败、成功、非源文件不选 | 171 抽样 |
| AC-04 失败保护 | 写冻结/删除拒绝注入；断言无半删、可重试 | 171 故障注入或共享环境 |
| AC-05 多租户 | 两租户服务测试 | 171 有第二租户时验证 |
| AC-06 提示 | 前端 helper/弹窗/三语言测试 | 页面确认 |
| AC-07 幂等 | 两个任务并发处理同一记录；重复运行 | 只有一个任务获得认领并删除；只产生一批回收、一条审计；重跑不再删除 |

**未验证边界：** 真实对象存储/ES/Milvus/OpenFGA 的清理结果、真实 171 定时任务窗口、版本/分发入口的删除拒绝。开发期不启动全栈。

## 9. 发布与恢复

- 部署：后端迁移（加列＋豁免）→ 后端/Worker/Beat 新版本；前端文案随平台构建。任务首轮先观察日志，不做额外灰度开关。
- 回滚：移除 Beat 条目并回退代码；豁免列可保留；已移入回收站的记录按现有恢复/保留期规则处理。停止任务后不再新增删除。
- 监控：每轮计数、失败文件与异常日志；无自动告警设施时以日志巡检为准。

## 10. 待决与变更

| ID | 事项 | 状态 |
|---|---|---|
| Q1 | 版本/分发入口记录的自动删除被拒绝 | 已知限制，人工处理；是否扩展服务 DI 待业务决定 |
| Q2 | 对象存储/索引清理在回收站保留期到期后由现有任务处理 | 本特性不立即物理清理，符合用户回收站语义 |
| Q3 | 历史异常记录永不自动删（含再次终态） | 用户 D-04 的保守实现 |
| Q4 | 171 已执行旧版 f125 的环境，历史异常行 `update_time` 已被改成部署时间；原值无备份时不可恢复 | 历史行已豁免、不会自动删除；仅展示/排序受影响。新迁移不再覆盖，需用备份恢复原值或接受现状 |

| 版本 | 日期 | 变更 |
|---|---|---|
| v1 | 2026-12-03 | 按 D-01～D-04 形成设计；待用户确认后实施 |
| v2 | 2026-12-04 | 失败原因改为列表读取时计算。不加列，不回写 `remark`。列表和审计重试共用 `describe_abnormal_failure`。新的 HTTP 415 仍写 10914，并把响应正文留在 `data.exception`。平台删除 `remark.ts` |
| v3 | 2026-12-04 | 新失败把业务句子写入已有 `remark`。旧记录仍在列表打开时用同一函数补。不加列，不改历史 `remark`。前端不映射 |

## 11. 失败原因契约

`list_uploads` 把 `describe_abnormal_failure` 的三个字段并进原字典：`failure_reason`、`error_message`、`retryable`。

分类顺序：状态 7；`stale membership generation`；10958 仅 encrypted／damaged，以及 10913、10914、10911、10912、10915、10014～10018、10954；状态 6 或超时正则；连接失败正则；解析服务名正则（etl4lm、paddleocr、mineru、file partition）；最后「解析失败。」。

诊断原文取值：`data.data.exception`、`data.exception`、`exception`、`message`、`status_message`。跳过字面量 `File parsing failed: {exception}`。

审计 `retry` 在改状态前拒绝。不可重试且状态 7 返回 18057，含归属标记返回 18058，其余返回 18059。批量逐条调用，不回滚已派发的其他文件。

平台在失败原因列后增加错误信息列。预览把两段非空文字叠在一起。列标题 `log.abnormalErrorMessage`。门户和 `auto_delete_category` 不调用这个函数。

回滚必须前后端一起。只回滚后端，新页面会缺这三个字段。

## 12. 写入时记下失败原因

`process_file` 的解析失败、内容违规、`BaseErrorCode` 和未分类异常，以及任务级失败，调用 `record_failure_reason`。它先用 `describe_abnormal_failure` 算出句子，再写进现有 JSON 的 `data.failure_reason`。程序原文仍在 `data.exception`。`_etl_failure_remark` 返回前同样写入。不新增列，不改历史行。

列表读取时：非豁免且 JSON 里已有 `failure_reason`，直接用这句；错误信息和能否重试仍按当前规则从原文计算。豁免组织忽略记下的句子并重算，避免自动删除说明留在豁免记录上。没有该字段的旧记录走第 11 节的已知码，然后按组件和种类归类。

组件识别顺序：向量库、解析服务、模型服务、模型配置。种类：缺字段、账号欠费、配置不可用、超时、连不上、其他。其后是超时和连不上的原文。再其后是已经见过、但原文里没有组件名的几种：模型不存在、检索库磁盘满、检索库写入失败、切分过长、文档转 docx 失败、文件还不能转正式、数据库死锁、以「拒绝新文件名」开头的纯文本。这些都可以重新解析。仍然对不上且原文非空时，失败原因是「解析过程出现了还没归类的程序错误。」。空原文仍是「解析失败。」。状态 6 仍先于组件判断，保持「解析超时。」。

`text_knowledge` 仍把异常截成纯文本，不写 `failure_reason`。这类旧路径打开列表时归类。门户继续读 `data.exception`，不读 `failure_reason`。`auto_delete_category` 不调用这个函数。
