# Platform 后台表单页面只读盘点

> 范围：`src/frontend/platform/src/pages`，排除 `BuildPage/**`。本清单依据路由入口与源码中的 `<form>`、`DialogContent`、`Input/Select/Textarea`、上传/编辑状态等静态线索整理；**未执行 UI、未提交任何业务数据**。`候选` 表示源码存在可填写控件或表单弹层，实际是否显示取决于权限、列表数据、按钮点击和运行时状态。

## 路由入口

源码：`src/frontend/platform/src/routes/index.tsx:91-126`

| 模块/入口 | 路由 | 主要表单候选 | 条件 |
|---|---|---|---|
| 知识库 | `/filelib/create` | 创建知识空间 | `knowledge` 权限；新建入口 |
| 知识库 | `/filelib/:id/settings` | 知识空间设置、处理默认值、元数据 | `knowledge` 权限；需已有空间 |
| 知识库 | `/filelib/upload/:id` | 文件上传/解析步骤 | `knowledge` 权限；需空间与上传入口 |
| 知识库 | `/filelib/adjust/:fileId` | 文件解析调整 | `knowledge` 权限；需文件 ID |
| 知识库 QA | `/filelib/qalib/:id` | QA 库、新建/编辑 QA、导入 QA | `knowledge` 权限；需 QA 库 |
| 知识库 | `/filelib`、`/filelib/:id` | 文件/目录操作、标签、元数据、移动/复制 | `knowledge` 权限；需空间/文件数据 |
| 模型管理 | `/model/management` | 模型创建/编辑、自定义配置、上传 | `model` 权限 |
| 微调 | `/model/finetune` | 微调相关操作；资源查看弹窗非业务表单 | `model` 权限；依赖任务数据 |
| 系统 | `/sys` | 用户、角色、部门、OAuth 客户端、服务账号、品牌/主题、权限配置 | `sys` 权限；大量弹窗按 tab/按钮开启 |
| 审批 | `/approval` | 场景、流程、节点、路由、异常审批人、取消原因 | `sys` 权限；审批配置数据/操作入口 |
| 日志 | `/log` | 相似问题加入 QA 库、筛选/搜索 | `log` 权限；相似问题弹窗需操作入口 |
| 评测 | `/evaluation/create` | 创建评测 | `evaluation` 权限 |
| 数据集 | `/dataset` | 数据集相关弹窗/预览；需运行时入口判断 | `dataset` 权限 |
| 标注 | `/label`、`/label/:id` | 标注任务/应用选择、筛选 | `mark_task` 权限；任务数据 |
| 看板 | `/dashboard`、`/dashboard/:id` | 指标组件配置、筛选条件、格式设置、编辑器标题 | `board` 权限；编辑已有看板时弹窗出现 |
| 租户 | `/tenant` | 租户管理表单 | `sys` 权限 |
| OAuth 同意 | `/oauth-consent` | OAuth 授权确认（非后台主菜单） | 独立路由 |
| 登录/账号 | `/register` 等公开入口 | 注册、重置密码、用户密码弹窗 | 未登录/账号操作条件 |

## 高置信度表单候选（建议截图优先级 A）

### KnowledgePage（知识库）

