# Design: 新手配置引导与系统自检

> 本文是现状快照：只写为什么这么实现、运行时不直观的事实、对外契约。做什么见 [spec.md](./spec.md)。

**关联**: [spec.md](./spec.md) · tasks.md（待拆）· 交互原型 https://claude.ai/artifact/YXDggDBY3FwkqWxtGiX7b9
**版本**: v3.2.0-beta1
**最后更新**: 2026-12-09（初稿，尚未实现）

---

## 1. 目标与非目标

- **目标**：全新部署后，引导系统超管把界面上能配置的必备项配完。之后在产品内按检查项清单逐项检查配置和功能，给出可以直接交给运维处理的报告。检查项与全新部署验收清单使用同一套编号。
- **非目标**：
  - 不把全部验收用例的界面检查搬进产品，界面冒烟只放关键用例。
  - 不做定时自检。
  - 不给子租户管理员开放。
  - 不新增任何「硬删除」能力。
  - 不检查宿主机、镜像和 Kubernetes 控制面。

---

## 2. 关键约束

- **宪法条款**：
  - C1 分层：新模块按 `api → domain/services → domain/repositories` 组织。
  - C2 双库：新表要同时兼容 MySQL 和 DM8，JSON 一律存 Text。
  - C3 租户：自检和引导只在根租户上下文中运行。
  - C4 权限：入口只认全局超管 `UserPayload.is_global_super`。
  - C5 错误码：新增模块号 282。
  - C8：进度和锁不放本地文件，用 DB 加 Redis。
- **路由名不能含 `config`**（`src/backend/AGENTS.md`）：客户的 WAF 会拦截路径里带 config 的请求。新接口统一用 `onboarding`、`selfcheck`、`settings`。
- **多节点**：任何检查都不能假设本机是唯一节点。按节点检查的项走 Celery 广播。
- **运行时长**：必备检查约 138 项，按单项估时串行相加约 90 分钟，必须在后台运行。
- **只碰自己的数据**：版本契约 INV-1 规定，自检只能写名称以 `selfcheck_` 开头的数据和自检账号自己的数据，不改全局配置。引导会写配置，但引导是系统超管自己在操作，不受 INV-1 约束。

---

## 3. 方案对比与选定

### 决策 1：自检分三层，界面冒烟在产品内运行 QA 的脚本，只放关键用例
- **备选**：
  - A. 只做程序检查：探针加接口冒烟，QA 的界面脚本只在 CI 里跑。
  - B. 把 QA 全部界面脚本搬进产品运行。
  - C. 三层：探针、接口冒烟覆盖全部检查项；界面冒烟运行 QA 脚本，只覆盖关键用例。
- **选定**：C。
- **原因**：
  - 后端镜像已经装好 `playwright==1.57.0` 和 Chromium（`src/backend/pyproject.toml`、`base.Dockerfile:46`），PDF 导出、知识库缩略图、深度研究的 HTML 检查都在用。在产品内跑界面脚本不增加镜像体积。
  - 账号和数据的问题可以由自检框架统一解决（决策 12），不是界面脚本特有的障碍。
  - 界面操作比直接调接口慢几倍，而且客户的 Logo、菜单名定制、开源版和商业版的菜单差异都会影响脚本定位元素。所以 B 的全量界面脚本既慢又容易误报。
  - C 让 QA 写一次脚本，CI 和产品内都能运行；配置和链路问题由更快更稳的前两层负责定位。
- **何时重新考虑**：如果界面冒烟在现场误报率高，就缩减用例；如果稳定，可以逐步把更多用例纳入。

### 决策 12：界面冒烟脚本的约定
- **脚本形态**：
  - QA 用 Playwright Python 同步 API 编写。
  - 每个用例是一个函数，接收自检框架提供的 `ctx`：基础地址、自检账号的登录态、临时数据前缀、清理注册函数、截图函数。
  - 脚本放在 `src/backend/bisheng/selfcheck/ui_checks/`，由 QA 负责维护。
  - CI 用一个 pytest 包装层调用同一批函数，`ctx` 由 CI 的测试环境提供。
- **定位元素**：只用 `data-testid`，不按页面文字、Logo 或菜单名定位（AC-45）。前端给关键用例涉及的元素补测试标识，并加一条 lint 规则，防止这些标识被删除。
- **执行**：
  - 在 Celery 任务内串行执行，同一时间只开一个浏览器。Chromium 一个实例约占几百 MB 内存，不能并发开。
  - 每个用例都有超时限制。
  - 失败时截图，截图前把输入框中的密码和 Key 打码（AC-43）。
