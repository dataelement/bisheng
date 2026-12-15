# Design: 新手配置引导与系统自检

> 本文是现状快照：只写为什么这么实现、运行时不直观的事实、对外契约。做什么见 [spec.md](./spec.md)。升级和运维注意事项见 [upgrade.md](./upgrade.md)。代码路径相对 `src/backend/bisheng/`，前端路径另行写全。

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md) · [upgrade.md](./upgrade.md) · 交互原型 https://claude.ai/artifact/YXDggDBY3FwkqWxtGiX7b9
**版本**: v3.2.0-beta1
**最后更新**: 2026-12-10（`/sdd-code-review` 第 1 轮修复后回写）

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
  - C2 双库：新表要同时兼容 MySQL 和 DM8，JSON 字段用 `JsonType`。
  - C3 租户：自检和引导只在根租户上下文中运行。
  - C4 权限：入口只认全局超管 `UserPayload.is_global_super`。
  - C5 错误码：新增模块号 282。
  - C8：进度和锁不放本地文件，用 DB 加 Redis。
- **路由名不能含 `config`**（`src/backend/AGENTS.md`）：客户的 WAF 会拦截路径里带 config 的请求。新接口统一用 `onboarding`、`selfcheck`、`settings`。
- **多节点**：任何检查都不能假设本机是唯一节点。按节点检查的项走 Celery 广播。
- **运行时长**：必备检查 160 项，其中 155 项在产品内运行。页面预计约 38 分钟，119 全新部署实测 11.5 至 19 分钟，必须在后台运行（估时算法见决策 3）。
- **只碰自己的数据**：版本契约 INV-1 规定，自检只能写名称以 `selfcheck_` 开头的数据和自检账号自己的数据，不改全局配置。引导会写配置，但引导是系统超管自己在操作，不受 INV-1 约束。管理员才能做的检查步骤以发起人身份执行（决策 11），产生的数据仍然带 `selfcheck_` 前缀。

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
- **三层和另外两类条目**：清单 `tier` 字段共五个值。前三个由后端执行，后两个不在后端执行。

| tier | 结果表 `layer` | 执行方 | 执行方式 | 清单条数（全部 / 必备） |
|---|---|---|---|---|
| `probe` 探针 | `probe` | worker | 只读检查配置和连通性，最多 8 个并发 | 122 / 60 |
| `smoke` 接口冒烟 | `api` | worker | 以自检账号调用 service 层，串行 | 88 / 77 |
| `ui` 界面冒烟 | `ui` | worker | Playwright 打开页面，排在最后，同一时间一个浏览器 | 13 / 13 |
| `browser` 浏览器检查 | `browser` | 管理员浏览器 | 进度页执行后回传（决策 6） | 5 / 5 |
| `ops` 人工核对 | — | 运维 | 产品内不运行，报告列入「需要人工核对」 | 17 / 5 |

- **首批 13 个界面冒烟**：按业务领域编号，与 E2E 编号一一对应。脚本在 `selfcheck/ui_checks/round1_*.py`。

| 编号 | 名称 | E2E | 脚本 |
|---|---|---|---|
| IAM-034 | 管理后台各菜单和页签能打开 | E2E-001 | `round1_admin_console.py` |
| IAM-035 | 能在组织页新建部门 | E2E-008 | `round1_org_department.py` |
| IAM-036 | 空间加入申请能在页面送达审批人 | E2E-040 | `round1_space_join.py` |
| MDL-032 | 模型管理页显示模型可用 | E2E-003 | `round1_model_status.py` |
| MDL-033 | 系统模型设置页能正常显示 | E2E-004 | `round1_system_models.py` |
| INF-045 | 代码执行设置页能连上沙箱 | E2E-006 | `round1_code_sandbox.py` |
| KB-027 | 知识空间页能上传并预览文件 | E2E-022 | `round1_space_upload.py` |
| KB-028 | 知识空间问答能打开引用来源 | E2E-023 | `round1_space_qa.py` |
| APP-035 | 助手能在搭建页创建、调试并上线 | E2E-062 | `round1_assistant_build.py` |
| APP-036 | 工作流能在画布上搭建并上线 | E2E-065 | `round1_workflow_build.py` |
| WS-035 | 工作台对话能收发和管理会话 | E2E-021 | `round1_daily_chat.py` |
| WS-036 | 深度研究页能完成任务并下载报告 | E2E-051 | `round1_deep_research.py` |
| WS-037 | 应用广场能打开助手和工作流对话 | E2E-073 | `round1_app_square.py` |

- **何时重新考虑**：如果界面冒烟在现场误报率高，就缩减用例；如果稳定，可以逐步把更多用例纳入。

### 决策 12：界面冒烟脚本的约定
- **脚本形态**：
  - QA 用 Playwright Python 同步 API 编写。
  - 每个用例是一个函数 `case(ui: UiContext)`。`UiContext`（`selfcheck/ui_checks/ctx.py`）提供基础地址、两种登录态的页面、临时数据前缀、清理注册函数和步骤命名 `ui.step(name)`。
  - `ui.page` 以 `selfcheck_bot` 登录。`ui.admin_page` 以发起这次自检的系统超管登录，用于自检账号没有权限的步骤（决策 11）。两种登录态都由平台会话服务直接签发，不输入密码。
  - 脚本放在 `selfcheck/ui_checks/`，由 QA 负责维护。
  - CI 用 pytest 包装层 `test/selfcheck/test_ui_cases_ci.py` 调用同一批函数。
- **定位元素**：只用 `data-testid`，不按页面文字、Logo 或菜单名定位（AC-45）。用到的标识登记在 `src/frontend/selfcheck-testids.json`，lint 检查这些标识仍然存在。
- **执行**：
  - 在 Celery 任务内串行执行，同一时间只开一个浏览器。进程内另有一把锁（`_BROWSER`），上一个超时用例的浏览器还没关时，下一个用例等待，最多 300 秒。
  - 每个用例都有超时限制。
  - 失败时截图，截图前把输入框中的密码和 Key 打码（AC-43）。打码失败就不截图。截图存 MinIO 临时桶 `selfcheck_<run_no>/ui/` 下。
  - **超时原因带页面提示**：元素等待超时时，原因里追加页面最近一条警告或错误提示（`[data-bisheng-notice] [role=alert]` 的文字）。多数「元素没出现」是因为页面弹了错误提示，只写超时看不出原因。
  - **同账号单点登录时跳过**：平台设置为同一账号只能在一处登录时，签发管理员会话会把发起人当前的登录踢掉。这时用到 `ui.admin_page` 的用例标为「跳过」并写明原因。
