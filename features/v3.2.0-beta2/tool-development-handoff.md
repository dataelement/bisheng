# 毕昇 3.2 beta2 · 图像生成参考图与 MCP 用户授权开发交接

> **归档说明**　下文保留交接包原始阶段及操作建议。2026-12-30 用户已确认两份规格及设计，本轮仅在主仓开发。当前进度以[验证记录](tools-validation.md)、[图像生成任务](028-image-generation-references/tasks.md)、[授权任务](029-mcp-user-oauth/tasks.md)和[桌面对接说明](tools-desktop-integration.md)为准。

**交接日期**　2026-12-30　　**阶段**　两份 Full SDD 规格已按仓库清单复核，待用户确认。尚未进入正式设计、任务拆解或实现。

> **给新 Agent 的第一条指令，可直接复制**
>
> 请接手毕昇 F028 和 F029。先读这份交接、两份 spec 和版本契约，核对目标分支。沿用已确定的产品范围。先检查交接消息中是否已明确确认两份规格。未确认的规格先提交给我确认，已确认的按仓库 Full SDD 进入各自设计评审。两项可并行，分别记录验收证据。不要把个人 OAuth 接到图像服务，也不要改 Gateway 登录。先报告分支、差异与需要我裁定的实质问题，不重复询问文中已确定的产品选择。

## 1. 先读什么

