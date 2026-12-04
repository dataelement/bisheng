# Tasks：客户端使用分析埋点与查询

**关联规格**：[spec S1](./spec.md)；**设计**：[D1](./design.md)；版本v3.1.0-alpha2/客户端V1.4.0。

## 状态

| 步骤 | 状态 | 备注 |
| --- | --- | --- |
| spec.md | ✅ 已评审 | 用户2026-12-01“继续”确认 |
| design.md | ✅ 已评审 | 用户2026-12-02“继续”确认 |
| tasks.md | ✅ 已拆解 | 21项清单评审LGTM，见tasks-review-evidence.md |
| 实现 | 🔄 自动评审修复复验 | 97 / 97；有效实现意见已配对修复、本地增量复核完成；最终CI按PR当前head核验；环境限制见validation.md |

## 开发模式

按依赖逐项推进，W1公共租户/普通日志，W2采集API与企业端，W3内置T+1，W4查询与旧组件，W5验证。测试任务先落盘并执行红测，再实现配对功能。每项最多两个生产/测试文件；locale与必要注册为独立增量任务。T053～T059是在所属业务链内补全实际文件范围的细化任务，ID不表示执行顺序，以依赖DAG为准。共享文件后续仅增量装配，不互相重写。`client:`表示客户端隔离工作树，不是BiSheng两SPA目录。QA参考文档不作为测试任务输入，任务与自动验收独立从已确认spec/design推导。

无新SQL表/列或数据回填，无数据库rollback；ES additive mapping留存可兼容，能力可关闭/任务可停，新索引保留。已上线租户隔离不能回滚为不带scope旧查询。Worker从Celery headers恢复可信tenant；Beat系统枚举后逐tenant派发，不用全程bypass替代隔离。真实中间件/DM8/真机按现有中央验收边界记录，不写无依据的通过。实际owning文件若命名与计划不同，在对应任务改路径并同步design，不扩展业务决策。

## Tasks

### Wave 1

- [x] **T001**：错误码与编码登记
  **类型**：基础设施；**文件**：`src/backend/bisheng/common/errcode/telemetry.py`、`docs/constitution.md`。
  **逻辑/验收**：新增17020～17025的BaseErrorCode/HttpStatus/ClientCode，保持既有错误不变，登记C5既有170模块号段；无SQL迁移。
  **依赖**：无。

- [x] **T002**：中文错误文案
  **类型**：基础设施；**文件**：`src/frontend/packages/locales/src/api_errors/zh-Hans.json`。
  **逻辑/验收**：按17020～25加入中文错误说明，键与异常Code一致，保留无关键。
  **依赖**：T001。

- [x] **T003**：英文与日文错误文案
  **类型**：基础设施；**文件**：`src/frontend/packages/locales/src/api_errors/en.json`、`src/frontend/packages/locales/src/api_errors/ja.json`。
  **逻辑/验收**：加入相同六个错误键，不新增业务页面或store。
  **依赖**：T001。

- [x] **T020**：能力开关与协商
  **类型**：基础设施；**文件**：`src/backend/bisheng/core/config/settings.py`、`src/backend/bisheng/dsh/api/endpoints/identity.py`。
  **逻辑/验收**：新增telemetry v1部署开关及支持起点；默认关闭，旧/dsh/config响应可选usage_telemetry版本；无新config URL，不改旧客户端字段。
  **依赖**：T001。


- [x] **T004**：采集DTO及默认身份测试
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_client_usage_schema.py`。
  **逻辑/验收**：先写红测：严格v1元数据、三事件、身份额外字段拒绝、gap与完整区间区分、64位/长度/批次边界，旧UserContext可None，新写归属不可静默1。
  **依赖**：T001。
  **覆盖 AC**：AC-04、AC-05、AC-20、AC-28、AC-38、AC-41。

- [x] **T005**：默认tenant与事件类型
  **类型**：基础设施；**文件**：`src/backend/bisheng/common/schemas/telemetry/base_telemetry_schema.py`、`src/backend/bisheng/common/constants/enums/telemetry.py`。
  **逻辑/验收**：UserContext加入tenant_id可空仅兼容旧读；新增三个事件enum，保留秒timestamp与前缀序列化。
  **依赖**：T004。

- [x] **T006**：三类严格采集DTO
  **类型**：实现；**文件**：`src/backend/bisheng/common/schemas/telemetry/client_usage.py`。
  **逻辑/验收**：按D1提供submission/span/capture批次模型、严格字段校验与规范事件ID；模型不得接收tenant/user/内容，closed与gap分别校验。
  **依赖**：T005。
  **覆盖 AC**：AC-04、AC-05、AC-20、AC-28、AC-38、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T007**：纯租户谓词测试
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_tenant_scope.py`。
  **逻辑/验收**：先测missing/null仅归1、显式优先/0不默认、raw/mid路径、无可信请求tenant拒绝、不可编辑scope；无SQL或ES依赖。
  **依赖**：T001。
  **覆盖 AC**：AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11。

- [x] **T008**：统一ES读取scope
  **类型**：实现；**文件**：`src/backend/bisheng/common/telemetry/tenant_scope.py`。
  **逻辑/验收**：提供immutable TelemetryReadScope、raw/mid谓词及可信scope解析；不依赖domain，不用当前成员重归属历史。
  **依赖**：T007。
  **覆盖 AC**：AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T009**：默认logger租户与线程行为
  **类型**：测试；**文件**：`src/backend/test/common/test_telemetry_thread_context.py`、`src/backend/test/common/test_telemetry_user_context_cache.py`。
  **逻辑/验收**：先测tenant/user复合缓存、调度前捕获、provider失败不冒充1、同IDcreate去重、mapping失败不标ready、线程保持context，更新受影响旧测试。
  **依赖**：T006、T008。
  **覆盖 AC**：AC-03、AC-05、AC-06、AC-07、AC-08、AC-40、AC-41。

