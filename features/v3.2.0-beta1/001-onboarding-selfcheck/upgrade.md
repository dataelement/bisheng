# 升级说明：新手配置引导与系统自检（F001）

适用于从 3.2.0-beta1 之前的版本升级到包含 F001 的版本，也适用于全新安装。

**结论**：升级本身不需要手工步骤。迁移只建表、加一列，不改已有数据。升级环境不会被引导打扰。运维要关注三件事：

1. beat 必须在运行，否则自检的「定时任务服务在运行」一项失败。
2. 后端依赖新增 `ruamel.yaml`，arm64 镜像要确认能装上。
3. 全新安装要按第 7 节补齐 nginx `/object/` 代理和 `platform_auth.public_origin`，否则文件预览、下载或登录会失败，自检也会报出来。

本文每条行为都注明了代码位置，路径相对 `src/backend/bisheng/`。

---

## 1. 升级后引导的状态

升级环境的引导状态是「已完成」，系统超管登录后不会被带到引导页。全新安装的引导状态是「待完成」，系统超管第一次登录后进入引导第 1 步。

判定发生在第一次读取引导状态时，迁移不写数据（design 决策 10）：

1. 系统超管登录后，管理端和用户端调用 `GET /api/v1/onboarding/state`。
2. 接口调用 `OnboardingStateService.get_or_init()`（`onboarding/domain/services/onboarding_state_service.py`）。
3. 如果 `onboarding_state` 表里已有记录，接口直接返回这条记录，不再判定。
4. 如果表里没有记录，服务跨所有租户查 `llm_server`、`flow`、`assistant` 三张表。任一张表有数据，就写入 `completed`；三张表都为空，就写入 `pending`。

| 环境 | 第一次读取时的库 | 写入的状态 | 系统超管登录后 |
|---|---|---|---|
| 升级环境，配过模型或建过应用 | 三张表至少一张有数据 | `completed` | 不进入引导 |
| 升级环境，一个模型和应用都没有 | 三张表都为空 | `pending` | 进入引导。这种环境本来就需要配置 |
| 全新安装 | 三张表都为空 | `pending` | 进入引导 |

如果想让升级环境重新走一遍引导，系统超管可以在头像菜单点「配置与自检」，再打开「新手配置」页签（`src/frontend/platform/src/layout/AdminSetupMenuItems.tsx`）。

## 2. 数据库变更

迁移脚本：`core/database/alembic/versions/v3_2_0b1_f001_onboarding_selfcheck.py`，revision `v320b1_f001_onboarding_selfcheck`，down_revision `v310_group_name_index`。

| 对象 | 变更 | 用途 |
|---|---|---|
| `onboarding_state` | 新表，只有一行 | 引导状态（pending / skipped / completed）和当前步骤 |
| `selfcheck_run` | 新表 | 每次自检运行一行：编号、范围、状态、心跳、汇总 |
| `selfcheck_result` | 新表 | 每个检查项一行：状态、原因、失败步骤、截图位置、保留数据 |
| `user.system_purpose` | 新增可空列 `VARCHAR(32)` | 标记自检账号，值为 `selfcheck`。真实用户为空 |

迁移只做 DDL。全新安装时 `create_all()` 已经建好这三张表，迁移发现表存在就跳过。JSON 字段用 `JsonType`，MySQL 和达梦都兼容。

**回退**：downgrade 删除三张新表和 `system_purpose` 列。这三张表只存引导和自检数据，删除不影响其他功能。回退后，自检账号 `selfcheck_bot` 仍留在用户表里，状态为停用。

## 3. 新增依赖：`ruamel.yaml`

后端新增依赖 `ruamel.yaml>=0.18,<0.19`（`src/backend/pyproject.toml`），`uv.lock` 锁定 0.18.17。引导写系统配置时用它定位 YAML 里的键，只替换改动的值，保留配置里的中文注释（design 决策 9）。

