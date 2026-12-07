# 开发验证记录：客户端使用分析

日期：2026-12-02。双仓本地开发完成，SDD API隔离链路通过；真实环境验收状态为 **PARTIAL**。本记录区分自动验证、产品页面/真机验收与部署，不代表已发布。

## 交付范围与基线

| 仓库 | 独立分支 | 基线 / 配套提交 |
| --- | --- | --- |
| BiSheng | codex/alpha2-client-usage-telemetry | feat/3.1.0-alpha2：21c0c9a0843b497e1c3ca74b2f155b220facab4f |
| bisheng-work | codex/v140-client-usage-telemetry | V1.4.0：25173d401471f6e15e5b8cfe3d1d03d913a8ed24；实现：0a5d1dd9（含Host准入与关闭旧turn迟到隔离） |

实现了默认tenant上下文、三类元数据事件、Desktop/Headless企业采集、三张内置T+1中间表、四指标专用计算、固定API及旧组件/公式/枚举隔离。历史missing/null仅归租户1；未回填或核对生产用户映射。排除项与41条已确认AC未改变，无Gateway统计生产、SQL统计账本、投影版本或持久采集队列。

## 后端结果

运行环境：Python3.11.13，使用现有项目venv；工作目录为独立工作树的src/backend，PYTHONPATH=当前目录。未安装或变更依赖。

修复后最终组合回归 **602 passed / 27 skipped / 0 failed**。选择包括telemetry、telemetry_search全目录，公共logger/cache/原前缀事件、两条新HTTP、既有DSH用量contract/repository/dispatch、外围认证中间件、platform_auth全目录、新旧登录、全局用户统计、上传统计授权、Flow租户DAO及新E2E。跳过项包括现有真实ES/DSH依赖条件测试，本轮未把它们算作已验收。以下命令保留实际选择，现有环境不具备的项目由原有skip条件明确跳过：

```bash
PYTHONPATH=. E2E_CLIENT_USAGE_OWNER_EVENTS=/private/tmp/bisheng-client-usage-public-owner-events-final-20261202.json python -m pytest \
  test/telemetry test/telemetry_search \
  test/common/test_telemetry_thread_context.py test/common/test_telemetry_user_context_cache.py \
  test/common/test_telemetry_event_data_keys.py \
  test/user/test_global_user_telemetry.py test/user/test_login_telemetry_scope.py \
  test/user/test_child_tenant_admin_login.py test/user/test_account_login_rules.py \
  test/dsh/test_usage_analytics.py test/dsh/test_usage_telemetry.py test/dsh/test_telemetry.py \
  test/dsh/test_usage_repository.py test/dsh/test_usage_contract.py test/dsh/test_usage_dispatch.py \
  test/dsh/test_middleware.py test/dsh/test_native_responses_middleware.py \
  test/dsh/test_content_safety_middleware.py test/platform_auth \
  test/security/test_upload_telemetry_authorization.py test/workflow/test_flow_dao_tenant_isolation.py \
  test/e2e/test_e2e_client_usage.py test/admin/test_f114_scope_middleware.py \
  test/admin/test_admin_scope_middleware.py::TestManagementApiDetection::test_management_configuration_still_uses_scope \
  test/admin/test_management_view_filtering.py::test_prefix_boundaries_exclude_business_and_rpc_routes -q
```

该artifact来自客户端最终真实公开Hook owner路径，仅含元数据；其原始DTO先原样校验，再统一平移至隔离历史日，保留相对时差。未提供ENV时只跳过这一可选跨仓样本用例，其余套件仍可运行。客户端44 Hook/7队列/6 Desktop传输共57项专项在最新完整回归中通过（完整5260通过/11跳过/1原生时序失败）；本轮Node24真实公开样本另复跑后端E2E16项通过。

| 检查 | 结果与边界 |
| --- | --- |
| Python代码格式 | 83个相对基线变更Python文件全部ruff format --check通过 |
| Ruff | 78个文件全通过；5个已修改旧文件保留基线诊断，86→84，同(code,message)多重集无新增。主要为旧component/init及既有Enum升级建议；不能称全仓ruff无问题 |
| 架构门禁 | 56个变更生产Python文件逐文件传参执行arch-guard，全部通过；未将无参退出当通过 |
| 文档和任务元数据 | 97个ID唯一、DAG无环；全部增量生产/测试文件有任务归属；41条AC正文与确认版本完全一致；44条QA主表严格八列，仍待QA执行；三语言错误键唯一且一致 |
| 独立审查后修复 | 同步/异步logger混用客户端初始化；真实ES SDK response.body解包；缺tenant且有效dynamic:false时在PUT前拒绝危险mapping。最后一项独立重审14 passed，已关闭，无残余高/中代码问题 |