- [x] **T010**：用户上下文应用接口
  **类型**：实现；**文件**：`src/backend/bisheng/user/application/telemetry_context.py`、`src/backend/bisheng/telemetry/composition.py`。
  **逻辑/验收**：所属用户repo读取DTO，严格传入已验证tenant，提供同步/异步provider并由telemetry组合函数注册；不查询用户历史tenant映射。
  **依赖**：T009。
  **覆盖 AC**：AC-03、AC-05、AC-40。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T011**：common logger依赖倒置与mapping
  **类型**：实现；**文件**：`src/backend/bisheng/common/services/telemetry/telemetry_service.py`。
  **逻辑/验收**：移除common用户domain/SQL导入；注入provider，tenant捕获与缓存、规范event_id/create、已有索引put_mapping；普通失败日志不阻断调用。
  **依赖**：T010。
  **覆盖 AC**：AC-03、AC-05、AC-06、AC-07、AC-08、AC-40、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T012**：API与Celery组合注册
  **类型**：实现；**文件**：`src/backend/bisheng/main.py`、`src/backend/bisheng/worker/main.py`。
  **逻辑/验收**：在已有进程初始化组合点幂等注册telemetry provider；未配置/异常记录诊断，不新增业务启动阻断。
  **依赖**：T011。
  **覆盖 AC**：AC-03、AC-05。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T013**：独立Linsight组合注册
  **类型**：实现；**文件**：`src/backend/bisheng/linsight/worker.py`。
  **逻辑/验收**：在独立worker初始化注册同一provider，遵守该目录AGENTS，不改Agent业务协议。
  **依赖**：T011。
  **覆盖 AC**：AC-03、AC-05。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T014**：旧组件全分支隔离测试
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_tenant_scope_queries.py`。
  **逻辑/验收**：先测普通/公式两次/虚拟查询、枚举、离职迁租历史与F066窄scope，覆盖mapping不可索引时拒绝；mock ES请求而不mock谓词逻辑。
  **依赖**：T008。
  **覆盖 AC**：AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-39。

- [x] **T015**：查询引擎强制scope
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/services/search_engine_service.py`、`src/backend/bisheng/telemetry_search/domain/services/component.py`。
  **逻辑/验收**：SearchParameters/DataQueryService内部scope强制全分支传播，DSL末端AND租户；保留老计数、dataset绑定和公式行为，无scope拒绝。
  **依赖**：T014。
  **覆盖 AC**：AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-39。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T016**：看板入口与枚举隔离
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/services/dashboard.py`。
  **逻辑/验收**：原visible/数据集资格后解析可信scope，F066窄scope拒绝；枚举去active名单、保留index/field allowlist；验证注册索引tenant mapping可索引。
  **依赖**：T015。
  **覆盖 AC**：AC-06、AC-07、AC-08、AC-09、AC-10、AC-11。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

### Wave 2

- [x] **T017**：HTTP采集鉴权/边界测试
  **类型**：测试；**文件**：`src/backend/test/dsh/test_usage_telemetry.py`。
  **逻辑/验收**：先以FastAPI/httpx测试Desktop principal身份、额外字段、body/事件数量限额、queued含义、去重及依赖失败出口，不发送模型请求。
  **依赖**：T006、T011。
  **覆盖 AC**：AC-03、AC-04、AC-05、AC-20、AC-21、AC-22、AC-23、AC-38、AC-41。

- [x] **T018**：普通埋点接收服务
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/application/ingest_client_usage.py`、`src/backend/bisheng/telemetry/domain/services/client_usage_ingest.py`。
  **逻辑/验收**：可信principal tenant/user补充；构造前缀事件DTO并调用普通logger；返回queued计数不承诺持久ACK，不碰计费。
  **依赖**：T017。
  **覆盖 AC**：AC-03、AC-04、AC-05、AC-20、AC-21、AC-22、AC-23、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T019**：DSH采集路由
  **类型**：实现；**文件**：`src/backend/bisheng/dsh/api/endpoints/usage_telemetry.py`、`src/backend/bisheng/dsh/api/usage_body.py`。
  **逻辑/验收**：提供POST /dsh/telemetry/events及共用有界JSON读取器（全局router在T046统一注册），desktop_principal+principal_scope、CREDENTIAL检查、streaming256KiB/32条；DshRoute与标准成功envelope。
  **依赖**：T018。
  **覆盖 AC**：AC-03、AC-04、AC-05、AC-20、AC-21、AC-22、AC-23、AC-38、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T021**：企业采集器与公开hook行为测试
  **类型**：测试；**文件**：`client:test/enterprise-usage-harness.test.mjs`、`client:test/enterprise-usage-telemetry.test.mjs`。
  **逻辑/验收**：先写事件形状/透明next/取消/等待并行/午夜gap/普通fork与subagent、提交去重、TTL/换账号清队列/不上传内容的行为红测；只使用合成fixture。
  **依赖**：T006。
  **覆盖 AC**：AC-03、AC-04、AC-20、AC-21、AC-22、AC-23、AC-24、AC-25、AC-26、AC-27、AC-28、AC-41。

