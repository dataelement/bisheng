# F028 与 F029 逐条复核记录

2026-12-30 · 分支 `feat/3.2.0-beta2-028-029-tools` · 发布线基线 `038058bb16` · 复核起点 `ea23469d25`

**本地主仓代码复核 PASS_WITH_WARNINGS，完整环境验收 PARTIAL。** 按图像后端、OAuth 后端和两端 Web 三条线并行核查，再单独复核跨模块调用、权限和恢复。已对照原 ZIP 校验 [交接文档](tool-development-handoff.md) 的 142 行原文和两份规格的全部 54 条验收条件。保留已确认的产品范围。只改主仓，未修改 Gateway 登录或独立桌面仓库，图像服务仍用原预置配置。

> 以下模型能力限制的记录对应 2026-12-30 版本。2026-12-31 修订的 [F028 AC-20](028-image-generation-references/spec.md) 已取消模型名白名单。

## 优先核实的风险

| 场景 | 修复前可复现的现象 | 修复后的直接证据 |
|---|---|---|
| 前序生图，员工确认工单 | 先前仅用模拟节点计数，无法证明文件和结算能跨中断保留 | [组合测试](../../src/backend/test/e2e/test_e2e_mcp_user_oauth.py) 通过本机 HTTP 端点接收原图，连接成功、等待确认时工单业务调用次数仍为零。确认后重建 LangGraph，海报仍可读取，生图请求、图像结算、关单业务和关单结算各 1 次。重复领取无额外请求。对象存储、第三方、调度和账本用测试替身 |
| 助手内并行工具与多次暂停 | 只处理第一项，工具文本成为最终回答，第二次暂停可能误取上次结果 | [真实助手运行链](../../src/backend/test/workflow/test_assistant_runtime.py) 恢复未发布文件并向受控模型交付两个对应结果。[图检查点](../../src/backend/test/workflow/test_mcp_resume.py) 覆盖并行分支、再次暂停、过期和重复领取 |
| 跨页面和跨权限变更 | 旧页面可确认新清单，已移除工具仍可授权，计费准备期间撤权仍发请求 | [授权与发布](../../src/backend/test/tool/test_mcp_oauth.py)、[待处理操作](../../src/backend/test/tool/test_mcp_pending.py)、[图像服务](../../src/backend/test/tool/test_image_generation.py) 和组合测试分别验证拒绝旧版本、撤权后不外发且不结算 |
| 选图、批次与重放 | 重试改变顺序，部分失败仍能发送，工作流中原件变量覆盖技能，重新入队使用不同运行号 | 上传按原位置恢复，失败时整组阻止。按任务、节点、步次与批次区分操作，重新取租约后逐一校验文件摘要，损坏不交付部分文件 |

## F028 图像生成参考图

[规格](028-image-generation-references/spec.md) · [修订设计](028-image-generation-references/design.md) · [联调清单](028-image-generation-references/e2e-checklist.md)