- **访问地址**：优先使用对外访问地址。服务器访问不到时，退回到内部的前端服务地址，并在「复制给运维」中注明（AC-44）。这一段只代表服务器所在的网络，用户实际所在网络的入口仍由浏览器检查负责（决策 6）。
- **与编号的关系**：每个界面用例标注它对应的 E2E 用例编号，报告按 E2E 编号汇总。
- **对管理员不可见**：分层（`layer` 字段）只给研发和 QA 用，前端不展示，界面只按必备、可选和功能分组呈现（AC-46）。

### 决策 2：检查项清单进仓库，注册表与清单互相校验
- **选定**：
  - 清单放在 `docs/deploy-checklist/v3.2.0/checks.json`（245 项，12 个可选组）和 `e2e.json`。维护方式见 `docs/deploy-checklist/README.md`。
  - 后端镜像只从 `src/backend/` 构建，看不到 `docs/`。所以后端读的是副本 `selfcheck/checks.json`，`test/selfcheck/test_runs_api.py` 在两份内容不一致时失败。
  - 后端每个检查项用装饰器注册，例如 `@check("KB-025", "smoke", needs=(...), timeout=30)`（`selfcheck/domain/registry.py`）。级别、分组、名称、修复建议、`est_seconds` 以清单为准。
  - 单元测试 `test_registry_matches_checklist.py` 做双向校验：注册的每个编号都必须在清单里；清单中每个必备、可在产品内运行的条目都必须有注册的检查。
- **检查项名称只做中文**：名称取清单的 `title` 字段，例如「代码执行沙箱能连上」，不进三语文案（用户 2026-12-10 确认）。技术描述留在 `feature` 字段给 QA 用。页面其他文案仍是三语。
- **被否**：
  - 只在代码里维护检查项：QA 看不到。
  - 只在清单里维护：清单和代码会脱节，没有护栏。
- **何时重新考虑**：如果清单改由 QA 平台维护，届时改为从那里导出。如果有外文客户要用自检，再给 `title` 和 `fix_hint` 做翻译。

### 决策 13：可选检查组的开启状态由系统检测
- **选定**：每个可选组注册一个只读的检测函数，返回「已开启」「未开启」「需要你判断」和一句依据。分组定义在清单的 `groups` 里，检测函数在 `selfcheck/domain/groups.py`。

| 分组 | 检测依据 |
|---|---|
| 商业版 | `BISHENG_PRO` |
| 多租户 | 多租户开关。单租户部署时前端不展示本组（`SystemCheck/shared.tsx` 的 `visibleGroups`） |
| 部署方式 | 数据库类型、Celery 节点数、OCR 队列配置、统计 ES 配置 |
| 对外接入 | 个人令牌开关、OAuth2 客户端、应用工场开关、组织同步源 |
| 网络入口 | 浏览器访问自检页时的协议和域名（`GET /selfcheck/groups` 读请求的 Origin 或 Referer） |
| 外网与外部服务 | 联网搜索、图像生成、MCP 服务是否已配置。网页链接导入 KB-023 也在本组（决策 15） |
| 频道订阅 | 订阅服务地址是否已填写 |
| 额外部署的组件 | 微调服务、OnlyOffice 地址是否已配置 |
| 可选模型 | 对应默认模型槽位是否有值 |
| 默认关闭的开关 | 各开关当前值 |
| 积分与额度 | 积分、存储额度是否开启 |
| 桌面客户端 | 无可靠依据，返回「需要你判断」 |

- **被否**：让管理员按组名自行判断。组名本身说明不了包含什么，管理员不知道要不要勾。
- **原「其他可选功能」组拆散**：部署形态类并入「部署方式」，模型类并入「可选模型」，组织同步并入「对外接入」，桌面知识检索并入「桌面客户端」，邀请码和公平调度并入「默认关闭的开关」，积分和配额单独成组。应用表单变量（MDL-031）、用户端应用对话（WS-033）、分享链接（WS-034）改为必备：它们覆盖的 E2E-073、E2E-074 本来就是必备用例（用户 2026-12-09 确认）。
- **必备检查固定勾选**：选择范围页上必备检查不能取消，`POST /selfcheck/runs` 只接收可选组列表。

### 决策 3：后台运行放在 Celery 默认队列，一次运行就是一个长任务
- **备选**：
  - A. 在 backend 进程内用 asyncio 后台运行。
  - B. 作为 Celery 任务投到 `celery` 队列。
  - C. 新建专用队列。
- **选定**：B。任务名 `bisheng.worker.selfcheck.execute_selfcheck_run`，`worker/config.py` 把 `bisheng.worker.selfcheck.*` 路由到 `celery` 队列。
- **原因**：
  - A 在多节点下不知道任务落在哪个节点，进程重启后任务直接丢失。
  - `celery` 队列由 `min_worker` 或 `default` worker 消费，线程池并发是 100（`docker/bisheng/entrypoint.sh:34/39`），长任务只占其中一个线程。
  - C 要改 entrypoint 和 Helm，所有部署形态都得跟着动。
- **相关机制**：
  - 用 Redis 锁 `selfcheck:start:lock`（30 秒）加「是否已有 running 行」保证同时只有一次运行（AC-19）。
  - 运行行每 30 秒写一次心跳。启动新运行、读运行列表时，心跳超过 5 分钟的运行被标为「中断」；它留下的数据由下次运行开始时的清理删除（决策 11）。这里不依赖 Celery 的 acks_late。
- **估时**：每项的 `est_seconds` 取 119 全新部署两轮实测时间加 50%；没有实测数据的项，按同一 tier 实测与原估值之比的中位数缩放。合计时探针按 8 个并发折算（探针秒数之和除以 8），其余项串行相加（`run_service._est_seconds`）。页面按分钟向上取整。原先按单项串行相加估出 114 分钟，实测只有 16 至 19 分钟，所以改为按实测校准。
- **何时重新考虑**：如果 `celery` 队列出现排队拥塞，改用专用队列。如果现场实测普遍明显长于或短于估时，重新校准 `est_seconds`。

### 决策 4：需要按节点检查的项走 Celery 广播
- **选定**：注册一个自定义 remote control 命令 `selfcheck_probe(item_id)`（`worker/selfcheck.py`），先用 `control.ping` 找到所有节点，再 `control.broadcast(..., destination=节点列表, limit=节点数)` 收集结果。任一节点失败，整项失败并带节点名。`/app/data` 可写和共享、Redis、外部地址可达、LibreOffice、ffmpeg 走这条路。
- **被否**：投递普通任务。普通任务只会落到某一个节点上，看不到其他节点。
- **已知缺口**：linsight worker 不是 Celery 进程，广播覆盖不到。它的存活靠 Redis 心跳 `linsight:node:heartbeat:*` 判断，镜像内工具靠深度研究冒烟间接验证。