- [x] **T022**：公开运行事件适配
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/usage-harness.js`、`client:packages/dsh-desktop-enterprise/usage-harness.d.ts`。
  **逻辑/验收**：仅公开rc.5事件；fresh inbox计轮，origin根解析、正向/等待/退避闭合span及gap/午夜cut；next透明，effect生命周期，不改底座。
  **依赖**：T021。
  **覆盖 AC**：AC-04、AC-20、AC-21、AC-22、AC-23、AC-24、AC-25、AC-26、AC-27、AC-28、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T023**：企业内存批次与capture
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/usage-telemetry.js`、`client:packages/dsh-desktop-enterprise/usage-telemetry.d.ts`。
  **逻辑/验收**：v1协商、每日capture、256条/512KiB内存、32批、1s/5s/TTL60s及两重试；账户世代清理，不落盘。
  **依赖**：T022。
  **覆盖 AC**：AC-03、AC-04、AC-20、AC-21、AC-22、AC-23、AC-28、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T024**：企业传输DTO契约
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/contract.js`、`client:packages/dsh-desktop-enterprise/contract.d.ts`。
  **逻辑/验收**：加入usage API_PATH、严格payload/capability解析，保留旧版本与字段；同步声明。
  **依赖**：T023、T020。
  **覆盖 AC**：AC-04、AC-05、AC-38、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T025**：Desktop与Headless凭证行为测试
  **类型**：测试；**文件**：`client:test/enterprise-usage-transport.test.ts`。
  **逻辑/验收**：先测broker白名单限额、connectionKey/epoch、原Desktop token刷新与换连接取消；不依赖renderer和Web bridge cookie。
  **依赖**：T024。
  **覆盖 AC**：AC-03、AC-04、AC-05、AC-41。

- [x] **T026**：Desktop broker受控上报
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/desktop/credential-broker.ts`、`client:packages/dsh-desktop-enterprise/desktop/enterprise-service.ts`。
  **逻辑/验收**：增加/v1/usage/events和reportUsageEvents，复用原Desktop凭证、前后世代校验、超时取消、refresh一次；不暴露token。
  **依赖**：T025。
  **覆盖 AC**：AC-03、AC-04、AC-05、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T027**：企业插件双运行装配
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/index.js`、`client:packages/dsh-desktop-enterprise/index.d.ts`。
  **逻辑/验收**：apply独立采集器不依赖企业模型被选中，ingest账户状态，Desktop broker/Headless原token路径，注销dispose、日志无内容。
  **依赖**：T026、T023。
  **覆盖 AC**：AC-03、AC-04、AC-20、AC-21、AC-22、AC-23、AC-41。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

### Wave 3

- [x] **T028**：区间归并与状态扣除测试
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_active_intervals.py`。
  **逻辑/验收**：先测试根内/跨根/跨用户、并行工具待用户、退避/abort、跨日交集、gap/缺根两项同覆盖集合、随机守恒性质。
  **依赖**：T006。
  **覆盖 AC**：AC-24、AC-25、AC-26、AC-27、AC-28、AC-29、AC-35。

- [x] **T029**：区间纯函数与normalizer
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/services/active_intervals.py`。
  **逻辑/验收**：整数毫秒merge/subtract/intersect、按agent/turn/call扣等待再保留组织正向标签；缺边界不补now；输出每日根/org有效区间和质量。
  **依赖**：T028。
  **覆盖 AC**：AC-24、AC-25、AC-26、AC-27、AC-28、AC-29、AC-35。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T030**：三表日期重算测试
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_usage_mid_tables.py`、`src/backend/test/telemetry/test_usage_sync_boundaries.py`。
  **逻辑/验收**：先测双ES客户端、稳定ID、完整日期优先、跨日overlap/gap、unknown保留、旧key删除、失败重跑/空日和摘要未知，不mock核心重算。
  **依赖**：T029、T008。
  **覆盖 AC**：AC-01、AC-02、AC-03、AC-05、AC-12、AC-13、AC-14、AC-20、AC-21、AC-27、AC-28、AC-29、AC-35、AC-40。

- [x] **T031**：三表mapping与bulk仓储
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/mid_table/client_usage.py`、`src/backend/bisheng/telemetry/domain/mid_table/base.py`。
  **逻辑/验收**：三张D1索引的模型/mapping/稳定doc_key，raw用statistics ES、target用business ES；补BaseRecord tenant映射，完整分区覆盖清旧ID。
  **依赖**：T030。
  **覆盖 AC**：AC-01、AC-02、AC-05、AC-12、AC-13、AC-14、AC-20、AC-21、AC-27、AC-28、AC-29、AC-40。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T032**：DSH用量公共导出
  **类型**：实现；**文件**：`src/backend/bisheng/dsh/application/usage_export.py`、`src/backend/bisheng/dsh/domain/repositories/usage_export.py`。
  **逻辑/验收**：在传入可信tenant执行scope/strict下keyset导出全部started范围调用含unknown，actual与cache独立；缺started异常诊断，禁止改结算/模型重放。
  **依赖**：T030。
  **覆盖 AC**：AC-12、AC-13、AC-14、AC-15、AC-16、AC-17、AC-18、AC-19、AC-29、AC-40。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T033**：统计当前目录公开接口
  **类型**：实现；**文件**：`src/backend/bisheng/department/application/statistics_directory.py`、`src/backend/bisheng/department/domain/repositories/statistics_directory.py`。
  **逻辑/验收**：提供scope内当前部门树/全员/多任职/展示DTO给同步与查询；不查询历史映射，不以active名单过滤ES事实，分母当前全员。
  **依赖**：T030。
  **覆盖 AC**：AC-10、AC-18、AC-30、AC-31、AC-32。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T034**：T+1按日业务编排
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/services/client_usage_sync.py`、`src/backend/bisheng/telemetry/domain/repositories/sync_results.py`。
  **逻辑/验收**：三表独立按日raw/SQL读取、区间归一化、bulk覆盖，Redis400天普通任务结果；无投影checkpoint/版本/一致读屏障。
  **依赖**：T031、T032、T033、T029、T053。
  **覆盖 AC**：AC-01、AC-02、AC-03、AC-05、AC-12、AC-13、AC-14、AC-20、AC-21、AC-27、AC-28、AC-29、AC-35、AC-40。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T035**：三项任务与租户传递
  **类型**：Worker；**文件**：`src/backend/bisheng/worker/telemetry/client_usage.py`、`src/backend/bisheng/worker/config.py`。
  **逻辑/验收**：Beat00:30枚举可信租户后逐tenant任务，tenant_id放Celery headers且任务校验并重建tenant_execution_scope+strict，显式日期优先；不套全程bypass。
  **依赖**：T034、T056。
  **覆盖 AC**：AC-01、AC-02、AC-03、AC-05、AC-40。

- [x] **T036**：导出任务注册
  **类型**：Worker；**文件**：`src/backend/bisheng/worker/__init__.py`。
  **逻辑/验收**：导入三个任务使Celery discover；继承headers→ContextVar，重跑不重放模型、不扣费；通过已注册任务名验证。
  **依赖**：T035。
  **覆盖 AC**：AC-01、AC-02、AC-40。