| 入口/用途 | 源码 | 条件 |
|---|---|---|
| 创建知识空间 | `KnowledgeSpaceCreatePage.tsx`、`components/SpaceBasicFields.tsx` | `/filelib/create`；需 knowledge 权限 |
| 空间设置/处理默认值 | `KnowledgeSpaceSettingsPage.tsx`、`ProcessingDefaultsDialog.tsx`、`DocumentProcessingDefaultsFields.tsx`、`SpaceSettingsControls.tsx` | `/filelib/:id/settings`；已有空间 |
| Web 链接导入 | `components/WebLinkImportDialog.tsx:214-267` | 从知识库导入入口打开；包含 `<form>` 和 submit |
| 编辑知识空间 | `components/EditKnowledgeDialog.tsx:64-91` | 空间列表/设置中的编辑按钮 |
| QA 库创建 | `components/QaLibraryDialog.tsx:163-244` | QA 库入口；创建/编辑模式 |
| QA 编辑 | `components/EditQa.tsx:144-183` | QA 行编辑入口 |
| QA 导入 | `components/ImportQa.tsx:37-67,254-305` | 导入 QA 按钮；文件/内容导入步骤 |
| 元数据管理 | `components/MetadataManagementDialog.tsx:239-285`、`FileMetadataValueFields.tsx` | 空间开启元数据且有管理权限 |
| 文件元数据 | `components/SpaceFileMetadataDialog.tsx:105-146` | 文件详情/元数据入口 |
| 标签选择/批量标签 | `components/tags/KnowledgeTagSelect.tsx:200-317`、`BatchTagDraftDialog.tsx` | 选中文件或标签管理入口 |
| 文件上传/解析步骤 | `FileUploadStep1.tsx`、`FileUploadStep2.tsx`、`FileUploadStep4.tsx`、`FileUploadParagraphs.tsx`、`filesUpload.tsx` | `/filelib/upload/:id`；需选择文件 |
| 调整文件解析 | `AdjustFilesUpload.tsx`、`FileUploadSplitStrategy.tsx`、`RuleTable.tsx` | `/filelib/adjust/:fileId`；需文件 ID |
| 目录/空间操作 | `DepartmentSpaceDialog.tsx`、`MoveDialog.tsx`、`SpaceFileMetadataDialog.tsx`、`SpaceDirectoryOverlays.tsx` | 目录/文件操作按钮与权限 |

### SystemPage（系统）

| 入口/用途 | 源码 | 条件 |
|---|---|---|
| 创建/编辑用户 | `components/CreateUser.tsx:111-150`、`components/UserRoleModal.tsx:69-91` | 用户管理 tab；系统权限 |
| 部门设置 | `components/DepartmentSettingsDialog.tsx:131-292` | 部门管理入口 |
| 新建部门/成员 | `components/CreateDepartmentDialog.tsx:65-113`、`DepartmentPage/components/AddMemberDialog.tsx:75-134`、`CreateLocalMemberDialog.tsx:128-192` | 部门/成员管理入口 |
| 编辑组织成员 | `DepartmentPage/components/OrganizationMemberEditDialog.tsx:332-502` | 成员行编辑 |
| OAuth 客户端 | `components/OAuthClients/ClientFormDialog.tsx:137-334` | OAuth 客户端管理；新建/编辑 |
| OAuth 客户端操作确认 | `components/OAuthClients/index.tsx:320-362` | 删除/密钥等操作弹窗 |
| 服务账号 | `components/ServiceAccount/CreateServiceAccountDialog.tsx:88-136`、`ResourceGrantDialog.tsx:266-403`、`KeyIssueDialog.tsx:312-495` | 服务账号 tab；新建、授权、签发密钥 |
| 服务账号密钥/授权 | `ServiceAccount/ResourceGrantRevokeDialogs.tsx:52-167`、`KeyRevealDialog.tsx:76-135` | 对应操作入口 |
| 角色配置 | `components/RolesView.tsx:330-435`、`permission/ActionLevelBoard.tsx:181-326`、`permission/ImpactDialog.tsx:252-493` | 角色/权限 tab；编辑权限 |
| 邀请码 | `components/InviteCodeTab.tsx:246-357` | 邀请码 tab；创建/查看/撤销入口 |
| 品牌资源上传 | `theme/BrandAssetUpload.tsx:417-435`、`BrandPreviewPanel.tsx` | 主题/品牌设置；上传按钮 |
| DSH 内容安全设置 | `dsh/DshContentSafetySettings.tsx:170-288` | `/dsh` 的安全设置 tab |
| 模型审计筛选 | `dsh/ModelAuditFilters.tsx:54-81` | `/dsh` 模型审计页；筛选表单 |

### ApprovalPage（审批配置）

| 入口/用途 | 源码 | 条件 |
|---|---|---|
| 场景新建/编辑 | `ScenarioDialog.tsx:41-79`、`ApprovalDialogs.tsx:159-181` | `/approval`；场景管理入口 |
| 流程新建/编辑 | `FlowDialog.tsx:27-45` | 场景/流程管理入口 |
| 节点配置 | `NodeDialog.tsx:103-196` | 流程节点管理入口 |
| 路由配置 | `RouteDialog.tsx:90-178` | 流程路由管理入口 |
| 异常审批人分配 | `ApprovalDialogs.tsx:183-213` | 异常任务处理入口 |
| 异常取消/原因 | `ApprovalDialogs.tsx:215-245` | 取消审批操作 |