### 决策 5：给 beat 加心跳，不靠数任务次数推断
- **备选**：
  - A. 每 20 秒采样两次 `inspect().stats()` 里 `dsh.dispatch_usage` 的计数，看增量。
  - B. 新增一个 beat 定时任务，每 30 秒写一次 Redis key `beat:heartbeat`，值是时间戳加 hostname。
- **选定**：B。beat 条目 `selfcheck-beat-heartbeat`，任务 `bisheng.worker.selfcheck.write_beat_heartbeat`。
- **主机名取 beat 自己的**：心跳任务由任意一个 worker 节点消费，所以消费方不能用自己的主机名。beat 加载 `worker/config.py` 时，把自己的 `socket.gethostname()` 写进这个条目的 `kwargs`（`worker/config.py:30-38`）。worker 执行任务时只记录参数里的主机名（`worker/selfcheck.py:46-62`）。
- **判定**（`read_beat_heartbeat`）：
  - INF-012：90 秒内没有新写入，判定 beat 不在运行。心跳里没有主机名时（升级前排进队列的消息），判为通过，但不写主机名。
  - INF-022：另一个主机名在 90 秒内也写过，判定「beat 不止一个」。
- **原因**：A 依赖线程池下 stats 计数的语义，而且 worker 繁忙时判定会抖动。B 改动小、判定准。
- **修复记录**：原实现记录的是消费 worker 的主机名。多节点部署下，两个 worker 轮流消费，INF-022 会误报两个 beat（`/sdd-code-review` 第 1 轮，8bf6cb1bee）。

### 决策 6：浏览器参与网络入口检查
- **选定**：进度页打开时，前端（`src/frontend/platform/src/pages/SystemCheck/browserChecks.ts`）做四类请求，把结果 POST 回后端：
  1. 下载后端为本次运行上传的签名对象链接（WS-005）。
  2. 请求一个用户端页面（INF-042）。
  3. 建立 WebSocket 连接 `/selfcheck/ws-ping`，`/api/` 和 `/workspace/api/` 两种前缀各一次（INF-043、WS-002）。
  4. 请求一个路径中含 config 的已冻结旧接口 `GET /api/v1/web/config`（INF-028）。
- **原因**：后端位于入口 nginx 和 WAF 之内，看不到用户实际经过的网络路径（用户 12-09 拍板）。第 4 项故意请求含 config 的旧接口：这些接口在 `test_route_path_naming.py` 里冻结、仍在使用，客户 WAF 一旦拦截，登录页 Logo 和工作台配置都会失败。
- **何时重新考虑**：如果含 config 的旧接口全部改名，第 4 项随之删除。
- **离开页面怎么办**（AC-23、AC-47）：浏览器检查在进度页打开后立即执行，几秒就能完成。运行中重新打开进度页，前端发现缺少结果就补做。`RunExecutor` 在服务器端检查全部结束后汇总报告，届时仍没有回传结果的浏览器检查项写成 `unchecked`，不再等待。运行结束后回传的结果会被拒绝，以免改动已经生成的报告。
- **登录入口也在浏览器请求里看**：`POST /selfcheck/runs` 记下管理员请求的 Origin、后端推算的对外地址和是否放行，存进运行范围的 `entry`。INF-034（域名或 HTTPS 访问能登录）和 INF-038（Cookie 设置）在 worker 上读它判定，因为 worker 看不到管理员的请求。

### 决策 7：自检账号固定为 `selfcheck_bot`，用停用代替删除
- **选定**（`selfcheck/domain/services/bot_account.py`）：
  - 第一次运行开始时创建账号，密码随机生成，只存哈希。账号加入根租户，只有默认角色。
  - 用户表新增标记列 `system_purpose='selfcheck'`，用来区分「自检创建的账号」和「真实存在的同名用户」（AC-26）。同名用户的 `system_purpose` 不是 `selfcheck` 时返回 28203，所有冒烟标为跳过，那个用户不被读写。
  - 每次运行开始时启用账号并清除密码错误计数，结束时停用（`delete=1`），失败和取消时同样停用。停用走 `ainvalidate_jwt_after_account_disabled`，账号的 `token_version` 每次加 1。
  - 检查需要额外角色时用 `BotAccount.grant_roles` 授予，运行结束或下次运行开始时收回。
- **原因**：产品没有硬删用户的能力（`department_service.py:3037` 只做软删）。登录名正则 `[A-Za-z0-9][A-Za-z0-9._@-]{0,63}`（`user/domain/rules/identity.py:42`）不允许以下划线开头。
- **未实现**：原设计里的「部门管理员」是 OpenFGA 关系，不是角色，没有做授予与收回。需要管理员权限的步骤改为以发起人身份执行（决策 11）。
- **被否**：
  - 每次运行新建一个临时账号：账号会越积越多。
  - 只靠用户名识别：可能误用真实用户。

### 决策 8：引导复用现有配置组件，不另写一套表单
- **选定**（`src/frontend/platform/src/pages/Onboarding/`）：

| 引导步骤 | 复用 |
|---|---|
| 1 环境检查 | 只读接口 `env-checks`（决策 14） |
| 2 添加模型服务商 | `ModelPage/manage/ModelConfig.tsx` 的嵌入版，含 `ModelDiscovery`、`CustomForm`、`ModelItem` |
| 3 确认默认模型 | 「默认模型」页签：`SystemModelConfig.tsx` 的五个页签；「工作台」页签：`BuildPage/bench/DailyChatConfig` |
| 4 文件解析 | 按键合并写系统配置（决策 9），保存后调 `parse-test` |
| 5 代码执行 | `BuildPage/tools/builtInTool/CodeExecutor.tsx`、`SandboxEndpointFields` |
| 6 登录与安全 | 按键合并写系统配置 |
| 7 可选能力 | 联网搜索 `WebSearchFrom.tsx`、图像生成 `ImageGeneration.tsx`；OnlyOffice 和情报订阅按键合并写入，保存后调 `capability-checks`；敏感词只跳转「构建 → 工作台」（商业版） |

- **原因**：
  - 保存逻辑、校验和自动获取模型列表都在这些组件里，重写一遍会和原来的行为出现差异（用户 12-09 要求）。
  - 新增服务商时，`add_llm_server_hook` 会自动回填空着的默认模型槽位，引导第 3 步就依赖这个行为。
- **第 3 步有「工作台」页签**：全新安装时工作台日常对话配置一直是内置默认值（`is_fallback=True`），必备项 MDL-013 必然失败，而原来的引导里没有地方保存它。第 3 步因此加了「工作台」页签，嵌入工作台页的同一个表单（T029 拍板，2026-12-10）。第一次保存会出现工作台页原有的覆盖提示。
- **嵌入时隐藏可选字段**：`ModelConfig` 的嵌入版不渲染「服务设置」（单日调用次数上限），保存时该字段取默认值不限制（AC-09）。
- **代价**：这些组件原来是整页形态，需要抽出可嵌入的版本。`ModelConfig.tsx` 原有 599 行，已先拆分再加嵌入模式。