- [x] **T037**：开源旧表源tenant传递
  **类型**：Worker；**文件**：`src/backend/bisheng/worker/telemetry/mid_table.py`。
  **逻辑/验收**：app/knowledge取可靠源row tenant、raw取显式tenant或旧missing默认1；全局User初版停产问题由T060～T062修复：owning应用明确global_identities归Root并恢复原数量，不猜当前/最早成员关系、不改为入租指标；不使用跨租户任务的ambienttenant统一填行，源导出扩展经所属application。
  **依赖**：T031、T011、T054、T055。
  **覆盖 AC**：AC-05、AC-06、AC-07、AC-08、AC-10、AC-40。

### Wave 4

- [x] **T038**：四指标和Token质量测试
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_usage_analytics_metrics.py`。
  **逻辑/验收**：先测actual/cache400/600/200、unknown、失败取消、distinct轮数、根内/跨根/跨user、model-only过滤与根缺失同覆盖。
  **依赖**：T029、T031。
  **覆盖 AC**：AC-12、AC-13、AC-14、AC-15、AC-16、AC-17、AC-18、AC-19、AC-20、AC-21、AC-24、AC-25、AC-26、AC-27、AC-28、AC-29。

- [x] **T039**：查询严格DTO与结果契约
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/schemas/usage_analytics.py`。
  **逻辑/验收**：定义D1四指标/日期/维度/预算/nullable MetricValue与响应metadata，拒绝额外tenant、非法组合，所有epoch毫秒半开Shanghai。
  **依赖**：T038。
  **覆盖 AC**：AC-01、AC-19、AC-29、AC-33、AC-34、AC-35、AC-36、AC-37、AC-38。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T040**：共同指标reducer
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/services/usage_metrics.py`。
  **逻辑/验收**：Python整数计算actualTokens/cache独立质量、distinct submission、同覆盖两层union；支持budget溢出错误与未知不归0，单模型只Token。
  **依赖**：T039。
  **覆盖 AC**：AC-12、AC-13、AC-14、AC-15、AC-16、AC-17、AC-18、AC-19、AC-20、AC-21、AC-24、AC-25、AC-26、AC-27、AC-28、AC-29。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T041**：组织时间排序分页组合测试
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_usage_analytics_query.py`、`src/backend/test/telemetry_search/test_usage_source_repository.py`。
  **逻辑/验收**：先测DIRECT/SUBTREE、多任职去重、历史/零行、当前同一分母、全局稳定排序、相对热力全域peak、前期/独立panel、预算和freshness。
  **依赖**：T040、T033。
  **覆盖 AC**：AC-01、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-30、AC-31、AC-32、AC-33、AC-34、AC-35、AC-36、AC-37、AC-38。

- [x] **T042**：ES数据源有界读取
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/repositories/usage_analytics.py`。
  **逻辑/验收**：三索引allowlist/可索引tenant预检，scope AND+事实毫秒窗口/interval日交集，稳定doc_key search_after全量读到预算，不能topN冒充全量。
  **依赖**：T041、T008。
  **覆盖 AC**：AC-06、AC-07、AC-08、AC-09、AC-10、AC-29、AC-33、AC-38。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T043**：使用分析分组与周期编排
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/services/usage_analytics.py`。
  **逻辑/验收**：先按组织事实过滤再union；当前树扩展、补零/历史/分母、等长前期、全域排序分页/峰值、source质量和普通同步结果说明；无结果全局状态。
  **依赖**：T042、T040、T033。
  **覆盖 AC**：AC-01、AC-06、AC-07、AC-08、AC-09、AC-10、AC-30、AC-31、AC-32、AC-33、AC-34、AC-35、AC-36、AC-37、AC-38。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T044**：共同查询应用接口
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/application/usage_analytics.py`。
  **逻辑/验收**：提供query_usage(scope,query)，组装repo/目录/同步结果依赖，scope不可由body提供，无get_runtime计费依赖。
  **依赖**：T043。
  **覆盖 AC**：AC-01、AC-08、AC-09、AC-11、AC-35、AC-37、AC-38、AC-40。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T045**：管理查询HTTP与资格测试
  **类型**：测试；**文件**：`src/backend/test/dsh/test_usage_analytics.py`。
  **逻辑/验收**：先测系统管理员允许、子租户管理员/普通/窄scope/无tenant拒绝、管理视图、JSON错误码、未知/预算/依赖失败；旧/dsh/usage语义保持。
  **依赖**：T044。
  **覆盖 AC**：AC-01、AC-04、AC-05、AC-08、AC-09、AC-10、AC-11、AC-19、AC-35、AC-37、AC-38、AC-39、AC-40。

- [x] **T046**：管理固定查询API
  **类型**：实现；**文件**：`src/backend/bisheng/dsh/api/endpoints/usage_analytics.py`、`src/backend/bisheng/dsh/api/router.py`。
  **逻辑/验收**：注册POST /dsh/usage-analytics/query并在全局router接入采集与查询两个入口，系统管理员及全量数据范围与可信目标租户scope验证、DshRoute、256KiB严格body、resp_200，无业务ORM与计费运行时；F002明细入口共用读取资格。
  **依赖**：T045。
  **覆盖 AC**：AC-01、AC-04、AC-05、AC-08、AC-09、AC-10、AC-11、AC-19、AC-35、AC-37、AC-38、AC-39、AC-40。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T047**：管理租户视图路径登记
  **类型**：实现；**文件**：`src/backend/bisheng/common/middleware/admin_scope.py`。
  **逻辑/验收**：将新管理查询与已有/dashboard路径纳入现有可信管理视图解析（实际owning文件按源码定位更新，不复制解析逻辑）；无body任意tenant。
  **依赖**：T046。
  **覆盖 AC**：AC-05、AC-08、AC-11。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T048**：旧组件新数据集适配测试
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_usage_component_adapter.py`、`src/backend/test/telemetry_search/test_dashboard_startup_tenant.py`。
  **逻辑/验收**：先测新code静态分派、虚拟时长不是SUM、质量/毫秒/字段白名单、scope全分支、unsupported明确拒绝、老dataresult兼容。
  **依赖**：T044、T016。
  **覆盖 AC**：AC-09、AC-19、AC-24、AC-25、AC-29、AC-33、AC-35、AC-38、AC-39。

