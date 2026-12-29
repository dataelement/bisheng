# 专家套件文件与文件夹重命名（Issue #150）

本变更仅实现后端重命名和 MCP 接线。需求依据为文档 PR `laiyinyizao007/cofco-1130-review#3` 中的专项 PRD、plan.md、33 条规则及 67 项验收。后端基线为 `b6a1f06e32719bfabe3966795c62f3271e11170d`；上传类型过滤和原生助手入口由独立工作树负责。

## 契约与可信身份入口

- MCP 工具：`bisheng_knowledge_file_rename`，`knowledge:write`，允许员工 PAT 与 S/D 模式；只读连接不发现也不能执行。
- 共用输入/输出：[KnowledgeSpaceRenameInput/Data](../src/backend/bisheng/knowledge/domain/schemas/knowledge_space_rename_schema.py)。MCP 在 [contracts.py](../src/backend/bisheng/open_mcp/contracts.py) 中导出别名 `KnowledgeFileRenameInput/Data`。
- 共用适配：[KnowledgeSpaceRenameService](../src/backend/bisheng/knowledge/domain/services/knowledge_space_rename_service.py)。构造时必须显式传服务端 `Request/login_user`，并注入 `change_service_factory`；调用 `.rename(command)`。
- 标准组合：[build_knowledge_space_rename_service](../src/backend/bisheng/bootstrap/open_api_knowledge.py)，参数为可信 `request/login_user`、可选 `knowledge_file_repo/version_repo/doc_repo` 与服务端控制的 `supports_approval`。主线程的助手闭包可调用此组合入口，无须复制 GUI 改名逻辑。
- MCP 包装：[rename_space_resource](../src/backend/bisheng/open_mcp/application.py) 通过 `get_open_api_operator_async()` 取得已认证身份；工具参数没有 `user_id`、`tenant_id`、凭据或 `Request`。服务账号 S 模式传 `supports_approval=False`，沿用既有员工委托审批约束。

| 输入 | 语义 |
| --- | --- |
| `knowledge_id` | 知识空间 ID，仅 type=3；文档库、问答库不能冒充空间 |
| `resource_id` | 已确认的原文件/文件夹 ID，不接受空间根节点 |
| `resource_type` | `file` 或 `folder`；点号不能用来判断类型 |
| `name` | 确认后的完整新名；Issue165 本地候选按 JS trim 后要求 GUI UTF-16 加权长度≤50，含完整后缀；既有 max_length=500 保留，普通文件保留原后缀 |
| `expected_name` | 确认时展示的原始完整名称，必填 |
| `expected_parent_id` | 确认时父目录 ID，必填；根目录显式传 null |
| `confirmed` | 默认 false；仅在员工确认对象、位置和完整新名后传 true |

`expected_name/expected_parent_id` 是提交前检查，不是数据库 CAS 或锁。名称不做大小写、Unicode 或全半角归一化；不新增路径字符黑名单，不套用上传名称规则。Issue165 仅对新入口增加与 GUI 一致的 JS trim/加权长度校验，历史批量改名 DTO、审批执行校验的 500 字符限制不变。`expected_name` 不设新长度约束、不 trim。候选边界、历史测试整合项及未验证项见 [专项说明](rename-gui-name-165.md)，不声称已完成 105 对照。

| 输出状态 | 可报告的事实 |
| --- | --- |
| `not_submitted` | 未确认，没有读取目标或提交改名；也不等同撤回后台已有请求 |
| `unchanged` | 已授权且快照一致，新旧名称相同，没有新增改名或审批 |
| `completed` | 本次直接执行返回了同 ID、同空间、同类型且名称符合请求的资源；不是后续列表名字碰巧相同 |
| `pending` / `queued` | 只回报待审批/处理中，返回已有 `approval_instance_id/change_request_id/approval_status`，不回报已改名 |
| `unknown` | 无法证明本次完成；不自动重试，不把当前名称相等视作本次成功 |