提交后边界复核另复现极端年份转换/日分桶OverflowError：6个新增参数化反例先红，再统一在DTO验证UTC、Shanghai整日和上一周期的可表示性；16项输入/HTTP专项通过，当时组合为280通过，随后本次修复扩展至498通过。非法日历范围返回17023，不访问查询依赖。

## 历史复评三项问题的修复与重审

用户本轮“修复”授权后新增T060～T067，未改变原41条AC。新增配对反例先红后绿；首次修复专项24项通过，随后补充目标ID归属/刷新边界，最终组合498项通过。

| 原问题 | 修复 | 验证事实 |
| --- | --- | --- |
| P1：旧sync_mid_user_increment直接停产 | owning用户应用明确旧global_identities统计范围归Root，恢复原全局User创建数量；不是用户本人的租户归属，也不改为成员入租指标 | 真实SQLite只有User、没有UserTenant表；分页包含禁用身份，排除end边界，保持同秒完整。worker重复补跑、显式日期优先、Root兼容游标、重读末秒通过 |
| P1：登录bypass下普通logger拒绝未知tenant | 新旧密码登录均传已验证identity.tenant_id，保留公共logger的拒绝规则 | 实际UserService→公共logger→ES.index路径，tenant1/6与ambient7/bypass组合4项通过，未改写调用方context |
| P2：旧Cookie抢先拦截Desktop凭证 | 外围DSH_CREDENTIAL_ROUTES仅补精确POST /api/v1/dsh/telemetry/events | 实际CustomMiddleware/admission/desktop_principal/ingest路径3种Cookie组合通过；Cookie-only仍为DSH 401，相邻路径和GET不继承例外 |

旧全局表写入只复用归Root的user_<id>；已有显式6/0旧行保持，Root新事实另存稳定global_user_1_<id>。存在性仅取ID，归属由有界Root/非Root查询证明；备用命名空间若外租户占用则拒绝。mget实时可见、search未刷新时明确失败待重试，不生成第二份Root计数。12项旧用户任务/ID专项通过；沿用普通T+1，没有投影、CAS、用户映射核对或生产回填。客户端源码本轮未变，先前33项专项及构建结果继续作为该配套提交的历史证据，本轮未重跑客户端全套。

## 客户端最终结果

配套提交0a5d1dd9，共14文件全部在企业白名单；本轮只改usage-harness.js、对应测试和说明，没有对外类型变更。原f72结果及失败过程保留在客户端说明的历史部分。

| 检查 | 本轮最终结果 |
| --- | --- |
| 自动评审修复 | Host准入与关闭旧turn两项High已修复；16准入配对和8迟到组合，44 Hook通过。旧turn marker有界保留，根隔离缓存淘汰后仍拒绝迟到执行 |
| 完整npm test | Node24.15.0/Office Python3.12.14，515文件中510通过/4跳过/1失败；5272用例中5260通过/11跳过/1失败，57项埋点专项通过；唯一失败是未改动原生sidebar resize的鼠标move/up时序，随后基线/当前各2通过 |
| 环境错误保留 | 默认Node及node@24链接实际均为25.6.1，首轮11个localStorage失败；一次重复错误环境运行及时停止。使用本任务已有且确认为24.15.0的Node后完整通过，无产品/断言变更 |
| 公开Hook/Headless owner | 真Cordis/SessionStore/AgentLoop/enterprise.apply及第三方合成模型，原Desktop bearer；连接路由与HTTP为合成fixture，未启动完整Headless/浏览器 |
| Desktop broker | 真实随机回环、临时vault；白名单/限额/401刷新及二次拒绝/注销世代隔离在完整套件通过 |
| 类型/语法 | Node24 typecheck、usage-harness.js node --check与diff检查通过；typecheck不覆盖JS行为 |
| Desktop/Web | Node24 npm run build、web:pack及launcher --version通过，darwin/arm64；分发8份JS/声明与源逐字节一致，使用包内Node导入enterprise.apply成功 |
| 边界门禁 | PR相对V1.4.0的14文件通过官方checkPaths；全分支仍因V1.4.0既有.tmp-work/create_holiday_notice.py删除失败。未恢复个人脚本、改门禁或触发规则 |
| 云端CI | V1.4.0不在既有workflow触发列表，PR为0项checks，不能称云端通过；本地完整回归覆盖CI核心选择 |