- [x] **T049**：三个dataset静态适配
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/services/usage_component.py`、`src/backend/bisheng/telemetry_search/domain/services/component.py`。
  **逻辑/验收**：仅allowlist三个code调用共同query_usage，将有限筛选/分桶/指标转DTO，输出原dimensions/value且保留nullable与metadata；老数据集路径不改。
  **依赖**：T048。
  **覆盖 AC**：AC-09、AC-19、AC-24、AC-25、AC-29、AC-33、AC-35、AC-38、AC-39。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

- [x] **T050**：内置数据集登记
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/init_dataset.py`、`src/backend/bisheng/telemetry_search/domain/schemas/component.py`。
  **逻辑/验收**：在既有初始化路径登记三schema metrics/dimensions/虚拟时长提示；DataQueryResult可选availability/freshness，不建新配置存储。
  **依赖**：T049、T057。
  **覆盖 AC**：AC-04、AC-09、AC-19、AC-24、AC-25、AC-29、AC-35、AC-39。
  **测试/设计依据**：前驱测试中相应行为通过；设计D1 §4对应职责及契约，完成后执行task-review。

### 实际文件范围细化（归入所属Wave）

- [x] **T053**：raw事实按毫秒及租户读取（Wave 3）
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/repositories/client_usage_raw.py`。
  **逻辑/验收**：statistics ES、带前缀字段、真实SDK response.body、closed/gap跨日overlap；PUT前拒绝未索引tenant危险mapping，无历史数据改写。
  **依赖**：T030、T008。
  **覆盖 AC**：AC-05、AC-06、AC-07、AC-08、AC-27、AC-28、AC-29。

- [x] **T054**：应用旧表源租户导出（Wave 3）
  **类型**：实现；**文件**：`src/backend/bisheng/workflow/application/telemetry_export.py`、`src/backend/bisheng/database/models/flow.py`。
  **逻辑/验收**：新application导出使用可选include_tenant，旧tuple列数不变；不把调用方tenant当源归属。
  **依赖**：T030。
  **覆盖 AC**：AC-05、AC-08、AC-39、AC-40。

- [x] **T055**：知识库旧表源租户导出（Wave 3）
  **类型**：实现；**文件**：`src/backend/bisheng/knowledge/application/telemetry_export.py`。
  **逻辑/验收**：经所属repository读已有源tenant交付统计，不改变知识库API/业务写入。
  **依赖**：T030。
  **覆盖 AC**：AC-05、AC-08、AC-40。

- [x] **T056**：系统统计租户枚举（Wave 3）
  **类型**：实现；**文件**：`src/backend/bisheng/tenant/application/telemetry.py`、`src/backend/bisheng/tenant/domain/repositories/statistics_tenants.py`。
  **逻辑/验收**：所属领域窄系统枚举，随后逐tenant恢复scope；不把系统bypass用于业务读取。
  **依赖**：T030。
  **覆盖 AC**：AC-01、AC-05、AC-08、AC-40。

- [x] **T057**：已有安装内置数据集并发登记（Wave 4）
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/repositories/implementations/dataset_repository_impl.py`。
  **逻辑/验收**：ensure_builtin逐code，unique竞态回滚并读胜者；不覆盖已有自定义schema，测试属于T048。
  **依赖**：T048。
  **覆盖 AC**：AC-04、AC-09、AC-39。

- [x] **T058**：旧看板绑定与缺索引回归（Wave 4）
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_dashboard_dataset_binding.py`、`src/backend/test/telemetry_search/test_search_engine_missing_index.py`。
  **逻辑/验收**：受影响旧fixture补mandatory内部scope，保留数据集绑定与缺索引行为断言；不放宽生产授权。
  **依赖**：T015、T016。
  **覆盖 AC**：AC-08、AC-09、AC-39。

- [x] **T059**：旧模型聚合与上传安全回归（Wave 4）
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_model_event_aggregation.py`、`src/backend/test/security/test_upload_telemetry_authorization.py`。
  **逻辑/验收**：旧模型调用聚合仅补scope，保留计数含义；安全测试只调整统计断言，上传边界不变。
  **依赖**：T015、T016。
  **覆盖 AC**：AC-08、AC-09、AC-39、AC-40。

### Wave 5

- [x] **T051**：采集到查询HTTP链路
  **类型**：测试；**文件**：`src/backend/test/e2e/test_e2e_client_usage.py`、`src/backend/test/e2e/helpers/client_usage.py`。
  **逻辑/验收**：按e2e-test独立spec AC生成，测试允许/拒绝成对、合成专用资源前缀、接收到T+1与查询两种时长、重复补跑及旧tenant兼容；真实middleware测试明确环境，不能以mock冒充部署。
  **依赖**：T046、T036、T027、T050、T037、T058、T059。
  **覆盖 AC**：AC-01、AC-02、AC-03、AC-04、AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-12、AC-13、AC-14、AC-15、AC-16、AC-17、AC-18、AC-19、AC-20、AC-21、AC-22、AC-23、AC-24、AC-25、AC-26、AC-27、AC-28、AC-29、AC-30、AC-31、AC-32、AC-33、AC-34、AC-35、AC-36、AC-37、AC-38、AC-39、AC-40、AC-41。

- [x] **T052**：两仓门禁、E2E与特性审查
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：执行适当pytest/ruff/逐文件arch-guard，客户端行为/边界/typecheck/build/web pack/完整tests；记录API E2E、真实环境/DM8/真机未验收项，按sdd-code-review七维度审查修复。
  **依赖**：T051。
  **覆盖 AC**：AC-01、AC-02、AC-03、AC-04、AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-12、AC-13、AC-14、AC-15、AC-16、AC-17、AC-18、AC-19、AC-20、AC-21、AC-22、AC-23、AC-24、AC-25、AC-26、AC-27、AC-28、AC-29、AC-30、AC-31、AC-32、AC-33、AC-34、AC-35、AC-36、AC-37、AC-38、AC-39、AC-40、AC-41。

## 2026-12-02 复评修复（用户已指示“修复”）