业务异常保持原错误码；既有共享服务返回 invalid 时回报原有状态错误。提交后未知异常可能发生于数据库已提交之后（例如索引/调度失败），因此不能说未执行；服务记录异常并返回 unknown。任务取消传播 `CancelledError`，不会反向改名或自动重试；调用方丢失响应时仍应保持待核实。

## 业务调用链与边界

```mermaid
flowchart TD
    M[MCP 已认证身份] --> A[application.rename_space_resource]
    H[主线程显式助手闭包：可信 Request/login_user] --> B[标准组合入口]
    A --> B
    B --> S[KnowledgeSpaceRenameService]
    S --> T[当前租户与空间类型检查]
    T --> O[GUI owner.build_file_change_command / authorize_file_change]
    O --> C[确认快照和无需修改检查]
    C --> F[GUI FileChangeService.request_change]
    F --> D[直接 rename_file / rename_folder]
    F --> P[既有审批、footprint 与执行复核]
    D --> R[本次执行结果证据]
    P --> R
```

现有 GUI 入口为 `knowledge/api/endpoints/knowledge_space.py` 的 `rename_file/rename_folder`。本实现调用相同 owner 和 change service，不调用 endpoint 函数，不新增 HTTP 改名接口，不新建数据库操作、锁、审批或撤销系统。

| 核对项 | 源码事实与限制 |
| --- | --- |
| 文件判重 | `KnowledgeSpaceService.rename_file` 按整个知识空间判文件重名，不按父目录缩小；普通文件后缀大小写按既有精确比较 |
| 文件夹判重 | `rename_folder` 使用同空间、同父目录条件；不同父目录同名不因此冲突 |
| 审批生效 | `KnowledgeSpaceMutationRepository.build_rename_manifest/apply_rename_cutover` 复核原对象、类型、后缀及重名，既有 saga 处理索引及补偿 |
| 权限与租户 | 服务先要求当前租户与实际调用员工一致；既有 repository 读取当前租户空间；owner 统一 rename 动作授权，不另读角色表/OpenFGA |
| 类型伪装、不可用对象 | 交给既有 owner 的类型、生命周期与权限校验；不转调空间改名，不遍历后代以绕过限制 |
| 后代关系 | 改名保留 ID 路径；适配器不移动、复制、上传或删除，不枚举后代名称/数量。列表和导航的真实表现仍需现场验证 |
| 分页与定位 | 继续使用现有 `file_list` 游标和目录浏览；registry 使用要求明确不把一页或文件搜索无结果当作全范围唯一/文件夹不存在；不新增有副作用的模糊搜索 |
| 撤回与最终查询 | 既有业务有 `KnowledgeSpaceFileChangeApplicationService.get_detail` 和审批入口；本次 MCP 不另造查询/撤回工具。返回关联标识供现有 GUI 跟进；无可用关联结果时保留待核实。聊天“取消”不能代替后台撤回 |
| 并发与确认 | 仅保证提交前名称和直接父目录快照检查；之后发生的竞争依赖共享服务。直接执行仍是判重后更新，未证明跨资源争名原子性。祖先改名不改变父 ID，工具快照也不检测全部祖先变更 |

MCP `source_route` 记录现有 GUI 文件改名来源；文件夹实际来源为同前缀下 `/{space_id}/folders/{folder_id}`。`service_only=True` 明确标识本工具是服务适配；原有 HTTP `SOURCE_ALLOWLIST` 只收录 HTTP-backed 工具。测试显式限制当前只有该重命名工具可以是 service-only，并验证其 write/PAT/mode 边界。此元信息不是 HTTP 转发路由，未将 GUI 路由加入开放 API scope map，既有 v2 endpoint 参数与认证范围保持冻结。只读核验脚本仅同步发现清单，仍拒绝调用任何写工具。

## 验证与交接

