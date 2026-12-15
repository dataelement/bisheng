# Tasks: 新手配置引导与系统自检

**关联规格**: [spec.md](./spec.md) · [design.md](./design.md) · [test-cases.md](./test-cases.md)
**版本**: v3.2.0-beta1

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-09 用户确认（AC-01 至 AC-48） |
| design.md | ✅ 已评审 | 2026-12-09 用户确认（决策 1 至 13，含引入 ruamel.yaml） |
| test-cases.md | ✅ 已生成 | 2026-12-09，供 QA 参考，不设审批 |
| tasks.md | ✅ 已拆解 | 2026-12-09 `/sdd-review tasks` 第 2 轮通过；第 1 轮的测试与实现合并、AC 范围写法、回滚、tenant 传递等问题已修 |
| 实现 | 🔄 进行中 | 34 / 35 完成（Wave 1 至 5、T030、T031 已合入，2026-12-10；剩 T029：多节点与人工用例待验证） |

---

## 开发模式

- **按 Wave 组织**：同一 Wave 内无依赖的任务可以并行。每个任务标了 `依赖`。
- **后端 Test-First**：先写测试再实现。后端测试在 116 上用 `~/.claude/scripts/bisheng-remote-pytest.sh` 跑，一次只跑一个 run。
- **前端**：手动验证，步骤写在任务里。界面冒烟依赖的 `data-testid` 由 T027 补齐。
- **设计论证不复制**：为什么这么做见 design 对应决策。
- **约束**（每个任务都适用）：
  - 路由路径不含 `config`（`src/backend/AGENTS.md`）。
  - 新表兼容 MySQL 和 DM8，JSON 存 Text（宪法 C2）。
  - 入口只认 `UserPayload.is_global_super`（宪法 C4）。
  - 前端 store 不直接发 HTTP（宪法 C7）；文案进 zh-Hans、en、ja 三个语言文件。
  - 自检只能写 `selfcheck_` 前缀数据和自检账号自己的数据（release-contract INV-1）。

---

## Tasks

### Wave 1：基础（互相无依赖）

- [x] **T001**: 检查项清单迁入仓库
  **文件**: `docs/deploy-checklist/v3.2.0/e2e.json`, `docs/deploy-checklist/v3.2.0/checks.json`, `docs/deploy-checklist/README.md`
  **逻辑**: 把 `reports/deploy-checklist/e2e.json`（已含 2026-12-09 MDL-031、WS-033、WS-034 改必备）和 `selfcheck/merged.json` 迁入；`checks.json` 每项含 id、tier、level、group、needs、cases、fix_hint、ops_key、预计秒数。可选分组按 design 决策 13 的 12 个组写入，含管理员可读说明。README 写清单怎么随版本维护、QA 与研发各改哪部分。
  **覆盖 AC**: AC-38, AC-48（分组定义）
  **依赖**: 无

- [x] **T002**: 错误码模块 282
  **文件**: `src/backend/bisheng/common/errcode/selfcheck.py`, `docs/constitution.md`（C5 表）, `features/v3.2.0-beta1/release-contract.md`, `src/frontend/packages/locales/src/api_errors/{zh-Hans,en,ja}.json`
  **逻辑**: 28201 已有运行在进行、28202 不是全局超管、28203 存在同名非系统用户 `selfcheck_bot`、28204 运行不存在、28205 引导设置键不在白名单。写成 `Code: int = 282xx`，三语文案同一提交。先用 C5 的命令重新确认 282 未被占用。
  **覆盖 AC**: AC-04, AC-19, AC-26
  **依赖**: 无