- [x] **T060**：旧全局用户统计来源与同步回归
  **类型**：测试；**文件**：`src/backend/test/user/test_global_user_telemetry.py`、`src/backend/test/telemetry/test_legacy_user_sync.py`。
  **逻辑/验收**：无UserTenant表的真实SQL分页、全局统计固定Root、禁用用户旧口径、重复补跑、显式日期、同秒迟到与Root游标；外租户/未知来源拒绝。已有显式6/0旧ID保留、备用ID稳定且拒绝外租户占用，未刷新不可复制第二份Root计数。
  **依赖**：T037。
  **覆盖 AC**：AC-02、AC-05、AC-06、AC-08、AC-10、AC-39、AC-40。

- [x] **T061**：用户领域声明全局身份创建统计契约
  **类型**：实现；**文件**：`src/backend/bisheng/user/application/global_user_telemetry.py`、`src/backend/bisheng/user/domain/repositories/global_user_telemetry.py`。
  **逻辑/验收**：全局User身份创建沿用原数量口径，用户领域明确dataset统计归属租户1；仅导出ID/名称/创建时刻，keyset有界分页，不查当前/最早成员关系，无业务来源默认归1。
  **依赖**：T060。

- [x] **T062**：恢复旧用户增长任务
  **类型**：Worker；**文件**：`src/backend/bisheng/worker/telemetry/mid_table.py`、`src/backend/bisheng/telemetry/domain/mid_table/user_increment.py`。
  **逻辑/验收**：可信全局source契约、Root scope、稳定ID普通bulk、Root兼容游标和显式补跑；旧user_<id>若属外租户则保留，Root用global_user_1_<id>，未刷新时明确失败待重试；不新增入租人数，不回填或重归属已有ES。
  **依赖**：T061。

- [x] **T063**：新旧密码登录到实际logger回归
  **类型**：测试；**文件**：`src/backend/test/user/test_login_telemetry_scope.py`。
  **逻辑/验收**：登录免检查bypass及不同ambient tenant下，可信identity1/6正确写旧user_login；失败不能通过放松默认tenant规则解决。
  **依赖**：T011。
  **覆盖 AC**：AC-03、AC-05、AC-08、AC-39。

- [x] **T064**：登录调用方透传可信租户
  **类型**：实现；**文件**：`src/backend/bisheng/user/domain/services/user.py`。
  **逻辑/验收**：complete_password_login与旧兼容user_login传identity.tenant_id，公共logger保持未知/bypass归属拒绝。
  **依赖**：T063。

- [x] **T065**：采集接口外围凭证回归
  **类型**：测试；**文件**：`src/backend/test/dsh/test_usage_telemetry.py`。
  **逻辑/验收**：实际CustomMiddleware/admission/desktop_principal边界，无Cookie/旧Cookie/选中平台Cookie的有效Desktop bearer均成功；无bearer拒绝，相邻路径/方法不继承例外。
  **依赖**：T019。
  **覆盖 AC**：AC-04、AC-05、AC-08、AC-39。

- [x] **T066**：登记采集接口独立凭证入口
  **类型**：实现；**文件**：`src/backend/bisheng/utils/http_middleware.py`。
  **逻辑/验收**：精确POST路径登记，与CREDENTIAL route职责一致，不扩大免检查URL范围。
  **依赖**：T065。

- [x] **T067**：复评问题闭合与SDD记录
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：运行配对反例/主链路及受影响认证/旧看板回归、Ruff/逐文件arch；D1记录全局User与业务活动的统计归属区别，补任务审查与QA场景，41条AC不改。
  **依赖**：T062、T064、T066。

## 2026-12-02 PR CI修复（生成产物）

- [x] **T068**：平台英文/日文错误码产物同步
  **类型**：基础设施；**文件**：`src/frontend/platform/public/locales/en-US/api_errors.json`、`src/frontend/platform/public/locales/ja/api_errors.json`。
  **逻辑/验收**：仅由共享locale官方生成器同步17020～17025，不手改产物；产物与官方生成输出字节一致、内容与源一致。
  **依赖**：T003、T004。
  **覆盖 AC**：AC-38、AC-39。

- [x] **T069**：平台中文错误码产物同步
  **类型**：基础设施；**文件**：`src/frontend/platform/public/locales/zh-Hans/api_errors.json`。
  **逻辑/验收**：使用同一官方生成器同步中文六键，不改UI/组件。
  **依赖**：T002。
  **覆盖 AC**：AC-38、AC-39。

- [x] **T070**：Web客户端英文/日文错误码产物同步
  **类型**：基础设施；**文件**：`src/frontend/client/src/locales/en/api_errors.gen.json`、`src/frontend/client/src/locales/ja/api_errors.gen.json`。
  **逻辑/验收**：仅由共享locale生成器生成，错误码与平台及后端同源。
  **依赖**：T003、T004。
  **覆盖 AC**：AC-38、AC-39。

- [x] **T071**：Web客户端中文错误码产物同步
  **类型**：基础设施；**文件**：`src/frontend/client/src/locales/zh-Hans/api_errors.gen.json`。
  **逻辑/验收**：同一生成器同步六键，保持已有语言运行时及路径。
  **依赖**：T002。
  **覆盖 AC**：AC-38、AC-39。

- [x] **T072**：生成产物本地验证与CI问题记录
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：复现远端同一生成检查红测，运行官方build再check、i18n一致性、三语言字节/新增键断言及diff检查；D1/任务审查同步原因。远端CI与自动评审以PR当前head结果为最终合入依据，不将本地检查冒充远端通过。
  **依赖**：T068、T069、T070、T071。

## 2026-12-02 自动评审：ES不完整读取

- [x] **T073**：原始/分区/查询不完整页反例
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_incomplete_usage_reads.py`、`src/backend/test/telemetry_search/test_incomplete_analytics_reads.py`。
  **逻辑/验收**：timeout/failed shards、首/续页及空/非空页矩阵；拒绝有问题的HTTP200，分区扫描失败不调用bulk。
  **依赖**：T072。
  **覆盖 AC**：AC-02、AC-03、AC-08、AC-38、AC-40。

- [x] **T074**：分区扫描及raw读取拒绝不完整结果
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/mid_table/client_usage.py`、`src/backend/bisheng/telemetry/domain/repositories/client_usage_raw.py`。
  **逻辑/验收**：每页消费hits或判空前验证timed_out与_shards.failed，普通任务错误传播，不能删除旧日统计或标成功0。
  **依赖**：T073。