- **访问地址**：优先使用对外访问地址。服务器访问不到时，退回到内部的前端服务地址，并在报告中注明（AC-44）。这一段只代表服务器所在的网络，用户实际所在网络的入口仍由浏览器检查负责（决策 6）。
- **与编号的关系**：每个界面用例标注它对应的 E2E 用例编号，报告按 E2E 编号汇总。
- **对管理员不可见**：分层（`layer` 字段）只给研发和 QA 用，前端不展示，界面只按必备、可选和功能分组呈现（AC-46）。

### 决策 2：检查项清单进仓库，注册表与清单互相校验
- **选定**：
  - 把 `reports/deploy-checklist/e2e.json` 和分类结果 `selfcheck/merged.json` 移进仓库，放在 `docs/deploy-checklist/<版本>/`。
  - 后端每个检查项用装饰器注册，例如 `@check(id="MDL-003", tier="probe", level="必备", needs=[...], timeout=30)`。
  - 加一个单元测试做双向校验：注册的每个编号都必须在清单里；清单中每个「必备、非 external」的条目都必须有注册的检查。
- **被否**：
  - 只在代码里维护检查项：QA 看不到。
  - 只在清单里维护：清单和代码会脱节，没有护栏。
- **何时重新考虑**：如果清单改由 QA 平台维护，届时改为从那里导出。

### 决策 13：可选检查组的开启状态由系统检测
- **选定**：每个可选组注册一个只读的检测函数，返回「已开启」「未开启」「需要你判断」和一句依据。分组和检测函数随清单一起放在 `docs/deploy-checklist/`（决策 2）和 `selfcheck/domain/groups.py`。

| 分组 | 检测依据 |
|---|---|
| 商业版 | `BISHENG_PRO` |
| 多租户 | 多租户开关 |
| 部署方式 | 数据库类型、Celery 节点数、OCR 队列配置、统计 ES 配置 |
| 对外接入 | 个人令牌开关、OAuth2 客户端、应用工场开关、组织同步源 |
| 网络入口 | 浏览器检查回传的访问协议和域名 |
| 外网与外部服务 | 联网搜索、图像生成、MCP 服务是否已配置（网页链接导入 KB-023 也在本组，2026-12-10 由必备改入） |
| 频道订阅 | 订阅服务地址是否已填写 |
| 额外部署的组件 | 微调服务、OnlyOffice 地址是否已配置 |
| 可选模型 | 对应默认模型槽位是否有值 |
| 默认关闭的开关 | 各开关当前值 |
| 积分与额度 | 积分、存储额度是否开启 |
| 桌面客户端 | 无可靠依据，返回「需要你判断」 |

- **被否**：让管理员按组名自行判断。组名本身说明不了包含什么，管理员不知道要不要勾。
- **原「其他可选功能」组拆散**：部署形态类并入「部署方式」，模型类并入「可选模型」，组织同步并入「对外接入」，桌面知识检索并入「桌面客户端」，邀请码和公平调度并入「默认关闭的开关」，积分和配额单独成组。应用表单变量（MDL-031）、用户端应用对话（WS-033）、分享链接（WS-034）改为必备：它们覆盖的 E2E-073、E2E-074 本来就是必备用例（用户 2026-12-09 确认）。

### 决策 3：后台运行放在 Celery 默认队列，一次运行就是一个长任务
- **备选**：
  - A. 在 backend 进程内用 asyncio 后台运行。
  - B. 作为 Celery 任务投到 `celery` 队列。
  - C. 新建专用队列。
- **选定**：B。
- **原因**：
  - A 在多节点下不知道任务落在哪个节点，进程重启后任务直接丢失。
  - `celery` 队列由 `min_worker` 或 `default` worker 消费，线程池并发是 100（`docker/bisheng/entrypoint.sh:34/39`），长任务只占其中一个线程。
  - C 要改 entrypoint 和 Helm，所有部署形态都得跟着动。
- **相关机制**：
  - 用 Redis 锁保证同时只有一次运行（AC-19）。
  - 运行行每 30 秒写一次心跳。下次启动运行时，发现心跳超过 5 分钟的运行，就标为「中断」并清理它留下的数据。这里不依赖 Celery 的 acks_late。
- **何时重新考虑**：如果 `celery` 队列出现排队拥塞，改用专用队列。

