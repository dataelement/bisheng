# 专家套件两项能力的助手接入（Issue 152）

## 结论

本候选把知识空间文件列表、文件及文件夹重命名、当前上传能力接入已登录的内部助手。上传沿用已有 MCP 连接和业务入口，增加同连接的能力预检，不新增文件入库、审批或替换路径。依赖重命名 PR 153 和上传类型过滤任务 151；尚未完成独立审查、合并和 105 验收。

## 身份和范围

- `AssistantAgent.allow_knowledge_management` 默认关闭。只有私有 JWT WebSocket 路由在原有助手 use 权限通过后开启，经 ChatManager、ChatClient 传递；标记不是请求正文或模型参数。
- 开放 API、匿名分享、评测、机器人及其他未启用的调用不默认增加管理工具。工作台使用原有登录依赖，只在选择知识空间时增加原生工具；普通文档库不冒充知识空间。
- 闭包绑定实际调用员工、当前租户和已选空间。检索的作者身份回退不用于管理；每次调用校验租户上下文，模型不能提供用户身份或扩大范围。
- 空间选择不赋予权限。列表和能力查询保留服务端读权限，重命名复用 GUI 编辑及审批服务，不新增权限位。

## 上传与兼容

`McpTool` 只对现有 `bisheng_knowledge_file_upload` 和 `seedmind_knowledge_file_upload` 增加预检。能力查询与上传使用同一个已配置 MCP 客户端，不换账号、不新建连接配置、不注入模型提供的身份。

每次上传重新查询，不缓存类型范围。只有版本、目标、状态和文件名规则匹配才判断支持类型。有效空范围与能力不可用分开：前者可以跳过不支持文件，后者暂停，不能声称全部类型不支持。不支持时返回跳过结果，不调用上传工具。

取消同名上传不依赖能力范围；替换前查询当前能力，再由原服务器确认存储中的实际待替换文件类型及权限。预检后配置变化仍由服务器最终校验。不重试其他节点绕过检查，不改变原去重、审批、凭证和大小限制。旧后端缺少能力工具时明确报能力不可用。

工作台识别 MCP 的 `isError=true` 为失败观察，避免把能力不可用显示为成功工具结果。未验证的外部工具凭据不冒充原生当前员工身份；现有上传的实际操作者仍由原连接授权决定，现场须使用目标员工自己的授权进行验收。

## 实现和验证

| 范围 | 位置 |
| --- | --- |
| 原生管理组合 | `bisheng/bootstrap/assistant_knowledge.py` |
| 私有助手接线 | `api/v1/assistant.py`、`common/chat/manager.py`、`common/chat/client.py`、`api/services/assistant_agent.py` |
| 工作台及失败识别 | `workstation/domain/services/chat_service.py` |
| 同连接上传预检 | `mcp_manage/langchain/knowledge_upload.py`、`tool.py` |
| 身份和空间边界 | `test/api/test_assistant_space_management.py`、`test_assistant_knowledge_adapter.py` |
| 工作台接线 | `test/workstation/test_space_management_tools.py` |
| 上传预检及确认 | `test/open_mcp/test_assistant_upload_identity.py` |

路径除本文外均相对 `src/backend/bisheng/` 或 `src/backend/` 测试目录。已记录先失败后实现的过程；局部测试不能替代最终依赖版本上的组合测试、覆盖率及 105 真入口验证。没有新增数据库迁移、运行依赖、配置密钥或正式环境变更。

回滚恢复本轮服务端产物，不自动撤销已完成改名，不删除已上传文件，不把聊天取消视为撤销后台申请。发布仍须双轮独立审查、相关 PR 合并及 105 验收。
