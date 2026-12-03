# Feature: 云端工作台 —— 客户端（F009，bisheng-desktop V1.4.0）

> 纯 What。How 在 [design.md](./design.md) 与 [tasks.md](./tasks.md)。代码在客户端仓库 dataelement/bisheng-desktop，分支 `feat/v140-cloud-workbench`（基于 `origin/V1.4.0`）；SDD 放在服务端仓库的 features 目录，与本方案其余特性同处。

**关联 PRD**: 云端工作台 —— 需求与技术方案 v1.4 §3.1 客户端、§3.6 制作与发布、§3.7 鉴权与申请、§3.8 AC-01–05、AC-18–25、§4.8 客户端、§4.9 规范与构建指令、§7 TC-01–09、TC-11–16、§5.3 顺序第 6 步
**优先级**: P0
**所属版本**: 客户端 V1.4.0；服务端 `feat/3.1.0`（F002–F008 已提供接口）
**依赖**: 服务端 F005（`kind: workbench` 提交、`/dsh/apps/deploy`、进度接口、入口 `X-BiSheng-Access-Level`）、F006（`/dsh/apps/dev-credential`）、F003（员工端工作台列表带 `cloud`）、平台菜单权限申请接口、客户端 V1.3.1 的工作台收藏改造（#180）

> **范围边界**
> - **本次纳入**（方案 §4.8 第 1–13 条）：
>   1. 云端服务通道 `workbenchCloud`：企业插件向工作台插件提供，按包名只放行自己绑定的 `/apps/{slug}/`，主进程附员工网页登录（`web-session`，到期 / 401 再换），支持流式与 SSE，审计，账号切换 / 退出失效，离线明确报错。
>   2. 工作台页：「来自企业」→「企业工作台」，卡片 `cloud` 标签；删除单独的「云端工作台」标签页与 `cloud-workbench-view.ts` / 票据 `launch` / 源码 `checkout`。
>   3. 安装、升级、停用沿用企业工作台。
>   4. 制作入口：按钮直接 `createWorkbench(developmentPrompt)` 新开会话 + 复制 `completeDevelopmentPrompt` 到剪贴板；删除 `submit` 页；指令按 §4.9 由客户端按登录 / 服务器 / 运行时 / 权限生成。
>   5. 发布工具 `bisheng_cloud_workbench`（guide / try / publish / status / apply），替换 `cloud_workbench` 八种操作与工程编号。
>   6. 链接唤起 `bisheng://workbench/{try,publish,status,apply}?path=…`（开发版 `bisheng-dev://`），只能「提出请求」，原生确认框，结果写 `.bisheng/desktop-publish.json`。
>   7. 发布（打包 `service/` + `workbench/` + 清单，排除规则同命令行，以员工登录调 `/dsh/apps/deploy`，轮询进度 + 审批单，写进度文件、卡片、系统通知）。
>   8. 上线后自动把本机开发版换成企业版本（同包名替换安装）。
>   9. 本机试用：拉起本机云端服务（平台同名环境变量、`.local/`），`cloudDevUrl` 本机回环转发并注入员工身份头，声明平台能力时申请并注入开发凭据。
>   10. 员工确认：对话里用 `ctx.userQuestions.ask()` 提问卡片；链接用 `dialog.showMessageBox`；内容只从项目读。
>   11. 申请「使用云端服务」走平台菜单权限申请接口。
>   12. 进度轮询与系统通知；重启后恢复。
>   13. 制作指令要求 AI 用 `ask_user_question` 提问卡片。
> - **本次明确排除**：公开市场投稿入口放哪（方案 Q11）；AI 在审批结果出来时自动接着说（Q12，依赖 Harness 能力）；Windows 安装包实测（无 Windows 机器）。

---

## 1. 用户故事

作为 **员工**，我希望在客户端里点一下就开始做工作台，本机试用、对 AI 说「发布到企业」、看进度，整个过程不装命令行、不碰密钥。

作为 **用 Codex / Claude Code 的员工**，我希望复制一份提示词给那个工具，它做完后打开 `bisheng://` 链接就能让客户端装到本机或发布，我在客户端里点确认。

作为 **同事**，我希望云端工作台和其他企业工作台一样出现在「企业工作台」里、带「云端」标签，装上就能用，数据是同一份。

---

## 2. 验收标准

| AC-ID | 句型 | 内容 |
|---|---|---|
| AC-01 | WHEN 云端工作台的工作台插件通过 `workbenchCloud` 请求 `/apps/{slug}/…` | THE SYSTEM SHALL 以当前员工的网页登录转发（Cookie / Bearer），支持流式与 SSE；请求自己绑定之外的路径拒绝；账号切换、退出后立即失效；离线返回明确错误；每次请求记审计。 |
| AC-02 | THE SYSTEM SHALL | 工作台页标签为「企业工作台 / 工作台市场 │ 我的收藏 / 已安装」；云端工作台在「企业工作台」里带「云端」标签；没有单独的云端标签页和嵌入页面。 |
| AC-03 | WHEN 点「制作我的工作台」 | THE SYSTEM SHALL 直接新开会话并带好开发指令块与想法模板，同时把外部工具版提示词复制到剪贴板并提示；不再进入说明 / 投稿页。 |
| AC-04 | WHEN 开发会话里 AI 调 `bisheng_cloud_workbench` 的 try / publish / apply | THE SYSTEM SHALL 在会话里用提问卡片请员工确认（内容从项目读出；`ask()` 不超时；取消 / 自写意见按不执行处理并把意见交给 AI），确认后才执行；guide / status 不需确认。 |
| AC-05 | WHEN 外部工具打开 `bisheng://workbench/{try,publish,status,apply}?path=…` | THE SYSTEM SHALL 校验目录（`bisheng-app.yaml` 且 `kind: workbench`，或 try 的本地工作台包目录）、登录与权限，弹原生确认框（删表 / 删列用勾选），结果与后续进度写 `.bisheng/desktop-publish.json`；不合规时说明原因、不做任何事。 |
| AC-06 | WHEN 发布被确认 | THE SYSTEM SHALL 打包（排除 `.git` / `node_modules` / 虚拟环境 / `.local/` / `.bisheng/` / 数据与密钥文件，大小上限）以员工登录调 `/dsh/apps/deploy`，轮询 `deployments/{id}` 与审批单，进度写文件、显示在「已安装」卡片与对话、发系统通知；没有「使用云端服务」时返回 `need_permission` 并可申请。 |
| AC-07 | WHEN 发布状态变为已上线 | THE SYSTEM SHALL 把本机开发版替换为同包名的企业版本（本地修改不带入、项目目录不动、`.local/` 留在项目里），切换菜单里只剩一个同名工作台；`try` 可重新装开发版（标「开发版」）。 |
| AC-08 | WHEN `try` 一个云端工作台项目 | THE SYSTEM SHALL 装工作台包到本机、按清单拉起本机云端服务（`PORT` / `BISHENG_APP_DB_PATH` 等，数据与日志在 `.local/`），`cloudDevUrl`（仅回环地址）的请求注入员工身份头并去掉 `/apps/{slug}` 前缀；清单声明平台能力时申请开发凭据注入。 |
| AC-09 | WHEN 员工同意申请「使用云端服务」 | THE SYSTEM SHALL 先查在途申请，再调菜单权限申请接口；角色未开放在线申请时说明「请联系管理员在角色里开通」。 |
| AC-10 | THE SYSTEM SHALL | 只在有在途发布 / 申请时轮询（10 秒起、放慢到 1 分钟），状态变化发系统通知（点击定位会话），客户端重启后从进度文件与服务器恢复。 |
