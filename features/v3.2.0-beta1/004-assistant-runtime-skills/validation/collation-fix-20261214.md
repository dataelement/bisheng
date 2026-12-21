# 历史迁移排序规则修复与 109 空间检查

日期：2026-12-14。修复前本地提交 `a3dba6ad7b`，代码修复提交 `5ee34f4362`（仅本地，未推送）；本次仅处理原升级的数据库适配遗漏，不改变助手 spec/design、接口、授权语义、数据模型或依赖版本。按 SDD Hotfix 流程复核；不替代助手特性最终 L2/真实业务验收。

## 修复范围

沿 `unify_knowledge_spaces.py` 的历史准备和转换调用链，发现三处同类比较，均复用既有 `core/database/dialect_helpers.StrJoinKey`：

| 位置 | 原比较 | 本次处理 |
| --- | --- | --- |
| unification_history_empty_root.candidates | 字符串 resource_id 对比数字 Knowledge.id 的裸 CAST | 统一转换助手 |
| UnificationConversionRepository._tag_relations | 数字 File.id 的裸 CAST 对比字符串 link.resource_id | 统一转换助手 |
| 同上 | 数字 File.knowledge_id 的裸 CAST 对比字符串 tag.business_id | 统一转换助手 |

数据库/表默认字符集与排序规则仍由部署策略决定，连接及方言差异仍由 core/database 处理。没有在业务查询添加 MySQL COLLATE 字面量，也没有修改已有适配器、数据库排序规则、已发布 Alembic 或 Coverage 记录。用于校验文本键是否合法的文本转整数 CAST 保持原行为。

## 验证

- 第一处新增回归先得到 1 failed / 1 passed / 1 skipped，MySQL 断言因缺少适配而失败。修复后对同链路标签检查新增回归，再得到 1 failed / 3 passed / 2 skipped，暴露另外两处裸转换。[标签检查修复前日志](./evidence/tag-collation-before-fix.log)
- 最终定向回归 **68 passed / 2 skipped**。两项跳过均是 macOS 缺少 DM8 驱动的方言编译参数，不计通过；原测试套件 2514 个 warning 单列在日志，不影响通过/跳过计数。[完整日志](./evidence/collation-fix-regression.log)

```bash
cd src/backend
.venv/bin/pytest \
  test/knowledge_unification/test_migration_join_collation.py \
  test/knowledge_unification/test_history_empty_root.py \
  test/knowledge_unification/test_history_upgrade_defaults.py \
  test/knowledge_unification/test_history_fact_view.py \
  test/knowledge_unification/test_migration_conversion_repository.py \
  test/database/test_dm_dialect_helpers.py::TestStrJoinKey -q
```

- 三个改动 Python 文件 Ruff format/check 通过，架构守卫无输出（0 VIOLATION/WARNING），`git diff --check` 通过。
- 本轮 `.log` 归档仅移除行尾空白，保留断言、结果及 warning 内容；[原始/归档指纹清单](./evidence/log-normalization-20261214.json) 明确记录两份 hash，原始临时日志未改写。
- 在 109 原数据库 MySQL 8.0.43 中，对**由本次源代码实际生成的两条完整 SELECT**执行修复前后只读对照：去除统一适配产生的 COLLATE 时，两条 `EXPLAIN` 均重现 1267；修复后的 `EXPLAIN` 和实际 `SELECT` 均成功，当前数据各返回 0 行。业务行未写入，服务中的源文件未替换。[现场查询与源 SHA256](./evidence/109-collation-fix-20261214.json)
- 109 Linux 的真实 DM8 驱动将既有适配器编译为 `CAST(id AS VARCHAR2)`，不带 MySQL COLLATE；没有连接 DM8 数据库，这只证明适配器编译，不冒充 DM8 数据库验收。

## 热修复代码复核

| 维度 | 复核结论 |
| --- | --- |
| 边界条件 | 空集合、200 条分页、NORMAL 类型与三类 payload 不存在检查保持；既有空根保留/拒绝回归通过 |
| 权限与租户 | 同租户键关联和资源类型约束保持；显式维护 scope、逐对象事实核验、标签所属关系拒绝、写入租户条件回归通过 |
| 并发与恢复 | 未改变事务/锁/回执逻辑；原生提交未知、事实漂移、父事务回滚和取消回归通过 |
| 信息泄漏 | 未增加接口、日志字段或凭据；现场证据仅含版本、规则、计数和源指纹 |
| 测试质量 | 测试取得真实查询构建函数产生的 statement；仅隔离外部 I/O。编译、SQLite 行为回归、MySQL 实际执行分别记载 |
| 实现范围 | 仅两个已有 Repository 复用既有适配器，三个比较；不新增抽象、配置、依赖或数据库专属业务语法 |
| 文档同步 | 本文及 deployment-109/tasks/local-progress 更新实际结果；原 12-11 失败/恢复证据保留历史含义 |

本次局部修复无阻塞代码发现。助手特性 T003/T034 与整体 L2 仍未完成。

## 空间排查与已授权清理

109 原服务/镜像与 12-11 恢复后相同，数据库仍为 `v310_f025_dataset_catalog`、Coverage Run 0 条。本次开始时根分区可用 0 字节，不能沿用 12-11 的可用容量。

[只读盘点证据](./evidence/109-disk-audit-20261214.json) 区分以下资源：