- [x] **T003**: 数据表与迁移
  **文件**: `src/backend/bisheng/onboarding/domain/models/onboarding_state.py`, `src/backend/bisheng/selfcheck/domain/models/{run,result}.py`, `src/backend/bisheng/core/database/alembic/versions/v3_2_0b1_f001_onboarding_selfcheck.py`, 用户模型加列
  **逻辑**: 建 `onboarding_state`、`selfcheck_run`、`selfcheck_result`（字段见 design §4.2）；用户表加 `system_purpose`（可空字符串）。迁移只做 DDL；`OnboardingStateService.get_or_init` 首次读取时写入引导初值：已有模型服务商或应用则 `completed`，否则 `pending`（design 决策 10）；存取在 `OnboardingStateRepository`，只有异步路径。
  **回滚**: downgrade 删除三张新表和 `system_purpose` 列；新表只存自检和引导数据，删除不影响其他功能。
  **跨 Feature 影响**: 用户表属于 user 领域，只加一个可空列，不改现有读写；`selfcheck_bot` 的识别只读这个列。
  **测试**: `test/onboarding/test_migration_ddl.py`：迁移不写数据、可重复执行；DM8 方言下 DDL 生成成功；downgrade 后表和列都不存在。`test/onboarding/test_onboarding_initial_state.py`：首次读取时空库得 `pending`，有服务商或应用得 `completed`，之后读取不覆盖已存状态。
  **覆盖 AC**: AC-01, AC-02, AC-26, AC-36
  **依赖**: 无

- [x] **T004**: Celery 公共能力：beat 心跳与广播探测命令
  **文件**: `src/backend/bisheng/worker/selfcheck.py`, `src/backend/bisheng/worker/config.py`（beat_schedule）, `src/backend/test/worker/test_selfcheck_panel.py`
  **租户**: 心跳和探测只读部署级状态，不涉及租户数据，不设置 tenant ContextVar。
  **逻辑**: beat 每 30 秒写 Redis `beat:heartbeat`（时间戳加 hostname，保留最近两个 hostname 用于判断多个 beat）。注册 `Panel` 命令 `selfcheck_probe(item_id)`，在每个 worker 节点执行本节点探测并返回结果。设计见决策 4、5。
  **测试**: 心跳写入与过期判定；广播命令在两个模拟节点上各返回结果，任一失败整体失败并带节点名。
  **覆盖 AC**: AC-39
  **依赖**: 无

- [x] **T005**: 拆分 `ModelConfig.tsx`，抽出可嵌入版本
  **文件**: `src/frontend/platform/src/pages/ModelPage/manage/ModelConfig.tsx` 及新拆出的子组件
  **逻辑**: 文件已 599 行，先按 `react-component-refactor` 技能拆出连接信息表单、模型列表、服务设置三块，整页行为不变。新增 `embedded` 形态：不渲染「服务设置」，保存时单日上限取默认（design 决策 8）。
  **跨 Feature 影响**: `ModelConfig.tsx` 是模型管理页的共享组件，拆分只做结构调整，整页形态的行为和接口调用不变。
  **手动验证**: 在「模型管理」新增、编辑、删除服务商，自动获取模型列表，行为与拆分前一致。
  **覆盖 AC**: AC-09
  **依赖**: 无

- [x] **T006**: 系统配置按键合并写入（测试）
  **文件**: `src/backend/test/onboarding/test_settings_merge.py`
  **逻辑**: 用一份带中文注释的 `initdb_config` 样本，断言合并后注释、键顺序、未改动的键保持原样；白名单外的键返回 28205；合并后 Redis 缓存 `config:initdb_config` 被清除。
  **覆盖 AC**: AC-13, AC-14
  **依赖**: T002

### Wave 2：核心服务

- [x] **T007**: 系统配置按键合并写入（实现）
  **文件**: `src/backend/pyproject.toml`、`uv.lock`（加 `ruamel.yaml` 并锁版本）, `src/backend/bisheng/onboarding/domain/services/settings_merge.py`
  **逻辑**: ruamel.yaml 往返模式读出、按白名单改键、写回并记审计日志（与 `/settings/save` 同一事件类型）。确认 arm64 镜像能安装（design 决策 9）。
  **测试**: T006 全部通过。
  **覆盖 AC**: AC-13, AC-14
  **依赖**: T006

- [x] **T008**: 检查项注册表与清单双向校验（测试）
  **文件**: `src/backend/test/selfcheck/test_registry_matches_checklist.py`
  **逻辑**: 注册的编号必须都在 `checks.json` 里；`checks.json` 中每个必备、非 external 的条目必须已注册；每项至少关联一个 E2E 编号。本任务先写好，检查项实现前会失败，由 T014 至 T021 逐步变绿。
  **覆盖 AC**: AC-38
  **依赖**: T001