`ruamel.yaml` 会带上 C 加速包 `ruamel.yaml.clib`。该包有 linux x86_64 和 aarch64 的预编译 wheel，但 **arm64 镜像构建尚未实测**。出 arm64 镜像时，在构建日志里确认这两个包装上，并在容器内执行：

```bash
python -c "import ruamel.yaml; print(ruamel.yaml.__version__)"
```

## 4. 新增 Celery 定时任务

| 项 | 值 |
|---|---|
| beat 条目名 | `selfcheck-beat-heartbeat` |
| 任务名 | `bisheng.worker.selfcheck.write_beat_heartbeat` |
| 周期 | 每 30 秒 |
| 队列 | `celery`（`bisheng.worker.selfcheck.*` 都路由到这个队列） |
| 作用 | 写 Redis key `beat:heartbeat`，值为时间戳和 beat 所在主机名，过期时间 1 小时 |

配置位置：`worker/config.py` 的 `beat_schedule.setdefault(...)` 和 `task_routes.setdefault(...)`。如果 `config.yaml` 的 `celery_task.beat_schedule` 里已有同名条目，以 `config.yaml` 为准。

自检检查项 INF-012 读这个 key。90 秒内没有新写入，判定 beat 没有运行。如果最近 90 秒内有两个不同主机名写入，判定部署了不止一个 beat。自检运行本身是一个长任务 `bisheng.worker.selfcheck.execute_selfcheck_run`，也投到 `celery` 队列，由 default worker 或 min_worker 消费。

## 5. 自检账号 `selfcheck_bot`

### 5.1 为什么有这个账号，什么时候创建

接口冒烟和界面冒烟需要一个真实的普通用户身份去建空间、上传文件、发起对话。自检不能借用真实用户，所以使用固定账号 `selfcheck_bot`（`selfcheck/domain/services/bot_account.py`）。

系统超管第一次启动自检运行时，`BotAccount.acquire()` 创建这个账号：

- 登录方式为本地账号，用户表 `system_purpose='selfcheck'`。
- 密码随机生成，只存哈希，没有人知道密码，也不会有人用它登录。
- 账号加入根租户，只有默认角色。

之后每次运行都复用同一个账号。用户无法硬删除，所以账号一直留在用户表里。

### 5.2 运行之间账号是停用的

每次运行的开始和结束都会切换账号状态：

1. 运行开始时，`acquire()` 启用账号（`delete=0`），清除密码错误计数，收回上次遗留的临时角色。
2. 运行结束时，无论成功、失败还是取消，`release()` 都先收回临时角色，再停用账号（`delete=1`）。
3. 停用时调用 `UserService.ainvalidate_jwt_after_account_disabled()`，这个函数把账号的 `token_version` 加 1，并吊销它的个人令牌。所以每次运行结束后，`token_version` 都会增加，这是正常现象。

用户管理列表里会看到一个停用的 `selfcheck_bot`。不要手工启用它，也不要删除它。

### 5.3 已有同名真实用户时

如果用户表里已有名为 `selfcheck_bot` 的用户，而它的 `system_purpose` 不是 `selfcheck`，自检不使用、也不修改这个用户：

- `acquire()` 抛出 28203（「存在同名非系统用户 selfcheck_bot」）。
- 探针照常执行。所有接口冒烟和界面冒烟标为「跳过」，原因写「自检账号不可用 [28203] …」（`run_executor.py` 的 `_blocked`）。
- `release()` 和遗留数据清理遇到同名真实用户时直接返回，不碰它。

处理方法：把这个真实用户改名，然后重新运行自检。

### 5.4 管理员才能做的步骤用发起人的身份执行

账号、组织、权限和开放能力里有些步骤只有管理员能做，例如新建部门、签发服务账号授权。这些步骤以发起这次自检的系统超管的身份执行（`checks/iam/common.py`、`checks/opn/_common.py`、`checks/app/common.py` 和界面冒烟的 `ui.admin_page` 都调用 `bot_account.starter_identity(run_id)`）。所以这些步骤产生的审计日志记在发起人名下，备注里带自检运行编号。每次运行另外写一条事件类型为 `system_selfcheck`（「系统自检」）的审计日志。

