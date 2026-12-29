# Issue170：真实Service + 独占MySQL的首次RED

来源：[Issue170](https://github.com/dataelement/bisheng-enterprise/issues/170)。worktree为bisheng-rename-170，分支fix/170-atomic-rename，生产源码验证基线为1539a8e6d483d71a71914839e7f9c13312d439ed。此RED检查点仅新增测试/夹具和文档，尚未改生产实现；本组测试未访问105或既有DB、未新增依赖。

## 最终实跑

Python3.11.14；既有aiomysql0.3.2/PyMySQL1.1.2/SQLAlchemy2.0.44；固定本地镜像`sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b`。正常import当前worktree的KnowledgeSpaceService、KnowledgeSpaceMutationRepository，显式断言类来源路径；不使用AST、Fake Service/Repository或根目录premock conftest。

主线程对最终稳定测试独立实跑：**2 failed、4 passed、10 warnings，46.24秒，退出码1**；setup/teardown错误均为0。两项failed都是预期业务不变量失败，不是setup/import/SQL错误。脱敏结构化日志在本地ignored目录的`n20-stable-red-20261229T075614Z-a70094d5.jsonl`，不提交日志或凭据。

最终行为断言固定为一个目标名、一完成一既有Duplicate、两个原ID及败者原名保持；COUNT次数与旧调用timeline只作诊断。旧COUNT同步可由两次真实查询或两个实际空间锁尝试释放，不强迫正确串行实现完成第二次COUNT。实际SQL编译参数校核目标空间，并要求锁、更新、after_commit属于同一Session/事务；这些实现证据在旧实现因目标数断言失败时不会冒记通过。稳定回归的两处同步与绑定修正已独立静态复核，未发现阻塞。

| 用例 | 真实查询/更新观察 | 结果 |
|---|---|---|
| file并发 | COUNT 0/0，count/count/update/update，两条物理连接 | 最终同名2，RED |
| folder并发 | COUNT 0/0，count/count/update/update，两条物理连接 | 最终同名2，RED |
| file串行 | COUNT 0/1，第二请求现有重名错误 | 通过 |
| folder串行 | COUNT 0/1，第二请求现有重名错误 | 通过 |
| repository空间行锁/commit | 同空间第二连接等待；不同空间可完成；commit后继续 | 通过 |
| repository空间行锁/rollback | 同空间第二连接等待；不同空间可完成；rollback后继续 | 通过 |

两请求绑定不同合成操作者，真实数据库连接ID仅内存用于判异，不输出或持久化。权限服务为外围端口隔离；此测试不代表真实员工权限、105竞争或审批executor集成已经验收。

名称查询观察wrapper先await原始DAO方法的真实MySQL结果，再用事件同步；没有返回固定0、改SQL或替换session。更新wrapper仍调用真实DAO提交。每请求保留独立真实connection，其内部DAO仍原样打开/关闭session，从而复现原共享方法的check-then-update缺口。种子文件status=1，不触发外部Celery入队；后置分支与完整权限/审批回归留待GREEN阶段。

原始目录判重含回收站隐藏谓词，因此夹具创建Knowledge、KnowledgeFile及原有RecycleEntry/RecycleMember四张真实ORM表；没有删除谓词或改生产模型。所有DDL/DML只在新临时容器的测试DB中执行。

## 夹具隔离与回收

- 显式本机desktop-linux named-pipe context、固定本地镜像、pull=never。
- 唯一task170/run标签和名称；127.0.0.1随机端口；DB目录显式tmpfs；无host bind或volume。
- 随机root/测试密码仅进程内与subprocess环境，argv只给环境字段名，不写env文件/DSN。inspect只请求ID/name/image/labels/mounts/tmpfs/port，不读取Config.Env。
- SQLAlchemy echo=false/hide_parameters=true；Python网络护栏仅允许新随机DB端口及内部socketpair，不允许旧3306、105或模型端点。
- finally先关session/engine，再复核自建完整ID/name/image/task/run标签后remove；绝不prune或按前缀批量删除。
- 最终只读清点：task170容器剩余0。既有容器/DB未操作。

开发过程中先修正两处测试夹具问题：补齐原判重依赖的回收站表；加严tmpfs正向核验时的inspect字段数错误。该类setup失败不计业务RED；遗留自建实例经完整ID/标签/固定镜像/唯一run名及创建窗口核验后单独回收。最终版本又完成上述6项实跑。

## 准确runner

cwd：本worktree的 `src/backend`。使用已有Python 3.11测试环境，不安装新依赖：

```powershell
python -X utf8 test/integration/n20/run_isolated.py --test-deps <已有测试依赖目录>
```

`--test-deps` 可选，也可用 `BISHENG_N20_TEST_DEPS`；已有环境依赖齐全时省略。`--config` 或 `BISHENG_N20_CONFIG` 可选，只接受空对象YAML；缺省在worktree根 `.scratch-backup/n20-empty-config.yaml` 创建UTF-8无BOM空配置，不修改产品配置。runner显式设置 `BISHENG_RUN_N20_DB_TESTS=1`、关闭插件自动加载并显式加载pytest-asyncio；confcutdir只加载本目录conftest。正常收集未设置门禁时，在数据库依赖导入前跳过本模块，不启Docker、不patch socket。显式启用后Docker缺失/不可用为失败，不能skip。网络护栏不是autouse，仅真实DB夹具显式依赖。

结构化脱敏日志写入worktree根 `.scratch-backup`。当前该路径及旧backend日志目录均没有匹配的ignore规则；主线程需配置本地info/exclude，切勿stage日志/配置。旧证据原位保留，不移动运行中日志。

稳定回归固定业务断言：两个原ID保留、恰好一个winner与一个现有Duplicate；旧COUNT barrier只激发旧实现，counts/timeline只诊断。另独立断言新实现两请求space FOR UPDATE、同session/transaction更新及after_commit证据。旧实现上一轮实际2 failed/4 passed，setup/teardown错误0；本轮测试工程适配后再次实跑，结果另见结构化日志。

当前脚本刻意返回RED退出码1；不能报告CI通过。Ruff format/check及diff、UTF-8无BOM另行完成。

## 文件与后续门槛

- `test/integration/n20/owned_mysql.py`：自建容器生命周期、独占校验和回收。
- `test/integration/n20/conftest.py`：网络护栏、真实DB/session/表与真实导入。
- `test/integration/n20/test_real_mysql_rename.py`：两个RED、两个串行对照、两个真实row-lock对照。
- `test/integration/n20/run_isolated.py`：准确隔离runner。
- [实施计划](atomic-rename-170-plan.md)：当前停在测试阶段，待主线程独立复核；未开始生产实现。

已有Service+DAO真实DB RED及Repository锁可用证据，不等于新的原子Service→Repository实现已完成。GREEN、≥85%覆盖、审批nested-deadlock回归、DM8实际运行、双轮Codex、合并及仅105验收仍待后续授权阶段。N20仍blocked，不能凭有限碰撞观察标passed。