本轮Web归档bisheng-web-runtime-darwin-arm64-1796193667357.tar.gz，SHA256为23566aebc4f231b27602f657518b9e8f1b303caa61720feed65bc3a932b81896；仅本地构建，不发布/部署。日志为/private/tmp/bisheng-pr212-node24-full-test-20261202.log、bisheng-pr212-node24-typecheck-20261202.log、bisheng-pr212-final-{build,webpack}-20261202.log、bisheng-pr212-final-package-inputs-20261202.json，跨仓最新样本为bisheng-cross-repo-final-e2e-20261202.log。

逐条41条AC分类与方法追溯见[e2e-coverage.md](./e2e-coverage.md)。

## API E2E的实际边界

按e2e-test执行并生成了[test_e2e_client_usage.py](../../../src/backend/test/e2e/test_e2e_client_usage.py)及专用[helper](../../../src/backend/test/e2e/helpers/client_usage.py)。实际路径为：HTTP → DTO/公共logger/前缀序列化 → raw repository → 真实DshModelCall SQL导出 → 日分区replace/bulk → query_usage/ES repository/reducer → HTTP响应。

采用真实同步/异步ES Python客户端，但transport终止于套件独立内存节点；SQL使用真实DshModelCall的独立SQLite。身份、组织目录、Redis为明确边界替身；不是在线登录、OpenFGA、真实ES服务或Celery部署验收。setup/teardown只清理e2e-client-usage前缀和fixture私有存储，无外部flush或共享索引删除。成功按现有resp_200断言；新DSH错误精确断言HTTP状态和字符串ClientCode，未强改成技能旧模板的数值错误envelope。查询接口本身为POST，用后续查询HTTP校验落地结果，未为测试增设GET。

artifact模式：**16 passed**。无artifact模式与基础测试组合：78 passed / 1 skipped；默认skip明确为可选跨仓样本。已确认：

- 同成员两个并发根各600秒，绝对1200秒、相对600秒；子Agent不重复累加。
- 失败调用实际Token1200，三分400/600/200；写缓存未知、拆分矛盾、全未知和缺支持状态分开表达。
- missing/null只归1，0不默认、子租户只显式匹配；历史用户/挂载目录边界、配对403。
- 等长前期、全域排序/分页/峰值、DIRECT/SUBTREE、多部门/当前同一人均分母、跨日等待扣除/小时半开交集。
- 同日补跑、过时ID删除、bulk失败再补跑、空日与失败摘要可诊断，不重放模型或扣费。
- 最终客户端四事件样本：原始轮数1，两时长均0.006秒。

AC分类：01～22、24～38、40～41的数据行为由API隔离链路与专项服务测试覆盖；09的旧组件/公式/枚举入口另由tenant_scope_queries及adapter回归；23的内部来源抑制由客户端真实公开Hook专项；39由旧用量/旧模型聚合测试。没有新增整页UI的AC；04/11/22/23/26的真机表现与旧组件界面交互另留[e2e-checklist](./e2e-checklist.md)，不得把它们标为已执行。

## 限制与交接

- 采集开关client_usage_telemetry.enabled默认false，start_date默认null；部署后须设定实际启用日。关采集不禁历史查询或手动补跑；三项任务沿用内置Beat/Celery 00:30，显式日期范围优先。未执行发布、PR、推送、合入或生产修改。
- 旧全局User数据集沿用原身份创建数量，由owning应用显式声明统计范围为Root；它不代表这些用户本人都属于租户1。Root旧新增/总用户数继续生产；子租户不读取这份全局表。app/knowledge/raw及新业务活动仍使用可靠源tenant。既有显式其他租户/0记录不重归属，无新人数卡片、用户映射推断或历史回填。
- 原普通遥测允许丢失，closed/gap与capture不构成完整采集证明。共享Host下没有访问者Desktop凭证接缝的foreign/未知liveshare执行不由Host代发，混合turn保留已确认提交并标capture_gap；未新增多用户凭证池。
- 首版资源预算已验证错误路径，尚无生产规模性能SLA。真实ES/Redis/Celery/MySQL/DM8、Linux中央回归、完整Headless/浏览器、Windows、真实Electron发送/审批UI及正式安装包仍待测试环境验收。
- 未进行生产tenant回填或用户映射核对。已有未索引显式tenant的危险schema会拒绝统计而非误归租户1；普通索引缺字段可用additive mapping和读端默认规则，无全量扫描更新。

## 原始本地证据

