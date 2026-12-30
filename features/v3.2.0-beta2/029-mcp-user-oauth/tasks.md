# F029 MCP 用户授权开发任务

v3.2.0-beta2 · [规格](spec.md) · [设计](design.md)

## 状态

| 步骤 | 状态 | 备注 |
|---|---|---|
| spec.md | ✅ 已评审 | 2026-12-30 用户确认 |
| design.md | ✅ 已评审 | 2026-12-30 用户确认。仅改主仓，桌面保留对接说明 |
| tasks.md | ✅ 已拆解 | 已核对测试先行和 30 项覆盖 |
| 实现 | 主仓开发完成 | [本地验证](../tools-validation.md)已记录，环境验收待执行 |

## 自检影响

APP-011、APP-028、E2E-072，按现有清单更新，无新增自检编号。

## Tasks

后端路径以 src/backend 为根，其他路径相对仓库。先完成测试，再落地对应功能。共享 ToolExecutor 分别扩展预置和个人模式，用户身份、工具 ID、权限、计费契约继续沿用。

- [x] **T001** 基础设施　独立表、部署信任资料、租户索引和安全错误码，回退先禁用新入口并保留加密数据，禁止旧版以其他身份调用。
  **文件** `bisheng/tool/domain/models、bisheng/core/config/settings.py、bisheng/common/errcode/tool.py、src/frontend/packages/locales/src/api_errors`。依赖: 无。

- [x] **T002** 测试　受控授权方验证目标限制、只读目录、草稿与发布、回调防重、两个账号、续期并发、断开和凭据隔离。
  **文件** `test/tool/test_mcp_oauth*.py、test/mcp_manage`。依赖: T001。
  覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-12, AC-13, AC-14, AC-19, AC-20, AC-21, AC-22, AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30

- [x] **T003** 后端 Domain　启用版本和个人连接隔离。验证本人、受信元数据与 PKCE，限域调用，status/authorize/invoke 按代次执行，区分不足范围和业务拒绝。
  **文件** `bisheng/tool/domain/{services/mcp_oauth*,services/tool.py,repositories}、bisheng/mcp_manage、bisheng_langchain/utils/safe_http.py`。依赖: T002。

- [x] **T004** 后端 API　提供 /tool/mcp 草稿、预览、确认启用、OAuth 回调和本人连接查询与断开；保护通用管理入口。
  **文件** `bisheng/tool/api/{tool,mcp_oauth}.py`。依赖: T003、T002。

- [x] **T005** 测试　覆盖无权及无员工身份、首次等待、授权不执行、写入确认、跨用户及跨版本、并发继续、工作流重复副作用与未决结果。
  **文件** `test/tool/test_mcp_pending.py、test/workflow、test/e2e`。依赖: T001。
  覆盖 AC: AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-21, AC-22, AC-23, AC-24, AC-27, AC-28, AC-29, AC-30

- [x] **T006** 后端 API 与 Domain　在工具入口校验真实登录和当前权限，按登录会话与 chat_id 提供 pending、authorize、resume、cancel，原子领取和回传结果，阻止静态身份回落。
  **文件** `bisheng/tool/{api/mcp_pending.py,domain/services/{mcp_pending,executor}.py}、bisheng/dsh、bisheng/assistant、bisheng/linsight、bisheng/workstation`。依赖: T005、T003。

- [x] **T007** Worker　Celery headers 恢复 tenant_id 到 ContextVar，工具或助手暂停保存检查点，继续时只恢复待处理调用，禁止重跑前序。
  **文件** `bisheng/workflow/{graph,nodes}、bisheng/worker/workflow/tasks.py、bisheng/api/services/workflow.py`。依赖: T005、T006。

- [x] **T008** 前端 Platform　两种身份、草稿、回调、只读预览发布和调试卡，以组件和接口测试切换模式并确认。浏览器操作另列。
  **文件** `src/frontend/platform/src/{pages/BuildPage,controllers/API}、三语资源`。依赖: T004、T006。

- [x] **T009** 前端 Client　工作台与应用连接卡、写入确认、取消和我的连接，以隔离测试账号核对。真实账号另列。
  **文件** `src/frontend/client/src/{api,components,pages,locales}`。依赖: T006。

- [x] **T010** 测试　验证个人模式不借员工凭证自检且服务模式不变。
  **文件** `test/selfcheck/checks/test_app.py`。依赖: T001。
  覆盖 AC: AC-02, AC-23, AC-30

- [x] **T011** 后端 Domain　更新 APP-011、APP-028、E2E-072，仅用受信元数据自检。
  **文件** `bisheng/selfcheck/domain/checks/app/tools.py、docs/deploy-checklist/v3.2.0`。依赖: T010、T003。

## 实际偏差记录

桌面分仓由用户明确排除，仅提供主仓适配和联调要求。

2026-12-30 复核 T001 至 T011。待处理接口与管理接口各自独立，授权后恢复由 graph/mcp_resume.py 和专用 Celery 任务负责。个人模式使用独立传输标记，阻止旧版按服务身份连接。测试覆盖目录切换、退出与断开、受控双账号、重复点击、跨图恢复、前端组件和只读自检。未改用户确认的验收口径。

2026-12-30 第二轮[逐条复核](../tools-review.md)覆盖草稿与版本、授权和业务确认、员工关系失效、助手绑定移除、并行工具与中断恢复。修复已回归，详见[验证记录](../tools-validation.md)。

- [ ] T008 浏览器手动确认模式切换与影响应用。T009 用真实第三方双账号复核。按 [F029 联调清单](e2e-checklist.md) 记录账号、调用和续跑，另做双库及独立进程验证。