### 决策 4：需要按节点检查的项走 Celery 广播
- **选定**：注册一个自定义 remote control 命令 `selfcheck_probe(item_id)`（Celery `Panel.register`），通过 `control.broadcast(reply=True)` 收集每个 worker 节点的结果。LibreOffice、ffmpeg、`/app/data` 共享目录、CLI 制品都走这条路。
- **被否**：投递普通任务。普通任务只会落到某一个节点上，看不到其他节点。
- **已知缺口**：linsight worker 不是 Celery 进程，广播覆盖不到。它的存活靠 Redis 心跳 `linsight:node:heartbeat:*` 判断，镜像内工具靠深度研究冒烟间接验证。

### 决策 5：给 beat 加心跳，不靠数任务次数推断
- **备选**：
  - A. 每 20 秒采样两次 `inspect().stats()` 里 `dsh.dispatch_usage` 的计数，看增量。
  - B. 新增一个 beat 定时任务，每 30 秒写一次 Redis key `beat:heartbeat`，值是时间戳加 hostname。
- **选定**：B。
- **原因**：A 依赖线程池下 stats 计数的语义，而且 worker 繁忙时判定会抖动。B 改动小、判定准。如果有多个 beat，会出现多个 hostname 交替写入，探针可以据此报告「beat 不止一个」（INF-022）。

### 决策 6：浏览器参与网络入口检查
- **选定**：进度页打开时，前端依次做四件事，把结果 POST 回后端：
  1. 下载后端为本次运行生成的签名对象链接。
  2. 请求一个用户端静态文件。
  3. 建立一次 WebSocket 连接，`/api/` 和 `/workspace/api/` 两种前缀各一次。
  4. 请求一个路径中含 config 的已冻结旧接口 `GET /api/v1/web/config`。
- **原因**：后端位于入口 nginx 和 WAF 之内，看不到用户实际经过的网络路径（用户 12-09 拍板）。第 4 项故意请求含 config 的旧接口：这些接口在 `test_route_path_naming.py` 里冻结、仍在使用，客户 WAF 一旦拦截，登录页 Logo 和工作台配置都会失败。
- **何时重新考虑**：如果含 config 的旧接口全部改名，第 4 项随之删除。
- **离开页面怎么办**（AC-23、AC-47）：浏览器检查在进度页打开后立即执行，几秒就能完成。运行中重新打开进度页，前端发现缺少结果就补做。`RunExecutor` 在服务器端检查全部结束后汇总报告，届时仍没有回传结果的浏览器检查项写成 `unchecked`，不再等待。运行结束后回传的结果会被拒绝，以免改动已经生成的报告。

### 决策 7：自检账号固定为 `selfcheck_bot`，用停用代替删除
- **选定**：
  - 第一次运行冒烟时创建账号，密码随机生成且不落地。
  - 用户表新增标记列 `system_purpose='selfcheck'`，用来区分「自检创建的账号」和「真实存在的同名用户」（AC-26）。
  - 每次运行开始时启用账号，结束时停用（`delete=1`），失败和取消时同样停用。
  - 账号需要的其他角色，例如部门管理员，按需授予，结束时收回。
- **原因**：产品没有硬删用户的能力（`department_service.py:3037` 只做软删）。登录名正则 `[A-Za-z0-9][A-Za-z0-9._@-]{0,63}`（`user/domain/rules/identity.py:42`）不允许以下划线开头。
- **被否**：
  - 每次运行新建一个临时账号：账号会越积越多。
  - 只靠用户名识别：可能误用真实用户。

### 决策 8：引导复用现有配置组件，不另写一套表单
- **选定**：

| 引导步骤 | 复用 |
|---|---|
| 添加模型服务商 | `ModelPage/manage/ModelConfig.tsx`，含 `ModelDiscovery`、`CustomForm`、`ModelItem` |
| 确认默认模型 | `SystemModelConfig.tsx` 的五个页签 |
| 代码执行 | `BuildPage/tools/builtInTool/CodeExecutor.tsx`、`SandboxEndpointFields` |
| 联网搜索 | `WebSearchFrom.tsx` |
| 图像生成 | `ImageGeneration.tsx` |
| 敏感词 | 不嵌入，跳转「构建 → 工作台」的三个页面（商业版） |

- **原因**：
  - 保存逻辑、校验和自动获取模型列表都在这些组件里，重写一遍会和原来的行为出现差异（用户 12-09 要求）。
  - 新增服务商时，`add_llm_server_hook` 会自动回填空着的默认模型槽位，引导第 3 步就依赖这个行为。