### 决策 9：引导写系统配置用「按键合并」接口，并保留注释
- **背景**：
  - 文件解析、密码策略、验证码、OnlyOffice、情报订阅都存放在系统配置 YAML（`initdb_config`）里。
  - 现有保存接口 `POST /api/v1/settings/save` 接收整份 YAML 文本，原样存储。
- **备选**：
  - A. 前端读出整份 YAML，改动后整份回写：管理员的手改内容会和并发修改互相覆盖。
  - B. 后端提供按键合并的接口，用 PyYAML 读出再写回：默认配置里大量中文注释是给管理员看的说明，PyYAML 写回会把它们全部丢掉。
  - C. 后端按键合并，用 ruamel.yaml 解析，保留注释和键的顺序。
- **选定**：C（用户 2026-12-09 同意引入）。新增后端依赖 `ruamel.yaml>=0.18,<0.19`，`uv.lock` 锁定 0.18.17。实现在 `onboarding/domain/services/settings_merge.py`。
- **只替换改动的那一段文本**：ruamel 往返写回整份文本会改动未修改的行（`True` 变 `true`、折行合并）。所以实现用 ruamel 定位每个标量在原文中的起止位置，只替换这一段；键在原文中不存在时才退回往返写回。写入后清 Redis 缓存，审计事件与 `/settings/save` 相同。
- **白名单**：19 个点分叶子键，覆盖引导第 4、6、7 步（文件解析 10 个、登录与安全 5 个、OnlyOffice 2 个、情报订阅 2 个，其中 4 个是密钥）。值只接受字符串、整数、布尔和空值，不接受浮点。白名单外的键返回 28205。`GET /onboarding/settings` 只返回非密钥键的值。
- **待确认**：arm64 镜像构建里 `ruamel.yaml.clib` 能否装上尚未实测（clib 0.2.15 有 linux aarch64 wheel）。

### 决策 10：首次读取引导状态时判定是否为新环境，不按登录次数判断
- **选定**：
  - 迁移只建 `onboarding_state` 表，不写数据。`OnboardingStateService.get_or_init()`（`onboarding/domain/services/onboarding_state_service.py`）第一次读取时发现没有记录，就在跨租户视角下查 `llm_server`、`flow`、`assistant` 三张表：任一张有数据，写 `completed`，视为升级环境（AC-02）；都为空，写 `pending`。之后的读取只读已存的状态，不再判定。表上没有唯一键，两个进程同时首读时各插一行，插入后重读 id 最小的一行，不是自己的就删掉自己的。
  - 系统超管登录后，管理端和用户端都调用 `GET /api/v1/onboarding/state`，状态为 `pending` 时跳转到管理端 `/onboarding`（AC-01）。
- **被否**：
  - 在用户表上记录首次登录。升级环境里的超管同样是「新字段的第一次」，会被误判为首次登录。
  - 在迁移里按数据写初值（2026-12-09 实现 T003 时改掉）。违反 `alembic/AGENTS.md` §5「迁移只做 DDL」，读数据出错会卡住升级；改到首次读取后，判定出错只影响是否弹引导。
- **已知边界**：老环境如果一个模型和应用都没有，升级后也会进入引导。这种情况本来就该配置，可以接受。

### 决策 11：冒烟的身份和清理
- **身份**：
  - 普通用户能做的冒烟以 `selfcheck_bot` 调用 service 层。
  - 管理员才能做的步骤（账号与组织、开放能力、部分应用和界面步骤）以发起这次自检的系统超管身份执行（用户 2026-12-10 确认）。这些步骤的审计日志记在发起人名下。
  - 冒烟步骤用 `ctx.bot`，它是 `BotAccount.acquire()` 在运行开始时返回的自检账号身份。其他地方只通过 `selfcheck/domain/services/bot_account.py` 的三个函数取身份，不自己拼 `UserPayload`：

| 函数 | 返回 | 用在哪里 |
|---|---|---|
| `starter_identity(run_id)` | 发起这次运行的系统超管 | 各领域 `common.py` 的管理员步骤、界面冒烟的 `ui.admin_page` |
| `bot_identity(allow_disabled=False)` | 自检账号；账号不存在时为 None；账号停用时为 None，或在 `allow_disabled=True` 时返回不带角色的身份 | 遗留清理。遗留清理在运行开始、账号启用前执行，所以 `checks/app/common.py`、`checks/ws/__init__.py` 用 `allow_disabled=True` |
| `bot_user_id()` | 自检账号的 user_id，不论是否停用 | 只要 user_id、不要登录身份的地方，例如清理部门、按归属人区分应用（`checks/iam/smokes.py`、`ui_checks/_common.py`） |

  - `acquire()`、`starter_identity()` 和启用状态下的 `bot_identity()` 都经过 `web_identity(user_id)`。它从用户行读当前的 `token_version`，并附上与浏览器登录相同的 `_runtime_credential_reference`（`kind=web_session`）。知识空间删除和文件处理作业在排队执行时会校验这个引用，没有引用或 `token_version` 不一致就拒绝（`knowledge/application/processing_identity.py`，`processing_web_origin_invalid`）。所以每次需要身份时现读，不缓存运行开始时的身份：`release()` 停用账号会让 `token_version` 加 1。
  - 用户已删除或停用时，`web_identity` 抛出 10620，和登录时的行为一致。所以发起人在运行中被停用后，管理员步骤判为失败，不会继续以停用账号执行。
  - `release()` 按 `system_purpose` 找自检账号，不按登录名找。运行中如果有人新建了同名真实用户，自检账号仍会被停用，真实用户不受影响。
  - 开放平台身份的链路（开放 API）由 OPN-016 为本次运行签发一把服务账号 Key（`BotAccount.issue_service_key`），有效期 1 天兜底，运行结束时吊销。服务账号只能软删，名称带运行编号。
- **清理**：
  - 每个冒烟检查在创建数据时登记清理函数。运行结束时按创建的逆序执行（`Cleanup.run`）。
  - 每个领域另外登记一个遗留清理函数。运行开始时执行，删除以往运行遗留的 `selfcheck_` 数据，跳过仍在运行的那次（`Cleanup.sweep_stale`，AC-28）。
  - 知识库检查在建数据前还会先清一次自己的遗留，限时 15 秒（`checks/kb/_support.py` 的 `SWEEP_BUDGET`）。删一个知识空间可能超过 10 秒，不限时会耗尽检查自身的超时并连带跳过后续项。超出的部分由运行结束时的清理删除。
  - 清理函数返回一句原因表示数据按设计保留，例如「服务账号只能软删除, Key 已吊销」。这些原因和清理失败一起写进报告的「保留数据」部分（AC-29）。完整清单见 upgrade.md 第 6 节。

