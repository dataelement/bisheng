# 真实主链验收准备

当前状态（2026-12-15）：后端仍为 727bae96afbd381c750fb3f6a8b2508580152819，四角色接专用沙箱；正式前端已到 8391664fa352cf21524c8c388a7a3dc83956388b，包含 Client 上传、内置工具名称和上游文件占位翻译修复。新增助手技能引用/失效五项与真实 Worker SQL 一项通过；当前 25 项 opt-in 用例已有分批通过观察（真实配置 24、独立假模型批量 1），不是单次全绿。模型过载按用户要求忽略。完整 Feature 仍为 PARTIAL：临时知识和部分页面步骤受 109 根盘耗尽、MinIO/Redis 写入故障影响，本轮测试会话、工作流及应用状态恢复尚未确认，journal 保留。详见 [最新验收](./assistant-continuation-20261215.md)。下文 19 项和 110 个工作区清零为上一轮历史状态；T034 不提前勾选。

按项目 e2e-test skill，以 spec/design 生成 assistant runtime/channels 两文件。原始快照 3 skipped，后扩展为 11 项；当前增加批量、Office 和通道检查共 19 项 opt-in 验收，未设置 profile 时显式跳过。套件限专用 tenant_id > 1、名称以 `e2e-assistant-` 开头的应用；保存检查只回写该测试应用当前设置。consumer/channel fixture 临时发布该测试应用，独立 journal 记录原状态及自建资源，开始/结束清理并恢复；工作流 fixture 只清理自身记录的 flow/context，并通过 GET 确认删除。不修改 Root 模型、配额或其他业务数据。

原六项非模型验收及旧 gpt-6-astra 端点失败日志保留。新模型首次使原七项通过；新增正式 consumer 后复现并修复 10427。新构建早期完整复跑出现上游过载，随后同配置重测通过；空间恢复后最新完整套件 **8 passed，60.36s**。调试测试每 30 秒续租，符合页面协议。历史失败保留，八项通过不替代旧质量集；详见 [运行索引](./evidence/109-live-gpt62-20261214.json)。

测试环境需要 API、Platform、Client、Celery/Beat、Redis、MinIO、真实模型和执行器；跨节点证据需要两个不共享本地文件卷的服务地址。提供专用应用的 owner、collaborator 登录 token 文件位置，后者有 edit 权但看不到应用已选模型。实际文件只由发起 debug context 的 owner 读取。其他用例另准备无模型可见权的使用者、跨租户用户、两种公开访客和服务账号，避免用管理员掩盖拒绝路径。

在安全目录保存 JSON profile，不提交凭据：

```json
{
  "base_urls": ["https://node-a.example.test", "https://node-b.example.test"],
  "tenant_id": 101,
  "assistant_id": "专用测试应用的实际ID",
  "hidden_model_id": "应用已选且仅owner可见的模型ID",
  "code_tool_id": 123,
  "code_tool_type_id": 45,
  "office_skill_ids": [201, 202],
  "api_probe_base_url": "https://main-api.example.test",
  "token_files": {
    "owner": "/secure/assistant-owner.token",
    "collaborator": "/secure/assistant-collaborator.token",
    "consumer": "/secure/assistant-consumer.token"
  },
  "require_executor": true
}
```

在 `src/backend` 执行：

```bash
ASSISTANT_E2E_PROFILE=/secure/assistant-e2e.json uv run --frozen pytest -q test/e2e/test_e2e_assistant_runtime.py test/e2e/test_e2e_assistant_channels.py
```

套件验证：协作者保留并保存合法隐藏模型；无模型候选的 consumer 可见应用但不能编辑/调试；真实上传字节与 Range、协作者拒绝、第二服务恢复、双窗口隔离和关闭撤权、两节点上传/关闭竞态；真实模型两轮覆盖同一路径，file_id 不变、hash 变化、旧 URL 返回当前字节。`require_executor=true` 时还要求代码执行事件。新增正式 consumer 用例验证先上传、首条消息绑定、已发布应用运行、跨节点原件/产物、历史消息及删除后的立即撤权；没有 consumer token 时相关用例显式跳过。没有第二个地址时跨节点和并发项为 skipped，不能计通过。可用 `--junitxml=... -o junit_family=legacy` 保存非敏感文件 ID/hash 证据。