| 验收项 | 核对内容 | 主仓结论与边界 | 测试或实现定位 |
|---|---|---|---|
| F028 AC-01 | 同源服务配置 | 修复协议或端口变化仍可沿用掩码密钥。受控服务收到同一配置的生成和编辑请求。待联调目标模型与代理。 | `test_image_generation`、`ImageGeneration`、`sharedSelection` |
| F028 AC-02 | 一个预置目录项 | 统一目录说明，保留必填 query 和唯一新增的可选 image_refs。新装种子、旧记录投影均已检查。 | `test_work_capabilities`、`test_image_generation` |
| F028 AC-03 | 旧名和原权限 | 修复同名自定义项被当作预置工具。旧名仍能调原项，冲突不调用。宿主前缀和旧应用升级待实机。 | `test_work_image`、`test_e2e_image_references` |
| F028 AC-04 | 开关与按需发现 | 检查工具装配和调用前的个人开关。验证固定绑定、延迟加载和默认选择。 | `test_plan_run_tools`、`test_capability_catalog`、`applyToolDefaults` |
| F028 AC-05 | 纯文不带历史图片 | 修复助手把早先消息中的照片当作本轮选图。无图生成仍使用文字端点。 | `test_image_tool_files`、`test_image_generation` |
| F028 AC-06 | 日常、研究和助手 | 检查在支持和不支持视觉时传递文件的路径，保留原图，避免用解析文本替代。两类真实主模型及进度展示待联调。 | `test_image_original`、`test_image_tool_files`、`TestChat.runtimeFiles` |
| F028 AC-07 | 工作区与本地选择 | 验证工作区版本、外发提示、Work 上传及取回。桌面本地选择与取消按独立协议待验。 | `workspaceSelector`、`InputFiles.imageReferences`、`test_e2e_image_references` |
| F028 AC-08 | 混选和调序 | 修复附件字段别名、失败重试移位和移除后残留。受控 HTTP 核对实际图片字节与图序。 | `InputFiles.imageReferences`、`test_image_generation`、`test_e2e_image_references` |
| F028 AC-09 | 缺图和歧义 | 修复缺少指定数量、多个候选和 Work 错误被覆盖。已查来源与目录显示，实机重名选择及自由表达仍待验。 | `test_image_tool_files`、`test_work_image`、`ImageReferenceStrip` |
| F028 AC-10 | 保持识图路径 | 补测“解读画面”“描述海报”等语句，识图请求阻止外发。自由表达仍有规则和模型误判风险。 | `unclear_selection`、`test_image_tool_files` |
| F028 AC-11 | 助手选图 | 修复调试页缺图仍可发送，补齐缩略图、调序与外发提示。补测两张只选一张。发布后实机对话待验。 | `TestChat.runtimeFiles`、`test_image_tool_files` |
| F028 AC-12 | 工作流直接绑定 | 修复 WebP 漏传、空槽和循环沿用旧文件登记。验证同步节点按绑定顺序发送且结果可取。 | `workflowImage`、`test_image_tool`、`test_image_generation` |
| F028 AC-13 | 助手按批次运行 | 修复上游文件变量覆盖技能绑定。通过真实节点适配器同时断言两组参数，并测批次文件隔离。 | `test_assistant_runtime`、`test_image_tool` |
| F028 AC-14 | 交付给下游 | 校验文件登记和摘要，跨运行引用失败。确认中断后能重新读取生成的海报，损坏对象不能部分发布。 | `test_image_tool`、`test_assistant_runtime`、`test_e2e_mcp_user_oauth` |
| F028 AC-15 | 外部任务 | 修复相同预置别名歧义。核对主体、显式工具、文件顺序和任务文件读取路径。完整外部业务方上传下载待验。 | `test_task_image_tool`、`test_task_mode_submit`、`test_task_mode_view`、`test_task_mode_endpoints` |
| F028 AC-16 | 全部成图交付 | 验证多图按序返回、去重及空响应、损坏或保存失败时整批失败。实际浏览器下载待验。 | `test_image_generation`、`test_image_tool_files`、`AssistantRuntimeAttachments` |
| F028 AC-17 | 续改与原图 | 修复重新选入成图后误当原图和同批次跨时间戳误选。验证唯一上一版、原商品图及多张先选择。 | `test_image_tool_files`、`assistantRuntimeFiles` |
| F028 AC-18 | 重开与归属 | 修复切换会话残留附件。重新核验已保存的文件、会话和批次。调试与一次性运行按原边界隔离。 | `test_workspace_service`、`test_runtime_api`、`assistantRuntimeFiles` |
| F028 AC-19 | 整组失败 | 修复上传失败仍可通过引导词发送及选中版本被替换。空列表、缺项、调序、损坏或超限时阻止提交。 | `test_image_generation`、`test_image_tool`、`AiChatInput`、`TestChat.runtimeFiles` |
| F028 AC-20 | 能力限制 | 核对未登记模型、旧入口和上游拒绝的处理。未确认编辑能力时不降级，目标服务实际限额待验。 | `test_image_generation`、`test_work_image` |
| F028 AC-21 | 发送前撤权 | 计费准备期间撤权现会停止请求且不结算。另测跨主体、工具关闭和版本变化。生产权限与外发策略待联调。 | `test_image_generation`、`test_e2e_image_references`、`test_tool_executor_permissions` |
| F028 AC-22 | 中断和未知结果 | 区分未提交、明确失败、结果未知和已保存。修复 Work 超时提示，验证取消后查询及恢复原结果。 | `test_image_generation`、`test_work_image` |
| F028 AC-23 | 重投和结算 | 同一投递使用同一操作，新任务与新步次分开。补测助手未发布对象的恢复和工作流重建后调用一次、结算一次。 | `test_mcp_resume`、`test_assistant_runtime`、`test_e2e_mcp_user_oauth` |
| F028 AC-24 | 内容保护 | 工作流输入日志不再附带图片签名链接。核对配置掩码、模型短引用、私有文件登记和安全报错。完整客户日志与导出待查。 | `test_image_tool`、`test_image_generation`、`test_work_image` |

## F029 远程 MCP 用户 OAuth

