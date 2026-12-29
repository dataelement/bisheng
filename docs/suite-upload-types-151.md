# 专家套件上传类型共享校验（Issue 151）

本分支原始候选实现上传类型能力与服务端兜底；本次历史整合接入主线程已合并的 PR153 重命名代码，助手入口仍由主线程处理。原始基线为 `b6a1f06e32719bfabe3966795c62f3271e11170d`；最新合并关系与复核结果见文末。本地测试不代表 105 或真实客户端验收，候选不自动合并、部署。

## 规则来源

唯一人工维护的扩展名源为 `src/backend/bisheng/knowledge/domain/upload_types.json`。服务端 `upload_type_policy.current_upload_extensions()` 读取当前配置，`GET /api/v1/env` 的 `uns_support` 也使用此函数。用户端 GUI 的回退数据与音视频分类来自生成文件 `knowledgeUploadTypes.generated.json`，由根目录 `scripts/generate-knowledge-upload-types.py` 生成；`--check` 和后端测试校验逐字节一致。GUI 运行时优先使用 `/env.uns_support`，不会以本地快照覆盖有效空列表。前端镜像只复制前端目录，故不跨目录导入后端文件。

图片能力沿用 `KnowledgeConf.image_parser_enabled`：由选中的 loader provider 及其解析服务配置决定；不是只判断 ETL4LM 名称。音视频能力沿用 `env.enable_media_upload`，缺省关闭，非布尔声明视为未知。配置使用既有配置服务及其缓存/失效机制。支持扩展名不意味着模型可用、文件完好或解析成功；这些仍由原有管线判断。本分支未取得部署后 105 的图片、音视频配置对照证据。

本次覆盖资源类型 0/1 的既有普通文件解析入口及类型 3 知识空间，保留原有合法上传。结构化问答表格导入是另一条业务路径，本次没有扩大其类型。类型 2 个人知识库、工作台聊天附件 `/files` 和 `knowledgeUpload` 不纳入本次正式知识空间上传过滤。

## 冻结契约

可供 Apifox 使用的字段、请求/响应示例和错误外层以 [本轮 OpenAPI 源码](api/expert-suite-rename-upload-types.openapi.yaml) 为准；其中 rename 页引用原始独立提交 `7d793d973a`。本次合入 PR153 后本上传分支具备两项 MCP 能力；文档当前仍为 developing，本轮未导入或发布。

工具：`bisheng_knowledge_upload_capabilities`；HTTP：`GET /api/v2/filelib/upload_capabilities`。

输入类 `UploadCapabilitiesInput`：`knowledge_id` 为严格正整数；`parent_id` 为严格正整数或 null，缺省 null。文档知识库不接受文件夹目标。

输出类 `UploadCapabilitiesData`：

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 固定 1 |
| `status` | 成功声明固定 `known` |
| `knowledge_id`、`parent_id` | 本次读取授权对应的目标 |
| `resource_type` | 0、1 或 3 |
| `supported_extensions` | 小写、不含点的扩展名列表；有效空列表表示已知零支持 |
| `filename_rule` | 固定 `last_suffix_case_insensitive`，只比较最后一个后缀 |
| `rule_version` | 不透明规则摘要，不是上传授权或上传凭证 |

读取失败/异常声明抛 `KnowledgeUploadCapabilitiesUnavailableError`，复用配置错误码 **10031**；类型拒绝复用 `KnowledgeFileNotSupportedError`，业务码 **10914**。错误不转成有效空列表。调用方不得猜测、变换扩展名、根据 MIME 放行或将未知记录为“全部跳过”。

读取能力要求 `knowledge:read`；当前租户必须与操作者及目标一致。知识空间/目录使用既有 visible 动作及目录归属/回收状态验证，普通库使用既有读取授权。能力查询不签发凭证、不授予 upload_file、不暴露完整配置。切换身份、租户、环境、目标后重新查询；实际上传与替换仍独立校验当前权限和规则。

## 实际调用路径与时序

| 路径 | 服务端闸门 | 本地证据类型 |
| --- | --- | --- |
| MCP 内联/远程来源 | 先 `ensure_upload_allowed`；`prepared_upload` 类型预检；正式服务再次校验 | 工具/适配器单元与原有远程下载回归 |
| Open API 服务账号 multipart | 先目标上传权限，再类型、临时缓存与共享正式服务 | 实际 FastAPI ASGI 路由，存储/权限端口模拟 |
| 员工 multipart/一次性上传凭证 | 原身份与目标授权后，在 stage 创建前按类型拒绝；一次性凭证在失败尝试后仍销毁 | 实际 FastAPI ASGI 路由；签发/销毁端口模拟 |
| GUI 有目标的上传暂存 | 先目标读取权限，再类型及字节存储；暂存不授予最终目录上传权限 | 原 endpoint 函数单元测试，不等同 GUI 浏览器 |
| 普通知识库同步/异步注册 | 原写权限及租户一致性后批次预检；`process_one_file` 在判重、正式对象及记录前再次检查 | 实际 save/asave/process 服务方法，端口哨兵 |
| 知识空间 `add_file` | 原目标 upload_file/归属/租户检查后预检；复用正式文件管线 | 实际服务方法及目录合法上传回归，外部端口模拟 |
| 原目录注册 `upload_folder_items` | 在新目录创建前预检相对名及真实暂存文件名；直接无效批次维持预检拒绝语义 | 目录共享服务回归 |
| 当前 GUI 暂存目录提交/审批 | `authorize_file_change` 先目标授权再类型；正式 `add_file_in_uow` 在文件、相对目录及文档版本图前重新检查 | 审批执行 SQLite 事务回归；能力变为零时无正式图/执行步骤/任务 |
| 同名确认/替换 | `resolve_confirmation` 替换前重读类型；共享库/空间替换方法校验实际临时对象及新显示名 | 确认回归和共享替换服务方法；取消仍可操作 |