## 6. 自检运行留下的数据

### 6.1 命名规则和清理时机

自检创建的临时数据都以 `selfcheck_<运行编号>` 开头（`cleanup.py` 的 `Cleanup.prefix`）。运行编号是启动时间加 4 位十六进制随机数，例如 `20261210093000ab12`。登录名和 ES 索引名不能以下划线开头，所以前缀不用 `__selfcheck__`。

清理分两个时机：

1. **运行结束时**：每个检查项在创建数据时登记一个清理函数。运行结束时，执行器按创建的逆序执行这些函数（`Cleanup.run`）。
2. **下次运行开始时**：执行器调用各领域登记的清理函数，删除以往运行遗留的 `selfcheck_` 数据（`Cleanup.sweep_stale`）。正在运行的那次自检的数据不会被删。

知识空间的检查在建数据之前还会先清一次自己的遗留，但最多用 15 秒（`checks/kb/_support.py` 的 `SWEEP_BUDGET`）。删一个知识空间可能超过 10 秒，超出的部分留给运行结束时的清理。

### 6.2 能删除的数据

| 数据 | 清理函数所在位置 |
|---|---|
| 知识空间、QA 知识库、文件 | `checks/kb/_support.py` |
| 部门、用户组、角色、邀请码、OAuth2 客户端、品牌资源 | `checks/iam/smokes.py` |
| 应用（助手、工作流） | `checks/app/apps.py`、`ui_checks/_common.py` |
| 工作台会话、记忆等 | `checks/ws/__init__.py` |
| Milvus 集合、ES 索引 | `checks/inf/storage.py` |
| 浏览器下载检查用的 MinIO 对象 | `services/browser_probe.py` |
| 标注任务 | `checks/kb/dataset_mark.py` |

### 6.3 删不掉、会保留的数据

以下数据按产品逻辑无法删除。自检在报告末尾的「保留数据」部分逐条列出原因（AC-29）。原因文字取自代码里清理函数的返回值。

| 数据 | 保留原因（报告原文） | 代码位置 |
|---|---|---|
| 自检账号 `selfcheck_bot` | 用户无法删除，自检账号已停用，下次自检时再启用 | `services/bot_account.py` |
| 服务账号 `selfcheck_<编号>` | 服务账号只能软删除，Key 已吊销 | `services/bot_account.py` |
| 审批记录、站内信 | 审批记录和站内信无法删除，申请已撤回 | `checks/iam/smokes.py` |
| 分享链接 | 分享链接没有删除功能，已设为失效 | `checks/ws/chat.py` |
| 开放 API 会话 | 会话只能软删除，消息已删除 | `checks/opn/open_api.py` |
| 审计日志 | 审计日志按规定不删除，备注带自检编号可区分 | `checks/opn/smokes.py` |
| 工作流 | 工作流只能软删除，已从列表中移除 | `checks/mdl.py` |
| 知识空间重新处理作业记录 | 没有删除接口，作为历史记录保留（文件已随知识空间删除） | `checks/kb/space.py` |
| 标注任务的应用分配记录 `mark_app_user` | 没有删除接口，已随任务失效 | `checks/kb/dataset_mark.py` |
| 数据集 | 数据集删除是软删除，上传的文件和预览包按产品逻辑留在对象存储。`preset_train` 行只标记 `is_deleted`，版本行 `FinetuneDataset` 和 MinIO 对象不删 | `checks/kb/dataset_mark.py`、`finetune/domain/repositories/dataset_catalog.py` |
| 工作流输入节点写入临时知识库的向量 | 没有删除接口，保留在共享的临时集合里 | `checks/app/apps.py` |

### 6.4 报告保留份数

系统只保留最近 20 份自检报告（`run_service.py` 的 `KEEP_RUNS = 20`）。每次启动新运行时，删除更早的运行记录和它们的结果。进行中的运行不会被删。