工作流用例使用 profile 指定的真实代码工具 ID，分别验证 `output_user=true/false`，完整图由 WebSocket 派发至 Celery；检查工具日志、文件字节/hash、下游 `<输出键>_deliverables` 展开、用户帧开关及关闭撤权。API 单节点用例向 `api_probe_base_url` 的正常 `/workflow/run_once` 发送调试请求，要求安全的 `assistant_files` 日志返回，并在主 API 和两个节点实读产物。该用例不冒充 Celery 执行证据；Worker 另外核对目标容器日志。三个角色地址都需对应相同业务数据库/MinIO 及可解释该账号 Home 的身份配置。

当前两文件共收集 19 项。新增批量项验证同名文件的逐键隔离；Office 项按 `office_skill_ids` 读取原 Word/PPT 包并真实生成两种文件。channels 套件创建/清理临时服务账号，配对应用授权、真实图片的 URL 非流式/Base64 流式、非法图片和同一开放 WS 的逐轮工作区。`code_tool_type_id` 是专用代码工具的类别 ID，区别于工具项 ID；开放 WS 正向账号还需这个类别的独立 viewer 授权，不能靠应用授权绕过工具权限。模型图片声明及测试应用发布状态用 journal 恢复；密钥只留进程内。

2026-12-14 按用户要求降低上游模型压力：诊断先单样本一次、串行执行；两个真实模型测试在每次发送轮次前等待 60 秒，不并发运行模型批次，测试脚本不额外追加失败重试。双轮覆盖测试仍需两轮。图内工具执行后的正常模型续答不在此测试轮次间隔之列。历史 8 passed 记录保留其实际执行版本含义，节奏修改未用于冒充新的真实模型复跑。

后续用户授权真实模型过载时停止批量调用。可把 `helpers/assistant_batch_model_stub.py` 以独立无宿主端口服务部署在专用网络，通过正常配置 API 新建单独测试供应商；复制真实 profile，仅将 `hidden_model_id` 换为该测试模型 ID，并设 `model_kind=deterministic_test_stub`。使用 `-k batch_worker` 运行原用例，JUnit 保存模型环境，保留真实 Worker、沙箱、MinIO 和拒绝断言。该桩只接受命名的两条合成输入，不能拿它跑完整真实模型套件；结束恢复五类模型配置、删除供应商和容器。此次实测和清理见 [批量收据](./evidence/109-batch-stub-20261214.json)。其他真实场景没有替换模型。

测试创建的 context ID 写入按环境/租户/应用隔离的本地 journal，开始及结束只关闭这些 ID，失败后下次启动继续清理；不会按前缀批量删除服务端数据。journal 默认在 `/tmp`，可通过 `ASSISTANT_E2E_JOURNAL_DIR` 指定受控目录。进程崩溃后的临时数据由服务端窗口租约/清理任务回收，同时保留 journal 便于核对。

自动套件以外还必须执行以下主链，不能用 3 个脚本替代全部 68 条 AC：