[规格](029-mcp-user-oauth/spec.md) · [修订设计](029-mcp-user-oauth/design.md) · [联调清单](029-mcp-user-oauth/e2e-checklist.md) · [部署与回退](029-mcp-user-oauth/deployment.md)

| 验收项 | 核对内容 | 主仓结论与边界 | 测试或实现定位 |
|---|---|---|---|
| F029 AC-01 | 服务认证方式 | 确认管理端只保留服务身份和用户 OAuth 两种方式，作用于整组工具，聊天入口没有切换身份的参数。 | `EditMcp`、`McpOAuthEditor`、`test_mcp_oauth` |
| F029 AC-02 | 旧服务兼容 | 旧服务仍走原有传输。验证静态配置、刷新、错误处理和个人模式旧客户端拒绝。真实存量升级待验。 | `test_parse_mcp_schema_errors`、`test_mcp_refresh_errors`、`test/mcp_manage` |
| F029 AC-03 | 受信地址与草稿 | 验证受信 HTTPS、固定回调、密钥未填可保存。修复环境补齐人员登记后旧草稿无法继续发现。 | `test_mcp_oauth`、`McpOAuthEditor` |
| F029 AC-04 | 发现与密钥 | 核对授权方、范围、用途、客户端登记和密钥只写。确认切换后不会复用静态凭据。 | `test_mcp_oauth`、`McpOAuthEditor` |
| F029 AC-05 | 失败保留线上版 | 验证不受信地址、缺少映射、不完整登记、目录异常和旧版本仍可用。第三方实际回调待验。 | `test_mcp_oauth`、`McpOAuthEditor` |
| F029 AC-06 | 本人预览 | 修复预览途中退出仍能写入目录。校验本人、账户掩码、目录只读及范围补充。 | `test_mcp_oauth`、`McpOAuthEditor` |
| F029 AC-07 | 确认发布子集 | 修复旧页面确认了更新后的清单。按预览修订号发布子集，调用前再比对目录。 | `test_mcp_oauth`、`McpOAuthEditor` |
| F029 AC-08 | 身份与版本变更 | 补充切回服务身份时的版本确认。核查影响应用、旧连接、待回调和待处理操作失效。 | `test_mcp_oauth`、`EditMcp` |
| F029 AC-09 | 作者与用户隔离 | 检查助手绑定仅保存工具引用，预览凭据不转运行连接。跨账号测试通过，真实复制、分享和导出待验。 | `AssistantExecutionAdmission`、`test_mcp_oauth`、`test_e2e_mcp_user_oauth` |
| F029 AC-10 | 入口与工具权限 | 修复调试和正式助手撤除工具后旧卡片仍可授权。撤权、停用、过期及未发布均重查。 | `test_e2e_mcp_user_oauth`、`test_mcp_pending` |
| F029 AC-11 | 首次请求 | 验证保留原问题，卡片展示服务、用途和范围，未连接时第三方业务调用为零。 | `McpPending`、`test_e2e_mcp_user_oauth` |
| F029 AC-12 | 浏览器授权 | 修复切会话后仍打开旧授权页。前端只打开受信流程返回的 HTTPS 链接。真实账号选择和同意页待联调。 | `McpPending`、`test_mcp_oauth` |
| F029 AC-13 | 取消、拒绝和迟到 | 验证取消、超时、拒绝、重复回调和新请求覆盖旧授权。浏览器手动关页与到期交互待验。 | `test_mcp_oauth`、`test_mcp_pending` |
| F029 AC-14 | 可信本人核验 | 验证企业、人员来源、稳定外部标识和唯一性。错误账号不能覆盖已有连接。真实试点映射待验。 | `test_mcp_oauth` |
| F029 AC-15 | 回原会话 | 核验回调只建连接、脱敏展示、主动继续与暂不查询。Work 服务端会话已测，桌面回跳另验。 | `McpPending`、`test_e2e_mcp_user_oauth` |
| F029 AC-16 | 只执行一次 | 校验冻结参数、卡片所有权和原子领取。并发点击、跨账号和刷新均不得产生额外业务请求。 | `test_mcp_pending`、`test_e2e_mcp_user_oauth` |
| F029 AC-17 | 写操作确认 | 连接和业务确认分开。修复确认阶段凭据过期后无法继续，重新连接须再次核对内容。 | `test_mcp_pending`、`test_e2e_mcp_user_oauth` |
| F029 AC-18 | 工具及助手恢复 | 修复跳过模型汇总、丢并行工具、重复暂停取旧答案以及停止后仍可授权。检查前序文件、批次、消息和单次调用。独立 Worker 待验。 | `test_assistant_runtime`、`test_mcp_resume`、`test_e2e_mcp_user_oauth` |
| F029 AC-19 | 连接复用范围 | 核对同员工同生效版本的读请求不重复授权，版本、租户、目标服务或企业变化不能沿用。 | `test_mcp_oauth`、`test_e2e_mcp_user_oauth` |
| F029 AC-20 | 并发员工隔离 | 新增两名员工并发测试，核对第三方实际接收的身份和各自结果。真实 A-102、B-208 及数据权限待试点。 | `test_simultaneous_employee_queries_keep_separate_accounts`、`test_e2e_mcp_user_oauth` |
| F029 AC-21 | 业务拒绝 | 校验普通拒绝与凭据过期分流，保留其他能力。真实撤销关单后继续读取待验。 | `test_write_confirmation_challenge_and_ambiguous_result`、`test_mcp_pending` |
| F029 AC-22 | 增量范围 | 补齐新增范围、用途和上限提示。仅明确缺范围时允许补充一次。拒绝、越界或仍不足则停止。 | `test_mcp_oauth`、`test_mcp_pending`、`McpPending` |
| F029 AC-23 | 无本人入口 | 核对缺失有效平台会话时拒绝，不能退到固定身份。核查匿名、应用密钥、定时入口与 Work 的身份来源。 | `mcp_turn`、`test_mcp_pending`、`test_e2e_mcp_user_oauth` |
| F029 AC-24 | 本人断开 | 隔离本人连接列表。核对断开改变连接代次，尚未发送的操作不能继续，其他员工不受影响。 | `ConnectionsPane`、`test_mcp_oauth`、`test_mcp_pending` |
| F029 AC-25 | 远端撤销 | 核对本地先失效、远端撤销结果和未确认时的提示。再次连接需本人核验。 | `ConnectionsPane`、`test_remote_revoke_failure_and_callback_race_cannot_restore_old_generation` |
| F029 AC-26 | 续期 | 验证并发只刷新一次，暂时故障保留连接，授权失效时重新连接。 | `test_mcp_oauth`、`test_mcp_pending` |
| F029 AC-27 | 退出和切换 | 实测平台会话 Cookie 回调与退出，检查旧卡片、旧预览和迟到授权。正常退出不清除其他有效连接。 | `test_mcp_oauth`、`test_mcp_pending`、`McpPending` |
| F029 AC-28 | 停用与撤权 | 删除服务时清理凭据和待回调事务。发送前重新核对员工关系与权限，实测迟到续期不能恢复连接。撤权传播时限待双方约定。 | `test_mcp_oauth`、`test_e2e_mcp_user_oauth` |
| F029 AC-29 | 未知结果 | 校验写入超时进入未知，提示核实，不自动重发。工作流旧检查点与重复领取不能再次执行。 | `test_mcp_pending`、`test_mcp_resume`、`McpPending` |
| F029 AC-30 | 凭据与审计 | 验证错配回调、非登记目标、凭据回显拦截和加密状态。队列只带标识。完整审计链与真实导出待验。 | `test_mcp_oauth`、`test_e2e_mcp_user_oauth`、`test_mcp_resume` |

