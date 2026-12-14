# 109 真实环境部署与验收

用户于 2026-12-11 授权在 192.168.106.109 的 /opt/server/bisheng-zgq 部署最新代码并真实验收。SSH 凭据不写入仓库。

**当前状态（2026-12-14）**：后端仍为 `727bae96afbd381c750fb3f6a8b2508580152819`，四角色使用 `sha256:6a002840494e08bc752bf4b21d6965fec273ac3fa053dd32f8ee6f2b74af9609` 并连接原专用沙箱，配置、命令、队列及租户模式未改。正式前端已部署 Client 文件响应/multipart 修复 `43f34a06a4da4148eb0809ebd77eb072cf557175`，镜像 `sha256:be3a7aab5f3b2b40edfc1c8e4591a06445450437251b843b5fa341eb6152fa4e`；Platform 静态树与 f8b43f7948 相同。18 个真实配置 pytest 用例及两个通道探针已有分批通过观察，本轮独立假模型批量也通过；普通用户真实附件复制和历史预览通过，单条评测两次仍过载。最终 110 个工作区关闭且对象清零，临时模型与 UI 容器清理。完整 Feature 仍为 PARTIAL，质量、既有 Calc 和本轮 DM8 实测暂缓。见 [最新验收](./e2e-batch-and-client-20261214.md)、[前端部署](./evidence/109-client-file-deployment-20261214.json)、[最终角色核验](./evidence/109-batch-client-final-deployment-20261214.json)。下文旧构建、未接线和 BLOCKED_RESTORED 均为历史记录。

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

旧质量基线镜像是精确的开发基线源码；本段为初次构建快照，后续已执行 Q01/Q02 部分样本，见 quality-baseline.md。现有环境的原运行镜像不冒充这个基线。

## 12-11 实际升级阻塞（历史尝试）

结果为 **BLOCKED_RESTORED**：新版未切换为业务服务，真实验收未开始。[脱敏执行记录](./evidence/109-deployment-result.json) 保存构建、备份、恢复和 HTTP 核验事实。

1. 仅停止本项目原后端/Worker，存储与其它项目保留。停服后再次备份业务及权限数据库，`mysql-before-switch.sql.gz` 的 SHA256 为 `f18922550bba4bbe292243a9542bdab6b9bc92987d26fb576f25306ca252f3d4`，gzip 完整性检查通过。
2. 使用新构建运行原有安装初始化与 `alembic upgrade head`，成功到达唯一 head `f002_session_version_tag_filters`。创建了 7 张缺失模型表，正式迁移均成功；未修改、跳过或 stamp 迁移历史。
3. 当时库 `installation_bootstrap.state=completed`，`knowledge_unification_run` 为 0 条。按当时对升级指南的理解，在停服状态运行 `python scripts/unify_knowledge_spaces.py --run-id assistant-109-20261211 --dry-run`；后来核对确认缺少 Coverage 本身不是当前开服前置，见 12-14 适用性更正。
4. dry-run 在 history 阶段退出 4：MySQL **1267 Illegal mix of collations**，`preflight_complete=false`、`can_apply=false`、`ready=false`。没有执行该数据迁移的 apply。

失败查询位于 `src/backend/bisheng/knowledge/domain/repositories/unification_history_empty_root.py:142`：`resource_permission_mode.resource_id = CAST(knowledge.id AS CHAR)`。该文件相对最新目标线没有助手分支改动。通过相同新镜像和原配置再次执行只读 `EXPLAIN`，稳定复现 1267；实际 MySQL 8.0.43 的 server/database collation 为 `utf8mb4_unicode_ci`，Python 连接及 CAST 的 collation 为 `utf8mb4_0900_ai_ci`，`resource_id` 列为 `utf8mb4_unicode_ci`。因此不能通过只看库默认排序规则判断查询兼容。

当时没有修改现有库排序规则、伪造 Coverage 或执行失败后的 apply，而是恢复原库/服务。三处查询兼容遗漏在 12-14 正式修复；历史数据转换应先判定实际适用性，不能将旧 CLI 的索引检查统一作为当前开服前置。

## 12-11 恢复结果（历史快照）