- **嵌入时隐藏可选字段**：`ModelConfig` 的嵌入版不渲染「服务设置」（单日调用次数上限），保存时该字段取默认值不限制（AC-09）。
- **代价**：这些组件现在是整页形态，需要抽出一个可嵌入的版本。其中 `ModelConfig.tsx` 已有 599 行，按前端规则（不超过 600 行），改动前必须先拆分。

### 决策 9：引导写系统配置用「按键合并」接口，并保留注释
- **背景**：
  - 文件解析、密码策略、验证码、OnlyOffice、情报订阅都存放在系统配置 YAML（`initdb_config`）里。
  - 现有保存接口 `POST /api/v1/settings/save` 接收整份 YAML 文本，原样存储。
- **备选**：
  - A. 前端读出整份 YAML，改动后整份回写：管理员的手改内容会和并发修改互相覆盖。
  - B. 后端提供按键合并的接口，用 PyYAML 读出再写回：默认配置里大量中文注释是给管理员看的说明，PyYAML 写回会把它们全部丢掉。
  - C. 后端按键合并，用 ruamel.yaml 做往返解析，保留注释和键的顺序。
- **选定**：C（用户 2026-12-09 同意引入）。新增后端依赖 `ruamel.yaml`。它在 CPython 上会带上 C 加速包 `ruamel.yaml.clib`，该包有 x86_64 和 arm64 的预编译 wheel；往返模式（`typ="rt"`）本身走纯 Python 实现。合并接口只接受白名单里的键。
- **实现注意**：
  - 引入时在 arm64 镜像构建里确认能装上，并锁定版本（锁定 0.18.17，clib 0.2.15 有 linux aarch64 wheel；镜像构建待验证）。
  - 实现时（T007）发现 ruamel 往返整份写回会改动未修改的行（`True` 变 `true`、折行合并）。改为用 ruamel 定位标量在原文中的起止位置，只替换这一段文本；键在原文中不存在时才退回往返写回。白名单为引导第 4、6、7 步涉及的 19 个点分叶子键，值只接受字符串、整数、布尔和空值。

### 决策 10：首次读取引导状态时判定是否为新环境，不按登录次数判断
- **选定**：
  - 迁移只建 `onboarding_state` 表，不写数据。`OnboardingStateService.get_or_init()` 第一次读取时发现没有记录，就写入一行初始状态：库里已经有模型服务商或应用，写 `completed`，视为升级环境（AC-02）；否则写 `pending`。之后的读取只读已存的状态，不再判定。
  - 系统超管登录后，管理端和用户端都调用 `GET /api/v1/onboarding/state`，状态为 `pending` 时跳转到管理端 `/onboarding`（AC-01）。
- **被否**：
  - 在用户表上记录首次登录。升级环境里的超管同样是「新字段的第一次」，会被误判为首次登录。
  - 在迁移里按数据写初值（2026-12-09 实现 T003 时改掉）。违反 `alembic/AGENTS.md` §5「迁移只做 DDL」，读数据出错会卡住升级；改到首次读取后，判定出错只影响是否弹引导。
- **已知边界**：老环境如果一个模型都没配过，升级后也会进入引导。这种情况本来就该配置，可以接受。

### 决策 11：冒烟的身份和清理
- **身份**：
  - 冒烟以 `selfcheck_bot` 调用 service 层。
  - 必须走开放平台身份的链路（已发布工作流、托管应用部署、开放 API），为本次运行签发一把服务账号 Key，运行结束后吊销。服务账号只能软删，名称带运行编号。
- **清理**：
  - 每个冒烟检查项都声明自己的清理函数。运行结束时按创建的逆序执行。
  - 删不掉的数据写进报告的「保留数据」部分（AC-29）。

---

## 4. 系统现状（接手必读）

> 尚未实现。下面是目标结构。

### 4.1 数据流
1. 管理员在页面勾选检查范围后，调用 `POST /api/v1/selfcheck/runs`。服务端加 Redis 锁，建 `selfcheck_run` 行，投递 Celery 任务 `selfcheck.execute(run_id)`。
2. worker 端的 `RunExecutor` 执行一次运行：
   1. 清理以往运行遗留的数据（AC-28）。
   2. 启用自检账号。
   3. 按依赖拓扑执行检查项：探针并发执行，最多 8 个；接口冒烟串行执行；界面冒烟放在最后，同一时间只开一个浏览器。每项结果写入 `selfcheck_result`。
   4. 逆序执行各项的清理。
   5. 停用自检账号。
   6. 汇总结果，给发起人发站内信（`MessageService.send_message`）。
