# Issue170：direct rename 本地 GREEN 候选

本地授权以 RED checkpoint `37aa5a0b9d` 为基线。主线程已独立运行固定测试取得 2 RED / 4 PASS，本候选未提交、未推送、未合并、未访问105或正式环境。旧证据保留，不能把本地 MySQL 当成105 DM验证。

## 实现范围

- `KnowledgeSpaceService.rename_folder`、`rename_file`：保留原加载及权限检查，进入仅供 direct 调用的 `_rename_direct_resource`。
- 私有 helper：一个 session 的显式事务内依次锁空间、锁当前资源、核对原空间及类型、按当前文件后缀或网页标题规则校验、判重、更新并 commit。当前租户缺省时仅取可信 login_user 租户。资源消失、类型或空间改变不改锁另一空间。
- `KnowledgeSpaceMutationRepository.direct_rename_name_conflicts`：匹配 ID 的 `SELECT ... FOR UPDATE` 做 current read；文件仍全空间同类型判重（含隐藏文件），目录仍仅可见同级判重，NULL/空根路径等价，自身排除。
- `apply_direct_rename`：只 flush/refresh，不开 session、不 commit；保留原 DAO 的 remark 截断，网页文件复制 metadata 后更新 web_title。调用方事务提交后，才执行重建及更新时间副作用。
- 公开签名、schema、历史 HTTP 名称长度、权限入口、审批 executor 调用链不改；无依赖、迁移或数据库特有 SQL。

## 冻结测试与结果

原 `test_real_mysql_rename.py`、`conftest.py`、`run_isolated.py` 相对 checkpoint 无改动；最终唯一目标、一 winner / 一既有 Duplicate、两个原 ID、锁目标及同 session/事务 commit 证据全部保留。

1. 生产改动后先独立运行固定核心：6 PASS，49.92秒。
2. 新增 `test_direct_rename_edges.py` 后最终运行：59 PASS，111.98秒，setup/teardown错误0，skip0，退出码0；自建容器经完整ID/镜像/name/标签核验回收。
3. 新增53项覆盖普通/无后缀/noop/历史长名/网页标题与metadata、原判重范围和隐藏谓词、权限拒绝、类型/空间/租户/资源变更、后缀错误、flush后异常及取消回滚、实际commit后副作用和副作用失败仍已持久化。
4. 四项真实DB交错覆盖 direct与审批谁先持空间锁；审批侧实际运行 executor `_build_non_upload_manifest` 及 repository `apply_rename_cutover`，同一 caller-owned session，不进入 direct helper。另一侧真实SQL已尝试时仍等待，释放后完成。这是审批准备/cutover原语回归，不是完整外部审批 saga 验收。

## 覆盖率

固定分母包含两个 public rename、一个私有编排 helper 和全部两个新增 repository 方法，无 pragma、无缩小范围。真实 Service/Repository 方法本体未替换；权限、worker和更新时间等外围端口按用例隔离。

| 函数 | 行 | 分支 |
| --- | --- | --- |
| rename_folder | 8/8 | 2/2 |
| rename_file | 13/13 | 4/4 |
| _rename_direct_resource | 26/26 | 14/14 |
| direct_rename_name_conflicts | 5/5 | 2/2 |
| apply_direct_rename | 10/10 | 2/2 |
| 合计 | 62/62（100%） | 24/24（100%） |

整个历史模块的 coverage 行/分支合计显示值为 Service 10%、Repository 24%、合计12%；不能将本次函数100%描述为整个模块覆盖100%。

## 复现与本地证据

cwd为本worktree的 `src/backend`，使用已有Python3.11测试环境。`--test-deps` 可选；已有测试环境依赖齐全时省略。不安装依赖、不读取外部连接配置。

```powershell
python -I -X utf8 test/integration/n20/run_isolated.py --test-deps <已有测试依赖目录> -p pytest_cov.plugin --cov=bisheng.knowledge.domain.services.knowledge_space_service --cov=bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository --cov-branch --cov-report=json:../../.scratch-backup/n20-coverage-final.json --cov-report=term:skip-covered
```

最终结构化脱敏日志（worktree根、已本地ignore）：`.scratch-backup/n20-stable-red-20261229T080511Z-60d4203c.jsonl`。日志文件名沿用检查点runner命名，不表示本轮失败；`session_finish` 为 passed59/failed0。

核心6项日志：`.scratch-backup/n20-stable-red-20261229T080027Z-ed9e1b5e.jsonl`。最终原始coverage JSON：`.scratch-backup/n20-coverage-final.json`；函数摘要：`.scratch-backup/n20-changed-functions-coverage.json`。日志不保存 SQL、参数、凭据、真实连接ID或异常正文。Ruff check、diff检查、UTF-8无BOM另行核验。

## 仍需门禁

主线程双轮独立Codex审查、原顺序相关组合和完整外部审批 saga 回归、合并后105 DM部署及两真实身份验收仍未完成。审批同一空间锁互斥证据不扩展为 create/move/upload 争名保证。副作用异常保持原失败语义，不能据此自动重试已提交的重命名。

后续主线程已独立复跑相同 59 项，162.86 秒、63 条依赖／原 DAO 弃用警告，零失败／跳过／setup 或 teardown 错误；独立 coverage JSON 五函数仍为 62/62 行、24/24 分支，无排除行。日志为 `.scratch-backup/n20-stable-red-20261229T081517Z-d706e7fb.jsonl`，覆盖为 `.scratch-backup/n20-main-coverage.json`。

两轮独立 Codex 源码及证据审查已完成，各 45/50，未发现阻塞；第二轮 clink 默认模型不受账号支持的失败请求没有计入审查。原 709 组合重新执行发现旧单测 DAO 替身接线及真实类导入隔离问题，正在保留原业务断言的前提下迁移测试；尚不能称组合通过。上述审批和真实 DM／105 门禁继续保留。

回滚仅在后续批准部署时由主线程恢复前一105 API/worker版本，不自动回改数据。计划和历史RED见 [实施计划](atomic-rename-170-plan.md)、[RED报告](atomic-rename-170-red.md)，关联 [PROJECTWIKI](../PROJECTWIKI.md)、[CHANGELOG](../CHANGELOG.md)（ref #170）。

## 原组合回归完成增量

原709项按保留XML恢复的46模块顺序重新运行，最终709 PASS、43.60秒、3条既有警告。首次收集错误是历史mock包遮蔽真实模块；runner先预载真实配置、保留worker包路径，再预载真实BaseService/AssistantUtils。实际第一次执行13失败696通过中，8项为该真实类预载问题，另外5项因旧测试仍替换旧COUNT/DAO端口。仅迁移5项的session/repository外围端口，仍执行真实direct helper，保留成功、Duplicate及后缀拒绝且不更新断言，并增加commit/rollback核对；这5项先5 FAIL后5 PASS，随后全709通过。两生产源和固定RED三文件未变。

独立数据库59项与709项使用不同隔离入口，分别报告，不能相加为67项复合验收通过数。完整现场审批冲突、DM锁行为和真实双身份竞争仍待合并后的105验收；未访问正式环境。