普通重新解析历史正式对象不作为新上传追溯拦截。服务端跳过/拒绝不返回已有同名文件充当新上传结果，也不触发该旧文件标签处理。客户端混合批次的固定输入清单与汇总由套件实现；本分支不增加批次事务或撤销系统。

## 验证与未验证

RED 证据包括：缺失工具/适配器 2 项、缺失策略 21 项、实际建档/空间/目录入口越过闸门 3 项；另补 GUI 暂存和后缀空格回归。最终相关回归 408 项通过；新增规则服务分支覆盖率 100%，目标读取能力服务 97%（合计 99%）。覆盖率统计仅指两个新增服务模块，不代表整个知识领域、全部入口或前端覆盖率。新增文件 Ruff 通过；已改历史 Python 文件诊断从基线 272 条降为 236 条，无新增诊断；全文件 lint 并非全绿。生成快照、diff、UTF-8 无 BOM 检查通过。

测试仅复用已有 Python 3.11 解释器，所有源码、脱敏 `{}` 配置、测试报告及附加测试插件均在本 worktree；未修改复用环境依赖。测试用明确的模拟部署配置，外部数据库/Redis/MinIO/权限端口按既有 fixtures 模拟；审批执行用内存 SQLite。临时安装的 pytest-cov 6.3.0、coverage 7.10.7 仅用于本 worktree 报告，不新增生产依赖。

仍待主线程：双轮独立代码审查、共享模块冲突集成、原生助手入口与网关/真实套件联合调用、Apifox 同步、前端类型检查和镜像构建、真实中间件与 DM8 回归、按合并源码部署后的 105 正式记录/解析任务核验、环境音视频切换、多实例差异及旧/新套件组合验收。未修改 105、生产、模型配置或账单，也未绕过 CI。

回滚为撤销本次代码/静态生成资产；不需要数据库迁移。已合法完成的业务文件不会随代码回滚删除，已明确跳过的文件不会自动补传。

## 153/154 历史整合复核

用户授权本次以 Codex 复核替代 Claude，沿用已审查组合树 `72f2a3ec23`；本任务只处理上传工作树已有 merge，提交并推送功能分支，PR154 合并与 105 验证由主线程执行。

- 合并前上传 tip：`a008da8ed8`，包括原上传实现 `e5805768cb` 和接口文档。
- 当前 merge 的另一父提交：`427621fb85`，即主线程已合并 PR153 的业务基线；没有重启或替换这次 merge。
- 7 个冲突文件均逐块合并，保留 rename 与 upload-capabilities 两套契约、注册、文档；补齐自动合并不能相加的 registry/server 数量断言。
- 最终工具集合为 21，员工只读 PAT 发现 6 项、读写 PAT 发现 17 项；rename 保留 service-only 标记，HTTP source allowlist 不被 GUI 来源元信息扩大。
- 共用 application/contracts/registry、file handlers、标准 rename factory、只读核验脚本、registry/server 测试与 `72f2a3ec23` 内容一致。上传取名 helper 及 prepared_upload 调用取自同一审查树，保持原始后缀校验在 legacy trim 之前；不是新的上传规则。
- 相对审查树，刻意不带入 8 个助手生产文件的改动及 4 份助手测试；也不带入 `utils.get_request_ip` 针对无 client 内部助手请求的修复，保留本上传分支原值。该修复由主 integration 树保留，本分支没有修改它。除这些明确差异外，后端代码、测试、前端和脚本与审查树零差异。
- 没有删除原有定制文件，部署配置、迁移目录和前端功能未在这次合并中改动。

| 复核 | 结果 |
| --- | --- |
| 上传、MCP、rename 与审批相关回归 | 517 passed，0 failed / errors |
| `test/cofco`、`test/celery`、`test/database/test_alembic_single_head.py` | 28 passed，0 failed / errors |
| 四个新增共享模块行与分支覆盖 | 合计 99%；`upload_file_name`、`upload_type_policy`、`knowledge_space_rename_service` 均 100%，`knowledge_upload_capability_service` 97%（一条分支未覆盖），不是全项目覆盖率 |
| Alembic 离线图 | 单 head：`f090_space_recycle` |
| 生成快照 | `python scripts/generate-knowledge-upload-types.py --check` 通过 |
| 静态检查 | 新取名 helper 标准 Ruff 通过；共用历史文件仅排除原有 RUF001/002/003 后通过，未更改 lint 配置或 CI；合并相关生产文件 arch-guard、diff 检查通过 |

相关回归在 `src/backend/` 以 Python 3.11 执行：

```powershell
python -m pytest test/open_mcp test/knowledge/test_upload_type_policy.py test/knowledge/test_upload_type_entrypoints.py test/knowledge/test_file_change_upload_executor.py test/knowledge/test_knowledge_space_folder_upload.py test/open_api/test_upload_type_filter.py test/open_api/test_file_upload_validation.py test/open_api/test_pat_upload_remote_sources.py test/knowledge/test_file_change_request_service.py test/knowledge/test_file_change_rename_move_saga.py -q
python -m pytest test/cofco test/celery test/database/test_alembic_single_head.py -q
python -m alembic heads
```

仅只读复用历史 Python 环境及现有 coverage/pytest-cov 插件，未安装或修改其依赖；空 `{}` YAML、临时文件、日志和 coverage JSON 均位于本工作树 `src/backend/.scratch-backup/merge-151/`，不提交。Windows 临时目录使用本工作树的扩展长度路径，避免既有上传长文件名用例触发系统路径长度限制。测试使用既有模拟外部端口及 SQLite；不等同 105、真实客户端、MySQL/DM8 或多实例验收。