- [x] **T075**：管理统计事实读取拒绝不完整页
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/repositories/usage_analytics.py`。
  **逻辑/验收**：逐页验证ES完成状态，返回既有usage_dependency_unavailable，不对不完整事实做归并或成功0。
  **依赖**：T073。

- [x] **T076**：真实SDK隔离链路错误/保留/补跑回归
  **类型**：测试；**文件**：`src/backend/test/e2e/test_e2e_client_usage.py`、`src/backend/test/e2e/helpers/client_usage.py`。
  **逻辑/验收**：健康transport包含真实ES的timeout=false/failed=0元数据；在raw/分区/query三条实际SDK链路注入timeout/failed shards；旧文档保留，任务failed/API503，恢复后可补跑与正常查询。
  **依赖**：T074、T075。
  **覆盖 AC**：AC-02、AC-03、AC-08、AC-38、AC-40。

- [x] **T077**：ES评审修复记录与重审
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：配对红→绿、后端组合及SDK/API隔离链路、格式/架构与SDD追溯，补QA不完整读取场景；本地任务验证完成后，合入仍须另行确认PR最新head的远端CI/自动评审；未达标前不合入。
  **依赖**：T076。

## 2026-12-02 客户端自动评审：续跑归属

- [x] **T078**：内部续跑归属配对反例
  **类型**：测试；**文件**：`client:test/enterprise-usage-harness.test.mjs`。
  **逻辑/验收**：无主/受限根×claimed/pre-step×内部retry无RPC/空user共8拒绝；对应真实非空user/显式RPC重试8允许，保留原始轮数与next透传。
  **依赖**：T077。
  **覆盖 AC**：AC-03、AC-05、AC-08、AC-20、AC-23、AC-24、AC-41。

- [x] **T079**：统一插入与执行阶段直接所有者准入
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/usage-harness.js`。
  **逻辑/验收**：代际inputOwners仅用于隔离旧账号，不能授予owner；两路径共用非空user/显式RPC retry判定，保留foreign/旧代/子委派限制，内部续跑只继承已证明归属。
  **依赖**：T078。

- [x] **T080**：客户端归属修复说明与复验
  **类型**：验证；**文件**：`client:docs/bisheng-client-usage-telemetry.md`。
  **逻辑/验收**：语法、typecheck、核心/埋点及真实公开owner路径复验，完整回归与构建按影响执行；更新明确输入代际与owner凭证区别。
  **依赖**：T079。

- [x] **T081**：双仓最终复评追溯
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：D1/QA/任务与源码同步；已有自动意见配对修复并本地重审，最新head另行请求自动复审。合入前核验PR实时CI/评审；配额失败须如实披露，不把请求或本地任务完成称为自动通过。
  **依赖**：T079、T080。

## 2026-12-02 后端自动复审：管理路由与模型枚举

- [x] **T082**：真实看板路由租户范围回归
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_dashboard_scope_middleware.py`。
  **逻辑/验收**：实际挂载telemetry_search router，组件/枚举两入口覆盖超管选中1/6及普通用户忽略他租户选择；断言响应scope、ES谓词、管理头和请求后上下文恢复。
  **依赖**：T077。
  **覆盖 AC**：AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-39。

- [x] **T083**：实际看板管理前缀登记
  **类型**：实现；**文件**：`src/backend/bisheng/common/middleware/admin_scope.py`。
  **逻辑/验收**：将不存在的/api/v1/dashboard替换为真实/api/v1/telemetry/dashboard，沿用既有管理选择与普通用户范围；不扩大到telemetry采集或相邻路径。
  **依赖**：T082。

- [x] **T084**：模型枚举字段搜索契约回归
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_usage_mid_tables.py`。
  **逻辑/验收**：模型ID/名称两项注册维度必须同时支持keyword聚合和已注册single_char_analyzer的.text查询，捕获无搜索子字段导致空结果。
  **依赖**：T077。
  **覆盖 AC**：AC-09、AC-13、AC-39。

- [x] **T085**：模型ID/名称搜索子字段
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/mid_table/client_usage.py`。
  **逻辑/验收**：两个新模型维度沿用共享字符串.text/analyzer映射；不改既有keyword字段或枚举DSL；若试运行新表已有数据，通过原指定日T+1补跑更新文档，不涉及历史tenant回填。
  **依赖**：T084。

- [x] **T086**：自动复审问题与验证记录闭合
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：真实路由和搜索契约红→绿，组合追加admin管理中间件，更新D1/QA/L1与跨仓最新artifact；PR当前head CI及自动复审另作合入前最终门禁。
  **依赖**：T083、T085。

## 2026-12-02 Lite复审：结束后迟到旧turn

- [x] **T087**：旧turn结束后的迟到事件配对回归
  **类型**：测试；**文件**：`client:test/enterprise-usage-harness.test.mjs`。
  **逻辑/验收**：根隔离缓存保留/淘汰×重复旧end×新turn结束前/后8组合；旧model/tool不归新账号，当前owner正常内部retry可继续。原实现4失败/4通过。
  **依赖**：T079。
  **覆盖 AC**：AC-05、AC-08、AC-23、AC-41。

- [x] **T088**：保留已关闭旧turn的有界隔离标记
  **类型**：实现；**文件**：`client:packages/dsh-desktop-enterprise/usage-harness.js`。
  **逻辑/验收**：旧turn/end将marker转为closed tombstone而非删除，所有迟到片段仍拒绝；已关闭标记不再表示该session仍有旧执行，不污染当前owner内部续跑；不新增落盘或无界状态。
  **依赖**：T087。

- [x] **T089**：迟到turn修复复验与能力意见核实
  **类型**：验证；**文件**：`client:docs/bisheng-client-usage-telemetry.md`。
  **逻辑/验收**：配对红→绿后完整回归、typecheck/build/web pack和分发输入复验；核对Medium能力意见：既有契约只在连接建立时协商，30秒读本地账户/已有broker状态，运行变更需元数据刷新/重连，未承诺30秒远程探测。
  **依赖**：T088。

- [x] **T090**：Lite复审与两仓证据同步
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：同步D1、QA及最新客户端提交/验证，记录有效High与不适用Medium的依据；最终云端结果仍由PR单独核验。
  **依赖**：T089。

## 2026-12-02 后端Lite补充问题

- [x] **T091**：旧用户增长游标不完整响应回归
  **类型**：测试；**文件**：`src/backend/test/telemetry/test_legacy_user_sync.py`。
  **逻辑/验收**：超时/失败分片×空/非空4拒绝、正常空/非空2允许，保持Root/missing谓词。
  **依赖**：T086。
  **覆盖 AC**：AC-03、AC-08、AC-39。

- [x] **T092**：用户增长游标读取完整性检查
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry/domain/mid_table/user_increment.py`。
  **逻辑/验收**：读取hits/返回cursor前拒绝timed_out与failed shards，保留普通任务失败重试。
  **依赖**：T091。