本轮日志保留在/private/tmp：bisheng-client-usage-backend-final.log、bisheng-client-usage-arch-final.log、bisheng-client-usage-quality-style-final.json、bisheng-client-usage-vitest-final-source.log、bisheng-client-usage-focused-all.log、bisheng-client-usage-typecheck-final.log、bisheng-client-usage-build-final.log、bisheng-client-usage-webpack-final-retry.log、bisheng-client-usage-native-overlay-recheck.log、bisheng-client-usage-boundary-final.log。源码和本文支持复验，临时日志/产物不作为必须存在的运行依赖。

本次复评修复日志：/private/tmp/bisheng-usage-fix-red.log（修复前14失败/8通过）、bisheng-usage-fix-cursor-red.log、bisheng-usage-fix-owner-red.log、bisheng-usage-fix-user-owner.log（12通过）、bisheng-usage-fix-final-regression.log（498通过/27跳过）、bisheng-usage-fix-final-quality.json及bisheng-usage-fix-metadata.json。临时证据不随源码提交；上方命令可重新生成验证结果。

## PR CI复验：共享语言产物（2026-12-02）

PR #2853在head 57f06c8的Frontend Quality失败于“Shared locale artifacts in sync”，后续lint/typecheck尚未执行；任务不是后端回归失败。已在本地用同一脚本复现6份生成产物落后：platform三语言api_errors.json及client三语言api_errors.gen.json。

运行官方生成器node src/frontend/packages/locales/scripts/build.mjs，只生成新增17020～17025六键，共6文件/36新增行；再次--check、node src/frontend/scripts/check-i18n.mjs通过。逐语言校验两产物与官方生成输出字节一致、解析后与源内容完整一致、原有键值未改，git diff --check通过。未改变语言源、UI、租户查询/采集代码、依赖或门禁配置。新增T068～T072，原41条AC和QA35条不变。

红测日志/private/tmp/bisheng-usage-ci-locales-red-20261202.log；云端失败任务见https://github.com/dataelement/bisheng/actions/runs/46806101529/job/143204390471?pr=2853。本记录完成本地验证；推送后仍须核对PR最新head的远端CI及自动评审，不把前次失败、skip或本地检查写成云端通过。

## 自动评审ES读取修复（2026-12-02）

Copilot对raw读取、目标分区扫描、管理事实查询分别提出HTTP200可能超时/分片失败的三项High意见，均确认有效并修复。三个入口每页在读取hits/判空前检查timed_out和_shards.failed；raw/分区按既有RuntimeError失败路径传播，query按既有17025/usage_dependency_unavailable返回503。无新错误码、SQL表、快照/投影或强一致性机制。

新增24个首/续页×空/非空×超时/分片失败反例，修复前24失败，修复后通过。新增6个实际ES SDK transport链路：旧日统计存在时注入两种失败标志，验证旧ID不删除、任务failed/API503，恢复后指定日重跑与查询正常。正常ES替身补上timed_out=false和failed=0；测试目标限定拥有完整采集证据的成员42。六条链路修复前失败；最终专项30通过。

最终后端组合528 passed/27 skipped/0 failed（包含上述30新增用例和artifact模式E2E16项）；82个Python格式通过、56个生产文件arch-guard通过；77文件Ruff全通过，5旧文件84项无新增。新增T073～T077，当前77任务，QA36条仍待执行，原41条AC不改。记录：/private/tmp/bisheng-usage-pr2853-incomplete-red-20261202.log、bisheng-usage-pr2853-es-e2e-red-20261202.log、bisheng-usage-pr2853-incomplete-green-20261202.log、bisheng-usage-pr2853-final-backend-20261202.log、bisheng-usage-pr2853-final-quality-20261202.json。

客户端同一f72提交本轮补跑CI核心19文件+埋点3文件，共22文件625项通过。对原生截图测试另外导出V1.4.0的测试/配置/work-ui-client/package.json（四份输入与PR字节一致），共享同一依赖：基线1项及PR1项均通过；不是在干净基线跑完整套件，不将先前完整回归1失败改写成全套通过。全分支boundary的.tmp-work删除在25173d4已存在，PR相对基线对此路径无变更。没有修改客户端源码或门禁。

38da8a7语言产物修复后GitHub已显示1项Frontend Quality成功；本轮ES修复提交后仍须核对最新head的CI与Copilot重审后才能合入。客户端V1.4.0不在现有CI触发分支列表，不能将Checks0称为远端CI通过；其补跑证据为上述本地等价核心回归。

## PR自动复审：实际看板范围与模型枚举（2026-12-02）

