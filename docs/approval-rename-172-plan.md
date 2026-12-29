# Issue172：审批改名前置冲突的真实链路 RED 与最小方案

## 结论

本地真实 Repository → Executor → Worker 调用链已复现两个确定性改名前置冲突未终结的问题。作者和主线程分别运行均为四项预期 RED、五项对照通过；主线程 63.69 秒，setup／teardown 错误为零，原件未变。计划仅将目的名占用和审批原名变化两个拒绝分支改为现有业务异常，保留其余异常路径。当前尚未修改生产、未部署或恢复105原请求；现场任务与日志的精确关联仍未证明。

## 最新本地GREEN进度（8b09920164检查点之后）

main独立RED和review/checkpoint后已明确授权A+B最小本地GREEN。生产实际仅repository三项导入和两条raise变化；冻结9项9 PASS，扩展29项通过，整函数行15/15、分支12/12均100%，既有saga/worker/暂态/重试70项通过。当前源和两份172测试已冻结，详见[GREEN报告](approval-rename-172-green.md)。main全部88/709、双轮source审查、合并及105仍待；无恢复、commit/push或远程操作。下文“禁止生产/待授权”等为RED阶段历史护栏，不改变最新的最小授权范围。

## 授权与当前边界

来源：[Issue172](https://github.com/dataelement/bisheng-enterprise/issues/172)。隔离 worktree 为 `bisheng-approval-172`，分支 `fix/172-approval-rename-terminal`，base `780af955aaf29bfd1981d718c9bb78697e4cb826`（PR171合并对象）。本阶段仅本地测试、方案和WIKI/CHANGELOG；禁止生产修改、105访问、恢复操作、commit/push。主线程独立复核RED后checkpoint，再另行授权GREEN。

本方案由本轮Codex依据真实源码和本地RED整理，沿用用户已明确的Codex路线；没有Claude规划或独立审查完成声明。后续主线程负责双轮独立复核。本地MySQL不能冒充105 DM8或Celery transport验收。

## 已知现场事实与尚未证实部分

主线程报告：正常API产生的原请求approval已approved，knowledge request为queued，dispatch为dispatched，尚无execution token/steps；105 worker源码摘要与1539相同，排除该文件是未COPY旧版本。近期日志四次出现与repository目的冲突相同的精确错误字符串，active/reserved/scheduled为0。

这些支持本地可达链假设，但原request与四条worker异常的精确task/request关联未证明；不能把字符串匹配当成现场逐请求完整因果证据，也不能因当前队列空就声称请求永远不会被迟到任务触发。

## 源码定位与本地可达链

路径均相对 `src/backend/bisheng/`：

1. `knowledge/domain/repositories/knowledge_space_mutation_repository.py:118` 的 `build_rename_manifest` 在真实锁定资源后检查原名和目标名；137行原名变化、151行目的占用均抛普通ValueError。
2. `knowledge/domain/services/knowledge_space_mutation_executor.py:245` 的 `prepare_execution` 进入494行 `_execute_rename_or_move`；构建manifest发生在request token/steps持久化之前。异常退出事务后，原request可仍为queued、token空、steps0。
3. `worker/knowledge/file_change_tasks.py:502` 的 `_coordinate_execution_async` 实际调用executor；533行先放行两类暂态权限错误，535行只对BaseErrorCode调用真实 `fail_unstarted_request`。普通ValueError不会进入这个永久失败分支。
4. Celery任务19行配置异常自动重试；本地测试调用真实worker异步协调函数，不启动broker、task lease、调度器或Celery重试进程，不声称复现了dispatch表/Redis租约生命周期。
5. executor 299行 `fail_unstarted_request` 只允许not_started/queued变为failed；APPLYING已有token/step必须由原代际恢复链处理。

## RED方法与固定行为契约

测试为 `test/integration/n20/test_issue172_approval_rename.py`，复用170的opt-in runner和独占Docker MySQL夹具。该历史夹具标签仍是task170，实际每次创建新唯一run/name、随机loopback端口、tmpfs数据库；不是复用170容器或既有DB。未改170冻结的测试、conftest、runner。

- 正常import当前worktree的真实Repository、Executor、Worker；不抽AST、不复制方法、不用AsyncMock直接制造目标ValueError。
- 创建真实ApprovalInstance(approved)、KnowledgeSpaceFileChangeRequest(queued)及execution step表，连同真实资源表使用独占DB。四个场景为文件/目录 × 原名变化/目的名占用，冲突来自真实持久化行。
- worker builder只注入使用同一真实DB factory的真实executor/coordinator；外部权限、dispatcher及重复审批提交端口可隔离。repository observer只转调原方法，异常原样传播。
- 四项期望为request terminal failed、有失败原因、token空/steps0、原件/目的资源完全不改、仍仅一个原批准实例和request、无新审批或外部step分发。当前实现必须失败在“queued应为failed”断言，不把导入/setup错误算业务RED。
- 三个对照：实际manifest构建成功后，外部权限端口抛PermissionServiceUnavailableError、PermissionPublishNotReadyError或未知ValueError；必须同一异常对象传播，request保持queued、token空/steps0，资源不变。未知ValueError不能被catch-all永久化。
- 两个APPLYING对照保留已有token、dispatched step和checkpoint，真实目的冲突及 `fail_unstarted_request` 均不得覆盖原代际；该保护不是对不完整APPLYING状态作自动修复。

首轮真实执行（尚未加入APPLYING对照）：4项预期AssertionError RED、3项对照PASS、59 deselected，62.64秒，setup/teardown错误0。

最终固定测试实跑：**4 failed、5 passed、59 deselected，63.45秒，setup/teardown错误0、skip0，退出码1为预期RED**。四项均失败在queued应为failed的行为断言；两个APPLYING及三个重试对照通过。新独占容器经完整ID/镜像/name/标签核验回收，未操作其他容器。

最终脱敏结构化日志：worktree根 `.scratch-backup/n20-stable-red-20261229T084434Z-f5f04a16.jsonl`；JUnit为 `.scratch-backup/issue172-red-final.xml`。首轮日志 `n20-stable-red-20261229T084238Z-c0d4eaa1.jsonl` 和 `issue172-red.xml` 原位保留。摘要及source proof见 `.scratch-backup/issue172-red-proof.json`。这些工件已ignored，不提交。

## 最小修复范围：main已确认A+B同一修复，仍待RED审查/checkpoint

main已根据两类×文件/目录的四个真实旁支RED，明确A+B都纳入Issue172。此处是范围决定，不是GREEN执行授权；最终9 cases须独立review并checkpoint，之后另发生产执行授权。

预期唯一生产改动为 `knowledge/domain/repositories/knowledge_space_mutation_repository.py`：增加三个已有领域异常的导入，仅替换 `build_rename_manifest` 两个现有拒绝分支。worker、executor、direct170、判重查询和全部move/upload路径不改。不新增依赖、迁移、公开code、异常类或catch-all。

### A：目的名占用

目录抛现有 `SpaceFolderDuplicateError`（18012），文件抛现有 `SpaceFileNameDuplicateError`（18023）。条件和判重范围不变，进入worker既有BaseErrorCode永久失败路径，再由真实 `fail_unstarted_request` 依原状态锁/事务提交失败原因。两类暂态权限错误仍在worker更早的RETRYABLE分支传播。

### B：原名变化

复用现有 `SpaceFileChangeInvalidStateError`（18074），实例msg精确设为 `F046 rename source name changed after approval`。语义是原审批改名在当前资源状态下不可执行；不修改该异常类通用Msg、不复用18077的未完成请求锁含义，不新增类型或错误码。仅在已核对的root.file_name与old_name不一致分支抛出。

原未知ValueError、无效execution token、LookupError资源缺失、move/upload的既有拒绝及DB/网络故障继续沿原异常/重试路径。APPLYING/token/steps不满足fail-unstarted条件时不能改写原代际；本次不扩展worker状态机。

### 已完成的旧ValueError调用者/断言审计（只读）

- 在生产 `src/backend/bisheng` 搜索 `build_rename_manifest`，只有定义与executor `_build_non_upload_manifest` 调用（executor.py:1224）；其错误经prepare原样传播到worker。没有发现生产调用者按这两个精确英文字符串分类或专门捕获其ValueError。
- 全测试树搜索两个原精确错误字符串：仅新Issue172测试中的旧源诊断捕获。该捕获不把ValueError当通过条件；GREEN后worker应返回failed而不再漏出异常，因此不需要为了改变类型放宽terminal行为契约。
- 用AST逐项检查rename/file_change/mutation相关测试的 `pytest.raises(ValueError/LookupError)`：未找到针对本次两个build-manifest拒绝分支的旧类型断言。保留worker tenant header、dispatcher正ID、固定审批场景、move目标删除/版本链跨tenant/cutover冲突、rename跨tenant request、upload stage metadata以及GUI weighted length等现有断言。
- 新测试的未知ValueError对照保留同一对象传播，APPLYING诊断保留旧实现精确字符串捕获及状态不变要求；未来领域错误被worker处理后该旧异常捕获自然不触发，不需改为catch-all。
- 结论为当前仓内静态调用/断言审计，不保证仓外Python调用者兼容。若后续组合暴露与两分支直接相关的旧类型断言，只迁到对应18012/18023/18074并保留原业务语义；不得批量把所有ValueError改为领域错误。

## 接口、数据、兼容与风险

- 公开方法签名、MCP/HTTP schema、权限/tenant主体、审批实例与原决策关联均不变。现有数据模型已能表达failed及failure_reason，无DDL/迁移。
- A+B仅将这两个已确认的旧ValueError拒绝分支改成现有领域异常；仓内调用/断言审计见上。已决定不新增异常类型、不用ValueError多继承兼容层；公开签名和拒绝条件不变。
- terminal failed指knowledge execution失败，不撤销已批准决策、不另建审批、不覆盖原件。FAILED仍可能参与原资源占用规则；不能声称失败即自动解锁或擅删footprint。
- APPLYING/COMPENSATING或已有token/steps必须保留原恢复协议。既有worker在状态不满足时返回状态的语义另行评估，不借本修复改全部代际状态机。

## 测试与验收门槛

1. checkpoint前：新测试真实DB RED及五项对照、原生产diff空、冻结3文件diff空、源路径核验、独占容器回收、日志持久化。
2. A+B范围已由main确认，GREEN仍需最终9项RED独立审查、checkpoint和另行生产授权。变更函数行/分支覆盖目标均≥85%，永久拒绝/暂态传播/rollback和APPLYING保护关键分支全覆盖；范围不靠缩分母或Mock方法本体达标。
3. GREEN：固定terminal契约相应场景通过，failure_reason及现有18012/18023/18074保留，B消息精确为上述审批旧名改变字符串；无覆盖/重复审批、no token/steps、未知ValueError/暂态同对象传播。原queued终态写入与APPLYING拒绝变更均由真实DB断言。
4. 相关审批、rename/move saga、dispatcher、权限重试、170真实59项及原顺序709组合回归；不以此局部RED替代。
5. 主线程双轮独立Codex审查、文档一致性、合并后仅105的真实DM/API/worker验收；本地MySQL仅是本地证据。

准确入口（cwd为当前worktree `src/backend`，复用已有Python3.11环境，不安装依赖）：

```powershell
python -I -X utf8 test/integration/n20/run_isolated.py --test-deps <已有test-deps目录> -k issue172 --junitxml=../../.scratch-backup/issue172-red-final.xml
```

不选 `BISHENG_RUN_N20_DB_TESTS=1` 时测试模块在数据库依赖导入前skip；显式runner设置门禁后Docker不可用必须失败。日志仅合成类别、布尔、计数、代码函数名；不打印DSN、凭据、真实账号/请求/连接ID或105地址。

## 原queued请求的合法恢复门槛（不执行）

1. 合并/部署后，先由main单独批准精确请求allowlist和恢复journal，核对原批准实例、tenant/操作者、action=rename及当前源/目的快照。不能复用旧race journal或批量重投。
2. 必须重新证明请求仍not_started/queued、无token、无steps及无已应用manifest；精确核对当前dispatch/租约/迟到任务可能性。active/reserved/scheduled=0只作辅助，不代替请求级互斥证据。
3. 只能通过已审服务入口在同tenant、锁定请求的事务内执行既有fail-unstarted保护；若无公开维护入口，先独立review恢复driver，不临时SQL改状态，不绕权限或先删锁。
4. 恢复目的是显式终态和保留审计，不重新批准/覆盖文件。目标冲突若已消失或源状态已变，不自动重放prepare以免变成意外写入；停下由main判断原审批快照是否仍有效。
5. APPLYING/token/steps/租约任一存在即不走此恢复；转原token-bound恢复协议。恢复前后只读核对原件、审批数、失败原因和状态，不盲重试未知结果。

## 回滚与任务顺序

无依赖/迁移，代码回滚仅由main恢复此前105 API/worker版本，保留配置/挂载/其他容器。回滚代码不自动把failed改回queued、不回改文件名、不撤销审批；已发生终态的恢复另行授权，不做数据倒灌。

- [x] 源码链路调查及首轮真实4 RED / 3 PASS。
- [x] 完成APPLYING对照最终RED（4 RED / 5 PASS），待main独立复核。
- [x] main明确A+B范围与三个已有领域错误映射。
- [ ] 最终9项RED由main独立review、checkpoint，再另行授权GREEN。
- [ ] 最小typed修复、覆盖与相关组合、双轮独立审查。
- [ ] main合并后仅105验证、原queued请求另审恢复。

关联 [PROJECTWIKI](../PROJECTWIKI.md)、[CHANGELOG](../CHANGELOG.md)。当前禁止生产、105、commit/push保持不变。