- 22 个没有标签、也未被任何容器引用的悬空镜像；Docker 当时的独占层总和约 1.67GB。共享层与依赖使它不能视作精确的释放量。
- 构建缓存当时摘要约 144MB；另有无引用的带标签镜像，涉及历史构建/回滚，不在本次清理范围。
- `bisheng-docker-socket-proxy` 的 json-file 日志约 4.49GB，未配置日志轮转；是否丢弃历史日志仍需保留策略，不直接截断。
- `/opt/server/dm/bisheng-dm/docker/data` 约 53G，含约 37G 的 `tmp-dir-dm` 桶及永久对象/索引；没有找到现有容器挂载、Local Volume device 或进程已打开文件的引用。用户已明确**保留历史数据**，不因目录名含 tmp 或没有运行引用就删除。
- `/opt/server/bisheng-dev/docker/mysql/data` 约 14G，确由正在运行的 `bisheng-mysql` 挂载，保留。离线 images.tar.gz 约 4.56GB，属于交付材料，未删除。

用户仅授权清理上述两类构建残留。执行前重新验证全部 22 个具体 ID 仍无标签、无任何现存容器引用，使用非强制 image rm；全部 22 个删除成功。仅 prune 超过 24 小时的未用构建缓存，命令报告 611.9MB；没有运行 system/volume/container prune。[清理证据](./evidence/109-cache-cleanup-20261214.json)

文件系统已用量在观测区间下降约 2.56GB，但可用空间只从 0 增至 917245952 字节（约 0.92GB），不能把已用下降量等同可用增加量。收尾再次检查时可用空间又为 0；原后端 healthy、HTTP health 200，原服务镜像未改变。历史 DM 数据、在用数据库、日志和离线包未清理。

## 清理构建残留后的首次预检（历史状态）

清理后通过原服务配置对目标临时桶执行本次唯一前缀的 34 字节写入探测，MinIO 返回 **XMinioStorageFull**，没有成功上传对象。[存储预检证据](./evidence/109-storage-preflight-20261214.json)

该阶段未停服或切换服务；随后按用户单独授权继续清理并重新部署，结果见下文。不能将此处首次失败视为当前存储状态。DM8 数据库级验收仍待相应环境。

## 持续增长来源的只读核对

进一步定位到 xpie-app 写层约 104.14GB，其中 /tmp 约 98G；主要为 xpie-attachment-* 附件下载临时目录。[目录盘点](./evidence/109-active-growth-audit-20261214.json)、[大目录明细](./evidence/109-tmp-detail-audit-20261214.json)。

当前 87 个临时附件目录中，已冻结 39 个超过 24 小时、单一普通文件、未发现进程打开的 `.resource.download.*.tmp`，合计 48314557450 字节（约 48.3GB），且都超过应用的 100MiB 附件上限。`/xpie/server/xpie/communication/adapter/bridge.mjs` 通过外部平台 CLI 下载至临时目录；异常分支只删除预期最终文件 resource.download，遗漏 CLI 的 .tmp。没有修改该应用代码、凭据或原始附件。[候选及代码片段证据](./evidence/109-old-attachment-candidates-20261214.json)。

用户随后明确授权删除这 39 份旧临时副本。先 dry-run，再逐个复核原路径、inode/大小/mtime、普通单链接文件、超过 24 小时、目录中只有该文件且没有进程占用；最终删除 **39 份、0 跳过，共 48314557450 字节**，仅移除随之为空的对应临时目录。[预演](./evidence/109-attachment-cleanup-dryrun-20261214.json)、[执行结果](./evidence/109-attachment-cleanup-result-20261214.json)。未修改或重启 xpie-app，外部附件、近期/在用副本、历史 DM 数据均保留。

清理后可用空间为 45338652672 字节，原配置 MinIO 的 34 字节唯一前缀对象写入、读回及删除均通过。[清理后存储预检](./evidence/109-storage-preflight-after-cleanup-20261214.json)。后续仍有其他服务持续写盘，不能将这一时间点的空间视为长期保证。

## 重新部署与历史迁移适用性

后端/Worker 已部署 `5ee34f43626061afcd5f020d7eebedd4fc359109`，前端仍使用 `f8b43f7948` 构建（两提交间前端源树未变）。正式 Alembic 升级到 `f002_session_version_tag_filters`，主服务健康；两个独立本地目录的临时 API 节点也已启动并健康。精确镜像和备份指纹见 [部署记录](./deployment-109.md)。

修复后历史统一迁移 dry-run 又报告 `migration_reference_state_original_index_configuration_mismatch`，仍未执行 apply。重新核对已确认的 `features/v3.1.0-beta2/006-reference-hints/spec.md` AC-07/10/11 与当前安装、租户创建、引用读取代码：正常业务和开服不依赖辅助索引、Coverage/Run；先前把缺少 Coverage 视为所有环境开服前置的判断不准确。本环境只有 1 个原生 SPACE、0 旧知识文件/QA/助手/工作流，无待转换历史业务，因此历史转换不适用；没有补造 Coverage 或改写其他四类模型配置以满足旧 CLI。

按本特性正式 CLI 刷新 Root 的 assistant_llm 单源辅助引用后，五类原始模型配置 hash 均保持不变。现有 LLM 与 Embedding 能返回非空组件结果；后续固定输入及应用调用证明 LLM 流没有完成标记，因此连通性不能视为模型可用。已正常登录应用管理员，创建专用前缀验收租户及测试用户。

后续六项非模型现场检查、真实沙箱代码双轮覆盖及 Word/PPT 原包组件通过；补充独立沙箱私有 IPC 修复为 7d14bb79e3、16 项相关回归通过。Excel profile 恢复后仍发生 Calc 原生崩溃，原启动器对照也失败；模型生成、完整生命周期/页面及旧质量对比未完成。完整成功/失败证据均见 [部署记录](./deployment-109.md)，T003/T034 保持未完成，尚不出具整体 L2 PASS。
