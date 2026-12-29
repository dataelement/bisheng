# Issue 170 / N20：direct rename 原子化计划与测试先行

## 本地GREEN候选进度（RED检查点之后）

主线程在 `37aa5a0b9d` 固定测试后明确授权本地生产实现。仅两个direct入口和session-bound repository helper已实现，固定核心6项GREEN，新增边界后59项通过；五个变更函数行62/62、分支24/24覆盖。审批准备/cutover原语双向真实空间锁互斥4项通过，不声称完整外部saga验收。未提交、未推送、未访问105。详见[GREEN报告](atomic-rename-170-green.md)；下文原授权/待办保留为测试检查点历史，最新状态以本节和GREEN报告为准，双轮独立审查、相关组合、合并及105 DM门禁仍未完成。

## 状态、授权与结论

来源：[Issue 170](https://github.com/dataelement/bisheng-enterprise/issues/170)，由主线程创建隔离worktree `bisheng-rename-170` / `fix/170-atomic-rename`，base为1539a8e6。当前授权仅测试/夹具和本地RED；不写生产代码、不提交推送、不访问105或既有DB。后续生产实现须主线程独立复核并明确推进。用户本轮明确使用Codex、不调用Claude；本文件由当前Codex会话基于源码和实际本地RED整理，不声称已完成独立双轮审查。

方法已闭合：只改两个direct rename的DB临界段，使同空间锁、当前资源读取、原判重和UPDATE在同一session/事务内；复用现有KnowledgeSpaceMutationRepository空间行锁。审批executor保持原执行链，绝不回调新的direct包装器。不改unique/migration、move、upload、审批流程、模型配置、依赖、公开工具schema或HTTP接口。

已有AST受控RED只是缺陷证据，不能当首次候选service集成RED或真实DB锁证明。合并门槛另需候选真实Service/Repository回归及真实数据库双连接证据。N20当前仍blocked。

## Issue170测试DB设计更新

主线程已确认本机Docker Linux及本地MySQL镜像可用。本轮只读核对desktop-linux为本机named pipe，固定镜像完整内容ID为 `sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b`（linux/amd64）。禁止pull，禁止使用浮动tag解析后的其他镜像。本机3306已有监听，不连接它；不走105锁probe。

- 测试夹具独占新容器：唯一 `codex-n20-170-<random>` 名称，标签含task=170、随机run token及test-owned=true。仅绑定127.0.0.1随机宿主端口到3306，不使用已有容器、固定3306、host network或host bind mount。
- /var/lib/mysql使用有界tmpfs；不创建宿主目录、数据卷或hostmount。只在该临时DB里用实际ORM定义创建必要表与合成行，DDL/DML绝不发向105或既有DB。
- root与测试用户密码随机生成，仅留父进程内存及传给docker subprocess的环境；argv只传环境字段名，不放值、不写env文件/DSN配置/日志。Docker inspect仅查询ID、name、image、labels、port、mount类型，绝不输出Config.Env或原始日志/异常。
- 当前已有aiomysql/PyMySQL，不安装依赖。SQLAlchemy真实engine echo=false/hide_parameters=true；真实Service/Repository正常import，使用实际AsyncSession与两独立物理连接，不能借SQLite/StaticPool或SQL Capture替身。
- 运行前校验本机Docker context和固定image，启动后校验完整自建ID、名称、镜像、loopback映射、tmpfs和标签。就绪探测有界；Python网络仅允许新容器随机loopback端口，不接其他DB、模型或105。
- finally先关闭SQLAlchemy连接和engine，再仅按完整自建ID且重新核验name/image/task+run标签后回收。不得按前缀批量删除、prune或操作既有容器/volume；核验失败留下明确cleanup-blocked，不盲删。
- RED为候选工作树正常导入的原始共享Service文件/目录rename，真实SQL count后受控同步，再允许实际UPDATE不同ID；两项应失败在最终同名数量2，串行对照应判重拒绝。
- row-lock对照通过真实Repository锁空间，验证不同连接在首事务释放前阻塞、commit/rollback后有界继续，以及不同空间正对照。当前阶段仅测试，不实现原子rename修复。
- 核验DM8仍单列，不把本地MySQL证据说成DM8运行通过；现有DM8模板NotImplemented不可计入通过。

仓内复用来源：默认conftest及open_api/conftest都是SQLite夹具；F086真MySQL测试可参考多连接观察方法，但其SQL Capture/外部传入容器不能替代本次独占生命周期与实际Service导入。用户提供的只读unit配置只含空对象，进程内使用；不修改任何产品配置。测试完成后交主线程独立复核，不自动进入生产实现。

## 1. 固定证据

参考对象：`1539a8e6d483d71a71914839e7f9c13312d439ed`。下列审批及direct相关文件已与该Git对象逐字核对（仅换行归一化），没有依据未确认的运行DDL作承诺。

- KnowledgeSpaceService.rename_folder：service.py:3906，COUNT在3914，旧独立UPDATE在3925。
- KnowledgeSpaceService.rename_file：service.py:4658，COUNT在4678，旧独立UPDATE在4686。
- SpaceFileDao.count_folder_by_name：knowledge_space_file.py:80；同空间、同父路径、目录类型，排除隐藏项及自身。
- SpaceFileDao.count_file_by_name：knowledge_space_file.py:99；同空间文件名称，**不按父路径**，不擅自增加隐藏过滤。
- KnowledgeFileDao.async_update：knowledge_file.py:435，另开session并commit/refresh。
- request_change无审批分支：knowledge_space_file_change_service.py:214/222/311；没有外层request事务持有。
- GUI目录/文件入口：knowledge/api/endpoints/knowledge_space.py:763/860，同一request_change；工具组合：bootstrap/open_api_knowledge.py:13。

路径均相对`src/backend/bisheng/knowledge/domain/`，service.py指services/knowledge_space_service.py；仓库根目录为`C:/Dev/projects/dataelem/cofco/bisheng-native-166`。

受控RED见同目录`n20_interleaving_red.py`：file/folder均COUNT 0/0后更新不同ID，最终同名数2；两项并发RED、两项串行对照通过。未将DAO替身或AST方法抽取当数据库集成。

## 2. 最小文件范围

生产文件只计划：

1. `src/backend/bisheng/knowledge/domain/services/knowledge_space_service.py`：两个rename方法改用共享原子流程；可增加一个仅供这两个入口调用的private编排helper。方法公开签名及返回类型不变。
2. `src/backend/bisheng/knowledge/domain/repositories/knowledge_space_mutation_repository.py`：增加session-bound的direct rename判重/变更能力，复用现有lock_space/get_formal_file；不得让helper自行新建session或commit。现有审批build_rename_manifest/apply_rename_cutover/_name_conflicts不改调用关系及语义。

测试计划：`test/knowledge/test_n20_rename_service_integration.py`、`test/integration/test_n20_rename_db_lock.py`，以及既有审批executor用例的最小补充。必要的测试DB夹具限定测试目录；不改生产依赖、应用配置或SQLite行为。

文档联动：实现时同一提交更新PROJECTWIKI/CHANGELOG、已有rename说明和错误知识库；本轮不修改这些受控文件。Issue和分支均由主线程创建，本计划不预编编号。

## 3. direct同session执行顺序

1. 沿用可信login_user与服务端tenant；按现有资源读取/权限入口先做授权，不让模型或HTTP请求传入操作者。未授权调用在取得写锁前失败，不扩大可见范围。
2. 记录原资源的space ID用于锁定位；打开**一个新session、一个显式transaction**。先用现有repo.lock_space(tenant_id, space_id)锁Knowledge空间行，再在该session对当前资源for_update读取。
3. 核对锁得的空间存在/type=3且tenant匹配，当前资源存在、kind和space不变；不能在持有旧空间锁时改锁另一个空间。必要冲突沿用现有错误语义。权限/隐藏状态、后缀和web-link名称规则保持现状，不借本次修复扩大N21承诺。
4. 在该session内执行原判重谓词的**current read**。可选择同session的SELECT匹配ID FOR UPDATE，不使用可能复用旧snapshot的普通COUNT；不得只锁源ID或只锁目标名称查询结果，因为不同源竞争同一空名称时不存在可锁的目标行。
5. 原子更新当前资源：folder只改原名称字段；file保留普通后缀校验及web-link标题metadata行为。DAO原有必要字段规范化、server-generated更新时间/返回值约定须逐项核对，不顺带调整其他业务字段。
6. 同session flush/必要refresh取得返回快照，commit成功后才退出临界段。不能调用旧另开session的count/async_update，不能内层commit后外层还持锁；不能返回已成功但事务还未commit。
7. **空间锁释放后**，执行原post-commit行为：file的成功状态chunk rebuild、父目录更新时间、空间更新时间；folder的空间更新时间。原有异常/unknown与禁止自动重试语义保持。post-commit异常不假称DB回滚。

无新增HTTP/MCP字段、无数据库结构变化、无业务数据迁移。冲突码沿用folder 18012、file 18023，不发明新锁错误码。

## 4. 审批executor关联与nested-deadlock闭合

已核实当前调用链：

- 审批准备：KnowledgeSpaceMutationExecutor._execute_rename_or_move，mutation_executor.py:507起，在一个session.begin内先锁request行；_build_non_upload_manifest(:1213)在:1220调用mutation_repository.lock_space，然后build_rename_manifest(:1224)锁资源。
- 审批验证：_validate_non_upload_execution(:2362)在:2381使用**传入的同一个repository/session**执行lock_spaces，然后构造可信申请人并调用service.authorize_file_change。后者只授权，不调用rename_file/rename_folder。
- 审批cutover：_cutover_non_upload_mutation(:1243起)锁request，validator锁space/resource，随后锁execution steps，并调用repo.apply_rename_cutover(:1311)。该repo方法(:616)直接修改、flush；没有再调用direct service或另开session。
- coordinator(:693)调cutover_verified_mutation，worker调mutation executor；同样没有direct rename回调。

因此设计上：

- **新原子helper只接入两个direct方法**；不接入authorize_file_change、审批validator、build/apply manifest或worker。审批已有锁的session不会进入另一个session来申请同一空间锁。
- direct锁序固定space→resource→判重/UPDATE；不在持锁期间触碰审批request/outbox/step行，不调用request_change或审批executor。审批原有request→space→resource→step锁序保留；在同一session重复锁本已持有的space行不等于跨连接嵌套。
- 若以后复用更低层判重代码，只允许显式传递caller-owned session的无commit repository函数；不引入隐式“检测已有事务就跳锁”或ContextVar跳锁。
- 不把DB锁放在request_change外层再await direct_executor：这会使内层新session对同一space自等待。也不把新helper放到authorize_file_change：审批validator当前持锁时会调用它，这是明确禁止的接线。
- direct与审批**同一物理Knowledge行**上的锁可互斥，不能换成另一张锁表、Redis key或独立进程锁。现有lock_space/lock_spaces见repo:82/101。

必须有回归证明：审批准备/cutover调用时，把新direct helper设为“被调用即失败”的spy，实际审批repository/session仍走真实实现；两方向direct先持space、审批先持space均能在释放后完成，不出现第二个session嵌套申请、锁序反转或双commit。此结论限源码调用链，真实DB并发门禁不可省。

## 5. 候选真实Service集成RED/GREEN

实现前先在主线程新分支补用例，**正常import候选KnowledgeSpaceService**，真实构建对应GUI/request_change direct流程及MCP适配层。不使用AST选取、复制Service、Fake Service、Fake Repository、假DB session或把count固定返回0。

允许隔离FGA/worker等外围端口，使用合成可信操作者；Service、repository、SQLAlchemy session、名称查询及UPDATE必须真实。真实DB用两个独立物理连接，不可StaticPool共用一个连接。

- RED：在旧候选真实名称查询返回后的测试观察点拦住第一请求，让第二请求也完成真实判重后再释放；观测真实SQL与两次UPDATE，file/folder各复现同名2。只用测试事件/端口观察，不给生产插入同步barrier。
- GREEN：改为在空间锁申请前同步两个请求；第一事务持锁时第二请求不能进入判重/UPDATE；第一commit后第二current read得到冲突；一完成、一现有重名拒绝，两原ID仍在。不能把“双方COUNT后barrier”强加给正确串行实现，否则测试本身会死锁。
- 分别覆盖同名、不同名、同父/不同父目录、文件跨父目录仍全空间判重、跨空间不阻塞、取消/回滚释放、错误码不变、同tenant不同操作者、跨tenant拒绝。
- 保留no-op、后缀/网页标题、隐藏目录、权限拒绝、审批pending/approve/reject/withdraw、工具unknown、目录后代ID/path及worker dispatch时序。

## 6. 真实DB锁门禁（必须独立留证）

现有test/conftest.py的sync/async DB都是SQLite内存夹具，不能用于该门禁。test/integration/test_cursor_dm8_e2e.py的DM8 fixture仍NotImplemented，不能将其skip当兼容通过。

先由主线程确认可用且授权的隔离MySQL/DM8测试库、驱动及实际表版本，连接只通过测试环境变量/既有安全helper读取，不写入源码、日志或报告。若没有真实DB，标记**环境阻塞**；不能靠SQLite、SQL编译文本、Mock锁、全skip或105有限race替代。此时不得宣称N20可关闭。

最小独立锁probe：

1. 验证实际dialect/driver、目标Knowledge表事务能力与测试资源范围，排除SQLite/StaticPool/同物理连接。公开报告只记类型、版本、布尔和计数，不记DSN、连接ID、账号或资源ID。
2. 连接A新事务通过**真实repo.lock_space**锁独占合成space。连接B证明SQL已进入driver后申请同一行，在A未释放时保持等待；A commit与rollback分别测试，释放后B有界完成。
3. 加阳性对照：B锁另一个合成space应能完成，避免把连接池或调度阻塞误认为行锁。锁等待与总时限均有限，finally rollback/close，不留长事务，不无限重试。
4. 在该库运行候选真实Service双请求GREEN，记录顺序和结果。再运行direct与真实审批executor交错，验证共享space锁和无nested-deadlock。
5. MySQL与DM8分别报告执行/阻塞；普通主库通过不冒充DM8通过。现已有本地Docker真实MySQL，本任务固定使用新独占本地容器，不再计划105读锁probe，不在105运行未合并候选。

可规划测试配置字段`BISHENG_N20_TEST_DB_URL`等，**不得给出真实值**；选中真实DB门禁时“连接不可用/全skip/未执行”是blocked，不是pass。不新增依赖或为跑测试修改共享数据库配置。

## 7. ≥85%覆盖与质量门槛

- 行覆盖与分支覆盖分别≥85%，固定分母为本次所有新增/修改的direct原子流程：两个Service rename函数、其新增编排helper及所有新增repository函数。文件/函数清单在RED前冻结，GREEN后不能缩小分母、加pragma或Mock掉方法本体来达标。
- 会话单一性、锁申请/释放、判重拒绝、rollback/cancellation、commit-before-sideeffects、审批不回调direct等关键分支全部覆盖；同session identity与SQL执行观察来自真实对象。
- 同时给出受影响整个模块的覆盖，旧大型service的总覆盖与改动范围指标分开报告；不能用工具工厂或DAO替身的高覆盖代替真实service/DB证据。
- 真实DB锁probe与候选服务集成需执行而非skip。双轮独立Codex审查（用户本轮豁免Claude）、Ruff、diff、UTF-8无BOM、权限/tenant与接口语义回归都通过后才允许合并。
- 既有相关组合回归按主线程原顺序执行，不能用局部测试替代；新增锁必须补等待超时、取消和真实审批路径。CI未运行或被组织额度阻断时如实标记，不改账单、不绕过。

计划runner（文件待实现，本轮未运行，不代表测试已存在/通过）：

```powershell
# cwd: 新分支/src/backend；使用既有Python3.11环境，不同步/升级依赖
$runnerN20 = 'C:/Dev/projects/dataelem/cofco/bisheng-upload-token-1130/src/backend/.venv/Scripts/python.exe'
& $runnerN20 -X utf8 -m pytest test/knowledge/test_n20_rename_service_integration.py -q
& $runnerN20 -X utf8 -m pytest test/integration/test_n20_rename_db_lock.py -q
```

真实Service测试的import隔离只能处理配置/外围I/O；不能用MagicMock包替换Service或数据库。现有环境没有pytest-cov插件；可沿用已验证的coverage7.12纯Python tracer从现有安装读取，不安装新依赖。完整coverage命令在实现用例和范围确定后冻结，输出上述函数行/分支及全模块两组指标。

## 8. 任务与门禁顺序

- [x] 主线程已建Issue170及隔离branch；base1539a8e6，计划复制到本文件。回滚镜像信息待发布阶段核对。
- [x] 新独占本地Docker MySQL可用；真实Repository两物理连接的commit/rollback锁对照通过。
- [x] 正常import当前候选真实Service/DAO，两物理连接在MySQL取得file/folder集成RED；两个串行对照通过。
- [ ] 实施仅两个direct rename与session-bound repository最小改动；原接口及业务语义不变。
- [ ] 候选GREEN、覆盖门槛、真实锁probe、direct/审批互斥与无nested-deadlock证据齐全。
- [ ] 原顺序相关组合回归、文档与知识库同步、两轮独立Codex、PR审查及合并。
- [ ] 仅105部署合并SHA对应的API/worker版本化镜像；保留旧版本及所有证据。
- [ ] 主线程用已批准两真实身份、新合成空间的file/folder做N20现场补充，并回归GUI/MCP/工作台既有能力。

## 9. 105验收、回滚与停止条件

用户授权仅105，正式环境、共享模型/权限配置、普通/托管网关、OCR等不变。测试只限批准的新合成对象，不重放既有inflight/race journal，不覆盖已有通过证据。

105主验收：两真实身份、独立transport、同空间同名、两个不同原资源，确认均走direct；文件和目录分开。一完成、一明确18023/18012拒绝；仅一目标名、两原ID完整、失败者旧名不变；目录后代ID/parentpath不变。pending/queued不能当direct竞争成功；传输不明保留journal且不重发。同步核对GUI同共享路径及既有审批至少一条真实执行链无锁等待异常。

关闭N20需要**候选真实Service集成 + 真实DB锁证据 + 105有限现场观察**共同支持，不要求一般数学证明，也不能只凭有限race标passed。N21及create/move/upload争名仍单独保留原边界。

没有迁移，回滚仅主线程恢复本次105 API/worker的前一版本镜像/保留容器，保持配置和已有网关不变；不自动回改名称、不删合成对象、不撤销审批。回滚后保留失败和成功报告。若锁等待/死锁、错误码/权限语义变化、后代损坏、模型401或post-commit未知结果出现，停止相应写入并只读核对，不盲重试；模型故障独立，不改全局key。

## 10. 待验证项（不是已完成声明）

当前已有正常导入的真实Service/DAO MySQL集成RED（file/folder），真实Repository commit/rollback行锁对照通过，最终2 failed/4 passed；详见[RED报告](atomic-rename-170-red.md)。原子化生产实现/GREEN、≥85%覆盖、审批nested-deadlock回归、双轮Codex、合并与新105验收尚未执行。环境缺口不能由主模型结论、SQLite或历史709/575回归数字填补。

## 当前测试runner（已实际运行）

旧章节的runner文件名是规划示意，当前准确入口为`src/backend/test/integration/n20/run_isolated.py`；使用指定既有Python3.11环境，在src/backend执行。详见[实际RED报告](atomic-rename-170-red.md)。测试源码及Docker夹具已落地，生产源码未改；等待主线程独立复核后才推进实现。

## 当前执行增量（前述未实施描述为 RED 阶段快照）

已先提交 RED 检查点 `37aa5a0b9d`，再实施两个 direct 入口及 session-bound repository 的最小修复。三份固定竞争测试／夹具／runner 相对检查点未变；作者和主线程各自实际运行完整 59 项真实 MySQL 回归通过。五个变更函数行 62/62、分支 24/24，整个历史模块合计 12%；具体范围见 [GREEN 报告](atomic-rename-170-green.md)。

两轮独立 Codex 均为 45/50、未发现阻塞；失败的 clink 模型请求不计审查。实际 DM、完整审批 saga 和合并后 105 双身份验收仍是独立门禁。原 709 项组合正在重新验证：首次收集污染已修正，实际执行的旧 DAO stub 接线与真实类预载问题分开处理，不改生产来迁就替身，不削弱固定 RED 断言。PR、合并和 105 部署尚未执行。