## 7. 全新安装要补齐的部署配置

在 119 全新部署上验证（T029）时，自检暴露了以下部署要求。缺少任一项，对应检查项失败，产品功能也会出问题。

| 要求 | 缺少时的现象 | 报出问题的检查项 | 处理 |
|---|---|---|---|
| nginx 有 `/object/` 代理 | 文件预览和下载失败。nginx 把 `/object/...` 当成页面路由，返回 `index.html` | WS-005、KB-027、KB-028 | 把 `docker/nginx/conf.d/default.conf` 里的 `location ~ ^/(workspace/)?object/([^/]+)/` 和 `location /_object_bucket_ok/` 两段加到入口 nginx。`Host` 头要和 `object_storage.minio.sharepoint` 一致 |
| `platform_auth.public_origin` 和浏览器地址一致 | 没填 `public_origin` 时，后端用请求的 `Host` 头推算对外地址（`user/domain/services/platform_origin.py`）。代理转发时丢掉端口（浏览器访问 `http://ip:3001`，`Host` 头只剩 `ip`），两者不一致，登录返回 10660 `csrf_rejected`，界面提示「安全校验失败」 | IAM-005、INF-034 | 在 `config.yaml` 把 `platform_auth.public_origin` 填成用户浏览器地址栏里的地址。多个入口写进 `allowed_browser_origins`。然后重启 backend |
| 代码执行沙箱 | 代码节点、代码执行器不可用 | INF-014、INF-045、APP-003、WS-003 | 部署 code-runner，在「工具 → 代码执行器」填地址和令牌 |
| 密钥文件 `BS_SECRET_KEYS_FILE` | 配置里的加密字段无法解密 | INF-026 | 挂载密钥文件，并确保其他用户不可读 |
| 情报订阅服务 `information_conf` | 频道订阅不可用 | WS-006 | 在系统配置的 `information_conf` 填服务地址和 API key。引导第 7 步也可以填 |

后三项在 119 上没有部署。如果客户确实不用这些功能，对应失败可以忽略；依赖它们的检查项会显示「跳过」。

## 8. 运行时长

| 项 | 值 | 来源 |
|---|---|---|
| 必备检查项 | 160 项，其中 5 项需要人工核对、不在产品内运行 | `selfcheck/checks.json` |
| 页面预计时间 | 约 38 分钟 | `run_service.py` 的 `_est_seconds`：探针按 8 个并发折算，其余项串行相加；`est_seconds` 取实测时间加 50% |
| 119 全新部署实测 | 11.5 至 19 分钟（单节点） | 有耗时记录的三轮分别为 19、16、11.5 分钟；最后一轮 run 6 为 11.5 分钟（T029 进度记录、提交 `b9f801848e`） |

页面预计时间有意比实测长。模型响应慢、知识库解析慢的环境会更接近预计时间。

**浏览器检查需要进度页保持打开。** 五项浏览器检查（INF-028、INF-042、INF-043、WS-002、WS-005）由管理员的浏览器执行，打开进度页后几秒就能完成。如果服务器端检查全部结束时浏览器还没有回传结果，这几项在报告里标为「未检查」，原因写「检查期间没有打开自检页面」（`run_executor.py`）。运行结束后再回传的结果会被拒绝。所以启动后至少保持进度页打开几秒；中途关掉再打开，页面会补做缺少的项。

## 9. 移除的接口

旧接口 `/api/v1/dataset`（list、create、del）已删除，见提交 `bcadeee944`。

- 这组路由没有注册到 `api/router.py`，线上本来就访问不到。
- 前端没有调用方。管理端「数据集」页用的是 `/api/v1/finetune/dataset-catalog`。
- 删除的文件：`api/v1/dataset.py`、`api/services/dataset_service.py`、`api/v1/schema/dataset_param.py`。`Dataset` 模型保留，微调数据集目录仍在使用。

如果客户自己写的脚本调用过 `/api/v1/dataset`，这些调用在升级前就已经返回 404，升级不改变结果。