### 决策 14：引导内的检查复用检查项，只读且不建运行记录
- **选定**：引导第 1、4、7 步需要即时检查，新增三个只读接口，不建 `selfcheck_run` 行、不启用自检账号、不写数据。

| 接口 | 引导步骤 | 执行内容 |
|---|---|---|
| `POST /onboarding/env-checks` | 第 1 步（AC-08） | 必备探针中属于「基础设施与部署」领域或带 `ops_key` 的项，且 `est_seconds` 不超过 20 秒；排除需要运行记录的 OPN-001。8 个并发，单项最多 20 秒 |
| `POST /onboarding/parse-test` | 第 4 步（AC-11） | 用已保存的解析方式解析内置 `selfcheck/assets/sample.pdf`，在加载阶段停止，不建知识库，120 秒超时，返回前 300 字 |
| `POST /onboarding/capability-checks/{office\|information}` | 第 7 步（AC-14） | `office` 执行 INF-036，`information` 执行 WS-006 |

- **原因**：同一个配置在引导和自检里用同一段检查代码判定，结论不会互相矛盾。只读检查用 `RunContext(0, "onboarding", None, _NoCleanup())` 执行（`onboarding/domain/services/env_checks.py`），所以会写数据的检查不能放进来。

### 决策 15：个别检查项的级别和判定
- **OPN-007 返回「需要运维处理」**：免登录链接的执行身份是系统超管时，原来判为失败。出厂默认值就是超管，全新安装必然失败。现在返回 `ops`，原因写明匿名访问者会拿到超管权限、建议改成普通账号（T029 拍板，2026-12-10）。
- **KB-023 网页链接导入改为可选**：不能访问外网的部署必然失败，属于误报。它归入「外网与外部服务」组（用户 2026-12-10 确认）。
- **APP-027 自定义 API 工具、APP-030 托管应用部署改为 `ops`**：产品内没有可供自定义 API 工具调用的测试目标；托管应用部署要构建几分钟镜像。两项都是可选项，改为由运维按修复建议人工核对。
- **MDL-020 复用 WS-011 的结果**：WS-011 已经以自检账号发过一次日常对话，MDL-020 不再重复调用模型。WS-011 失败时 MDL-020 按依赖跳过。

---

## 4. 系统现状（接手必读）

### 4.1 数据流
1. 管理员在页面勾选可选组后，调用 `POST /api/v1/selfcheck/runs`。服务端（`run_service.SelfcheckRunService.start`）：
   1. 加 Redis 锁，把心跳过期的运行标为中断，确认没有正在运行的运行。
   2. 建 `selfcheck_run` 行，范围里存检查项列表、浏览器检查项列表和管理员请求的入口信息。
   3. 删除最近 20 份以外的历史运行。
   4. 写一条 `system_selfcheck` 审计日志。
   5. 带根租户 header 投递 Celery 任务 `execute_selfcheck_run(run_id, report_url)`。
2. worker 端执行一次运行：
   1. 如果范围里有浏览器检查，上传浏览器下载检查用的 MinIO 对象。
   2. `RunExecutor.run` 把心跳过期的运行标为中断，执行各领域的遗留清理。
   3. 启用自检账号（决策 7）。账号不可用时，冒烟和界面项全部跳过。
   4. 按依赖拓扑执行检查项：探针并发执行，最多 8 个；接口冒烟串行执行；界面冒烟放在最后，同一时间只开一个浏览器。每项结果写入 `selfcheck_result`。依赖项失败、跳过或未启用时，后续项继承对应状态。
   5. 逆序执行各项的清理。
   6. 停用自检账号。
   7. 未回传的浏览器检查写成 `unchecked`，汇总写入 `selfcheck_run.summary`。
   8. 给发起人发站内信，内容为各状态数量和报告链接（AC-18）。
3. 前端每 3 秒轮询 `GET /api/v1/selfcheck/runs/{id}`，同时执行浏览器检查，结果 POST 到 `/api/v1/selfcheck/runs/{id}/browser-results`。
4. 报告通过 `GET /api/v1/selfcheck/runs/{id}/report` 读取。报告和站内信中的凭据统一打码（`run_service.mask`，AC-37）。

### 4.2 对外数据结构

| 结构 | 说明 | 消费方 |
|---|---|---|
| `selfcheck_run` | id、run_no（启动日期、字母 `t`、到秒的时间，加 4 位随机十六进制；`t` 用来隔开数字，见坑 28，格式 `RUN_NO_PATTERN`）、scope（groups、items、browser_items、entry、ui_base）、status（running/succeeded/failed/cancelled/interrupted）、started_by、heartbeat_at、summary、finish_time。保留数据列表存在 `summary["retained"]`（`run_executor.py` 的 `_finish`） | 前端进度页、报告页 |
| `selfcheck_result` | run_id、item_id、layer（probe/api/ui/browser）、status（pass/fail/ops/skip/disabled/unchecked/not_run）、duration_ms、reason、failed_step、screenshot_key（MinIO）、node。另有 `retained` 列，建表时加了，代码不读不写 | 报告 |
| `onboarding_state` | 单行：status（pending/skipped/completed）、current_step、updated_by | 管理端、用户端登录后跳转 |
| `user.system_purpose` | 可空，自检账号为 `selfcheck` | 自检账号识别 |
| 检查项清单 | id、title、domain、level、group、tier、needs、cases、est_seconds、ops_key、fix_hint | 报告、清单校验测试、QA |

### 4.3 模块职责

