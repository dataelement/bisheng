# Platform 后台表单页面盘点（BuildPage + 共享组件）

> 只读源码盘点；未操作浏览器。以下均为可在后台 UI 打开的表单、配置面板或弹窗入口。条件指触发/显示条件，便于后续 Computer Use 按路径截图。

## BuildPage 页面/弹窗

| 入口 | 源码 | 表单内容/触发条件 |
|---|---|---|
| 新建/编辑助手或工作流 | `src/frontend/platform/src/pages/BuildPage/CreateApp.tsx:277-325` | 父组件通过 ref `open(type)` / `edit(type, flow)` 打开；头像上传、名称、描述；编辑工作流且 Pro 时显示 `AssistantSetting` 安全配置。 |
| 快速创建助手 | `src/frontend/platform/src/pages/BuildPage/assistant/CreateAssistant.tsx:116-140` | 创建助手动作打开 Dialog；名称、角色/任务文本。 |
| 编辑助手 | `src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/EditAssistantDialog.tsx:91-123` | 编辑动作打开 Dialog；名称、描述；由 assistant 编辑页触发。 |
| 助手自动提示词 | `assistant/editAssistant/AutoPromptDialog.tsx:162-241` | 自动提示词功能打开大 Dialog；提示词与引导文本 Textarea。 |
| 助手 Prompt 编辑 | `assistant/editAssistant/Prompt.tsx:42-49` | 点击 Prompt 区域触发 Dialog；Textarea，`canEdit` 且未流式生成时可编辑。 |
| 助手高级设置 | `assistant/editAssistant/Setting.tsx:80-332` | 编辑助手设置面板；数字输入、Textarea、文件上传、Switch 等。 |
| 助手模型/温度 | `assistant/editAssistant/ModelSelect.tsx:19`、`Temperature.tsx:14` | 设置区渲染 Select、Slider；进入助手编辑页即可见，受模型配置/权限影响。 |
| 创建模板 | `src/frontend/platform/src/pages/BuildPage/CreateTemp.tsx:81-103` | 模板管理页点击创建；名称、描述。 |
| 工具配置总弹窗 | `tools/ToolSet.tsx:111-` | 工具编辑动作打开 Dialog；根据 `toolKeys` 显示 Web Search 等具体配置。 |
| 工具测试/编辑 | `tools/EditTool.tsx:102-`、`:286-` | 测试弹窗含输入/结果；工具编辑含名称等字段。 |
| Web Search（内置） | `tools/builtInTool/WebSearchFrom.tsx:419-451` | 选择搜索引擎/响应字段等，映射字段动态出现；工具配置弹窗内打开。 |
| Web Fetch | `tools/builtInTool/WebFetchForm.tsx:84-130` | URL/请求配置表单；工具配置弹窗内打开。 |
| Crawler | `tools/builtInTool/CrawlerConfig.tsx:46-109` | 爬虫 URL、深度/超时等字段；工具配置弹窗内打开。 |
| Email | `tools/builtInTool/EmailConfig.tsx:94-165` | 邮件服务器/收件人等输入及选择；工具配置弹窗内打开。 |
| Feishu | `tools/builtInTool/FeishuConfig.tsx:47-78` | 飞书凭据/参数；工具配置弹窗内打开。 |
| Bing Search | `tools/builtInTool/BingSearch.tsx:47-70` | API Key 等字段；工具配置弹窗内打开。 |
| Financial Data | `tools/builtInTool/FinancialData.tsx:32-47` | 金融数据配置；工具配置弹窗内打开。 |
| Tianyancha | `tools/builtInTool/Tianyancha.tsx:48-75` | 天眼查凭据/参数；工具配置弹窗内打开。 |
| SiliconFlow | `tools/builtInTool/SiliconFlowApiKey.tsx:43-59` | API Key 配置；工具配置弹窗内打开。 |
| Jina | `tools/builtInTool/JinaConfig.tsx:27-42` | Jina 配置字段；工具配置弹窗内打开。 |
| Image Generation | `tools/builtInTool/ImageGeneration.tsx:71-87` | 动态字段表单；工具配置弹窗内打开。 |
| Code Executor | `tools/builtInTool/CodeExecutor.tsx:298-325` | 执行器类型/密钥等配置；工具配置弹窗内打开。 |
| OpenAPI Schema / Request | `tools/OpenApiSchemaInput.tsx:50-65`、`OpenApiRequestFields.tsx:51-98` | URL 或 Schema 文本、请求字段动态输入；导入/调用 OpenAPI 工具时显示。 |
| OpenAPI Authentication | `tools/OpenApiAuthentication.tsx:39-42` | 参数名、API Key 密码输入；OpenAPI 工具认证配置时显示。 |
| 自定义 Web Search | `tools/builtInTool/CustomWebSearch.tsx:84-124` | 操作、媒体类型、请求 JSON、响应映射与测试查询；选自定义搜索工具时显示。 |
| 工作流节点参数 | `flow/FlowNode/Parameter.tsx:75-235` | 按节点参数类型动态渲染 Input、Select、多选知识库、Slider、Switch、代码输入、文件输入等；进入 `/flow/:id` 编辑并选中节点。 |
| 节点变量/输入表单 | `flow/FlowNode/component/InputFormEditor.tsx`、`InputFormFields.tsx`、`InputFormItem.tsx` | 节点输入表单编辑器；节点类型/版本决定字段。 |
| 工作流运行时输入表单 | `flow/FlowChat/InputForm.tsx:21-35` | 工作流运行产生 `inputForm` 且 `canExecute` 时，在聊天区显示文本、文件、单/多选字段。 |
| 工作流 Header 弹窗 | `flow/Header.tsx:423-471` | 切换已发布版本或离开未保存编辑时触发确认 Dialog；非业务表单但需截图覆盖。 |
| 部门知识库策略 | `bench/DepartmentKnowledgeSpaceManagerDialog.tsx:245-` | 管理入口打开 Dialog；部门/知识空间选择与成员配置。 |
| 日常对话配置 | `bench/DailyChatConfig.tsx:83-260` | 配置页；大量 FormInput、Switch、Select、推荐应用/知识库设置。 |
| 组织知识库配置 | `bench/OrgKbConfig.tsx:183-237` | 搜索、Checkbox 列表选择知识库；在应用配置页打开。 |
| 知识库敏感策略 | `bench/KnowledgeSpaceSensitivePolicy.tsx:159-192` | Switch、Checkbox、词库 Textarea、文件上传；策略开启后显示。 |
| 订阅敏感策略 | `bench/SubscriptionSensitivePolicy.tsx` | 应用订阅相关策略设置；由订阅配置入口渲染，条件取决于 Pro/权限。 |
| 工作台敏感策略 | `bench/WorkbenchSensitivePolicy.tsx:193-254` | Switch、Checkbox、词库文本/文件上传；工作台策略入口。 |
| 工作台导入 | `dsh/WorkbenchImportDialog.tsx:149-197` | 管理权限 `canManage` 且点击导入；tgz 文件、多包批量导入、非批量显示名称。 |
| 插件市场导入/详情 | `dsh/PluginMarketPage.tsx:352-424` | 点击导入打开文件上传 Dialog；点击插件详情打开详情 Dialog。 |
| 安装策略 | `dsh/InstallPolicySettings.tsx:50-` | 管理配置中渲染多个 Switch；`policy` 存在且非 pending 时可操作。 |
| Hosted App 发布层级 | `hostedApp/publish/TierSelectCard.tsx:103-111` | 发布流程中的套餐/层级 Select；候选项过滤空 code 后显示。 |
| 发布版本说明 | `hostedApp/VersionReleaseNotes.tsx:12-24` | 点击版本说明触发只读 Dialog，不是编辑表单但应纳入页面扫描。 |