### ModelPage（模型）

| 入口/用途 | 源码 | 条件 |
|---|---|---|
| 模型自定义配置 | `manage/CustomForm.tsx`、`manage/CustomForm.discovery.test.tsx` | `/model/management`；创建/编辑模型 |
| 模型文件上传 | `components/UploadModal.tsx:43-80` | 模型导入/上传入口 |
| 模型管理页面控件 | `manage/*`、`Management.tsx` | model 权限；后端模型列表/供应商配置 |

## 中置信度候选（建议截图优先级 B）

| 模块 | 源码/入口 | 说明与条件 |
|---|---|---|
| Dashboard 看板编辑 | `Dashboard/components/config/ComponentConfigView.tsx:521-552`、`FilterConditionDialog.tsx:367-493`、`MetricFormatDialog.tsx:33-214`、`components/editor/EditorHeader.tsx:279-295` | 指标组件配置、筛选条件、格式设置、标题编辑；需打开看板编辑器/配置按钮 |
| Label 标注 | `LabelPage/AddSimilarQuestions.tsx:119-195`、`taskApps.tsx` | 选择知识库、搜索 QA、任务筛选；需标注任务/相似问题入口 |
| Log 日志 | `LogPage` 下的相似问题/筛选组件（路由 `/log`） | 多数为筛选控件；写入型表单仅在“加入 QA 库”弹窗出现 |
| Evaluation | `EvaluationPage`（`EvaluatingCreate`、评测组件） | `/evaluation/create` 明确是创建入口；具体字段由页面子组件和权限决定 |
| Dataset | `DataSetPage/index.tsx:105-109` | 当前静态证据主要是预览弹窗；是否含编辑表单需运行时检查 |
| Tenant | `TenantPage` | `/tenant` 为系统权限租户管理，候选新建/编辑租户；需读取该模块子组件确认具体弹窗 |
| ChatApp | `ChatAppPage/components/ThumbsMessage.tsx:42-54`、`ResouceModal.tsx:384-389` | 主要是反馈/资源查看弹窗，未确认是后台业务表单，列为候选而非高置信度 |
| Menu 权限占位 | `MenuPermissionPlaceholder.tsx:81-102` | 权限申请/说明弹窗，可能含操作但通常不是数据表单 |

## 非表单或不应作为截图目标的弹窗

- `KnowledgePage` 的 `PreviewFile`、`Paragraphs`、`DocxFileViewer`、`TxtFileViewer`、`RichPreviewFile`：预览/阅读器。
- `ModelPage/finetune.tsx:147-156`：GPU 资源查看弹窗，信息展示为主。
- `ApprovalPage` 中 flow preview：`ApprovalDialogs.tsx:95-157`，只读流程预览。
- 各类删除确认、状态提示、异常提示：除非包含可填写原因，否则不计为表单。

## 建议的 UI 扫描顺序

1. `/filelib/create` → `/filelib/:id/settings` → `/filelib/:id`：创建、设置、文件/目录操作弹层最多。
2. `/sys`：按用户/部门、角色、OAuth、服务账号、品牌、DSH 设置 tab 逐一打开弹层。
3. `/approval`：场景 → 流程 → 节点 → 路由 → 异常处理。
4. `/model/management`：新建/编辑模型、自定义配置、上传。
5. `/evaluation/create`、`/dataset`、`/label`、`/dashboard`、`/tenant`。
6. 登录/公开账号表单（注册、重置密码）可单独截图，但不属于登录后后台主菜单。

## 证据与限制

- 路由证据：`src/frontend/platform/src/routes/index.tsx:91-126`。
- 表单证据：源码静态搜索命中 `<form>`、`DialogContent`、`Input/Select/Textarea` 与 submit handlers；代表“存在候选”，不代表当前用户一定可见。
- 未使用 Computer Use/UI 操作；未请求浏览器权限；未保存截图。本文件仅为只读盘点。