| 模块 | 职责 | 不做什么 |
|---|---|---|
| `onboarding/api/endpoints/onboarding.py` | 引导状态、系统配置读写、引导内只读检查 | 不建自检运行 |
| `onboarding/domain/services/` | `settings_merge`（决策 9）、`env_checks`（决策 14）、`parse_test` | 不写白名单外的配置 |
| `onboarding/domain/services/onboarding_state_service.py` + `onboarding/domain/repositories/onboarding_state_repository.py` | 引导状态首读判定（决策 10）与存取 | endpoint 不直接访问存储 |
| `selfcheck/api/dependencies.py` | `get_global_super`，自检与引导两组接口共用 | — |
| `selfcheck/api/endpoints/runs.py` | 运行、报告、浏览器结果、可选组、WS 探测接口，只对全局超管开放 | 不直接操作 ORM |
| `selfcheck/domain/checks/<领域>/` | 每个领域一个包（inf、iam、mdl、kb、app、ws、opn），内含检查函数、清理函数和遗留清理 | 只修改名字符合运行编号格式（`is_run_name`：`selfcheck_` + 14 位数字 + 4 位十六进制）的数据 |
| `selfcheck/domain/services/run_executor.py` | 依赖拓扑、并发、超时、取消、心跳、汇总 | 不包含具体检查逻辑 |
| `selfcheck/domain/services/run_service.py` | 启动、查询、报告、站内信、估时、历史保留 | 不执行检查 |
| `selfcheck/domain/services/bot_account.py`、`cleanup.py` | 自检账号、身份构造、服务账号 Key、清理注册表 | — |
| `selfcheck/ui_checks/` | QA 维护的界面冒烟用例，只通过 `UiContext` 拿账号和地址（决策 12） | 不自己建账号，不写死地址 |
| `worker/selfcheck.py` | Celery 任务入口、beat 心跳、`selfcheck_probe` 广播命令 | — |
| platform `pages/Onboarding/` | 七步引导，嵌入复用组件 | 不复制现有表单 |
| platform `pages/SystemCheck/` | 选择范围、进度、报告、浏览器检查 | — |
| platform `layout/AdminSetupMenuItems.tsx` | 头像菜单唯一入口「配置与自检」，只对全局超管显示；页面 `/system-check` 用页签分开自检和新手配置（`?tab=setup`），步骤行用 `/onboarding?step=<key>` 直达 | — |
| client 登录后跳转 | 全局超管且引导状态为 pending 时，跳到管理端引导 | — |

---

## 5. 已知坑 / 反直觉事实

| # | 事实 | 不知道会怎样 | 处理 |
|---|---|---|---|
| 1 | `verify_model_status` 会改写 `llm_model.status` | 自检把客户模型标成离线 | 自检用 `LLMService._invoke_model_probe`（`llm/domain/services/llm.py:882`）。引导里测试可以更新状态，因为那是真实配置 |
| 2 | 新增服务商会自动回填空着的默认模型槽位（`add_llm_server_hook`） | 自检临时加服务商，删掉后客户槽位指向失效模型 | 自检不测新增服务商 |
| 3 | 保存工作台配置时，子租户继承的配置会变成自有配置（`_aupsert_tenant_config`） | 自检写回配置会改变子租户的继承关系 | 自检不写配置，MDL-021 只做保存前的校验 |
| 4 | 密码错误次数达到上限会把账号 `delete` 置 1，等于停用 | 测连续输错会停用真实账号 | 只读取配置，不实测；自检账号的会话直接签发，不输入密码 |
| 5 | 登录名和 ES 索引名都不能以下划线开头 | `__selfcheck__` 前缀会创建失败 | 统一用 `selfcheck_` |
| 6 | 用户、审批、站内信、分享链接、服务账号、数据集都删不掉 | 承诺「跑完删干净」做不到 | 停用或失效，并在报告「保留数据」列出（AC-29） |
| 7 | 代码里原来没有 Celery inspect 的调用，beat 也没有心跳 | 探针无从判断 worker 和 beat 是否存活 | 决策 4、决策 5 |
| 8 | `loader_provider` 默认是 `etl4lm`，但 url 为空时回退到 `LocalPdfLoader`（`knowledge/rag/base_file_pipeline.py:270`），即「内置解析」，不支持 OCR | 误以为默认配置必须部署 ETL4LM | 引导中「内置解析」写的就是 url 为空 |
| 9 | 开放 API 发起的对话不计积分（`_open_api_unbilled`） | 用开放 API 对话验证积分扣减永远失败 | 积分用自检账号走工作台对话 |
| 10 | OIDC issuer 的取值顺序是 `dsh.platform_public_url` → `open_api.public_base_url` → 请求头，不读 `platform_auth.public_origin` | 探针检查了错的配置 | IAM-030 按前两项检查 |
| 11 | `/settings/save` 存的是 YAML 原文；ruamel 往返写回也会改动未修改的行 | 用 PyYAML 合并会丢失全部注释；用 ruamel 整份写回会改写 `True` 和折行 | 决策 9，按原文位置替换 |
| 12 | 后端在 WAF 之内，进程内请求自己的地址走的是容器网络 | 网络入口检查永远通过，结果失真 | 决策 6 |
| 13 | 后端镜像已内置 Playwright 和 Chromium，但服务器访问对外地址可能要绕回外网，或被防火墙拦截 | 界面冒烟全部超时，误报「平台打不开」 | 先探测对外地址，访问不通就退回内部地址，并在报告中注明（决策 12） |
| 14 | 预置工具按租户各存一份，分类是 18 个，不是清单写的 19 个 | 探针误报缺失 | APP-002 按租户逐个比对 |
| 15 | 知识空间删除和文件处理作业在排队执行时校验身份的 web 会话引用和 `token_version` | 用 `init_login_user` 直接构造的身份，或运行开始时缓存的身份，被拒为 `processing_web_origin_invalid` | 每次用 `web_identity()` 现读（决策 11） |
| 16 | 删除一个知识空间可能超过 10 秒 | 检查前清遗留耗尽检查自身超时，连带跳过 20 多项（119 run 3） | 检查前清理限时 15 秒（决策 11） |
| 17 | 入口 nginx 缺 `/object/` 代理时，下载请求拿到的是 `index.html` | 文件预览和下载失败，原来只报「大小不一致」 | WS-005 在返回页面时直接指出缺 nginx 路由；部署要求见 upgrade.md 第 7 节 |
| 18 | 没填 `platform_auth.public_origin` 时，对外地址按请求 `Host` 头推算；代理丢掉端口就和浏览器地址不一致 | 登录返回 10660 `csrf_rejected` | IAM-005、INF-034 检查并给出配置键 |
| 19 | Celery 广播不带 `limit` 时总是等满超时 | 一项检查发两次广播就要 20 秒，超过引导第 1 步的单项上限 | 先 ping 拿节点列表，再按节点数设 `limit`（决策 4） |
| 20 | 检查返回的文字可能比列宽长，例如拼接所有节点名的 `node` | MySQL 严格模式下插入报 1406，整次运行中止 | `SelfcheckResultDao.aadd` 按列宽截断 reason、failed_step、screenshot_key、node，末尾加「…」（`selfcheck/domain/models/result.py:43-64`） |
| 21 | 执行器抛异常或运行被取消时，正常路径后面的代码不执行 | 本次运行的临时数据留到下次运行开始才删除 | 清理在 `RunExecutor.run` 的 `finally` 里执行，在停用账号之前；清理出错不覆盖原来的错误（`run_executor.py:189-198`） |
| 22 | 执行运行的 worker 死掉后，运行行一直是 running | 进度页一直显示运行中 | `get_run` 和 `cancel` 先执行心跳过期规则，把它标为中断（`run_service.py:301-303`、`:384-385`） |
| 23 | 用户自己的数据也可能以 `selfcheck_` 开头，例如 `selfcheck_demo` | 遗留清理删掉用户的数据 | 只删名称匹配 `selfcheck_` 加 `RUN_NO_PATTERN`（日期、`t`、时间加 4 位十六进制，也认没有 `t` 的旧格式）的数据（`cleanup.py:42` 的 `is_run_name`） |
| 24 | 引导第 1 步和自检运行可能同时执行 INF-030 | 共用一个 Redis key 时，一方的 `finally` 删掉另一方正在用的地址列表 | 每次调用生成一个随机 key，token 作为广播参数传给 worker（`checks/inf/runtime.py:327-338`） |
| 25 | `onboarding_state` 没有唯一键，两个进程可能同时首读 | 插入两行，两个调用方看到不同的状态 | 插入后重读 id 最小的一行，不是自己的就删掉自己的；不需要迁移（`repositories/onboarding_state_repository.py`，决策 10） |
| 26 | beat 容器重建后主机名改变 | 约 90 秒内旧主机名的心跳仍在窗口内，这时跑 INF-022 会误报「发现多个 beat」 | 已知限制，未处理；升级后等 2 分钟再跑可选组「部署方式」（`worker/selfcheck.py` `read_beat_heartbeat`） |
| 27 | Celery 的 `inspect` 和 `ping` 不带 `limit` 时总是等满超时 | 引导第 1 步固定等约 19 秒：INF-011 等 10 秒、INF-030 的 ping 等 5 秒，INF-013 采样再等 6 秒 | 引导用 `RunContext.quick`：按上次完整广播记下的节点数（Redis `selfcheck:worker_nodes`）设 `limit`，缺队列时退回完整等待；INF-013 队列为空时不采样。完整自检不用 quick，仍能发现新加的节点（`checks/inf/runtime.py` `_inspect`、`worker/selfcheck.py` `broadcast_probe`） |
| 28 | 长期记忆拒收像银行卡号的内容：连续 13 至 19 位数字，且通过卡号校验 | 编号原来以 14 位时间开头，约十分之一的运行会被误判，WS-008 失败，WS-031 跟着跳过（119 run 7） | 编号在日期和时间之间加字母 `t`（`domain/models/run.py` 的 `new_run_no`） |