- [x] **T009**: `RunExecutor` 单元测试
  **文件**: `src/backend/test/selfcheck/test_run_executor.py`
  **逻辑**: 用假检查项覆盖：依赖拓扑和「因 X 失败而跳过」；未启用不计失败；探针并发上限 8、冒烟串行、界面冒烟最后且单个执行；单项超时；取消后不再执行未开始的项；心跳超 5 分钟的旧运行被标为中断并清理；清理函数逆序执行；浏览器检查在服务器端结束时仍未回传则标 `unchecked`、之后回传被拒。
  **覆盖 AC**: AC-17, AC-20, AC-21, AC-22, AC-23, AC-47
  **依赖**: T003

- [x] **T010**: `RunExecutor` 与检查项注册装饰器（实现）
  **文件**: `src/backend/bisheng/selfcheck/domain/registry.py`, `src/backend/bisheng/selfcheck/domain/services/run_executor.py`
  **逻辑**: `@check(id, tier, level, group, needs, timeout)` 注册；执行器按 design §4.1 的顺序运行，每 30 秒写心跳，每项结果写 `selfcheck_result`，汇总写 `selfcheck_run.summary`。
  **测试**: T009 全部通过。
  **覆盖 AC**: AC-17, AC-20, AC-21, AC-22, AC-23, AC-47
  **依赖**: T009

- [x] **T011a**: 自检账号与临时数据（测试）
  **文件**: `src/backend/test/selfcheck/test_bot_account.py`, `src/backend/test/selfcheck/test_cleanup.py`
  **逻辑**: 首次运行创建账号、再次运行复用；结束、失败、取消时都停用并收回临时角色；存在同名非系统用户时该用户不变、需要账号的检查全部跳过并报 28203；遗留的 `selfcheck_` 数据在开始时被清理；删不掉的数据进入保留列表；服务账号 Key 在结束时吊销。
  **覆盖 AC**: AC-25, AC-26, AC-27, AC-28, AC-29
  **依赖**: T003, T002

- [x] **T011b**: 自检账号与临时数据（实现）
  **文件**: `src/backend/bisheng/selfcheck/domain/services/bot_account.py`, `src/backend/bisheng/selfcheck/domain/services/cleanup.py`
  **接口**: `BotAccount.acquire(run_id) -> UserPayload`、`BotAccount.release(run_id)`、`Cleanup.register(run_id, kind, ref, fn)`、`Cleanup.run(run_id) -> list[Retained]`、`Cleanup.sweep_stale()`
  **逻辑**: 首次创建 `selfcheck_bot`（随机密码不落地，`system_purpose='selfcheck'`）；每次开始启用、结束停用（含失败和取消）；按需授予并收回角色；存在同名非系统用户时不碰它，需要账号的检查全部跳过并报 28203。清理注册表按 `selfcheck_<运行编号>` 前缀删除，运行开始时先清理以往遗留；删不掉的写入保留数据列表。开放平台链路为每次运行签发服务账号 Key，结束吊销（design 决策 7、11）。
  **测试**: T011a 全部通过。
  **覆盖 AC**: AC-25, AC-26, AC-27, AC-28, AC-29
  **依赖**: T011a

- [x] **T012a**: 引导接口（测试）
  **文件**: `src/backend/test/onboarding/test_onboarding_api.py`
  **逻辑**: 状态读写；跳过后状态为 skipped；子租户管理员和普通用户被拒（28202）；设置白名单。
  **覆盖 AC**: AC-01, AC-02, AC-04, AC-05, AC-07, AC-40
  **依赖**: T003, T007

- [x] **T012b**: 引导接口（实现）
  **文件**: `src/backend/bisheng/onboarding/api/endpoints/onboarding.py`, `src/backend/bisheng/onboarding/api/router.py`, `src/backend/bisheng/api/router.py`
  **逻辑**: `GET/PUT /api/v1/onboarding/state`（status、current_step）、`PATCH /api/v1/onboarding/settings`（调用 T007）。非全局超管返回 28202。
  **测试**: T012a 全部通过。
  **覆盖 AC**: AC-01, AC-02, AC-04, AC-05, AC-07, AC-40
  **依赖**: T012a