- [x] **T093**：scope拒绝HTTP错误分类回归
  **类型**：测试；**文件**：`src/backend/test/dsh/test_usage_analytics.py`。
  **逻辑/验收**：实际403除code外还必须返回permission_error，无data且不访问query。
  **依赖**：T086。
  **覆盖 AC**：AC-08、AC-11、AC-38。

- [x] **T094**：scope拒绝沿用权限错误类型
  **类型**：实现；**文件**：`src/backend/bisheng/common/errcode/telemetry.py`。
  **逻辑/验收**：仅UsageScopeDeniedError显式ErrorType=permission_error，不改HTTP403/17022/clientCode或其他错误。
  **依赖**：T093。

- [x] **T095**：全响应预算与混合完整日零值回归
  **类型**：测试；**文件**：`src/backend/test/telemetry_search/test_usage_analytics_query.py`。
  **逻辑/验收**：8组实际响应递归计数校验预算边界，含全量row_totals/per_capita、前期、1/4指标；12组完整/缺失/失败日×空/非零×scope/member，空未知为null而已知小计保留partial。
  **依赖**：T086。
  **覆盖 AC**：AC-03、AC-19、AC-34、AC-35、AC-36、AC-38。

- [x] **T096**：预算覆盖全响应与完整空周期判断
  **类型**：实现；**文件**：`src/backend/bisheng/telemetry_search/domain/services/usage_analytics.py`。
  **逻辑/验收**：呈现前按实际metric格计入page/全量行/列/峰值/Token构成/前期，保持全量行契约；Token无事实只有全周期完整才确认0，部分非零仍partial。
  **依赖**：T095。

- [x] **T097**：Lite补充问题验证与SDD收尾
  **类型**：验证；**文件**：`features/v3.1.0-alpha2/001-client-usage-telemetry/validation.md`、`features/v3.1.0-alpha2/001-client-usage-telemetry/code-review.md`。
  **逻辑/验收**：红→绿、后端组合/最新客户端样本、质量与文档依赖闭合；已识别有效意见全部修复后按PR实时门禁合入。
  **依赖**：T092、T094、T096。

## 实际偏差记录

- 2026-12-02复评补T060～T067，只修复已指出的旧增长任务、登录埋点和外围凭证路径；共67项，测试/实现配对与依赖先后、文件归属已核对。原41条AC不改，QA增加3条仍待执行。

- T019/T046 文件装配细化 → design §4.9：两端点共用 dsh/api/usage_body.py；全局router统一注册，不改HTTP契约。
- T009 旧测试改为provider边界 → design §4.4/§5：保留cache/线程断言，取消旧无tenant全局bypass回退。
- T020 作为无业务依赖的settings基础设施前移；ID不变，不改变设计。
- T030/T041/T048/T051补充第二个实际测试文件；T053～T059补齐raw仓储、owning导出/租户枚举、dataset竞态及受影响旧fixture。细化后59项，覆盖所有双仓增量生产/测试文件，原52个ID不重排。
- 客户端补充企业说明docs/bisheng-client-usage-telemetry.md作为T021～T027回执；SDD当前快照/QA/审查及E2E覆盖/手动清单文档随T052同步。

## 任务评审记录

已执行21项清单评审，结论LGTM，见[tasks-review.md](./tasks-review.md)与[逐项依据](./tasks-review-evidence.md)。本文件不增加用户确认停点。

## 2026-12-03：默认采集开启修复

- [x] 用户已明确将项目默认值改为开启；沿热修复流程，保留显式 false 与原 start_date。
- [x] Settings 默认值、Compose 关闭示例及当前 design/e2e 前置同步。
- [x] 新增 5 项真实 YAML loader 回归均通过；同选择与未修改 alpha2 对比无新增失败。
- [x] Ruff、架构守卫及七维差异复核完成；既有模板夹具失败单列。
- [x] 109 临时采集复测结束后恢复原配置，未部署本次默认值代码。

详细结果：docs/reviews/dsh109-client-usage-txt-fix-20261203.md。

## 2026-12-04：模型名称来源修复（用户已确认方案）

- [x] 基于最新 origin/feat/3.1.0-alpha2=9152bf82ef 创建独立修复分支；保持既有 AC-03/09/18/39/40。
- [x] 原始 model_invoke 增单次 request_id；Chat 四种装饰器局部传递 ID，Native Responses 独立补齐同类事件。
- [x] 原 T+1 按租户/request/user/model 分批关联调用时名称，保留 Token/null/缓存及日重读规则；不扩计量 SQL 表、不增加历史回填。
- [x] 原实现 8 项红测确认问题；新增源读取、并发采集、Native SDK 与 HTTP 查询链路回归。
- [x] design 决策/契约/已知坑、QA 参考及手动清单同步。
- [x] 最终受影响选集457通过/10跳过；扩大回归与基线失败集合一致，新增23项通过。Ruff、架构检查与七维差异复核完成，报告见 docs/reviews/client-usage-model-names-fix-20261204.md。