## 回归结果及未决验证

- 后端定向 273 项通过，另有 9 个子测试通过。扩展组 903 项通过、9 项失败。另一路 OAuth 扩大回归 237 项通过、5 项失败，和前述 9 项重合 2 项。按完整 pytest 用例标识排序，两组失败分别与原始基线一致，共 12 个不同的既有失败项。没有改动这些失败断言。详情及复跑范围见[验证记录](tools-validation.md)。
- 本地按 CI 范围分组运行租户、引导、自检、工作流、记忆和开放接口，3270 项通过、24 项跳过。管理端、应用端、共享聊天共 94 套 703 项通过。各组有交集。已查类型、ESLint、三语构建及一致性、Ruff、架构守卫和部署清单。远程 CI 未执行。
- 自检按本分支 `validate.py --affected` 对应关系复查，图像为 APP-007 与 E2E-071，MCP 为 APP-011、APP-028 与 E2E-072。原交接中的历史编号仅供查阅。自动自检不使用员工凭据执行业务。
- 前端与测试负责人按两份清单复核浏览器交互、上传取消、重开会话、导出及真实模型。独立桌面客户端由桌面负责人按 [Work 对接说明](tools-desktop-integration.md) 接入本地选图、同会话授权回跳与取消。
- 部署与后端负责人验证 MySQL、DM8、真实 Redis、对象存储、独立 Celery 进程恢复和账本。试点管理员与第三方负责核实账号映射、工单权限、回调、撤销与停用时限。39 个 QA 业务用例仍待执行。
