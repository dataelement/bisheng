# 2026-12-14 原生工具与本轮功能验收

**后续状态**：后端为 `727bae96af`，四角色接沙箱；Client 文件响应及 multipart 修复 `43f34a06a4` 已部署，Platform 静态树未变。累计 18 个真实配置 pytest 用例及两个通道探针分批通过，本轮另有 1 个独立假模型驱动的批量用例通过，不是单次 19 项真实模型全绿。实际管理端双窗口/覆盖旧卡片、普通用户首条真实附件复制和刷新历史预览通过；单条真实评测两次仍过载。最终 110 个工作区关闭且对象清零，Root 配置和原包 hash 不变。详情及未验范围见 [最新验收](./e2e-batch-and-client-20261214.md)。下文保留首批 11 项的历史过程。

本轮用户明确：降低模型调用频率；既有 Calc 问题暂忽略；移除文字 Action 协议；问答质量优化暂缓；主 API 和工作流 Worker 配置沙箱后继续 E2E；不做真实 DM8 测试，但模型、DAO 和接口仍遵守双数据库规范。该用户确认替代先前文字协议兼容与本轮质量/DM8 实测门槛，历史失败不删除也不计通过。

## 代码与本地检查

助手工厂直接接收原 BishengLLM，使用与日常/深度研究相同的原生工具调用。删除 233 行文字协议适配器，不再按 SDK profile 选择文字协议、追加 Action/Observation 提示或解析普通答案。已存 ReAct 字段保留，但运行忽略其执行模式；测试即使 SDK profile=False/缺失仍传原生 tools。

配置、权限、调用身份、计费和文件生命周期未因本次删减放宽。原生工具/文件、技能失效、记忆、取消回收五个文件组 61 passed（4.27s）；旧取消测试依赖被删除包装器强制流式调用，已将阻塞桩改到真实图使用的 _agenerate 入口。记忆桩也提供标准原生流式返回，两个历史配置字段共用相同原生回复。

Ruff 新增/其他改动源文件通过；test_memory_turn.py 的 25 个既有 pytest fixture F811 诊断与改动前 HEAD 一致，新增为零，未 suppression。61 项是本地真实锁版本图与隔离存储验证，不是现场 E2E。

核心 27 文件初轮 197 passed/2 failed，两个失败来自工作流批量回放桩仍输出已移除的 Action 文本；同步为原生 tool_calls 后 **199 passed，8.29s**。见 [核心日志](./evidence/109-native-core-20261214.log)、[图/记忆日志](./evidence/109-native-graph-memory-20261214.log) 和 [Ruff 基线](./evidence/109-native-ruff-baseline-20261214.json)。

## 部署与现场结果

`6e68083294` 原生工具代码已部署；发现并修复单节点调试接口过滤 `assistant_files` 的遗漏后，当前业务代码为 `fd48cb95049033355738aa362a8e85598171a3db`，镜像 `sha256:8e3bfdfd5431517274554d9eb8344bd30dd94e4d5857851c2f2d6bcdff8447f7`。主 API、工作流 Celery Worker、两个独立本地目录验收 API 均使用该镜像。主 API 和 Worker 已加入专用沙箱网络，实际 endpoint 为 `http://acceptance_sandbox:8080`，认证配置非空，无新增宿主机端口。保留原角色启动命令、队列及租户模式。见 [原生构建](./evidence/109-native-build-20261214.json)、[首次角色接线](./evidence/109-native-deployment-20261214.json)、[当前镜像/源码/健康](./evidence/109-native-preview-deployment-20261214.json)。

新增回归先复现文件描述被过滤，再允许原有的 `tool`、`variable` 及安全的 `assistant_files` 日志通过；内部提示词日志仍过滤。相关 29 文件 **203 passed，11.02s**，包括真实图、节点批量输出和单节点执行准入。三个既有测试桩补齐已存在的 flow tenant/creator 与 version_hint 参数，未更改产品权限规则。见 [回归日志](./evidence/109-native-preview-core-20261214.log)。

现场测试每次发起模型轮次前等待 60 秒，串行执行、脚本不追加自动重试；图内工具执行后的正常模型续答不受这个轮次间隔控制。本次原生工具构建的八项检查在两个多租户验收节点为 **7 passed / 1 failed**（163.00s）：无个人模型的使用者成功执行原生代码工具、首条附件原字节复制、两节点下载、权限拒绝和会话删除撤权均通过；双轮覆盖用例遇上游 `currently overloaded`，不能计通过。见 [当前批次证据](./evidence/native-peers-e2e-20261214.json)，不复用此前旧构建的 8 passed。