3. 前端每 3 秒轮询 `GET /api/v1/selfcheck/runs/{id}`，同时执行浏览器检查，结果 POST 到 `/api/v1/selfcheck/runs/{id}/browser-results`。
4. 报告通过 `GET /api/v1/selfcheck/runs/{id}/report` 读取。历史报告只保留最近 20 份，新运行创建时删除更早的。

### 4.2 对外数据结构

| 结构 | 说明 | 消费方 |
|---|---|---|
| `selfcheck_run` | id、run_no、scope（必备开关和可选组列表）、status（running/succeeded/failed/cancelled/interrupted）、started_by、heartbeat_at、summary | 前端进度页、报告页 |
| `selfcheck_result` | run_id、item_id、layer（probe/api/ui/browser）、status（pass/fail/ops/skip/disabled/unchecked/not_run）、duration_ms、reason、failed_step、screenshot_key（MinIO）、node、retained（保留的数据） | 报告 |
| `onboarding_state` | status（pending/skipped/completed）、current_step、updated_by | 管理端、用户端登录后跳转 |
| 检查项注册信息 | id、tier、level、group、needs、cases、fix_hint、ops_key | 报告、清单校验测试 |

### 4.3 模块职责

| 模块 | 职责 | 不做什么 |
|---|---|---|
| `bisheng/onboarding/` | 引导状态、按键合并的系统配置写入接口 | 不执行检查 |
| `bisheng/selfcheck/api/` | 运行、报告、浏览器结果接口，只对全局超管开放 | 不直接操作 ORM |
| `bisheng/selfcheck/domain/checks/<领域>.py` | 每个领域一个文件，内含检查函数、清理函数和管理员能看懂的名称 | 不修改非 `selfcheck_` 前缀的数据 |
| `bisheng/selfcheck/domain/services/run_executor.py` | 依赖拓扑、并发、超时、清理、心跳 | 不包含具体检查逻辑 |
| `bisheng/selfcheck/ui_checks/` | QA 维护的界面冒烟用例，只通过 `ctx` 拿账号和地址（决策 12） | 不自己建账号，不写死地址 |
| `bisheng/worker/selfcheck.py` | Celery 任务入口和 `selfcheck_probe` 广播命令 | — |
| platform `pages/Onboarding/` | 七步引导，嵌入复用组件 | 不复制现有表单 |
| platform `pages/SystemCheck/` | 选择范围、进度、报告、浏览器检查 | — |
| client 登录后跳转 | 全局超管且引导状态为 pending 时，跳到管理端引导 | — |

---

## 5. 已知坑 / 反直觉事实

| # | 事实 | 不知道会怎样 | 处理 |
|---|---|---|---|
| 1 | `verify_model_status` 会改写 `llm_model.status` | 自检把客户模型标成离线 | 自检用 `LLMService._invoke_model_probe`（`llm/domain/services/llm.py:882`）。引导里测试可以更新状态，因为那是真实配置 |
| 2 | 新增服务商会自动回填空着的默认模型槽位（`add_llm_server_hook`） | 自检临时加服务商，删掉后客户槽位指向失效模型 | 自检不测新增服务商（决策记录 2026-12-09） |
| 3 | 保存工作台配置时，子租户继承的配置会变成自有配置（`_aupsert_tenant_config`） | 自检写回配置会改变子租户的继承关系 | 自检不写配置，MDL-021 只读 |
| 4 | 密码错误次数达到上限会把账号 `delete` 置 1，等于停用 | 测连续输错会停用真实账号 | 只读取配置，不实测 |
| 5 | 登录名和 ES 索引名都不能以下划线开头 | `__selfcheck__` 前缀会创建失败 | 统一用 `selfcheck_` |
| 6 | 用户、审批、站内信、分享链接、服务账号都删不掉 | 承诺「跑完删干净」做不到 | 停用加报告列出（AC-29） |
| 7 | 代码里没有 Celery inspect 的调用，beat 也没有心跳 | 探针无从判断 worker 和 beat 是否存活 | 决策 4、决策 5 |
| 8 | `loader_provider` 默认是 `etl4lm`，但 url 为空时回退到 `LocalPdfLoader`（`knowledge/rag/base_file_pipeline.py:270`），即「内置解析」，不支持 OCR | 误以为默认配置必须部署 ETL4LM | 引导中「内置解析」写的就是 url 为空 |
| 9 | 开放 API 发起的对话不计积分（`_open_api_unbilled`） | 用开放 API 对话验证积分扣减永远失败 | 积分用自检账号走工作台对话 |
| 10 | OIDC issuer 的取值顺序是 `dsh.platform_public_url` → `open_api.public_base_url` → 请求头，不读 `platform_auth.public_origin` | 探针检查了错的配置 | IAM-030 按前两项检查 |
| 11 | `ModelConfig.tsx` 已有 599 行 | 直接加嵌入模式会超过 600 行上限，CI 不通过 | 先拆分（决策 8） |
| 12 | `/settings/save` 存的是 YAML 原文 | 用 PyYAML 合并会丢失全部注释 | 决策 9 |
| 13 | 后端在 WAF 之内，进程内请求自己的地址走的是容器网络 | 网络入口检查永远通过，结果失真 | 决策 6 |
| 15 | 后端镜像已内置 Playwright 和 Chromium，但服务器访问对外地址可能要绕回外网，或被防火墙拦截 | 界面冒烟全部超时，误报「平台打不开」 | 先探测对外地址，访问不通就退回内部地址，并在报告中注明（决策 12） |
| 14 | 预置工具按租户各存一份，分类是 18 个，不是清单写的 19 个 | 探针误报缺失 | APP-002 按租户逐个比对 |