---

## 6. 对外契约与依赖

### 6.1 提供给别人的

接口都挂在 `/api/v1` 下，只对全局超管开放，其他用户返回 28202。WS 接口对非超管直接以 1008 关闭。

| 方法与路径 | 请求 | 返回 data | 调用方 |
|---|---|---|---|
| `GET /onboarding/state` | — | `{status, current_step}`；首次读取时写初值（决策 10） | 管理端、用户端登录后，引导页 |
| `PUT /onboarding/state` | `{status: pending\|skipped\|completed, current_step?}` | 请求体原样 | 引导页 |
| `GET /onboarding/settings` | — | 白名单中非密钥键的当前值，`{点分键: 值}` | 引导第 4、6、7 步 |
| `PATCH /onboarding/settings` | `{点分键: 值}`，键必须在白名单内（决策 9） | 空；键不合法返回 28205 | 引导第 4、6、7 步 |
| `POST /onboarding/env-checks` | — | 检查项结果列表 | 引导第 1 步 |
| `POST /onboarding/parse-test` | — | `{success, provider, text}` 或 `{success: false, provider, reason}` | 引导第 4 步 |
| `POST /onboarding/capability-checks/{name}` | `name` 为 `office` 或 `information` | 检查项结果列表 | 引导第 7 步 |
| `POST /selfcheck/runs` | `{groups: [可选组 key]}`，必备项总是执行 | `{run_id, run_no, status}`；已有运行时返回 28201 并带运行中的 `run_id` | 自检页、引导完成时 |
| `GET /selfcheck/runs` | — | 最近 20 次运行的头信息和各状态数量 | 自检页历史下拉 |
| `GET /selfcheck/runs/{id}` | — | 进度：total、done、running、items、problems、browser_items、browser_probe（签名对象链接） | 进度页，每 3 秒轮询 |
| `GET /selfcheck/runs/{id}/report` | — | run、counts、failures、domains、manual_checks、ops_text、retained、error | 报告页 |
| `POST /selfcheck/runs/{id}/cancel` | — | `{run_id, status}` | 进度页 |
| `POST /selfcheck/runs/{id}/browser-results` | `{item_id, status: pass\|fail, reason?}` | `{accepted}`；运行已结束或该项已有结果时为 false | 进度页浏览器检查 |
| `GET /selfcheck/groups` | — | `required` 和 12 个可选组：检测状态、依据、条数、`est_seconds` | 选择范围页 |
| `WS /selfcheck/ws-ping` | — | 发送一条 `{type: "pong"}` 后关闭 | 浏览器检查 INF-043、WS-002 |

| 其他契约 | 形式 | 谁在用 |
|---|---|---|
| 检查项编号 | 与 `docs/deploy-checklist/v3.2.0/checks.json` 一致 | QA 的 CI 脚本、验收清单 |
| 界面冒烟 `UiContext` 约定（决策 12） | Python 函数签名 | QA 的界面脚本（产品内和 CI 共用） |
| 前端 `data-testid` | DOM 属性，登记在 `src/frontend/selfcheck-testids.json` | 界面冒烟脚本；删改需同步 QA |
| Celery 任务 | `execute_selfcheck_run`、`write_beat_heartbeat`（beat 每 30 秒），队列 `celery` | 部署 |
| Redis key | `beat:heartbeat`、`selfcheck:start:lock`、`selfcheck:cancel:{run_id}` | 自检 |
| 审计事件 | `system_selfcheck`，每次运行一条 | 审计日志页 |
| 错误码 282xx | 28201 已有运行在进行、28202 不是全局超管、28203 存在同名非系统用户 `selfcheck_bot`、28204 运行不存在、28205 引导设置键不在白名单 | 前端 |

### 6.2 依赖别人的

| 依赖 | 风险 |
|---|---|
| 各模块的 service 函数（模型、知识空间、工作流、助手、深度研究、开放 API） | 签名变了，对应冒烟就会失败。由清单校验测试和每项的单元测试兜底 |
| 知识处理的身份校验（`processing_identity.py`） | 引用格式或校验字段变了，知识类冒烟全部被拒 |
| `add_llm_server_hook` 的自动回填 | 行为改了，引导第 3 步会出现空槽位 |
| 现有配置组件（决策 8） | 组件改版要保持可嵌入 |
| `ruamel.yaml`（决策 9） | 新的后端依赖，arm64 镜像构建要确认能安装 |
| linsight 心跳 key `linsight:node:heartbeat:*` | key 改名，探针就会误报 |
| 页面提示的 `data-bisheng-notice` 容器 | 改名后界面冒烟的超时原因不再带页面提示 |

F001 为自检改了三处其他模块的代码。改这些位置时要保持下面的行为：

