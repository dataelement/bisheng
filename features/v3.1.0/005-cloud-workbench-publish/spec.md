# Feature: 云端工作台 —— 服务端发布与使用鉴权（F005）

> 纯 What。How 在 [design.md](./design.md) 与 [tasks.md](./tasks.md)。

**关联 PRD**: 云端工作台 —— 需求与技术方案 v1.4 §3.6 制作与发布、§3.7 鉴权与申请、§4.2 工程结构与清单、§4.3 服务端发布入口与流水线、§4.4 使用鉴权与列表、§5.3 顺序第 3 步
**优先级**: P0
**所属版本**: v3.1.0（分支 `feat/3.1.0`，叠在 F002 → F003 → F004 之后）
**依赖**: F004（托管应用入口与保留的桌面自然人提交接口）、F003（企业工作台授权等级）、F002（`plugin_workbench_cloud` 菜单键）

> **范围边界**
> - **本次纳入**：
>   - 应用清单新增 `kind`（`app` / `workbench`）与 `workbench`（`package` / `service`）字段；`app.kind`、`app_deployment.source`、`dsh_market_workbench` 的 `source` / `app_id` / `publisher_user_id` / `disabled` / `review_state` / `review_instance_id`、`dsh_market_plugin` 的 `publisher_user_id` / `review_state` / `review_instance_id` 双库迁移。
>   - 桌面自然人提交接口的六处修复（方案 §4.3 表）：还原身份时挂上授权来源；审批通过后按人核对而不依赖当时会话；审批执行失败回写发布状态并在进度接口返回原因；记录并显示提交入口（客户端 / 命令行）；首次发布要求 `plugin_workbench_cloud`，更新要求在绑定的企业工作台上是管理者以上；认 `kind: workbench`。
>   - 流水线：两部分打包与预检（`workbench/` 复用企业工作台包校验）、只构建 `service/`、审批单按 `kind` 显示、审批通过后把工作台包存入企业市场并创建 / 更新企业工作台记录（绑定 `app_id`，发布人为所有者）、再次发布版本递增。
>   - 使用鉴权与列表：入口代理对 `kind=workbench` 查企业工作台可见权限与停用状态，注入 `X-BiSheng-Access-Level`；员工端工作台列表带 `cloud: {slug, state}`；构建页、应用广场、最近使用、`/api/v1/dsh/apps` 排除 `kind=workbench`。
>   - 管理接口：企业工作台停用 / 启用联动托管应用 `online ⇄ stopped`；删除前必须先停用；详情带云端服务状态。
> - **本次明确排除**：开发凭据（方案 §4.5，下一特性）、员工导入审批场景 `dsh_market_import_request`（方案 §4.6 第 5 条，与本特性的 `review_state` 字段配套但审批场景另做）、管理后台页面（方案 §4.7 后半：工作台表格来源 / 状态列、云端工作台详情页）、客户端、规范与构建指令。

---

## 1. 用户故事

作为 **员工**，我希望在客户端对话里说「发布到企业」后，提交的云端工作台进入和命令行一样的审批管线，审批通过就上线、只有我自己可见，以便不用密钥、不用再学命令行。

作为 **审批人**，我希望审批单写明这是「云端工作台发布」、谁从哪个入口提交、工作台包版本，以便判断。

作为 **同事**，我希望只有被授权后才在客户端看到并能打开这个云端工作台，云端服务知道我是谁、什么等级，以便数据按人隔离。

---

## 2. 验收标准

| AC-ID | 句型 | 内容 |
|---|---|---|
| AC-01 | WHEN 清单写 `kind: workbench` 且带 `workbench.package` / `workbench.service` | THE SYSTEM SHALL 接受提交；缺 `workbench` 段、目录不存在或工作台包校验失败时按预检失败返回原因；不写 `kind` 即托管应用，行为不变。 |
| AC-02 | WHEN 员工通过客户端首次提交且有效菜单不含 `plugin_workbench_cloud` | THE SYSTEM SHALL 拒绝并返回可识别的错误码；含该菜单则接受。 |
| AC-03 | WHEN 员工通过客户端更新已有云端工作台 | THE SYSTEM SHALL 要求其在绑定的企业工作台上是管理者以上，否则拒绝。 |
| AC-04 | WHEN 客户端提交的发布被审批通过 | THE SYSTEM SHALL 上线成功（不再因「授权来源无效」失败），且员工在提交后退出客户端登录也不影响上线。 |
| AC-05 | WHEN 审批通过后上线失败 | THE SYSTEM SHALL 把发布记录置为失败并带原因，进度接口返回该原因。 |
| AC-06 | THE SYSTEM SHALL | 发布记录与审批单记录提交入口：客户端提交显示「客户端发布」，命令行显示「命令行发布」。 |
| AC-07 | WHEN `kind=workbench` 的发布审批通过并上线 | THE SYSTEM SHALL 把工作台包存入企业市场、创建或更新同包名的企业工作台记录（`source=cloud`，绑定 `app_id`，发布人为所有者、无其他授权），版本号必须高于已有版本。 |
| AC-08 | THE SYSTEM SHALL | 构建页应用列表、应用广场、最近使用、`/api/v1/dsh/apps` 不列出 `kind=workbench` 的应用。 |
| AC-09 | WHEN 员工请求 `/api/v1/dsh/market/workbenches` | THE SYSTEM SHALL 只返回其可见的记录，云端工作台带 `cloud: {slug, state}`；停用的不返回。 |
| AC-10 | WHEN 员工经入口代理访问 `kind=workbench` 的应用 | THE SYSTEM SHALL 按绑定的企业工作台授权判可见且记录未停用，剥掉伪造的 `x-bisheng-*` 头后注入身份头和 `X-BiSheng-Access-Level`（viewer / manager / owner，管理员为 manager）。 |
| AC-11 | WHEN 管理员或管理者停用 / 启用云端工作台 | THE SYSTEM SHALL 同步托管应用 `online ⇄ stopped`；删除前必须先停用。 |
| AC-12 | THE SYSTEM SHALL | 迁移在 MySQL 与达梦上行为一致，可预览、可回滚；已有记录默认值不改变现有行为。 |

## 3. 边界情况

- 命令行入口提交 `kind: workbench`：同样进流水线，负责人为服务账号归属人。
- 同包名已有「导入」来源的企业工作台：云端发布视为冲突，返回原因（不自动覆盖导入的）。
- 审批驳回：不创建企业工作台记录。

## 4. 设计与实现（指针）

见 [design.md](./design.md)、[tasks.md](./tasks.md)。
