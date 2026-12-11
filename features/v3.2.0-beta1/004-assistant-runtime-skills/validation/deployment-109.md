# 109 真实环境部署与验收

用户于 2026-12-11 授权在 192.168.106.109 的 /opt/server/bisheng-zgq 部署最新代码并真实验收。SSH 凭据不写入仓库。

## 部署前核对

- 实际 Compose 项目 bisheng-zgq-f025，配置 docker-compose.f025.yml/.env.f025；页面端口 3002，后端宿主仅本机 7861。
- 原后端/Worker 镜像 ID 11913d5d94dae4c86a686ce07176db286aa486171aff25ce42b8dd85f5bd7673，前端 f4d3c6074bf443bc94d1524b7563a2ff793fa461f0ed85c9d62c7f1801eaa689。
- MySQL 当前迁移 v310_f025_dataset_catalog，1 租户/1 用户，业务库约 10.6 MB。已有在线配置：LLM gpt-6-astra（ID 1），embedding text-embedding-v3（ID 2）；此处只证明配置存在，尚未证明模型真实调用。
- 原数据库/Compose/env 备份保存在 /opt/server/bisheng-zgq/deploy-records/assistant-320beta1-20261211-202202，权限 0700/0600。mysql-before.sql.gz 已 gzip -t 通过，1103192 字节，SHA256 5c7c24a056e95891e2b5c9a75d41f24377185ece46f1ba53d145abf1ceb8975c。
- 同机其它项目不更新，存储及服务凭据继续沿用当前部署。历史迁移文件挂载将在与新镜像内正式迁移核对后处理，不以临时改迁移代码绕过升级。

## 最新代码集成

本地助手实现提交 b92a061f93。本次 git fetch 确认 feat/3.2.0-beta1 最新为 41f352c098f418a6905fbdfcde4589b4667da8e4，已合并双方改动并逐项处理冲突。

版本目录已有 F001 自检、F002 知识检索和 F003 Vibe，助手目录顺延为 F004 / 004-assistant-runtime-skills；规格 68 条 AC 与业务范围不变。同步保留两类 Beat 任务、新版非助手上传默认值和页面自检标识；三语 JSON 按共同祖先逐键合并。

新自检对退休助手名单的引用改为用户可选模型目录/已验证工作流模型，自动填充不再写退休名单，系统模型页面自检改读工作台其他设置中的自动优化入口。相关集成测试与最终构建记录随后补充。

## 最终构建与本地复验

本次目标提交为 `f8b43f7948fef0ad71cba883217c34c4d77173b2`，已包含目标线 `41f352c098f418a6905fbdfcde4589b4667da8e4`。助手实现提交 `b92a061f93`，集成提交 `8a837ec14f`；最后一项仅为 KnowledgeModel Props 显式类型，解决最新 F002 测试触发的严格类型检查失败。后端源树与集成提交相同。全部提交只在本地，未推送。

- 后端核心 205 passed、自检/自动填充/候选集成 96 passed；两组可能重叠，不相加。
- Platform 助手/模型选择 31 passed，系统模型页相关 13 passed；Platform 1569、Client 2101 个 strict files 检查通过，两个生产构建通过。
- 三语一致性和相关后端 Ruff 检查通过。上述为本地验证，日志位于本目录 evidence/latest-beta1-*.log，不能作为真实模型验收。
- 原始上传包 SHA256 `c9e346206407693f370a33df2ea841a65d2485ba9cd9bc0df4d89515361809e9`；最终构建增量包 SHA256 `2b720eb4511305293c6bb610f074c5ffc0b1e9917ea0ae1556f208c0ad38124f`。服务器按 manifest 校验 13534 个文件。镜像使用固定基础镜像 digest 和 frozen uv.lock；构建时清除镜像内被源码删除的旧模块，再复制完整目标源码。