- [x] **T013a**: 自检运行接口与任务（测试）
  **文件**: `src/backend/test/selfcheck/test_runs_api.py`
  **逻辑**: 并发启动只成功一次（28201）；取消；报告字段完整（范围、时间、发起人、各状态数量、失败优先）；复制给运维内容；第 21 份创建时删最早一份；报告和站内信中凭据脱敏；非超管被拒；Celery 任务在根租户上下文中执行；每次运行写一条审计日志。
  **覆盖 AC**: AC-04, AC-17, AC-18, AC-19, AC-20, AC-23, AC-32, AC-33, AC-34, AC-35, AC-36, AC-37
  **依赖**: T010, T011b, T004

- [x] **T013b**: 自检运行接口、Celery 任务与站内信（实现）
  **文件**: `src/backend/bisheng/selfcheck/api/endpoints/runs.py`, `src/backend/bisheng/selfcheck/api/router.py`, `src/backend/bisheng/api/router.py`, `src/backend/bisheng/worker/selfcheck.py`
  **租户**: 投递任务时在 Celery headers 带根租户 tenant_id，worker 执行前恢复 `current_tenant_id` ContextVar；检查项内部需要子租户上下文时自行切换并恢复。
  **逻辑**: `POST/GET /api/v1/selfcheck/runs`、`/runs/{id}`、`/runs/{id}/report`、`/runs/{id}/cancel`、`/runs/{id}/browser-results`、`GET /api/v1/selfcheck/groups`（分组与检测状态）、`WS /api/v1/selfcheck/ws-ping`。Redis 锁保证同时一次运行（28201）；投递 Celery 任务到 `celery` 队列；结束后给发起人发站内信；只保留最近 20 份报告。报告与站内信对凭据统一脱敏。每次运行写一条「系统自检」审计日志，worker 日志加 `[selfcheck run=<id>]` 前缀（design §7）。
  **测试**: T013a 全部通过。
  **覆盖 AC**: AC-04, AC-17, AC-18, AC-19, AC-20, AC-23, AC-32, AC-33, AC-34, AC-35, AC-36, AC-37
  **依赖**: T013a

### Wave 3：检查项（按领域并行，每个任务含该领域检查项的单元测试）

各领域任务的共同要求：每个领域任务内先提交测试文件（红）再提交检查实现（绿），两次提交分开。每项检查写在 `src/backend/bisheng/selfcheck/domain/checks/<领域>.py`，测试在 `src/backend/test/selfcheck/checks/test_<领域>.py` 覆盖通过、失败、跳过三条路径；模型探针用 `LLMService._invoke_model_probe`，不用 `verify_model_status`；不写配置；fix_hint 写清配置键和处理方法。完成后 T008 中该领域的条目变绿。

- [x] **T014**: 基础设施与部署（INF）
  **逻辑**: 中间件连通、worker 和 beat 存活（T004）、多节点逐节点探测、`/app/data` 共享、浏览器检查对应的 INF-028、INF-042、INF-043 由浏览器回传。
  **覆盖 AC**: AC-23, AC-24, AC-39
  **依赖**: T010, T004

- [x] **T015**: 账号、组织、权限、审批（IAM）
  **逻辑**: OpenFGA readiness、对外地址一致性（IAM-005）、OIDC issuer 取值顺序（design §5 坑 10）、审批只走到待审批再撤回、密码策略只读不实测（坑 4）。
  **覆盖 AC**: AC-30
  **依赖**: T010, T011b

- [x] **T016**: 模型与系统配置（MDL）
  **逻辑**: 默认槽位有值且可调通（只读，坑 3）；不测新增服务商（坑 2）。
  **覆盖 AC**: AC-38
  **依赖**: T010

- [x] **T017**: 知识库与文件处理（KB）
  **逻辑**: 用自检账号建 `selfcheck_` 知识空间，上传样例文件、解析、检索、删除；OCR 能力随解析方式判断。
  **覆盖 AC**: AC-27
  **依赖**: T010, T011b

- [x] **T018**: 应用构建与发布（APP）
  **逻辑**: 预置工具按租户比对（坑 14）；工作流和助手冒烟；钉钉、飞书、企业微信、邮件工具只检查配置不发送。
  **覆盖 AC**: AC-31
  **依赖**: T010, T011b