| 需求 | 必读规格 | 业务原文及原型 | 交付判据 |
|---|---|---|---|
| F028 | [图像生成支持参考图](028-image-generation-references/spec.md) · 24 条 | [飞书 4.6](https://dataelem.feishu.cn/wiki/MdU0wJ5p9ihLxeknVuTcbUZ7ntg#NophdiFKZo30n5xWDZLcJcYZngf) | 图像服务实际收到所选原件，正确成图能回到会话并交给下一位助手。 |
| F029 | [MCP 工具支持用户 OAuth 授权](029-mcp-user-oauth/spec.md) · 30 条 | [飞书 4.7](https://dataelem.feishu.cn/wiki/MdU0wJ5p9ihLxeknVuTcbUZ7ntg#DGGud5GoXo19Vux8I9Pc0FvQnUd) | 第三方能核对真实操作人。员工的可见数据和业务操作由第三方逐次决定。 |

1. 读目标工作树的 `AGENTS.md`、[SDD 指南](../../docs/SDD-Guide.md)、[架构约束](../../docs/constitution.md)、[已知问题](../../docs/agent-pitfalls.md)、[beta2 契约](release-contract.md) 和 [beta1 继承约束](../v3.2.0-beta1/release-contract.md)。修改具体模块前再读该目录的指令。编码前按本次用户给出的仓库要求读核心 Ponytail。
2. **离线材料**随交接包提供，均保留原相对目录。合并稿 `docs/PRD/图像生成参考图与企业员工身份调用/产品需求.md` 的 4.1、4.2 分别对应飞书 4.6、4.7。其 `assets/` 内的六张原图已在飞书逐张刷新核实。无飞书权限时可直接看离线稿。
3. 两份补充 PRD 是 `docs/PRD/图像生成与会话图片编辑PRD.md` 和 `docs/PRD/工具按用户身份调用PRD.md`。早期提案 `docs/architecture/proposals/2026-12-22-image-generation-edits.md`、`2026-12-22-tool-user-identity.md` 只供理解方案和踩坑记录。提案基于旧提交，拟增路径、参数和表不能当成已存在的实现。上述材料在原工作区尚未入库，全新检出请配合交接包阅读。
4. 需求取舍以用户最后明确的决定为先。规格确认后按各自 AC 验收。旧 PRD 的 AC 编号与新规格不通用，跨文档引用必须写成“F028 AC-03”或“F029 AC-03”。协议参数和方案细节在正式设计中落档。

### 1.1 需求和验收索引

下表按飞书场景检索。每行编号只引用该行所属规格，供设计和后续用例查找。

| 原文章节 | 规格 | 验收编号 |
|---|---|---|
| 4.6.1 配置与 4.6.5 名称兼容 | F028 | AC-01、AC-02、AC-03、AC-04 |
| 4.6.2 对话选图、交付和继续编辑 | F028 | AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-16、AC-17、AC-18 |
| 4.6.3 业务助手、4.6.4 工作流、4.6.5 外部任务 | F028 | AC-11、AC-12、AC-13、AC-14、AC-15 |
| 4.6 跨入口的失败、隔离和计费 | F028 | AC-19、AC-20、AC-21、AC-22、AC-23、AC-24 |
| 4.7.1 认证方式和 4.7.2 双方接入 | F029 | AC-01、AC-02、AC-03、AC-04、AC-05、AC-06、AC-07、AC-08、AC-09 |
| 4.7.3 首次授权、本人核验与继续执行 | F029 | AC-10、AC-11、AC-12、AC-13、AC-14、AC-15、AC-16、AC-17、AC-18 |
| 4.7.4 连接管理、复用和隔离 | F029 | AC-19、AC-20、AC-21、AC-24、AC-25、AC-27 |
| 4.7.5 异常处理、补充授权与安全 | F029 | AC-22、AC-23、AC-26、AC-28、AC-29、AC-30 |

## 2. 工作树与下一步

- **发布线**　`origin/feat/3.2.0-beta2`。2026-12-30 通过远端查询核对到 `038058bb16945d5d807faf80c45c337f06eb684b`。本文的“现状”指这个提交的静态检查结果。原主工作区在旧 `main`，不要切换或清理它。
- **同机接手**　进入仓库根目录下的 `.worktrees/sdd-beta2-tool-specs`，本地分支 `feat/3.2.0-beta2-028-029-tool-specs`。两份 spec、本文和契约增量为本地工作区文件，未提交、未推送。仅检出分支不会带出未提交文件。
- **异机接手**　将交接包解压到仓库外。先看包内本文，再从最新 beta2 建独立工作树，确认编号未占用后复制两个 Feature 目录和本文。用包内 `release-contract.patch` 在目标树执行 `git apply --check` 再按实际差异合入四处登记。冲突时仅合入本次新增行并校对引用，保留其他人的版本登记。包内契约与规范是只读快照，勿整包覆盖工作树。
- **开始前核实**　记录当前发布线、分支和工作树，查看自上述基线以来相关变动。若编号已占用，同步改目录、交接、契约、文档链接和引用，不能覆盖已有功能。两项独立提交时分别带上本特性对应的契约行。共享树不做全库清理、还原、暂存或切换。

```sh
git status --short --branch
git worktree list
git fetch origin feat/3.2.0-beta2
git rev-parse origin/feat/3.2.0-beta2
git ls-tree --name-only origin/feat/3.2.0-beta2:features/v3.2.0-beta2
git diff --stat 038058bb16945d5d807faf80c45c337f06eb684b origin/feat/3.2.0-beta2 -- features/v3.2.0-beta2 src/backend src/frontend
```

**本轮 Discovery 依据**　用户已将需求收敛到“一个工具加一个参考图输入”和“远程 MCP 只保留服务身份、用户 OAuth 授权”。上述结论已经连续写入 PRD，不能把原型中的文字差异或早期三种认证草案重新解释成待选方案。本轮没有替用户签署任何规格或设计。

| 节点 | 接手动作 |
|---|---|
| 规格确认 | 两份 spec 已对照各自 PRD、版本契约及 `.claude/skills/sdd-review/references/spec-checklist.md` 复核。若改动需重新运行 `/sdd-review <Feature 目录> spec`。保留真实的用户确认记录，单项确认可单独推进。 |
| 设计确认 | 分别用 `features/_templates/design.md` 编写设计，写清现状、决策依据、备选、已知坑和对外契约。执行 `/sdd-review <Feature 目录> design`，逐项核对宪法并等待用户确认。 |
| 测试与计划 | 设计确认后，按模板生成并校验 `test-cases.md`，包括八列表头、用例与 AC 对应、数据准备和未决环境。再写 `tasks.md`，逐项追溯完整 AC，记录自检影响，执行 `/sdd-review <Feature 目录> tasks`。 |
| 实现与验收 | 逐任务运行 `/task-review`，完成后执行 `/e2e-test` 和相对实际目标发布线的 `/sdd-code-review`。推翻已确认的 AC 或设计决策须重新确认。区分本地单测、真实服务联调、部署与最终验收。 |

## 3. F028 交给下一位开发者的关键事实

### 3.1 对外约定

- **同一资源**　原始工具名 `image_generation`，桌面端对模型注册 `mcp__bisheng__image_generation`，前缀只加一次。存量 `dalle_image_generator` 和 `mcp__bisheng__dalle_image_generator` 仅用于兼容已识别的预置资源。旧 ID、权限、计费和历史绑定继续生效，不能按同名命中其他工具。
- **只加一个选填参数**　保留必填 `query`。新增 `image_refs`，值为本次运行可用的有序图片引用。省略表示文生图，显式空列表或已绑定却无文件须阻止。授权、顺序和原件版本由运行环境核对。不能把任意网址、绝对路径或内联图片编码当引用。
- **调用示例**　用户先选商品图，再选背景图。以下为目标形状，编号只在示例运行中有效。

```json
{"query":"把图1的水杯放到图2的沙滩上，保留杯身标志","image_refs":["img_01","img_02"]}
```

- **模型适配**　纯文字保留现有生成请求。带图首个联调样例为用户指定的 `gpt-image-2.5-flare` 兼容服务与 `/v1/images/edits`。服务可用性、多图表单、数量、格式、容量、代理及超时仍需拿目标环境验证。不能把当前输出保护值当成输入限制，不得自动把失败的修图请求转给其他服务。
- **外部 Agent**　沿用同一个获准主体的工作台任务。先取 `GET /api/v2/workstation/config?run_mode=task` 中的模型及工具子项，使用同一项的 `id` 和 `tool_key`。逐图 `POST /api/v2/knowledge/upload`，再向 `POST /api/v2/workstation/chat/completions` 提交 `run_mode=task`、`execution=async`、时间、主模型、提示词、有序 `files` 与指定的 `tools`。由 `GET /api/v2/workstation/tasks/{task_id}` 的 `result.files` 取成图，经该任务的 `/files/{file_id}` 下载。外部 Agent 无需生成 `image_refs`。这些任务入口已存在，内部为图像工具传原件和交付成图仍须实现。

### 3.2 从哪些位置核查

下表后端路径相对 `src/backend/`，行号仅供定位。平台前端相对 `src/frontend/platform/src/`，用户端相对 `src/frontend/client/src/`。

| 位置 | 本次核对结果与设计时要解决的问题 |
|---|---|
| `bisheng_langchain/gpts/tools/image_generation/tool.py` 的 `ImageInput`、`_run`、`_arun`，`bisheng_langchain/gpts/load_tools.py`，`bisheng/database/data/t_gpts_tools.json` | 当前只收文字，走生成端点。同步检查类型声明、种子、加载白名单、历史数据库中的工具定义和异步透传。 |
| `bisheng/tool/domain/services/executor.py` 的 `_init_preset_tool`、`_current_image_tool`、`_image_uploader` | 调用前会重建图像工具，现有上传回调返回链接。设计须覆盖同步与异步两条路径、重建后的安全读写、原件检查与计费顺序，以及实际文件交付。 |
| `bisheng/workstation/domain/services/direct_attachments.py`、`bisheng/linsight/domain/services/tool_assembly.py`、`bisheng/assistant/domain/services/runtime_service.py` | 附件可能异步写入，工作台有固定与按需装配。原有上游文件导入可能跳过失败项。已指定的参考图必须齐全，一次性助手运行仍遵守原留存规则。 |
| `bisheng/workflow/nodes/input/input.py`、`agent/agent.py`、`tool/tool.py`，平台 `util/flowUtils.ts` 和 `pages/BuildPage/flow/FlowNode/component/SelectVar.tsx` | 已有图片输入与上游文件。核对 `dialog_image_files`、`input_files`、`parse_tool_input`、`parse_log`。防止列表变成字符串或日志替代文件。下游需要可绑定的有序「结果图片」，同时保留旧文字输出。 |
| `bisheng/open_endpoints/api/endpoints/workstation.py`、同目录 `knowledge.py`，`bisheng/open_api/domain/services/task_mode_service.py` | 已有上传主体校验、工具配对检查，任务领取依赖 `final_files`。仅在回答正文中给出图片链接无法通过验收。 |
| 用户端 `components/Chat/Input/AttachmentBar.tsx`、`pages/appChat/components/InputFiles.tsx`，平台 `pages/BuildPage/tools/ToolSet.tsx` | 对照日常对话、助手、工具设置的实际入口。核对图序、同名消歧、只在指定时发原图、成图预览与历史再编辑。 |

**先验证的两条链路**　用获准的黑白合影，分别经纯文字和视觉主模型发起上色，核对实际收到的原件与新文件。再按「商品图 + 背景图 → 海报 → 排版助手」跑通多图、换序、批次隔离及文件复用。将其中一张撤权后，观察外发和扣费均为零。随后补齐桌面、外部任务、多图交付、超时与重复投递证据。此建议不裁减任何 AC。

## 4. F029 交给下一位开发者的关键事实

### 4.1 谁负责什么

| 参与方 | 需要提供或完成的工作 |
|---|---|
| 毕昇管理员 | 新建远程服务，选择用户 OAuth，保存草稿，核对授权方与用途。复制当前环境完整回调地址，交给第三方登记。回填客户端 ID 和按需提供的密钥，用本人账号验证并只读预览，确认工具清单后启用。 |
| 第三方授权系统 | 公布可信授权信息，分别为测试、生产登记毕昇客户端和精确回调。支持授权码与 PKCE，提供登录和同意页面、面向目标服务的个人访问凭据，明确核验员工、续期、撤销及停用的方式和生效时限。 |
| 毕昇运行侧 | 按发起员工执行平台工具准入、本人核验和连接保管。仅向对应服务发送本人获发的令牌。连接后等待原用户继续，写操作仍有独立确认。个人授权失败永不回退到共享身份。 |
| 第三方 MCP 服务 | 提供受保护资源信息，核验签发方、令牌适用服务、有效期及范围，把账号映射到企业员工。按真实身份检查工具目录、每次操作和数据范围，提供可与毕昇调用编号核对的测试记录。 |

**身份怎么传**　OAuth 模式下，第三方授权系统为本人访问目标服务签发访问令牌，毕昇服务端调用对应 MCP 服务时使用 `Authorization: Bearer <该服务的用户访问令牌>`。不把用户 ID 当作证明，也不把毕昇会话、Gateway 登录令牌或其他服务令牌透传给 MCP。第三方已有登录态可能简化登录，不能据此跳过本人核验和用户授权。

**本人核验举例**　毕昇用户 U17 和第三方工单账号 A53 必须能通过可信关系同时对应甲公司的员工 P82。只证明 A53 同意授权还不够。需要试点方说明企业标识、稳定人员标识、匹配来源、停用及变更通知。姓名、邮箱相同或自填工号均不能代替关联证据。无可信依据时阻止激活，保留原有效连接。

**协议核对**　以客户实际协商版本和锁定 SDK 为准。核对受保护资源发现、受信授权方、目标资源限制、授权码一次性校验、PKCE S256 和追加授权范围。参考 [MCP 授权规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) 与 [OAuth 安全最佳实践 RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html)。预注册服务端客户端和远程 HTTPS Streamable HTTP 是提案的试点组合，既有服务身份仍需兼容原支持的传输。

### 4.2 当前入口与风险

本表后端路径相对 `src/backend/bisheng/`。

| 位置 | 本次核对结果与设计时要解决的问题 |
|---|---|
| 平台 `pages/BuildPage/tools/EditMcp.tsx`，`tool/api/tool.py`，`tool/domain/services/tool.py` 的 `parse_mcp_schema`、`refresh_mcp_tools` | 现状按配置解析并实际连服务列目录，测试入口可执行工具，刷新能写公共目录。草稿、只读个人预览和确认发布必须分开，切勿借用测试接口关单。 |
| `tool/domain/services/read_projection.py`、`user/domain/models/user.py` | 已有密钥掩码和同地址配置恢复逻辑。检查跨模式或换目标时不会复用旧凭据。用户的外部标识可以为空，需核对人员来源和租户关系。 |
| `tool/domain/services/executor.py` 的 `_init_mcp_tool`、`_ensure_use_permission_async`，`mcp_manage/manager.py`、`mcp_manage/clients/base.py` | 现有出站客户端按工具组静态配置初始化，只解析首个服务，支持 SSE 与 Streamable HTTP，禁用 stdio。部分异常被转成字符串。须保留本人上下文，区分未连接、凭据过期、明确要求补充范围、业务拒绝和结果未知。 |
| `api/services/assistant_agent.py`、`linsight/domain/services/tool_assembly.py`、`workflow/nodes/tool/tool.py`、`workflow/nodes/agent/agent.py` | 跟踪真实发起人、调试者、固定工具、按需加载、技能依赖和同步节点。不能把资源创建者、服务账号或工作流默认用户当作实际员工。 |
| `workflow/graph/graph_engine.py` 的等待与恢复分支，`worker/workflow/tasks.py` 的 `continue_workflow` | 现有续跑重点处理输入和需用户输入的输出节点。还需设计工具或助手内部暂停、释放执行资源、跨进程恢复、校验原请求与防重。授权后不能从头重跑。 |
| `src/backend/uv.lock` 的 MCP SDK 1.30.0 | 核查安装版本对初始化、自动刷新、重定向、补查目录和业务重试的实际行为。重点防止把网络超时或授权恢复变成第二次写入。 |

**首轮联调**　用主管发布报修助手，小王和小李均无历史连接，各自只分配 A-102 和 B-208。核对授权前业务调用为零、同意后待确认、本人继续一次、跨助手复用、并发互不串号。保留查询权但撤销关单权，确认拒绝后没有授权循环。再试断开与并发续期、关单超时、重复回调、跨租户、工作流恢复和模式切换。用第三方真实操作人、状态和调用次数交叉核对，不能只看聊天回答。

**用词差异**　飞书首次连接说明使用「暂不连接」，原型和离线稿使用「取消」，均指不建立新连接。「暂不查询」发生在连接成功后，应保留连接。验收按这两种行为区分，界面文案在设计时统一。

## 5. 两个需求如何并行

| 共同接触点 | 协作约定 |
|---|---|
| `ToolExecutor` 和工具组 | F028 负责图像工具名称兼容、授权文件和费用。F029 负责第三方远程 MCP 出站身份。共享入口保持原用户、租户、工具 ID 和原有权限。避免整文件覆盖或两个功能各自重写初始化。 |
| 工作台、工作流、前端 | F028 传递原件与成图。F029 保存待本人确认的操作。一起验证「先生成海报，再请求工单服务」暂停恢复时不重复生图、不重复扣费、不借用作者身份。 |
| Desktop Work | `src/backend/bisheng/dsh/work_mcp.py` 是入站桥，`dsh/domain/services/work_capabilities.py` 和 `capability_catalog.py` 负责可见工具及调用名。不要与毕昇调用第三方的出站 MCP 混淆。图像传输与 OAuth 返回会话都需核对桌面适配。 |
| 分仓协作 | 独立桌面仓库本机目录 `../bisheng-work`（相对主仓根目录），只读参考本地 `origin/v1.8.0@2cd42368` 的 `packages/dsh-desktop-enterprise/work-capabilities.js`、同包 `desktop/work-mcp.ts` 和 `test/enterprise-work-capabilities.test.js`。注册处已加前缀，调用传原名。核对请求容量、Work 60 秒和客户端 65 秒时限、授权回跳与取消。桌面目标分支仍须在开发前核实。 |

### 回归与证据

- **F028**　从 `src/backend/test/` 的 `tool/test_image_generation.py`、`workstation/test_image_attachment_workspace.py`、`workflow/test_assistant_runtime.py`、`open_api/test_task_mode_submit.py`、`open_api/test_task_mode_view.py`、`open_api/test_task_mode_endpoints.py` 进入。补验证上游实收图序、成图文件、旧名与越权、费用次数和恢复行为。
- **F029**　从同目录 `tool/test_parse_mcp_schema_errors.py`、`tool/test_mcp_refresh_errors.py`、`mcp_manage/test_langchain_tool.py`、`mcp_manage/test_stdio_disabled.py`、`selfcheck/checks/test_app.py` 和平台 `EditMcp.test.tsx` 进入。补受控授权服务与真实试点两层证据，覆盖两用户并发、错误账号、断开竞态、业务拒绝与写操作防重。
- **共同回归**　覆盖 `tool/test_tool_executor_permissions.py`、`tool/test_tool_executor_billing.py`、`workstation/test_unified_tool_assembly.py`、`dsh/test_work_capabilities.py`、`dsh/test_capability_catalog.py`。按仓库规则补 Web、桌面和工作流端到端验证，MySQL 与达梦兼容、跨租户、跨进程恢复和敏感信息检查均需写入设计。
- **部署自检**　按 SDD 指南 1.2 运行 `git diff --name-only <实际基线> | python3 docs/deploy-checklist/validate.py --affected`。同时检查 `docs/deploy-checklist/v3.2.0/` 的 `checks.json`、`e2e.json` 和 `src/backend/bisheng/selfcheck/domain/checks/app/tools.py`。关注 F028 的 APP-007、E2E-070，F029 的 APP-011、APP-028、E2E-071。当前纯文字生成不能证明带图可用，自动自检不得借员工授权。受影响项随实现同步更新。
- **外部前提**　准备获准外发的样图和受控图像服务、可登记回调的第三方测试租户、两人账号关联、权限可调的测试工单及撤权时限。没有真机或客户环境仍可完成设计和受控测试，交付时单列未验证项及负责人，不把模拟通过当作客户联调通过。

本轮只做文档、静态核对和规格审查。未改业务代码，未运行产品测试，未验证模型服务、第三方系统或客户部署。