| 验收链 | 准备与操作 | 必须保存的证据 | 当前状态 |
| --- | --- | --- | --- |
| 原生工具 | 已存 ReAct 字段、SDK profile false/缺失均只走原生 tools；文字 Action 不执行 | 工具 schema/真实 ToolMessage、实际工具日志与结果 | 原生图七项测试通过；真实助手、两种 Worker 输出及主 API 单节点已通过。文字协议按用户确认移除，不再作为验收目标；历史 Q01–Q04 留档 |
| 技能原包 | 原字节 Excel/Word/PPT 包；唯一名及同名 ID 分别执行，输入只读、另存输出 | 包 hash、skill_id、执行器类型/镜像、真实文件可打开、格式诊断 | Word/PPT 原包真实图、分别指定 skill_id、真实 Office 内容/字节和三个节点下载已通过；三包 hash 保持原值。既有 Calc 忽略，同名/个人技能其他边界仍待验 |
| 配置与发布 | A/B/E 候选变化、不改模型保存/调试/发布；版本复制保留个人技能；四类失效提示 | 原、新配置和授权结果，下一轮 current hash | A3/B2/C0、B 保存 M3、C 编辑/调试拒绝、A 发布/B 发布拒绝、C 运行真实文件已通过；其余待验 |
| 正式/公开/调试 | 首条上传、先文字后上传、移除所有附件、刷新、多窗口；两个公开 nonce 不互用 | context→chat 绑定、前后端帧、越权及过期拒绝 | 调试两轮真实文件、Range、双节点/窗口，以及正式首条附件绑定、消费与删除撤权通过；公开等其余待验 |
| 节点原能力 | SQL/业务工具/临时知识/上游原件/两个节点/批次/空输出配置 | 原文本变量、每键 `_deliverables`、output_user 开关、files 序列化 | 两种 output_user 完整 Celery 图、空输出配置默认 output_deliverables、主 API 单节点及文件已通过；独立假模型驱动批量逐键隔离已通过，真实模型过载不追加批量；SQL/临时检索等专项仍待验 |
| 开放及评测 | 助手 OpenAI URL/base64、流/非流；助手 v2 WS 两轮与重连；工作流会话 API | 助手纯文字及逐轮回收，工作流 files 与 workflow:invoke 主体下载拒绝/放行 | URL 非流式、Base64 流式、非法图片、开放 WS 同连接两轮、公开访客原件/nonce 隔离及工作流 API files/主体隔离已通过；单条评测两次上游过载，未计通过；重连等其余矩阵待验 |
| 生命周期竞态 | 删除正式会话、调试 pagehide/心跳失联、运行取消、发布前关闭、迟到 put、存储删除失败 | 立即不可访问与最终清理分开；epoch、生产/读租约、墓碑、重试记录 | 正式会话删除、调试关闭与双节点竞态通过；管理端实际刷新/关标签逐窗口撤权已验；最终 110 个工作区关闭，pending/错误/对象均 0；其他待验 |
| 数据库 | MySQL 事务并发；双库可移植模型/接口 | 环境/版本、DDL、锁序、唯一键/回收运行记录 | MySQL/MinIO 两节点上传/关闭竞态通过；用户确认本轮不做真实 DM8 测试，仍遵循 C2，不记为 DM8 实测通过 |
| 升级兼容 | 按 model-reference-upgrade.md 对专用租户 dry-run/apply 两次 | 原五类配置 hash、单源投影、旧助手/自动优化、真实引用保护 | 原五类 hash 不变、assistant_llm 单源刷新已取证，页面旧链接及自动优化展示通过；其余待验 |
| 质量 | 冻结旧构建，再在目标构建回放 | quality-baseline.md 的同模型同规则评分和原通过项 | 用户明确本轮暂缓问答效果优化；保留历史部分样本，不阻塞本轮功能主链，也不记质量通过 |

所有证据记录目标 SHA/镜像摘要、服务角色、时间、数据库类型、模型 ID/版本、执行主体与执行租户；不记录 token、回执、文件正文秘密或技能 secrets。至少保存对象实际 hash，不能只凭模型“生成成功”的回复判通过。

窗口心跳 30 秒/租约 120 秒，健康依赖下每分钟扫描使失联约 180 秒内关闭并开始回收；一次性运行 90 秒/续租 30 秒，崩溃约 150 秒内进入回收；pending 无活动 30 分钟。物理删除失败不延长访问权限，持续重试并观察 `oldest_pending_seconds`。上述不是故障依赖下保证物理删除完成的 SLA。

真实主链在专用测试租户分批执行，18 个真实配置 pytest 用例、1 个独立假模型批量用例和两个通道探针已有通过观察；完整页面和其他专项未全部完成。真实批量历史三次过载保留，按用户指示不再追加；单条评测两次仍过载。质量及本轮 DM8 实测暂缓，双库开发规范保留。T034 和合入前 L2 审查完成前不标记发布验收通过。当前已有本地提交、MySQL 结构升级及 109 部署，未推送或合入；正常开服及验收租户创建不依赖历史辅助 Coverage。


2026-12-15：新增 test_e2e_assistant_skills.py 和 test_e2e_assistant_node_capabilities.py。两文件仍复用专用 live/workflow fixture，技能中心 CRUD 仅构造助手夹具。SQL 需单独配置仅有 SELECT 权限的合成数据库，收尾删除专用数据库和用户。临时知识探针位于 [temporary_knowledge_probe.py](./scripts/temporary_knowledge_probe.py)，仅在专用容器内运行，未因模型未调用而记为通过；当前正常上传即被 MinIO 空间保护拒绝。