- [x] **T019**: 用户端工作台（WS）
  **逻辑**: 日常对话、深度研究端到端、积分扣减走工作台对话（坑 9）、应用对话（WS-033）、分享链接（WS-034）。
  **覆盖 AC**: AC-27
  **依赖**: T010, T011b

- [x] **T020**: 开放能力与运营治理（OPN）
  **逻辑**: 开放 API、个人令牌、服务账号 Key 签发与吊销、统计。
  **覆盖 AC**: AC-27
  **依赖**: T010, T011b

- [x] **T021**: 可选组的开启状态检测
  **文件**: `src/backend/bisheng/selfcheck/domain/groups.py`, `src/backend/test/selfcheck/test_groups.py`
  **逻辑**: 按 design 决策 13 的依据表实现 12 个组的检测，返回状态和一句依据；「网络入口」读取浏览器回传的访问协议和域名。
  **测试**: 每组至少覆盖「已开启」「未开启」两种配置。
  **覆盖 AC**: AC-16, AC-48
  **依赖**: T001, T010

- [x] **T022**: 检查项名称改写为管理员可读的说法
  **文件**: `docs/deploy-checklist/v3.2.0/checks.json`（新增 `title` 字段）, 三语文案
  **逻辑**: 每项给出管理员能看懂的名称和失败原因模板，不出现「探针」「冒烟」等字样；技术描述保留在 `feature` 字段给 QA 用。
  **覆盖 AC**: AC-33, AC-46
  **依赖**: T001

### Wave 4：界面冒烟

- [x] **T023a**: 界面冒烟框架（测试）
  **文件**: `src/backend/test/selfcheck/test_ui_ctx.py`
  **逻辑**: 对外地址不通时回退到内部地址并写入运维说明；截图前密码和 Key 输入框被打码；同一时间只有一个浏览器实例；用例失败时记录失败步骤和截图位置。
  **覆盖 AC**: AC-42, AC-43, AC-44
  **依赖**: T010, T011b

- [x] **T023b**: 界面冒烟框架（实现）
  **文件**: `src/backend/bisheng/selfcheck/ui_checks/__init__.py`, `src/backend/bisheng/selfcheck/ui_checks/ctx.py`
  **逻辑**: `ctx` 提供基础地址（先探测对外地址，不通则用内部地址并记入「复制给运维」）、自检账号登录态、数据前缀、清理注册、截图（截图前把密码和 Key 输入框打码，存 MinIO）。同一时间只开一个 Chromium。CI 用 pytest 包装同一批函数（design 决策 12）。
  **测试**: T023a 全部通过。
  **覆盖 AC**: AC-42, AC-43, AC-44
  **依赖**: T023a

- [x] **T024**: 首批 13 个界面冒烟用例（与 QA 共同完成）
  **文件**: `src/backend/bisheng/selfcheck/ui_checks/round1_*.py`
  **逻辑**: 覆盖验收清单第 1 轮冒烟的 13 个用例；只按 `data-testid` 定位；每个用例标注对应的 E2E 编号。
  **手动验证**: 在测试环境改平台名称、Logo、一个菜单名后跑一遍，结果不变。
  **覆盖 AC**: AC-41, AC-45
  **依赖**: T023b, T027

### Wave 5：前端

- [x] **T025**: 管理端引导页
  **文件**: `src/frontend/platform/src/pages/Onboarding/`（外框和七步）, `src/frontend/platform/src/controllers/API/onboarding.ts`, 路由注册
  **逻辑**: 按原型实现外框（步骤栏、进度、底栏与表单对齐）和七步：第 1 步结论先行加指示灯；第 2 步嵌入 T005 的 `embedded` 版本；第 3 步复用 `SystemModelConfig` 页签；第 4 步分段选择加样例测试；第 5 步复用代码执行配置组件；第 6 步开关与说明；第 7 步三组折叠列表，联网搜索复用 `WebSearchFrom`、图像生成复用 `ImageGeneration`、情报订阅显示 `setup_guide_url`（为空则隐藏）、敏感词只给跳转。登录后状态为 pending 时跳转到引导；完成后启动必备检查并跳转进度页；引导已完成后再进入不自动启动检查。
  **手动验证**:
  - 全新环境首次登录进入第 1 步；跳过后头像菜单显示「未完成」。
  - 第 2 步保存并测试前「下一步」不可点。
  - 中途关闭浏览器，再进入回到原步骤。
  - 三种语言下文案完整。
  **覆盖 AC**: AC-01, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-40
  **依赖**: T005, T012b, T013b

