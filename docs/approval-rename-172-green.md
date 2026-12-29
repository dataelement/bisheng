# Issue172：本地GREEN候选与覆盖证据

## 结论

两个明确的审批改名前置拒绝分支已改为现有业务异常，冻结九项契约及扩展 29 项真实数据库检查通过。主线程独立运行全部 88 项真实 MySQL 与原 709 项组合均通过，完整 manifest 函数行／分支覆盖 100%。这仅是本地候选证据，合并、105 DM 验收和原 queued 样本恢复分别记录，不能据此宣称现场已完成。

RED checkpoint为 `8b099201646e48ada3521eb542b6a22b09784bde`。主线程独立4 RED / 5 PASS及RED/plan审查后，明确授权仅repository三个已有异常导入和两个拒绝分支的本地GREEN。当前未提交、未推送、未远程、未访问105，也未恢复原queued请求。

## 实现与冻结范围

唯一生产文件为 `src/backend/bisheng/knowledge/domain/repositories/knowledge_space_mutation_repository.py`：

- 原名变化：`SpaceFileChangeInvalidStateError`（18074），实例msg精确为 `F046 rename source name changed after approval`。
- 目的名占用：目录 `SpaceFolderDuplicateError`（18012），文件 `SpaceFileNameDuplicateError`（18023）。

两个条件、判重范围及其他ValueError/LookupError保持不变；worker/executor/direct170/公开schema不改。不新增code、异常类、catch-all、依赖、迁移或恢复入口。worker已有BaseErrorCode分支调用原fail-unstarted事务，暂态权限错误仍先传播，APPLYING仍受原代际保护。

test172保持 `f6e09c6ab2642629ec119415b4c573bbf1689c9a64c3e6650ed207f8bcb62e05`；170冻结测试、conftest、runner相对checkpoint不变。新增 `test_issue172_green_manifest.py` 后源码与两份172测试冻结，交main双轮审查；本报告后不再改生产或测试。

## 已执行结果

| 范围 | 实际结果 | 用时 |
| --- | --- | --- |
| 冻结9项真实MySQL契约 | 9 PASS，59 deselected | 52.03秒 |
| 172真实MySQL契约与GREEN补充 | 29 PASS，59 deselected | 86.52秒 |
| 既有rename/move saga | 26 PASS | 计入下述70项 |
| 既有worker | 33 PASS | 计入下述70项 |
| 暂态失败 | 4 PASS | 计入下述70项 |
| 重试耗尽 | 7 PASS | 计入下述70项 |
| 上述四组组合 | 70 PASS，683 deselected | 17.22秒 |
| 原170真实MySQL回归（单独进程） | 59 PASS，29 deselected | 67.86秒 |

两轮172真实MySQL均无setup/teardown错误、skip0，独占容器经原完整ID/镜像/name/标签核验回收。70项沿用main已修正且709实际通过的unit bootstrap，包含原测试的外围mock/SQLite；不把70项当真实MySQL或105验收。

20项GREEN补充执行真实manifest本体：4项持久化完整失败原因及18012/18023/18074，14项整函数旧分支（文件/目录/网页/无后缀/noop/500边界/不存在/类型/tenant/space/空名/超长/后缀），2项无效token仍在manifest前抛原ValueError。新增用例不mock manifest本体；observer仅转调原方法。原件不改、批准实例关联保留、token/steps0、未知ValueError/暂态传播和APPLYING不覆盖仍由冻结9项保护。

## 固定全函数覆盖

分母为整个 `KnowledgeSpaceMutationRepository.build_rename_manifest`，不是仅两条raise，无pragma或缩范围；coverage7真实运行结果：

- 行：15/15（100%）；排除0、未覆盖0。
- 分支：12/12（100%）；未覆盖/partial均0。
- 关键两类永久错误及文件/目录错误码、正常返回、旧LookupError/ValueError拒绝均实际执行。

整个历史repository模块：行104/479（21.71%），分支22/210（10.48%），coverage行/分支合并显示18.29%。不能把本次函数100%称为整个模块100%。

## 准确复现命令

cwd为本worktree的 `src/backend`。复用已有Python3.11/test-deps，不安装或升级依赖。

