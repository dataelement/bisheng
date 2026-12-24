# 本地开发验证与交接

2026-12-11，分支 `codex/feat-3.2.0-beta1-assistant`，独立工作区 `assistant-beta1-sdd/bisheng`。开发基线 `8d91a3d309097531d9d1c77ee085dd541ef5b74a`。以下原始快照记录本地开发结束时的验证；后续已本地提交并合并最新目标线，未推送。用户随后提供了 109 环境，部署尝试、阻塞和原服务恢复见 [109 记录](./deployment-109.md)。

PRD 1–4 的本地代码已接通：助手/节点共享真实图，模型协作候选与运行分离，按 ID 的当前技能/执行器视图，输入原件/解析与交付，跨轮私有工作区、稳定鉴权文件、关闭与可重试回收，以及 Platform/Client 配置、调试和上传界面。任务表 32 项本地部分已完成；T003/T034 保持未完成，111 条 QA 参考用例全部待执行。[设计](../design.md) 已同步 D3，[L1](./task-reviews.md) 已逐项登记。

## 环境与快照

- Python 3.11.13，工作区独立 .venv 按 frozen uv.lock 安装；deepagents 0.7.39、langchain 1.5.0、langchain-core 1.8.1。依赖锁文件未改。
- pnpm 9.15.9，按 frozen lockfile 安装；Node 25/arm64 可选 canvas 构建失败，移除了本工作区 node_modules 中该可选模块的失效链接，未改产品依赖/Jest 配置。Jest 定向运行关闭全库 coverage，停止 trace 使用本工作区 Python。
- [源快照](./evidence/source-snapshot.json) 保存源文件路径/内容 SHA256 和删除标记；HEAD 不是功能构建 SHA。
- 原始快照未包含跟踪引用 `41f352c098f418a6905fbdfcde4589b4667da8e4`。后续部署准备已实际 fetch、集成并处理冲突，以 `f8b43f7948fef0ad71cba883217c34c4d77173b2` 重新运行核心 205 项、自检/候选集成 96 项、Platform 31 + 系统模型页 13 项、两端类型检查及生产构建，结果通过。新日志为 evidence/latest-beta1-*.log；历史源快照仍保留原含义，不冒充最终构建，也不是 L2 PASS。

## 已通过的定向检查

后端各组有重叠，不能相加当成不同用例总数。

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 后端核心 27 文件 | **205 passed** | [日志](./evidence/backend-core.log)、[完整 argv](./evidence/core-command.json) |
| 会话/工作流/开放消息兼容 | **145 passed** | [日志](./evidence/backend-transport.log) |
| 知识鉴权/候选/创建审计/保存绑定/跨租户消息写入 | **42 passed** | [日志](./evidence/backend-compatibility.log) |
| 公开精确白名单/匿名身份/WS 拒绝 | **51 passed** | [日志](./evidence/backend-public.log) |
| Platform 11 套件 | **31 passed** | [日志](./evidence/frontend-platform-tests.log) |
| Client 6 套件 | **22 passed** | [日志](./evidence/frontend-client-tests.log) |
| 共享 chat 4 套件 | **11 passed** | [日志](./evidence/frontend-shared-chat-tests.log) |
| 共享错误/四类技能失效 | **20 passed** | [日志](./evidence/frontend-errors-tests.log) |
| 两端类型检查 | Platform **1528**、Client **2095** strict files 通过 | [Platform](./evidence/frontend-platform-typecheck.log)、[Client](./evidence/frontend-client-typecheck.log) |
| 共享包类型检查 | chat、api-client 通过 | [chat](./evidence/frontend-chat-typecheck.log)、[api-client](./evidence/frontend-api-client-typecheck.log) |
| Client/chat/api-client lint、三语一致性 | 通过 | [Client](./evidence/frontend-client-lint.log)、[chat](./evidence/frontend-chat-lint.log)、[api-client](./evidence/frontend-api-client-lint.log)、[i18n](./evidence/i18n-check.log) |
| 架构守卫 | 217 个源代码文件，**0 VIOLATION**、5 个既有/夹具 WARNING | [输出](./evidence/arch-guard.log)、[汇总](./evidence/gates.json) |
| Ruff | 127 个改动 Python 已格式化；新文件通过，旧文件与 HEAD 对照 **0 新增**问题 | 全量仍有 114 个基线问题，见下文 |
| 文档/范围 | 34 任务/32 本地完成、声明路径存在；111 QA 行各 8 列且待执行；68 AC 不变 | git diff --check 通过 |

前端四组共 84 项，不包含页面或真实服务验收。12-11 原始真实 E2E 快照为 **3 skipped**（无 profile），[日志](./evidence/live-pending.log)，不计通过；现扩展八项，109 的逐次执行见 [模型现场记录](./model-live-20261214.md)。

核心回归使用真实锁版本图、SQLite 事务、实际异步驱动池及本地字节，替换外部 LLM/对象存储/Redis/沙箱 I/O。覆盖隐藏存量模型、技能全集/同名消歧、旧配置、父会话删除/epoch、不可变对象、读/生产者租约、GC 公平性、Range、公开 nonce/回执、文件归属、流式停止及输出序列化。