- [x] **T026**: 管理端自检页与头像菜单
  **文件**: `src/frontend/platform/src/pages/SystemCheck/`（选择范围、进度、报告）, `src/frontend/platform/src/controllers/API/selfcheck.ts`, `src/frontend/platform/src/layout/MainLayout.tsx`（头像菜单）
  **逻辑**: 按原型实现：选择范围（必备大卡片、可选组卡片含说明、状态、依据、展开清单，底部悬浮合计）；进度页（指示灯面板加「已发现的问题」，每 3 秒轮询）；浏览器四项检查在进度页打开时立即执行并回传，重开页面补做；报告（失败优先展开，其余折叠按领域分组，历史报告下拉，复制给运维，保留数据）。界面不出现检查分层的说法。头像菜单只对全局超管显示两个入口及「未完成」「进行中」标记。
  **手动验证**:
  - 子租户管理员看不到菜单项。
  - 运行中另开标签页再点开始，跳到同一次运行。
  - WAF 环境下「平台接口放行」失败并归在基础设施分组。
  - 开始后立即关页面，报告中浏览器项为「未检查」。
  **覆盖 AC**: AC-03, AC-04, AC-16, AC-17, AC-19, AC-20, AC-23, AC-24, AC-32, AC-33, AC-34, AC-35, AC-36, AC-46, AC-47, AC-48
  **依赖**: T013b, T021

- [x] **T027**: 关键元素补 `data-testid` 与防删 lint
  **文件**: 第 1 轮冒烟涉及的 platform 和 client 页面组件, lint 配置
  **逻辑**: 给 13 个用例经过的按钮、输入框、列表补 `data-testid`；加一条 lint 或单测，检查这些标识仍存在。
  **手动验证**: 删除任一标识后 lint 报错。
  **覆盖 AC**: AC-45
  **依赖**: 无（可在 Wave 1 并行开始）

- [x] **T028**: 用户端登录后跳转
  **文件**: `src/frontend/client/src/` 登录后跳转处, `src/frontend/client/src/api/onboarding.ts`
  **逻辑**: 全局超管且引导状态为 pending 时，跳到管理端 `/onboarding`；跨域部署时用平台对外地址。
  **手动验证**: 全新环境用 SA 在用户端首次登录，跳到管理端引导第 1 步；普通用户登录不受影响。
  **覆盖 AC**: AC-01
  **依赖**: T012b

### Wave 6：收尾

- [ ] **T029**: 全新环境整体验证
  **逻辑**: 在全新部署环境（116 是升级环境，需另起）按 test-cases.md 执行 P0 用例并填写结果；多节点用例在 ENV-MN 上执行，环境缺失时写明未验证项。报告结果与人工验收清单逐项对照。
  **覆盖 AC**: 全部
  **依赖**: T014 至 T026, T028
  **进度（2026-12-10）**: 119 H 号全新部署（单节点、无沙箱、无外置密钥、无情报订阅服务）跑必备检查 6 轮：run 1 115 过/26 败 → run 6 141 过/6 败/2 需运维处理/5 跳过/1 未启用，耗时 11.5 分钟；6 项失败全部是环境缺失（APP-003、INF-014、INF-045、WS-003 沙箱，INF-026 密钥文件，WS-006 情报订阅），5 项跳过均因这些前置项失败；运行结束后无 selfcheck_ 残留数据。WS-033 在 run 5 偶发一次空回答（思考模型，未复现）。耗时预估按实测校准为约 38 分钟。多节点（ENV-MN）与 116 升级环境回归未验证。

- [x] **T030**: 升级说明与运维文档
  **文件**: `features/v3.2.0-beta1/001-onboarding-selfcheck/upgrade.md`, 功能手册对应章节
  **逻辑**: 写明升级环境引导状态为已完成、新增依赖 `ruamel.yaml`、新增 beat 定时任务、自检账号 `selfcheck_bot` 的来历和保留数据说明。
  **覆盖 AC**: AC-02, AC-29
  **依赖**: T029
  **进度（2026-12-10）**: upgrade.md 已写。仓库内没有功能手册，手册章节未写。