- 保存升级后的业务库快照 `mysql-after-schema-bisheng.sql.gz` 和所有日志，再从停服快照**仅恢复 bisheng 业务库**；没有导入或覆盖 OpenFGA/system 库，也没有修改其它部署。
- 恢复后为原 revision `v310_f025_dataset_catalog`、225 张表、1 用户/1 租户/1 知识空间/2 模型。原后端、Worker、前端的容器 ID 和镜像 ID 均与部署前相同；后端 healthy，Worker running。
- `127.0.0.1:7861/health`、3002 管理端、`/workspace/`、`/api/v1/user/public_key` 均 HTTP 200。可访问原页面 `http://192.168.106.109:3002`；这证明原服务恢复，不证明新版功能验收。
- 两个不共享本地数据目录的验收节点仅生成配置，未启动；未创建测试用户、模型、应用或其它验收业务数据。原配置的单租户开关不变。
- 构建镜像、数据库备份、私有 Compose 和日志保留在上述 deploy-records 目录，供后续处理。目录 0700、敏感文件 0600，不复制原配置、数据库备份或凭据到仓库。

T003/T034 保持未完成，111 条 QA 用例未执行，不出具 L2 PASS。真实模型、原包 Office 技能、执行器、多节点和数据库并发验收均未发生；此环境仅为 MySQL，DM8 还需相应授权环境。

## 2026-12-14 后续处理

用户授权修复排序规则问题。已将原候选筛选和同链路标签校验的三处数字转文本比较统一改用现有 StrJoinKey，68 项回归通过；109 的实际 MySQL 中，两条完整修复查询的 EXPLAIN/SELECT 均通过，原查询仍稳定重现 1267。详细修复与局部复核见 [后续记录](./collation-fix-20261214.md)。

本轮发现根分区满盘。经用户确认，仅清理 22 个未引用无标签镜像及旧构建缓存，保留约 53G 历史 DM 数据。清理后可用约 0.92GB，但目标 MinIO 的 34 字节写入仍报 XMinioStorageFull。因此本轮未停服或重试数据库升级，业务服务仍为原构建；当前阻塞已从排序规则改为实际存储空间不足。

以上是当日第一次清理的阶段状态。用户随后批准删除已冻结的 39 份超过 24 小时、无占用的 Xpie 附件下载临时副本，共 48314557450 字节；全部删除，历史 DM 数据保留。MinIO 唯一前缀对象写入、读回及删除通过，随后按既有授权继续部署。

### 12-14 部署结果

新记录目录 `/opt/server/bisheng-zgq/deploy-records/assistant-320beta1-20261214-5ee34f4362` 为 0700，敏感文件 0600。停本项目应用写入者后新建业务/OpenFGA 一致备份 `mysql-before-switch.sql.gz`，gzip 校验通过，SHA256 `ab7f005d3e079c9439466988c4549e24b976d270a454a3a8ce36cf8fe7540570`。正式 Alembic 升级成功到唯一 head `f002_session_version_tag_filters`。

后端/Worker 使用 `local/bisheng-assistant-backend:5ee34f4362`，镜像 ID `sha256:c48d84e0b452d83cddce89badb948b8fce96a54dd59688b9a89c17f6ad0bd331`。前端仍使用上表 `f8b43f7948` 镜像。保留原 F025 Worker 入口、配置/密钥/数据挂载与端口；删除四个已过时的迁移文件覆盖挂载，使用镜像正式迁移。主部署的单租户开关不变。主后端 health、管理端及 Client 页面均 HTTP 200。[脱敏部署核验](./evidence/109-deployment-verification-20261214.json)。

两个临时 API 节点使用相同新镜像，各自独立 `/app/data` 宿主目录及网络别名，宿主只监听 127.0.0.1:7862/7863；通过 SSH 隧道进行验收。只有临时节点的派生配置启用多租户，用于独立验收租户，不更改原主配置。两节点健康及数据目录分别记录在现场证据。

### 历史辅助索引适用性更正