复核修复：空技能保存不再提前初始化包存储；原生工具流先输出文字后再发工具片段时仍记录调用事实，后续错误不得回退。后者同步/异步回归先复现额外请求，再修复至通过，[修复前证据](./evidence/native-prefix-before-fix.log)。后台任务 finally 检查并记录收敛异常，公开新增路由已登记精确白名单。

模型投影 CLI 默认只读、严格单租户/单源；apply 两次只重算 assistant_llm 投影，不改原始五类配置或其他四源。原生池成功/异常/取消均释放。[升级与回退](../model-reference-upgrade.md) 说明运维边界。模型发现实测在 147 个 SQLModel 模块中包含新 runtime 表模块，未连接部署数据库。

## 已有失败及验证缺口

完整质量门没有全绿，以下未作为本次通过数：

| 检查 | 观察与归因 | 证据 |
| --- | --- | --- |
| Platform 全库 lint | 原 LogPage/useAppLog/index.test.tsx 两处硬编码中文错误；BatchTagDraftDialog 一条既有 directive warning，内容均未改 | [输出](./evidence/frontend-platform-lint-with-baseline-errors.log) |
| 全改动 Python Ruff | 114 个问题均可在 HEAD 原文件复现，主要是旧类型、pytest fixture F811 和中文标点；未放宽规则或 suppressions | [汇总](./evidence/gates.json) |
| 旧 memory_session | 当前 **9 failed/4 passed**，与原 HEAD 同环境的失败 ID 相同，旧门面/同步异步 mock 不匹配；核心 memory_turn/redaction/停止另组通过 | [旧](./evidence/baseline-memory.log)、[当前](./evidence/current-memory.log) |
| 扩展 transport | 首轮 **11 failed/166 passed**；10 个在旧 HEAD 复现。另一处为新 configure_runtime/files 对旧生成桩的要求，已适配，在 42 项组复验通过 | [首轮](./evidence/backend-transport-initial-with-baseline-failures.log)、[基线](./evidence/baseline-transport.log)、[修复后](./evidence/backend-compatibility.log) |
| 共享保护/执行器扩展 | **168 passed/3 failed**，另 6 subtests 通过；三失败旧 HEAD 同样复现：快照夹具额外文件、两项旧 Local continuity 桩连接真实 127.0.0.1:9000 | [当前](./evidence/backend-connected-with-baseline-failures.log)、[基线](./evidence/baseline-transport.log) |
| 路径命名 | 旧 /api/v2/workstation/config/knowledge 未在冻结清单，HEAD 同样 **1 failed/1 passed**；本次新增路径无 config | [基线](./evidence/baseline-route-naming.log) |
| 其他旧组合测试 | 发布知识 2 项/旧边界桩、管理探测 8 项已对照旧 HEAD，分别为旧 API monkeypatch/覆盖预期和 SQLite pool 参数 | 不宣称整个旧套件通过 |
| direct_workspace_and_skills | 缺少当前锁环境未声明的 fakeredis，收集失败；未临时改产品依赖。新增可选附件策略由核心附件测试覆盖 | 工作台整体兼容仍需环境补验 |

基线对照执行时 HEAD 固定为 8d91a3d309，在同一依赖环境通过 git show HEAD 加载原业务模块，迁移仅规范内部导入，memory_support 也取旧版；[加载器](./evidence/baseline_loader.py) 仅保存当时执行方式用于审计；当前已有新提交，不能直接用此 HEAD 加载器冒充旧基线，不是部署脚本。对照可区分已有失败，不能证明这些旧功能在真实部署均正常。

## 剩余验收

109 已部署后端 7d8c7b3448；12-11 失败/恢复、12-14 SQL 三处适配修复及授权清理的历史证据保留。68 项数据库回归、完整 MySQL 查询对照和 MinIO 写/读/删通过；辅助 Coverage 不构成正常开服门槛，见 [SQL 后续记录](./collation-fix-20261214.md)。真实 gpt-6.2-sol 接入后，现场发现的首条附件 10427 已修复，新增 46 项定向回归通过。空间恢复后最新完整八项 8 passed（60.36s），历史上游过载失败保留。Q01–Q04 旧、新各三次部分诊断已捕获，16/24 次过载，完整质量集和评分未完成；历史 DM 数据已完整校验迁移至独立盘，ES 积压归零，合成知识文件实际入库成功；Calc 原生崩溃、页面剩余步骤及 DM8 数据库级仍待验；已完成的只读页面与上传/移除检查见 browser-live-20261214.md。原包 Office 组件与图驱动验收分开记录；Linux 驱动编译不计 DM8 数据库验收。[现场](./model-live-20261214.md)、[主链](./main-flow.md)、[质量](./quality-baseline.md)、[页面](../e2e-checklist.md) 分别记录。

T003 先封存旧质量基线，T034 再按同输入/模型/温度/评分回放，不能以新图结果倒填旧基线。全部任务完成后针对实际目标线做正式 sdd-code-review。全量 QA、CI、发布部署和生产证明分别记录。