```powershell
# 冻结9项（新增GREEN用例已存在时，用文件名过滤保持精确9项）
python -I -X utf8 test/integration/n20/run_isolated.py --test-deps <已有test-deps目录> -k 'test_issue172_approval_rename' --junitxml=../../.scratch-backup/issue172-green-nine-review.xml

# 172全部29项与完整函数覆盖
python -I -X utf8 test/integration/n20/run_isolated.py --test-deps <已有test-deps目录> -k issue172 -p pytest_cov.plugin --cov=bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository --cov-branch --cov-report=json:../../.scratch-backup/issue172-coverage.json --cov-report=term:skip-covered --junitxml=../../.scratch-backup/issue172-green-all.xml
```

70项实际命令，cwd同上。main runner路径是已保存的真实config预载、worker包__path__及真实BaseService/AssistantUtils预载版本，不使用早先裸worker stub命令：

```powershell
& 'C:/Dev/projects/dataelem/cofco/bisheng-upload-token-1130/src/backend/.venv/Scripts/python.exe' -I -X utf8 'C:/Dev/projects/dataelem/cofco/评审文档/1130-review/.scratch-backup/remaining-105/runners/ordered709.py' test/approval/test_file_change_execution_worker.py test/knowledge/test_file_change_transient_failures.py test/knowledge/test_file_change_retry_exhaustion.py -k 'file_change_rename_move_saga or file_change_execution_worker or file_change_transient_failures or file_change_retry_exhaustion' --junitxml=../../.scratch-backup/issue172-saga-worker-regression.xml --tb=short
```

## 本地证据路径（均ignored）

- 冻结9项：`.scratch-backup/issue172-green-nine.xml`；结构化日志 `n20-stable-red-20261229T085212Z-c5780d16.jsonl`。
- 29项：`.scratch-backup/issue172-green-all.xml`；结构化日志 `n20-stable-red-20261229T085403Z-1a381dee.jsonl`。
- 覆盖：`.scratch-backup/issue172-coverage.json`，函数完整条目 `.scratch-backup/issue172-function-coverage.json`。
- 70项：`.scratch-backup/issue172-saga-worker-regression.xml`。
- 原170的59项：`.scratch-backup/issue172-regression170-59.xml`，对应日志 `n20-stable-red-20261229T085539Z-bdbc82bd.jsonl`。
- 冻结源码/测试摘要及结果：`.scratch-backup/issue172-green-proof.json`。

日志文件名沿用原runner的stable-red前缀，本轮session_finish实际为exit0。日志只保存合成类别、代码函数名、布尔/计数，不输出真实连接配置、凭据或现场账号/请求ID。

## 尚未完成与边界

main正在准备全部88真实DB及完整709、双轮独立source review；这些未作为本侧已完成结果。无105 DM、API/worker部署或正常客户端现场验收。原现场错误字符串与精确request/task的关联仍未完整证明，本地GREEN不补写为现场根因逐请求证实。

APPLYING控制证明既有token/step/checkpoint未被覆盖；worker在fail-unstarted返回false时仍使用既有status返回行为，本修复不改它，也不把该状态输出当作已终态化证明。FAILED是否仍占用资源沿原规则，不宣称自动解锁。

原queued恢复必须按[方案](approval-rename-172-plan.md)另审allowlist、租约/代际和维护入口，不在本修复执行，不新建public endpoint。回滚仅由main恢复代码版本，不把failed自动重置queued、不回改文件名或撤审批。

关联 [PROJECTWIKI](../PROJECTWIKI.md)、[CHANGELOG](../CHANGELOG.md)（ref #172）。

## 主线程独立回归增量

在冻结源码和两份172测试后，主线程以同一真实DB runner执行全部88项（170原59＋172新增29）：88 PASS、150.97秒、63条依赖/原DAO弃用警告，零setup/teardown错误；独占容器按原ID/image/name/labels核验回收。完整manifest覆盖独立复核仍为15/15行、12/12分支，无排除行。原709项同顺序组合另进程运行709 PASS、54.84秒、3条既有警告。

主侧证据为 `.scratch-backup/issue172-main-real88.xml`、`issue172-main-coverage.json`、`n20-stable-red-20261229T085623Z-0e4af701.jsonl` 及 `n20-ordered709.xml`。两组结果分别报告，不换算为67项复合验收通过数；候选未部署、原queued样本未恢复，真实DM/两身份/完整客户端门禁继续保留。

主线程两轮独立Codex源码复核已完成，各45/50，未发现阻塞；分别实际核对三个现有异常导入、两拒绝分支、worker永久失败与暂态传播、APPLYING保护、冻结测试及原始覆盖。未将APPLYING时worker返回failed当作持久化终态证明。候选105门禁和原queued恢复仍未完成。