修复查询后历史 dry-run 仍因 `migration_reference_state_original_index_configuration_mismatch` 失败，未执行 apply。当前已确认合同 `features/v3.1.0-beta2/006-reference-hints/spec.md` AC-07/10/11 和实际代码明确：安装、租户创建、开服及正常业务不依赖辅助引用、Coverage/Run。本环境只有 1 个原生 SPACE，旧知识文件、QA、助手、工作流均为 0，不需要历史业务转换。[适用性证据](./evidence/109-migration-applicability-20261214.json)。先前把旧 CLI 当作所有环境开服前置的解释已更正，没有伪造迁移结果或 Coverage。

仅执行本特性正式的 assistant_llm 单源引用刷新 CLI；Root 五类原始模型配置 hash 不变，其他四源未改。当前引用业务回归另有 9 passed，辅助提示不阻塞业务。

### 真实验收进展

使用用户提供的应用凭据正常登录后，经标准 API 创建 `e2e-assistant-20261214` 专用租户（ID 2）、三个测试用户、三个模型提供方及测试助手。原 Root 模型配置和可见策略未改；测试模型 ID 3/5/6 均沿用原模型名/连接，仅测试租户设置 A 可见 3 个、B 可见 2 个、C 无候选。

用户单独明确授权的测试所有者令牌只在受限部署目录临时保存；模型夹具创建结束已删除。管理员密码、模型密钥、会话令牌及私有 profile 不提交 Git 或验收材料；用户后续授权的模型密钥按正常配置 API 保存在专用测试租户供应商。

初次 3 项 E2E 为 **2 passed / 1 failed**；随后扩展无需模型的定向检查，最终为 **6 passed / 1 deselected**：隐藏模型投影和协作者保存、C 无模型候选且编辑/调试拒绝、原字节/Range/跨节点下载、窗口隔离和关闭后立即拒绝、两节点上传/关闭竞态。日志分别为 [首次完整执行](./evidence/109-live-initial-20261214.log)、[六项定向验证](./evidence/109-live-no-model-20261214.log)，两组重叠不相加。

现有模型 `gpt-6-astra` 的 `http://192.168.106.7:8080/v1` 端点虽能通过“返回内容非空”的组件探测，真实图调用因无完成标记返回 10499。独立固定“只回复 OK”的直接流诊断也返回无语义字符，且没有 finish_reason/usage；组件连通不代表真实模型可用。[脱敏观察](./evidence/109-model-stream-diagnosis-20261214.json)。已请求可用工具调用模型，不放松流结束保护或冒充质量通过。旧质量基线、模型驱动完整主链及 DM8 数据库级验证仍需补齐，T003/T034 未勾选。

### 执行器依赖与组件证据

原配置使用 ContainerExecutor，但沙箱地址为空。已给两个临时 API 节点接入本项目专用沙箱，使用新生成的独立测试密钥，原沙箱/模型密钥未复制。主服务环境不改。新沙箱无宿主端口、独立网络、只读根文件系统、会话 UID 隔离及 CPU/内存/进程限制；私有 Compose 保持 0600。

运行器源码来自当前 5ee34f4362，派生镜像 `sha256:f4510bff35cb4af761fd4e7fffc0bc7179ae7b4098ba618e1a98c9ec4fd07dbd`；基础镜像 `sha256:1c6bd7589802c23cd9bf2a350e01bef4436dd6fc34919102f2cf5168ec2aaa2f` 的第三方依赖/Office 二进制保留，基础层逐一核验。不能把旧基础镜像内所有依赖都宣称为按当前锁重新构建。

通过既有 ToolExecutor 权限/计费入口及真实沙箱，在专用工作区两轮写相同路径，退出码均为 0，MinIO 实际字节匹配，hash 变化且 file_id 保持不变。[执行器组件结果](./evidence/109-executor-component-20261214.json)。这是无 LLM 的组件调用，未替代模型驱动 E2E。

