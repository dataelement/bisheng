# 真实主链验收准备

状态：用户明确“先完成本地开发，真实环境稍后提供”。以下未连接环境执行，T003/T034 未完成；本地证据另见 [local-progress.md](./local-progress.md)。代码基线 `8d91a3d309097531d9d1c77ee085dd541ef5b74a`，待部署功能为其上的未提交工作区，尚无目标构建 SHA。

按项目 e2e-test skill，以 spec/design 生成 `src/backend/test/e2e/test_e2e_assistant_runtime.py`。本地收集结果为 3 skipped，未设置 profile 时显式跳过。它验证已配置应用，限专用 tenant_id > 1、名称以 `e2e-assistant-` 开头的应用；不创建用户、不修改全局模型、配额或业务数据。

测试环境需要 API、Platform、Client、Celery/Beat、Redis、MinIO、真实模型和执行器；跨节点证据需要两个不共享本地文件卷的服务地址。提供专用应用的 owner、collaborator 登录 token 文件位置，后者有 edit 权但看不到应用已选模型。实际文件只由发起 debug context 的 owner 读取。其他用例另准备无模型可见权的使用者、跨租户用户、两种公开访客和服务账号，避免用管理员掩盖拒绝路径。

在安全目录保存 JSON profile，不提交凭据：

```json
{
  "base_urls": ["https://node-a.example.test", "https://node-b.example.test"],
  "tenant_id": 101,
  "assistant_id": "专用测试应用的实际ID",
  "hidden_model_id": "应用已选且仅owner可见的模型ID",
  "token_files": {
    "owner": "/secure/assistant-owner.token",
    "collaborator": "/secure/assistant-collaborator.token"
  },
  "require_executor": true
}
```

在 `src/backend` 执行：

```bash
ASSISTANT_E2E_PROFILE=/secure/assistant-e2e.json uv run --frozen pytest -q test/e2e/test_e2e_assistant_runtime.py
```

套件验证：协作者保留合法隐藏模型；真实上传字节与 Range、协作者拒绝、第二服务恢复；真实模型两轮产生/覆盖同一路径，file_id 不变、hash 变化、旧 URL 返回当前字节。`require_executor=true` 时还要求实际出现代码执行事件；未配置执行器模式仅证明文件工具主链。没有第二个地址时跨节点项为 skipped，不能计通过。

测试创建的 context ID 写入按环境/租户/应用隔离的本地 journal，开始及结束只关闭这些 ID，失败后下次启动继续清理；不会按前缀批量删除服务端数据。journal 默认在 `/tmp`，可通过 `ASSISTANT_E2E_JOURNAL_DIR` 指定受控目录。进程崩溃后的临时数据由服务端窗口租约/清理任务回收，同时保留 journal 便于核对。

自动套件以外还必须执行以下主链，不能用 3 个脚本替代全部 68 条 AC：

| 验收链 | 准备与操作 | 必须保存的证据 | 当前状态 |
| --- | --- | --- | --- |
| 旧 ReAct / function call | 同输入/模型/温度，对比旧、新构建；工具成功和拒绝、流/非流 | 脱敏请求、原事件 JSON、实际工具结果/用量 | 待环境 |
| 技能原包 | 原字节 Excel/Word/PPT 包；唯一名及同名 ID 分别执行，输入只读、另存输出 | 包 hash、skill_id、执行器类型/镜像、真实文件可打开、格式诊断 | 待环境 |
| 配置与发布 | A/B/E 候选变化、不改模型保存/调试/发布；版本复制保留个人技能；四类失效提示 | 原、新配置和授权结果，下一轮 current hash | 待环境 |
| 正式/公开/调试 | 首条上传、先文字后上传、移除所有附件、刷新、多窗口；两个公开 nonce 不互用 | context→chat 绑定、前后端帧、越权及过期拒绝 | 待环境 |
| 节点原能力 | SQL/业务工具/临时知识/上游原件/两个节点/批次/空输出配置 | 原文本变量、每键 `_deliverables`、output_user 开关、files 序列化 | 待环境 |
| 开放及评测 | 助手 OpenAI URL/base64、流/非流；助手 v2 WS 两轮与重连；工作流会话 API | 助手纯文字及逐轮回收，工作流 files 与 workflow:invoke 主体下载拒绝/放行 | 待环境 |
| 生命周期竞态 | 删除正式会话、调试 pagehide/心跳失联、运行取消、发布前关闭、迟到 put、存储删除失败 | 立即不可访问与最终清理分开；epoch、生产/读租约、墓碑、重试记录 | 待环境 |
| 数据库 | MySQL 事务并发；DM8 Linux 中央回归 | 环境/版本、DDL、锁序、唯一键/回收运行记录 | 待环境 |
| 升级兼容 | 按 model-reference-upgrade.md 对专用租户 dry-run/apply 两次 | 原五类配置 hash、单源投影、旧助手/自动优化、真实引用保护 | 待环境 |
| 质量 | 冻结旧构建，再在目标构建回放 | quality-baseline.md 的同模型同规则评分和原通过项 | 待环境 |

所有证据记录目标 SHA/镜像摘要、服务角色、时间、数据库类型、模型 ID/版本、执行主体与执行租户；不记录 token、回执、文件正文秘密或技能 secrets。至少保存对象实际 hash，不能只凭模型“生成成功”的回复判通过。

窗口心跳 30 秒/租约 120 秒，健康依赖下每分钟扫描使失联约 180 秒内关闭并开始回收；一次性运行 90 秒/续租 30 秒，崩溃约 150 秒内进入回收；pending 无活动 30 分钟。物理删除失败不延长访问权限，持续重试并观察 `oldest_pending_seconds`。上述不是故障依赖下保证物理删除完成的 SLA。

本地开发交接后由研发接入环境复跑主链，QA 独立执行 test-cases.md 的 111 条参考用例；DM8 由 Linux 中央回归提供证据。T003/T034 和合入前 L2 审查完成之前不标记发布验收通过，当前无提交、推送、迁移或部署动作。
