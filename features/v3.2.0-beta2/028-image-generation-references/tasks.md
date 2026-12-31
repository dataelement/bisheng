# F028 图像生成参考图开发任务

v3.2.0-beta2 · [规格](spec.md) · [设计](design.md)

## 状态

| 步骤 | 状态 | 备注 |
|---|---|---|
| spec.md | ✅ 已评审 | 2026-12-30 用户确认 |
| design.md | ✅ 已评审 | 2026-12-30 用户确认。仅改主仓，桌面保留对接说明 |
| tasks.md | ✅ 已拆解 | 已核对测试先行和 24 项覆盖 |
| 实现 | 主仓开发完成 | [本地验证](../tools-validation.md)已记录，环境验收待执行 |

## 自检影响

APP-007 保留纯文生图自检。E2E-071 增加自定义模型别名和编辑接口拒绝的验收步骤，无新增自检编号。MDL-020、MDL-025、WS-025 命中同文件，日常回复、标题生成和联网引用的自检逻辑不变。

## Tasks

后端路径以 src/backend 为根，其他路径相对仓库。先完成测试，再落地对应功能。共享 ToolExecutor 分别扩展预置和个人模式，用户身份、工具 ID、权限、计费契约继续沿用。

- [x] **T001** 测试　受控 HTTP 端点核对纯文、模型别名、multipart 顺序与旧名，模拟损坏、无权、上游拒绝、重投和超时并断言外发与结算次数。
  **文件** `test/tool/test_image_generation.py、test/tool/test_tool_executor_billing.py`。依赖: 无。
  覆盖 AC: AC-01, AC-02, AC-03, AC-05, AC-16, AC-19, AC-20, AC-21, AC-22, AC-23, AC-24

- [x] **T002** 后端 Domain　新增 image_refs 解析与受信回调，先校验再占位、准备计费、提交和保存，原调用号结算。保留纯文请求和原记录。有效参考图沿用原配置直发 `/images/edits`，拒绝时明确报错，不重试或降级。
  **文件** `bisheng_langchain/gpts/{load_tools.py,tools/image_generation/tool.py}、bisheng/tool/domain/services/{executor,image_runtime}.py、bisheng/database/data/t_gpts_tools.json、bisheng/dsh/domain/services/tool_billing.py`。依赖: T001。

- [x] **T003** 测试　验证非视觉主模型、按需装配、批次、上下游文件、历史和临时会话、旧名、任务原主体及 Work 撤权。
  **文件** `test/workstation、test/workflow、test/dsh、test/open_api、test/tool`。依赖: 无。
  覆盖 AC: AC-03, AC-04, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-21, AC-23

- [x] **T004** 后端 Domain 与 Worker　按输入顺序为运行绑定工作区，成图发布到 output 或助手交付，节点 result_images 与原 output 并存，校验批次。Celery headers 恢复 tenant_id 到 ContextVar，跨进程只用共享对象。
  **文件** `bisheng/{assistant,workstation,linsight}/domain、bisheng/workflow/nodes/{tool,agent,input}、bisheng/open_api/domain/services/task_mode_service.py`。依赖: T002、T003。

- [x] **T005** 后端 API　唯一预置名映射，Work 按主体受控上传和读取，文档注明桌面客户端未改。
  **文件** `bisheng/dsh/{api,domain/services/work_capabilities.py,work_mcp.py}`。依赖: T002、T003。

- [x] **T006** 前端 Platform　输入图片变量及结果图片可选，以组件和工具节点联测复查新旧配置。浏览器操作另列。
  **文件** `src/frontend/platform/src/{util/flowUtils.ts,pages/BuildPage/flow,pages/BuildPage/tools}、三语资源`。依赖: T002、T004。

- [x] **T007** 前端 Client　按图号显示来源，重排、移除、提示外发，验证继续编辑与多图选择。
  **文件** `src/frontend/client/src/{components/Chat/Input,pages/appChat,locales}、现有工作区入口`。依赖: T004。

- [x] **T008** 测试　核对只用获准样图、自检不将纯文冒烟当作带图验证；测试任务文件可用性。
  **文件** `test/selfcheck/checks/test_app.py、test/e2e`。依赖: 无。
  覆盖 AC: AC-01, AC-15, AC-20, AC-24

- [x] **T009** 后端 Domain　同步 APP-007 和 E2E-071，检查存量工具兼容、手工编辑和交付。
  **文件** `bisheng/selfcheck/domain/checks/app/tools.py、docs/deploy-checklist/v3.2.0`。依赖: T008、T002。

## 实际偏差记录

桌面分仓由用户明确排除，仅提供主仓适配和联调要求。

2026-12-30 复核 T001 至 T009。同步与异步路径共用 ImageSession，工作区、助手和工作流新增独立的 image_files.py。装配、受控 HTTP、开放任务、文件回传、界面组件与自检均有自动化证据。重投测试发现新图无法读取旧结果，已补登记并复验。旧计费夹具改用当前用户策略与回执接口。未改用户确认的验收口径。

2026-12-30 第二轮[逐条复核](../tools-review.md)覆盖目录与旧名、附件重试、版本和图序、技能与文件绑定、重复投递、计费与撤权。修复已回归，详见[验证记录](../tools-validation.md)。

2026-12-31 按用户要求更新 T001、T002 对应的 AC-20，移除模型名白名单。编辑失败提示经工具错误中间件传给模型，实时工具卡与历史回放共用同一条安全提示。见[本地回归证据](e2e-checklist.md)。

- [ ] T006 浏览器运行输入到输出并复查旧流程。T007 在真实模型下核对外发和历史编辑。按 [F028 联调清单](e2e-checklist.md) 记录上游、文件和账本。