新租户的 Word/PPT/Excel 包 hash 与镜像原包一致。初次 Excel 重算遇到 LibreOffice profile 初始化失败，诊断得到 `ERROR: no valid pipe path found`。仅将 `/sessions` 缩短为 `/s` 未解决问题，不能将路径长度认定为这一报错的根因。对应 LibreOffice 25.2.3.2 启动源码先要求 `/tmp`/`/var/tmp` 可写，与当前 UID 隔离的共享目录规则冲突；见 [原启动器](https://github.com/LibreOffice/core/blob/libreoffice-25.2.3.2/desktop/unx/source/start.c#L271) 和 [私有 IPC 参数支持](https://github.com/LibreOffice/core/blob/libreoffice-25.2.3.2/sal/osl/unx/pipe.cxx#L118)。

独立本地提交 `7d14bb79e3` 添加沙箱专用启动器，用当前会话 TMPDIR 作为 IPC 目录；Compose/Helm 同步短会话卷 `/s` 以满足 socket 长度限制。共享 `/tmp` 仍为 0755，不放开 UID 隔离。两分支参数保留及既有部署安全回归 **16 passed**，见 [日志](./evidence/office-launcher-regression-20261214.log)。仅新增临时验收沙箱切换镜像 `sha256:b53d4064d4133a3ac4032b9a6bdeea0fc9a91f0f66abb547b552dade6ce60ef3`，主后端/Worker/前端保持上述镜像。

现场原包 Word 程序重开、PPTD 检查/导出及两种产物 MinIO hash 通过；原包未改。Excel 私有 IPC 修复后 profile 初始化通过，随后实际重算发生原生 `Signal 11`，公式缓存仍为空。一次性断网、无凭据、无可写宿主数据的原镜像/原启动器对照也失败；两者均保持 2GB 地址空间上限。进一步限制 JVM 虚拟内存的对照仍失败，不能认定简单缺包或已解决。当前镜像实际已安装 Calc、Impress、Writer、default-jre-headless 和 libreoffice-java-common。

Word/PPT、Excel 失败和原启动器对照分别归档：[Word/PPT 成功](./evidence/109-office-word-ppt-20261214.json)、[IPC 修复后完整 Office 检查](./evidence/109-office-final-20261214.json)、[原启动器对照](./evidence/109-office-original-launcher-20261214.json)、[受限 JVM 对照](./evidence/109-office-jvm-control-20261214.json)。Excel 未通过不被其他产物或模型回复抵消；当时模型端点不可用，后续真实模型记录见下节，Calc 原生崩溃仍未解决。T003/T034 保持未完成；Office 原包的图驱动生成、界面预览、完整质量比较或正式环境证明未完成。

**12-14 范围澄清**：重新通过已登录页面读取 PRD（页面显示最近修改 12-10 23:14），核对 2.1、2.3 与“四、测试重点”。PRD 要求按技能规范生成文件、正确传递脚本失败结果并继续运行，没有新增“修复 Calc/验证公式重算”的专门条款。Calc 是 LibreOffice 的电子表格组件；本次失败来自对原有 bisheng-xlsx/scripts/recalc_check.py 的无模型组件检查：写出带公式的 xlsx，再调用 Calc 重算并检查缓存值。它既不是上传 Excel 的解析失败，也不是已经证明模型生成了错误代码。该项应作为既有 Excel 技能/沙箱兼容问题单列，不把修复 Calc 本身扩展为助手改造的新需求；带公式 Excel 的完整生成场景仍未证明通过，技能失败按 PRD 回传及文件交付等集成行为仍需验收。[PRD 技能运行规则](https://dataelem.feishu.cn/wiki/Q0eMwvCbXiP4BbkQkl3cLw51nRg#doxcnpnLA3WRrJz1YZfYYzzi4Ql)。

“主 Worker 执行器未接线”指主部署中消费工作流任务的 Celery Worker 尚未配置可调用的代码沙箱地址/认证；并非 Worker 未启动或工作流队列未接通。工作流助手节点由该进程执行，代码工具再调用独立沙箱。主 API 原执行器地址也为空，两个临时 API 节点已接入测试沙箱；因此其通过证据不替代主 API/工作流 Worker 实际角色的执行器配置与复验。配置技能时自动绑定工具，与进程实际能访问沙箱是两个步骤。

### 用户指定真实模型后的后续验收

用户提供 gpt-6.2-sol 接口并另行允许密钥用于测试 M1/M2 和向量验收。测试租户模型 3/5/6 均接同一真实 LLM，4 使用已探测的 qwen3-embedding-0.6b（1024 维）；ID 与可见关系不变，A/B/C 仍为 3/2/0。Root 供应商和五类原配置 hash 不变。

正式 consumer 用例复现首条上传附件在父会话落库前触发 10427。共享 WorkspaceService 已修复，先失败后 46 项回归通过；镜像 `local/bisheng-assistant-backend:7d8c7b3448` / `sha256:c97018722a8a621265189b0b27256b199cce1b128494ab50f6b9379e84c8bc66` 已更新主后端、原 Worker、peer A/B。原 F025 入口、凭据、数据和端口保留，沙箱及前端不变。

原七项首次通过；增加正式消费并修复后，早期完整复跑出现上游过载。空间恢复后最新完整八项 8 passed（60.36s），失败历史保留。实际文件覆盖 hash、稳定 ID、C 运行已发布应用、B 下载拒绝、删除撤权、36 个关闭工作区与零剩余对象见 [现场记录](./model-live-20261214.md) 和 [脱敏审计](./evidence/109-gpt62-audit-20261214.json)。完整消息审计留在服务器私有部署目录，归档只含固定测试 ID、计数及 hash。

精确旧 API 和旧 Worker 已启动；环境变量覆盖 Celery 地址无效的问题已改用私有 YAML 并核验双方实际连接独立带认证队列，不启动旧 Beat。最初旧 Q01/Q02 各三次输出已保留（重复工具/递归或过载失败）；完整质量集未运行。空间恢复前，合成 TXT 已解析、入库失败定位于 Elasticsearch 新索引创建超时：集群元数据任务积压约 10.1 天、根盘使用率 93%。未把它归因为向量模型或解析器故障，亦未放宽磁盘水位。

最终核对：后端、Worker、前端、两临时 API 节点及专用沙箱均 running，主站/Client 和三个 API health 全部 HTTP 200；剩余可用约 31.4GB，远端测试会话令牌文件不存在。[最终镜像/健康核验](./evidence/109-final-deployment-20261214.json)。实际后台已将测试租户 17 个工作区全部关闭、对象清零，pending/error 均为 0；没有手动代替调度清理。[回收观察](./evidence/109-workspace-cleanup-20261214.json)。

本轮额外观察到仅提交 tool_list、不传 temperature 的局部 PUT 会写入 NULL 并报数据库错误；8d91a3d309 原基线的同一实现也直接写 req.temperature，本特性未引入该行为。验收夹具按实际前端的完整设置 DTO 保留模型/温度，未顺带修改既有局部 PUT 合同。

## 12-14 保留历史数据迁移及 Elasticsearch 恢复

用户明确批准将历史 DM 数据从 `/opt/server/dm/bisheng-dm/docker/data` 迁至 `/data/bisheng-history/dm-docker-data`，保留原路径软链接。97,631 个普通文件逐文件 checksum 及元数据校验无差异后才释放根盘旧副本；根盘净增 53,459,886,080 字节，历史数据完整保留。未再删除日志、镜像或其他附件，见 [迁移记录](./disk-space-followup-20261214.md)。

空间恢复后，仅重启本项目 ES，13.01 秒；容器 ID、镜像、数据挂载相同，原 10.1 天元数据积压清零，磁盘使用率 78%，未修改水位。单节点副本未分配仍为 yellow。正常 API 重试专用合成知识文件 1，最终 status=2、remark 为空，证明实际入库成功；[知识文件状态](./evidence/109-knowledge-ingest-after-space-20261214.json) 已归档。该恢复不等于完整质量集或页面验收通过。

之后补齐 Q01–Q04 旧、新各三次的部分诊断，24 次中 16 次上游过载。用户确认保持当前模型，稳定后完整批次复验，详见 [质量记录](./quality-baseline.md)。页面认证 502 另定位到 nginx 缓存旧后端 IP，经配置检查与平滑重载恢复；已正常登录并完成部分页面检查，临时多租户前端和转发已清理，见 [页面记录](./browser-live-20261214.md)。

收尾正常维护核验 55 个工作区全部关闭、cleanup_pending=0、剩余对象 0；实际 Root 五类模型配置 hash 不变，临时 owner token 不存在，历史原路径仍为正确软链接。07:57 UTC 根盘可用 57,749,852,160 字节；其他服务仍有持续写入，迁移净释放量以切换收据为准。见 [收尾审计](./evidence/109-post-batch-audit-20261214.json)。