RED 已观察到工具未注册的断言失败；另观察到“先去空格再限制 500 字符”的失败，修复后进入 GREEN。测试命令在 `src/backend/` 运行，使用 Python 3.11、现有依赖及 `config` 指向本工作树临时 `{}` YAML。历史 venv 仅复用解释器，不安装或修改其依赖。覆盖率工具 `coverage==7.10.6`（Apache-2.0）、`pytest-cov==6.2.1`（MIT）仅安装到本工作树 `.scratch-backup/test-deps`，不变更生产依赖或 lockfile。

```powershell
# 将 config 指向本 worktree 内的空 YAML，激活现有 Python 3.11 测试环境。
python -m pytest test/open_mcp/test_file_rename.py -q
python -m pytest test/open_mcp test/knowledge/test_file_change_request_service.py test/knowledge/test_file_change_rename_move_saga.py test/knowledge/test_file_change_visibility_guards.py test/knowledge/test_file_change_snapshot.py -q
# 统计新增共享服务与 schema 的行及分支覆盖；pytest-cov 为测试专用依赖。
python -m pytest test/open_mcp/test_file_rename.py --cov=bisheng.knowledge.domain.services.knowledge_space_rename_service --cov=bisheng.knowledge.domain.schemas.knowledge_space_rename_schema --cov-branch --cov-report=term-missing
```

测试包含合成身份、Mock 外部依赖与 SQLite 的既有 saga 回归，不等同真实 MySQL/DM8、多实例、OpenFGA、审批交互或 105 验收。新增模块有 61 项用例，覆盖真实标准 factory 的组装及实际 GUI direct executor 的转接，不只是一个未接线 helper。

| 本地验证 | 结果与范围 |
| --- | --- |
| 定向回归 | 最终 174 passed，覆盖新工具、MCP 合同/发现/只读执行、原 API 冻结、PAT 边界、原 application/file handlers、审批请求与 SQLite 改名 saga |
| 扩大回归 | `test/open_mcp` + request service / rename-move saga / visibility guards / snapshot：367 passed、1 failed、13 errors；不是全绿 |
| 扩大回归遗留 | Windows 多字节上传临时路径超长失败 1 项；既有 Redis 预加载模块未绑定 parent 属性导致 upload-ticket fixture 错误 13 项。已将 `b6a1f06e` 原始 `src/backend` 归档解到本 worktree 的临时目录，以相同解释器、空配置和临时目录复跑：同样 1 failed、13 errors（另 16 passed）。未修改上传实现/fixture，也未跳过或修改 CI |
| 新增逻辑覆盖 | 新共享 schema 33 条语句、4 条分支；service 64 条语句、16 条分支，均 100% 覆盖；不代表完整 GUI/数据库服务或全项目 100% |
| 静态与架构 | 新 schema/service/test 标准 Ruff 检查通过；全部修改 Python 在仅排除既有 RUF001/002/003 时通过，代码已由 Ruff 格式化。10 个既有修改文件的完整 lint 比对：基线 152 项，当前 150 项，余项均为原有中文混淆标点（138 RUF001、2 RUF002、10 RUF003），没有在配置或 CI 中新增豁免；7 个生产 Python 文件通过 arch-guard；`git diff --check` 通过 |

原始运行日志与 coverage JSON 位于本 worktree 的 `src/backend/.scratch-backup/`，未入版本控制、未写入凭据。审批通过/拒绝/撤回和真实客户端结果仍需合并后 105 验证；共享服务现有并发限制不能凭本地串行结果消除。

待主线程统一完成：双轮独立代码审查、共用文件冲突整合、原生助手显式工具选择与身份安全集成、文档及 Apifox 联动、合并后 105 实际客户端/GUI/权限审批回归。N20 跨资源竞争原子性、N21 审批期间变化、N24 祖先变化及 N28 不明结果查询等不能仅凭单元测试标为通过；上传用例由另一功能交付。未执行部署、合并、生产资源操作或账单调整。

回滚：回退此独立功能提交及所属部署资产；不迁移数据库。已完成的业务改名不会因代码回滚自动恢复，必须按正常授权和审批重新操作。变更见 [CHANGELOG](../CHANGELOG.md)，架构索引见 [PROJECTWIKI](../PROJECTWIKI.md)。