- [x] **T031**: design 回写与 `/sdd-code-review`
  **逻辑**: 实现中的偏差回写 design；运行 `/sdd-code-review --base feat/3.2.0-beta1`。
  **覆盖 AC**: —
  **依赖**: T029
  **进度（2026-12-10）**: `/sdd-code-review` 第 1 轮结论 NEEDS_FIX：1 个 HIGH、8 个 MEDIUM、约 14 个 LOW。修复已合入本分支：f001/rva（354e634557）、f001/rvb（8bf6cb1bee、1b58d477ef）、996770522a。修复内容已回写 design（决策 5、决策 11、§4.2、§5 坑 20 至 25、§6.2、§7）、spec AC-42 和 test-cases。等复审通过后勾选本任务。
  **结果（2026-12-10）**: 第 2 轮 `/sdd-code-review` PASS（0 HIGH / 0 MEDIUM / 3 LOW，LOW 已补文档）。

---

## AC 覆盖对照

| AC | 任务 |
|---|---|
| AC-01, AC-02 | T003, T012a, T012b, T025, T028, T030 |
| AC-03, AC-04, AC-05 | T002, T012a, T013a, T025, T026 |
| AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-40 | T005, T006, T007, T012a, T025 |
| AC-16, AC-48 | T001, T021, T026 |
| AC-17, AC-18, AC-19, AC-20, AC-21, AC-22 | T009, T010, T013a, T026 |
| AC-23, AC-24, AC-47 | T009, T010, T013a, T014, T026 |
| AC-25, AC-26, AC-27, AC-28, AC-29 | T011a, T011b, T017, T019, T020, T030 |
| AC-30, AC-31 | T015, T018 |
| AC-32, AC-33, AC-34, AC-35, AC-36, AC-37 | T013a, T022, T026 |
| AC-38 | T001, T008, T016 |
| AC-39 | T004, T014 |
| AC-41, AC-42, AC-43, AC-44, AC-45 | T023a, T023b, T024, T027 |
| AC-46 | T022, T026 |

---

## 实际偏差记录

> 只留一行指针，论证在 design.md。推翻已确认的决策时，先停下与用户重新确认。

- 2026-12-09 决策 10：引导初值从「迁移写入」改为「首次读取写入」（用户确认），见 design 决策 10。
- 2026-12-09 决策 9：ruamel 只用于定位，按原文位置替换，见 design 决策 9「实现注意」。
- 2026-12-10 T029（119 H 号全新部署）拍板：MDL-013 在全新安装必失败 → 引导第 3 步加「工作台」页签保存日常对话配置；OPN-007 执行身份是超管 → 结果从失败降为「需运维处理」（出厂默认值即超管）。
- 2026-12-10 Wave 4/5：界面冒烟 13 项按业务领域编号（IAM-034/035/036、MDL-032/033、INF-045、WS-035/036/037、KB-027/028、APP-035/036），均未实跑，需 QA 在干净环境验证；引导第 1 步、第 4 步、第 7 步新增只读接口 env-checks、parse-test、capability-checks（不建运行记录、不写数据）；自检页必备卡片固定勾选。
- 2026-12-10 Wave 3：管理员才能做的步骤（IAM、OPN）以发起自检的超管身份执行（用户确认）；KB-023 改可选（用户确认）；APP-027、APP-030 改 ops；MDL-020 复用 WS-011 结果；检查项名称本期只做中文（用户确认）。
- 2026-12-09 T011b：决策 7 的「部门管理员」是 OpenFGA 关系，未实现；T015 需要时另加授予与收回接口。
- 2026-12-10 T031 代码审查：单租户部署的选择范围页隐藏「多租户」组（`SystemCheck/shared.tsx` 的 `visibleGroups`，996770522a）。平台规则是已知多租户开关的地方不出现租户说法；决策 13 的检测表不变，只是前端不展示这一组。TC-CHK-002 已按此改写。
- 2026-12-14 维护机制：新增 `selfcheck-quality.yml`、`scripts/run_selfcheck.py` 和 Drone `release_selfcheck`，见 design §7；自动自检要等 beta1 合入 `release` 后才会首次运行，尚未验证。