## 共享 components 中后台表单/弹窗

| 入口 | 源码 | 表单内容/触发条件 |
|---|---|---|
| 变量编辑弹窗 | `src/frontend/platform/src/components/VariablesComponent/VarDialog.tsx:75-134` | 变量管理点击新增/编辑；名称、最大长度、选项值等。 |
| 变量管理弹窗容器 | `components/VariablesComponent/index.tsx:112` | `openPop` 为真时挂载变量 Dialog。 |
| 权限配置主弹窗 | `components/bs-comp/permission/PermissionDialog.tsx:127-237` | 权限入口打开；成员/主体搜索、模型 Select、Checkbox；含嵌套授权 Dialog。 |
| 权限模式确认 | `components/bs-comp/permission/ModeHeader.tsx:180-217` | 切换权限模式时 `confirmOpen` 打开确认 Dialog。 |
| 技能上传 | `components/LinSight/skill/SkillUploadDialog.tsx:163-306` | 技能管理点击上传；文件选择、元数据/导入操作。 |
| 技能新建/编辑抽屉 | `components/LinSight/skill/SkillFormDrawer.tsx:178-205` | 技能管理点击新建或编辑；显示名、技能 ID、描述、内容 Textarea。 |
| 安全表单策略 | `components/Pro/security/FormSet.tsx:82-112` | 安全设置中渲染 Checkbox、词库/自动回复 Textarea。 |
| 安全表单查看 | `components/Pro/security/FormView.tsx` | 安全设置只读/查看视图，需从 AssistantSetting 流程进入。 |
| 流程设置字段 | `components/EditFlowSettingsComponent/index.tsx:44-48` | 流程编辑设置中名称、描述输入；通常由 Flow Header/设置按钮挂载。 |
| 聊天链接配置 | `components/bs-comp/apiComponent/ChatLink.tsx:190-207` | API/聊天链接设置中 Switch 与 Select。 |
| 部门/用户选择 | `components/bs-comp/selectComponent/DepartmentUsersSelect.tsx:223-377` | 权限/成员选择面板；Checkbox 多选，需从权限或成员入口打开。 |
| 标签选择 | `components/bs-comp/selectComponent/LabelSelect.tsx:186-189` | 标签下拉/面板中 Checkbox 与内联 Input 编辑标签。 |
| QA 知识选择 | `components/bs-comp/selectComponent/QaKnowledgeSelect.tsx:47-49` | 知识库/问答配置中单选或多选 Select。 |
| 应用/用户过滤器 | `components/bs-comp/filterTableDataComponent/FilterByApp.tsx:32`、`FilterByUser.tsx:41`、`FilterByUsergroup.tsx:18` | 后台列表筛选条件；Select 面板，不一定是提交表单。 |
| API 权限授权 | `components/bs-comp/permission/PermissionGrantTab.tsx:107-483` | 权限授权 Tab；模型 Select、主体 Checkbox、多项授权控件。 |
| 全员权限 | `components/bs-comp/permission/AllMembersPermission.tsx:44` | 权限页 Switch 控制全员授权。 |
| 表格列用户筛选 | `components/bs-comp/tableComponent/ColFilterUser.tsx:44` | 表格列过滤 Checkbox 面板。 |
| Key-value 编辑 | `components/keypairListComponent/index.tsx:59-69` | 键值对配置中动态 Input 行。 |
| 字典编辑 | `components/dictComponent/index.tsx:37` | 点击字典值进入内联 Input 编辑。 |
| LinSight 工具选择 | `components/LinSight/ToolUsageSelect.tsx:45` | 技能/工具配置 Select。 |
| 组织租户切换 | `components/HeaderTenantScope.tsx:114` | 顶部租户/管理范围 Select；切换后台数据范围。 |

## 扫描优先级建议

1. **高优先级可见表单**：CreateApp、CreateAssistant、EditAssistant、CreateTemp、ToolSet 及其内置工具、DailyChatConfig、PermissionDialog、SkillFormDrawer/UploadDialog、WorkbenchImportDialog。
2. **需先进入编辑上下文**：Flow 节点 Parameter/InputForm、Assistant Setting/Prompt/AutoPrompt、敏感策略、OpenAPI 动态字段。
3. **条件/只读弹窗**：Header 未保存确认、VersionReleaseNotes、Workbench/Plugin 详情、ModeHeader 确认。

该清单是源码入口与条件盘点，不代表每个入口在当前运行环境都有权限或数据；截图时应记录“未出现/无权限/无数据”而不是尝试提交表单。