Copilot第二轮确认前述三个ES不完整读取问题已解决，提出1项High真实看板管理前缀错误与此前漏报的1项Medium模型搜索子字段缺失，均有效。管理前缀改为实际/api/v1/telemetry/dashboard，只覆盖该路由；真实挂载router的组件/枚举HTTP测试覆盖超管选1/6及普通用户自身6，断言scope谓词、管理头和请求后恢复。模型ID/名称维持keyword聚合，增加共享single_char_analyzer的.text。若试运行新模型表已有文档，按原日期参数补跑相应日即可；不做历史tenant回填。

8项新增反例在修复前均失败，修复后两文件17项通过。组合选择在原528上追加这8项、F114管理中间件34项及既有配置/邻接路径6项，最终576 passed/27 skipped/0 failed。未改既有管理权限模型或既有看板metric意义。红/绿日志为/private/tmp/bisheng-pr2853-dashboard-{red,green}-20261202.log，组合为/private/tmp/bisheng-pr2853-final-combined-20261202.log。

T082～T085本地完成；客户端T078～T081与最终跨仓证据继续收尾，当前head远端CI与自动复审必须在合入前重新核验。

## 本轮收尾状态与外部门禁

T078～T086本地全部完成，86任务/L1及39条待执行八列QA同步，41条确认AC未改。最终代码质量为83 Python格式通过、78文件Ruff通过/5旧文件84项无新增、56生产文件arch通过；元数据及质量回执为/private/tmp/bisheng-usage-final-{metadata,quality}-20261202.json。

后端3968f01已核实GitHub Frontend Quality为1项成功；Balanced后续Copilot请求因账户额度不足未能审查，已按页面建议请求Lite。客户端修复推送后也须核验其最新请求；自动复审不可用不写成通过，已有有效意见均已配对修复并由主Agent本地重审。最终PR实时状态与合并记录在PR描述更新，不为更新CI结果反复改代码。没有变更分支保护、付费来源或安全门禁。

## Lite补充意见最终复核（2026-12-02）

有效意见：客户端旧turn/end后marker删除（High），后端旧用户增长cursor部分ES响应（High）、scope403错误类型（Medium）、响应预算遗漏全量指标图（Medium）、多日空Token只凭部分成功日确认0（Medium）。均已完成配对修复。后台cursor保留Root/missing谓词，超时/失败分片不返回cursor；17022明确permission_error；响应呈现前计每个实际MetricValue，含重复列、全量row_totals/per_capita、峰值、Token构成与前期，不截断全量行；空Token范围只有所有日完整才确认0，可靠非零小计仍partial。

后端新增6个cursor控制/反例、12个混合日零值/非零/scope/member/前期场景、8个实际返回递归计数预算边界，另补既有403的类型断言。所选红测17失败/11通过，修复后相关3文件75通过，最终组合602通过/27跳过/0失败。日志/private/tmp/bisheng-pr2853-lite-{red,green,final-combined}-20261202.log。83 Python格式、78 Ruff、56生产arch通过；5旧文件84项无新增。

客户端旧turn反例为4失败/4通过，修复后44 Hook（含8新场景）通过，完整5272例中5260通过/11跳过/1未改动原生拖拽时序失败。相同Node24和依赖，导出V1.4.0四份原生测试输入逐字节相同，基线/当前串行各2通过；不是干净基线全量对照，不把最新全套改写为0失败。typecheck/build/web pack/launcher及8份分发输入、移除任务staging后的包内导入均通过；新归档SHA为23566aebc4f231b27602f657518b9e8f1b303caa61720feed65bc3a932b81896。日志/private/tmp/bisheng-pr212-late-turn-{red,green,full-test,typecheck,build,webpack}-20261202.log，配对证据bisheng-pr212-resize-baseline-20261202.json及bisheng-pr212-late-turn-package-inputs-20261202.json。

Medium要求每30秒远程刷新能力不适用：原f72客户端说明已明确本地连接状态检查与运行变更需元数据刷新/重新登录；代码连接建立协商，Desktop读取既有broker状态，Headless同connection不反复拉远端。D1补充相同实现边界，未新增热刷新。服务端disabled入口仍503拒绝采集（已有真实HTTP测试），不影响历史查询。

97任务/L1本地完成，44条严格八列QA仍待执行，41条确认AC未变。本次修复后由主Agent对新增差异作本地增量重审；没有宣称Copilot批准最后修复提交。已有最后自动结论与全部有效意见均已核对并修复，合入前只按仓库实际CI/冲突状态核验，不新增未配置的自动批准门禁，也不更改分支保护或付费配置。