| 位置 | 改动 | 自检怎么用 | 风险 |
|---|---|---|---|
| `llm/application/system_model_settings.py` | 从 `read_system_model_settings` 拆出 `diagnose_system_model_settings(login_user=None)`，不做管理员鉴权；原函数先鉴权再调用它 | MDL 检查在没有登录用户的 worker 里读默认模型诊断（`checks/mdl.py`） | 不要把鉴权加回 `diagnose_system_model_settings`，否则读默认模型诊断的 MDL 检查会失败 |
| `core/config/credential_checks.py` | 私有的 `_minio` 拆出公开的 `minio_client(settings)`；`es_client`、`milvus_client` 同样公开 | INF 存储检查用同一份短超时的客户端配置（`checks/inf/storage.py`） | 调用方负责关闭连接（函数 docstring）；函数改名或改签名，INF 存储检查会失败 |
| `knowledge/rag/pipeline/base.py` | `NormalPipeline` 在 `stop_at=LOAD` 时也返回 docs，原来不返回 | 引导第 4 步的 `parse-test` 解析到加载阶段就停止，用 docs 取前 300 字（`onboarding/domain/services/parse_test.py`） | 改回不返回 docs，解析测试总是显示空文本 |

---

## 7. 测试与可观测

- **单元测试**（`src/backend/test/selfcheck/`、`test/onboarding/`）：
  - 每个领域一个测试文件（`checks/test_<领域>.py`），覆盖通过、失败、跳过三条路径，用 fake service。
  - 清单双向校验（`test_registry_matches_checklist.py`）、名称校验（`test_checklist_titles.py`）。
  - `RunExecutor` 的依赖跳过、超时、取消、中断恢复（`test_run_executor.py`）。
  - 自检账号、清理、界面冒烟框架、按键合并、引导初值。
- **集成测试**：T029 在 119 全新部署（单节点，无沙箱、无外置密钥、无情报订阅服务）跑必备检查 6 轮。最后一轮 141 过、6 败、2 需运维处理、5 跳过，耗时 11.5 分钟；6 项失败都是上述环境缺失；运行结束后没有 `selfcheck_` 残留。多节点和 116 升级环境未验证。
- **前端测试**（vitest，`src/frontend/platform/src/pages/`）：

| 文件 | 覆盖 |
|---|---|
| `SystemCheck/shared.test.ts` | 选择范围合计 `selectionTotal`（AC-16）、估时和时钟格式、范围标签；单租户隐藏「多租户」组 `visibleGroups` |
| `Onboarding/guideGates.test.ts` | 引导步骤门槛 `nextBlocked`：只有第 2 步要求对话模型和 Embedding 模型都调通（AC-09），第 3 至 5 步不设门槛；步骤栏可进入的范围 `initialMaxStep`（AC-40）；代码执行当前方式 `currentMode`（AC-12） |
| `Onboarding/singleTenantCopy.test.tsx` | 引导和自检三语文案不出现「租户」；多租户关闭时复用的 `ScopeBanner` 不渲染 |
| `SystemCheck/browserChecks.test.ts` | 浏览器检查只补做缺少结果的项（AC-47），运行结束后不再执行，回传失败时下次轮询重试 |
| `SystemCheck/reportSections.test.ts` | 报告按结果分区、按领域分组，失败的必备项排最前（AC-33） |
| `Onboarding/guideFlow.test.ts` | 回到上次步骤、模型门槛、完成引导只启动必备检查（含 28201 时转到进行中的运行）、只提交改动过的设置 |
| `Onboarding/StepOps.test.ts` | 第 1 步「复制给运维」只列失败项的配置键和修复建议 |
- **流水线**（`.github/workflows/selfcheck-quality.yml`）：每个 PR 和直接推送 `feat/**` 时，运行清单校验、上述后端单元测试和页面定位标识校验。
- **合入 `release` 后自动自检**（`.drone.yml` 的 `release_selfcheck`）：部署 116 后，在后端容器里运行 `scripts/run_selfcheck.py --report-only`。
  - 脚本直接调用 `SelfcheckRunService`，以启用中的超级管理员身份发起，不走登录接口，所以流水线不需要保存管理员密码。自检仍由 worker 执行，报告与管理端相同。
  - 单独成一条流水线，不放进 `cicd`，这样自检结果不影响对部署是否成功的判断。
  - 脚本不打开浏览器，5 个浏览器检查记为 `unchecked`。发起请求没有浏览器来源地址，所以脚本只跑必备项，不选「网络入口」组。
  - 用法、结果怎么看和改为标红的条件，见 `docs/deploy-checklist/README.md`。
- **可观测**：
  - 每次运行打一条审计日志，事件类型为 `system_selfcheck`。
  - worker 日志统一加 `[selfcheck run=<id>]` 前缀。

---

## 8. 后续改进 / 不打算做的事

- 定时自检：下一期再做。届时决策 3 的锁和心跳可以直接复用。
- 子租户自检：先等系统超管版在现场用一轮。
- 检查项名称和修复建议的外文翻译（决策 2）。
- 部门管理员等 OpenFGA 关系的临时授予（决策 7）。

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-09 | 初稿 | spec 确认后进入设计 |
| 2026-12-10 | 回写实现偏差：三层与 13 个界面冒烟、引导只读接口（决策 14）、第 3 步工作台页签、个别检查项判定（决策 15）、发起人身份与 web 会话引用、估时校准、清理限时、接口契约 | T031，T029 全新环境验证 |
| 2026-12-10 | 回写代码审查修复：beat 心跳记录 beat 自己的主机名（决策 5）、三个身份函数（决策 11）、`retained` 存放位置（§4.2）、坑 20 至 25、三处跨模块改动（§6.2）、前端测试清单（§7）；删除未注册的旧接口 `/api/v1/dataset`（bcadeee944，见 upgrade.md 第 9 节） | `/sdd-code-review` 第 1 轮 |
| 2026-12-11 | 引导第 1 步提速（坑 27）；INF-030 失败原因写出地址、在用的服务和后台进程用途 | 114 试用反馈：第 1 步一直 loading、提示看不懂 |
| 2026-12-14 | 头像菜单两个入口合成「配置与自检」；自检页加「新手配置」页签，列出步骤并可直达 | 用户反馈：不常用的功能不该占两个菜单项 |
| 2026-12-14 | 选择检查范围由卡片改为一张表：每行固定为范围、检查什么、状态、项数、预计分钟，展开后看判断依据和检查清单；点行即勾选。「新手配置」页签沿用同一行样式 | 用户反馈：卡片高低不一，不整齐 |
| 2026-12-14 | §7 增加流水线校验和合入 `release` 后的自动自检 | 用户确认分工：改功能的研发同步改检查项，提测后自动跑自检 |