---

## 6. 对外契约与依赖

### 6.1 提供给别人的

| 契约 | 形式 | 谁在用 |
|---|---|---|
| `GET /api/v1/onboarding/state`、`PUT /api/v1/onboarding/state` | HTTP | 管理端、用户端 |
| `PATCH /api/v1/onboarding/settings` | HTTP，白名单键合并 | 引导 |
| `POST/GET /api/v1/selfcheck/runs`、`/runs/{id}`、`/runs/{id}/report`、`/runs/{id}/cancel`、`/runs/{id}/browser-results`、`WS /api/v1/selfcheck/ws-ping` | HTTP / WS | 自检页 |
| 检查项编号 | 与 `docs/deploy-checklist/` 一致 | QA 的 CI 脚本、验收清单 |
| 界面冒烟 `ctx` 约定（决策 12） | Python 函数签名 | QA 的界面脚本（产品内和 CI 共用） |
| 前端 `data-testid` | DOM 属性 | 界面冒烟脚本；删改需同步 QA |
| 错误码 282xx | 28201 已有运行在进行、28202 不是全局超管、28203 存在同名非系统用户 `selfcheck_bot`、28204 运行不存在、28205 引导设置键不在白名单 | 前端 |

### 6.2 依赖别人的

| 依赖 | 风险 |
|---|---|
| 各模块的 service 函数（模型、知识空间、工作流、助手、深度研究、开放 API） | 签名变了，对应冒烟就会失败。由清单校验测试和每项的单元测试兜底 |
| `add_llm_server_hook` 的自动回填 | 行为改了，引导第 3 步会出现空槽位 |
| 现有配置组件（决策 8） | 组件改版要保持可嵌入 |
| `ruamel.yaml`（决策 9） | 新的后端依赖，arm64 镜像构建要确认能安装 |
| linsight 心跳 key `linsight:node:heartbeat:*` | key 改名，探针就会误报 |

---

## 7. 测试与可观测

- **单元测试**：
  - 每个检查项一个用例，覆盖通过、失败、跳过三条路径，用 fake service。
  - 清单双向校验（决策 2）。
  - `RunExecutor` 的依赖跳过、超时、取消、中断恢复。
- **集成测试**：在全新部署的测试环境（116 是升级环境，需另起一套）跑一次必备检查，报告和人工验收结果逐项对照。
- **前端测试**：
  - 引导的步骤门槛（AC-09 至 AC-12）。
  - 选择范围合计（AC-16）。
  - 浏览器检查结果回传。
  - 单租户下不出现「租户」字样。
- **可观测**：
  - 每次运行打一条审计日志，事件类型为「系统自检」。
  - worker 日志统一加 `[selfcheck run=<id>]` 前缀。

---

## 8. 后续改进 / 不打算做的事

- 定时自检：下一期再做。届时决策 3 的锁和心跳可以直接复用。
- 子租户自检：先等系统超管版在现场用一轮。
- 检查项名称要从技术描述改写成管理员能看懂的说法。这是一项工作量，在 tasks 里单列。

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-09 | 初稿 | spec 确认后进入设计 |