| 镜像 | Image ID |
| --- | --- |
| local/bisheng-assistant-backend:f8b43f7948 | sha256:38cc0e7edc545c3d48cb56086ce5ff77db1e37415b00ec191513f08f929ae2f5 |
| local/bisheng-assistant-frontend:f8b43f7948 | sha256:f74e47d3f2fb0ff00d1fa37e9158955d1599726e6ccdf990026f5f603f80845b |
| local/bisheng-assistant-baseline:8d91a3d309 | sha256:fda1dd42d814086d67e3d5172a34743fa5cb9ca935d99526431c215548cbbc0e |

旧质量基线镜像是精确的开发基线源码，尚未执行质量样本。现有环境的旧镜像不冒充这个基线。

## 实际升级阻塞

结果为 **BLOCKED_RESTORED**：新版未切换为业务服务，真实验收未开始。[脱敏执行记录](./evidence/109-deployment-result.json) 保存构建、备份、恢复和 HTTP 核验事实。

1. 仅停止本项目原后端/Worker，存储与其它项目保留。停服后再次备份业务及权限数据库，`mysql-before-switch.sql.gz` 的 SHA256 为 `f18922550bba4bbe292243a9542bdab6b9bc92987d26fb576f25306ca252f3d4`，gzip 完整性检查通过。
2. 使用新构建运行原有安装初始化与 `alembic upgrade head`，成功到达唯一 head `f002_session_version_tag_filters`。创建了 7 张缺失模型表，正式迁移均成功；未修改、跳过或 stamp 迁移历史。
3. 现有库 `installation_bootstrap.state=completed`，但 `knowledge_unification_run` 实际为 0 条。初始化标记不能代替正式 Coverage。按升级指南，在停服状态运行 `python scripts/unify_knowledge_spaces.py --run-id assistant-109-20261211 --dry-run`。
4. dry-run 在 history 阶段退出 4：MySQL **1267 Illegal mix of collations**，`preflight_complete=false`、`can_apply=false`、`ready=false`。没有执行该数据迁移的 apply。

失败查询位于 `src/backend/bisheng/knowledge/domain/repositories/unification_history_empty_root.py:142`：`resource_permission_mode.resource_id = CAST(knowledge.id AS CHAR)`。该文件相对最新目标线没有助手分支改动。通过相同新镜像和原配置再次执行只读 `EXPLAIN`，稳定复现 1267；实际 MySQL 8.0.43 的 server/database collation 为 `utf8mb4_unicode_ci`，Python 连接及 CAST 的 collation 为 `utf8mb4_0900_ai_ci`，`resource_id` 列为 `utf8mb4_unicode_ci`。因此不能通过只看库默认排序规则判断查询兼容。

未以修改现有库排序规则、伪造 Coverage、忽略错误或临时修改迁移脚本继续升级。下一步需处理正式历史迁移的比较兼容问题，完成针对性数据库验证，再重新执行 dry-run / 正式迁移；这属于现有知识空间升级前置问题，未算作助手 PRD 1–4 的开发完成项。

## 恢复与当前环境

- 保存升级后的业务库快照 `mysql-after-schema-bisheng.sql.gz` 和所有日志，再从停服快照**仅恢复 bisheng 业务库**；没有导入或覆盖 OpenFGA/system 库，也没有修改其它部署。
- 恢复后为原 revision `v310_f025_dataset_catalog`、225 张表、1 用户/1 租户/1 知识空间/2 模型。原后端、Worker、前端的容器 ID 和镜像 ID 均与部署前相同；后端 healthy，Worker running。
- `127.0.0.1:7861/health`、3002 管理端、`/workspace/`、`/api/v1/user/public_key` 均 HTTP 200。可访问原页面 `http://192.168.106.109:3002`；这证明原服务恢复，不证明新版功能验收。
- 两个不共享本地数据目录的验收节点仅生成配置，未启动；未创建测试用户、模型、应用或其它验收业务数据。原配置的单租户开关不变。
- 构建镜像、数据库备份、私有 Compose 和日志保留在上述 deploy-records 目录，供后续处理。目录 0700、敏感文件 0600，不复制原配置、数据库备份或凭据到仓库。

T003/T034 保持未完成，111 条 QA 用例未执行，不出具 L2 PASS。真实模型、原包 Office 技能、执行器、多节点和数据库并发验收均未发生；此环境仅为 MySQL，DM8 还需相应授权环境。