主 API 保留单租户模式（false），专用账号 Home 为租户 2；其 HTTP 管理/文件用例 6 passed，而 WS 消息准入因 `browser_message_identity_changed` 拒绝，尚未触发模型。`read_current_person_records` 在单租户模式将 Home 解释为 Root，该现有语义与这组测试账号不匹配，不是本次原生图或沙箱错误。完整 WS 业务链使用原本启用多租户的两个验收节点；主 API 实际执行另通过正常 `/workflow/run_once` 验证，保持其全局租户模式不变。见 [主 API 首轮](./evidence/native-main-e2e-20261214.json)。

新工作流用例覆盖两种 `output_user` 的完整 Celery 图、下游交付变量，以及主 API 单节点入口，实际字节/hash、第三方账号拒绝、跨节点恢复及关闭撤权均作断言。首次权限预检的预期错误码写为 19000；现有统一业务入口实际定义为 403，已按源码纠正测试，三例当时均未触发模型且创建资源已清理。见 [预检记录](./evidence/109-native-workflow-setup-20261214.json)。

| 场景 | 业务代码 | 最终观察 | 证据 |
| --- | --- | --- | --- |
| 助手权限/上传/双节点/关闭竞争六项 | 6e68083294；后续补丁只改 run_once 日志过滤 | 6 passed | [八项批次](./evidence/native-peers-e2e-20261214.json) |
| 无个人模型使用者的正式会话、首条原件、真实代码执行及删除撤权 | 6e68083294；工厂与生命周期代码在 fd48cb9504 未变化 | passed | [八项批次](./evidence/native-peers-e2e-20261214.json) |
| 调试两轮同路径文件、稳定 ID/当前内容/hash | fd48cb9504 | 先过载，降频复验 passed | [两项定向复验](./evidence/109-native-targeted-recheck-20261214.json) |
| 工作流完整图，output_user=true | fd48cb9504，主工作流 Worker | passed，助手卡片和下游交付变量均正确 | [工作流批次](./evidence/109-native-workflow-e2e-20261214.json) |
| 工作流完整图，output_user=false | fd48cb9504，主工作流 Worker | passed，无助手用户帧，下游仍可取真实文件 | [工作流批次](./evidence/109-native-workflow-e2e-20261214.json) |
| 主 API HTTP 单节点调试 | fd48cb9504，主 API | 首次过载，降频复验 passed；返回 assistant_files | [两项定向复验](./evidence/109-native-targeted-recheck-20261214.json) |

两个完整图确实由 `bisheng-zgq-f025-backend-worker` 执行：该容器日志命中两个测试 flow_id，两个 `execute_workflow` 任务均有 received/succeeded；镜像与部署收据相同。INFO 日志未记录节点 debug UUID，不将其伪造成命中。用例在两个验收节点和主 API 读取相同真实字节/hash，拒绝其他账号并验证关闭后不可访问。见 [Worker 来源证据](./evidence/109-native-worker-execution-20261214.json)。

**本轮 API/Worker 主链：11 个不同用例分批取得通过观察**，不是单次全绿批次；保留每次过载及预检失败。当前 fd48cb9504 新增执行路径与两个过载场景已实际复验，其他沿用的七项在原生工具提交 6e68083294 上执行。汇总见 [功能索引](./evidence/109-native-functional-index-20261214.json)。

本轮五项调整及这些主链检查已完成；完整 Feature 仍为 PARTIAL：完整页面清单、公开访客/开放接口/评测全矩阵、原包经真实图生成 Office、真实工作流批量矩阵仍未全部执行，不能把 11 项结果当作 68 条 AC 或全部 111 条 QA 用例通过。T003 按用户确认暂缓，T034 保持未完成；该剩余范围与已豁免的 Calc/质量/DM8 实测分开记录。

## 收尾核验

正常维护两次均无失败：专用租户 2 的 **75 个工作区全部 closed，cleanup_pending=0、cleanup_errors=0、剩余对象=0**。测试创建的工作流已通过 GET 确认删除，正式测试应用已恢复原下线状态；四后端角色均运行，三个 `/health` 均 HTTP 200。远端临时 owner token 文件不存在，历史 DM 数据原路径仍链接至批准的新位置。见 [收尾审计](./evidence/109-native-final-audit-20261214.json)。Root 的五类模型配置与此前原值 hash 全部一致，使用明确 tenant_id=1 的 `tenant_system_model_config` 核验，见 [Root 审计](./evidence/109-native-root-audit-20261214.json)。
