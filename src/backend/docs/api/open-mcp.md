# Open MCP 接入指南

本轮新增能力与重命名工具的可导入接口定义见 [专家套件 OpenAPI 源码](../../../../docs/api/expert-suite-rename-upload-types.openapi.yaml)，仅含本轮 3 个文档页，均为 developing；原有接口未重新打包，未导入或发布 Apifox。

统一的远程 MCP 服务承载 F067 的 10 个知识资源和知识文件工具、F090 的 3 个回收站工具，以及目录、移动、标签、一次性上传凭证、共用重命名、只读上传类型能力，共 21 项。只读员工发现 6 项；读写员工发现 17 项，删除类工具仍不向员工 PAT 开放。
MCP 的 JSON 合同由 MCP 层适配，操作复用已有业务服务及权限校验；重命名复用 GUI 服务，不新增 v2 重命名接口。

新增专家套件 `bisheng_knowledge_file_rename`：只在知识空间（type=3）重命名文件或文件夹，复用现有 GUI owner/change service，不新增 v2 endpoint。输入 `knowledge_id/resource_id/resource_type/name/expected_name/expected_parent_id/confirmed`，其中 `resource_type=file|folder`，根目录的 `expected_parent_id` 显式传 null，`confirmed` 默认为 false。先展示对象、空间、目录和完整新名，经员工确认才传 true；普通文件保留原后缀，不自动猜测或追加后缀。身份来自服务端，不接受模型传入员工或租户。

该工具要求 `knowledge:write`；只读身份不能发现或调用，员工 PAT 可以按既有写开关使用。输出 `status` 为 `not_submitted/unchanged/completed/pending/queued/unknown`，只有 `completed` 能说明本次直接执行已完成；`requested_name` 不代表正式名称，`pending/queued` 返回既有审批关联标识而不声称改名成功。结果不明时禁止盲目重试，当前名称相等也不是本次请求成功的证据；提交后的聊天取消不代表撤回。分页定位必须继续游标或明确已查范围，不额外披露未授权后代。输入输出模型、可信助手接入位置及平台并发限制见 [实现说明](../../../../docs/suite-resource-rename.md)。

## Endpoint 与协议

- Endpoint：`https://<BISHENG_HOST>/api/v2/mcp`
- Transport：MCP Streamable HTTP，无状态模式
- 请求认证：每个 HTTP 请求都必须带 `Authorization: Bearer <credential>`
- 工具发现：客户端先完成 `initialize`，再调用 `tools/list`
- 工具调用：使用 `tools/call`，工具参数始终是 JSON object

客户端应使用支持 Streamable HTTP 的 MCP SDK，由 SDK 处理
`MCP-Protocol-Version` 和 `Accept` 等协议头；不应把 MCP session id 当作身份凭据。

## 认证与身份

`Bearer` 值可以是已有开放 API 的服务账号 API Key，也可以是租户允许的
PAT（个人访问令牌）。MCP 与开放 API 复用同一套凭据过期、撤销、主体状态、
scope、租户、数据范围和资源权限判定。`tools/list` 只返回当前凭据可使用的工具，
具体资源仍会在调用时逐次鉴权。

| 凭据模式 | HTTP headers | 可用范围 |
|---|---|---|
| 服务账号自身身份（S） | `Authorization: Bearer <API_KEY>` | 由 API Key 的 `knowledge:read` / `knowledge:write` scope 决定 |
| 服务账号委托身份（D） | 上述 header + `X-On-Behalf-Of: <BISHENG_PLATFORM_USER_ID>` | 另需凭据允许委托，按被代表用户执行 |
| PAT | `Authorization: Bearer <PAT>` | 可使用凭据允许的 5 个读取工具。租户开启写入且凭据包含 `knowledge:write` 时，还可创建、更新、上传、建文件夹、移动、移入回收站、恢复、创建标签和设置文件标签；删除类 4 个工具始终不对 PAT 开放 |

租户开关默认关闭。开启后，自签令牌要重新签发，MCP 专用令牌要重新连接，才能获取原令牌缺少的写权限。关闭后，已签发令牌的写权限也会在调用时停用。个人令牌上传只接受文件本身，传 `file_url` 或 `callback_url` 返回 400。自助签发的个人令牌从不带 `knowledge:write`，所以始终只读；只有专家套件经网关换取的 MCP 专用令牌带写权限。

`X-End-User: <external_user_partition>` 只用于已有 F053 终端用户分区语义，不能与
`X-On-Behalf-Of` 同时使用。`Authorization`、`X-On-Behalf-Of`、`X-End-User`、
`user_id` 和 `tenant_id` 都不属于工具 arguments，不得由模型在工具参数中指定。

## 18 个工具

| 工具 | scope | PAT | 主要输入 | 成功输出 |
|---|---|---:|---|---|
| `bisheng_knowledge_list` | `knowledge:read` | 是 | `type?`, `name?`, `sort_by?`, `page_size?`, `cursor?` | `ResourceListData` |
| `bisheng_knowledge_create` | `knowledge:write` | 开启写入后 | `name`, `type?`, `description?`, `model?`, `auth_type?`, `is_released?` | `KnowledgeResource` |
| `bisheng_knowledge_update` | `knowledge:write` | 开启写入后 | `knowledge_id`, `name?`, `description?` | `KnowledgeResource` |
| `bisheng_knowledge_delete` | `knowledge:write` | 否 | `knowledge_id` | `{"success":true}` |
| `bisheng_knowledge_clear` | `knowledge:write` | 否 | `knowledge_id` | `{"success":true}` |
| `bisheng_knowledge_retrieve` | `knowledge:read` | 是 | `query`, `knowledge_base_ids`, `filters?`, `top_k?`, `max_content?` | `RetrieveData` |
| `bisheng_knowledge_file_upload` | `knowledge:write` | 开启写入后 | `knowledge_id` + base64 或受控 URL，以及解析参数 | `FileRecord` |
| `bisheng_knowledge_file_list` | `knowledge:read` | 是 | `knowledge_id`, `parent_id?`, `keyword?`, `status?`, `page_size?`, `cursor?` | `FileListData` |
| `bisheng_knowledge_file_delete` | `knowledge:write` | 否 | `file_id` | `{"success":true}` |
| `bisheng_knowledge_files_delete` | `knowledge:write` | 否 | `file_ids` | `{"success":true}` |
| `bisheng_knowledge_recycle_list` | `knowledge:read` | 是 | `knowledge_id`, `keyword?`, `page_size?`, `cursor?` | `RecycleListData` |
| `bisheng_knowledge_recycle_trash` | `knowledge:write` | 开启写入后 | `knowledge_id` 和 `ids[]` 或 `items[]` | `RecycleMutationData` |
| `bisheng_knowledge_recycle_restore` | `knowledge:write` | 开启写入后 | `knowledge_id`, `ids[]` | `RecycleMutationData` |
| `bisheng_knowledge_folder_create` | `knowledge:write` | 开启写入后 | `knowledge_id`, `name`, `parent_id?` | `FolderCreateData` |
| `bisheng_knowledge_file_move` | `knowledge:write` | 开启写入后 | `knowledge_id`, `items[]`, `target_space_id?`, `target_folder_id?` | `FileMoveData` |
| `bisheng_knowledge_tag_list` | `knowledge:read` | 是 | `knowledge_id` | `SpaceTagListData` |
| `bisheng_knowledge_tag_create` | `knowledge:write` | 开启写入后 | `knowledge_id`, `tag_name` | `SpaceTagData` |
| `bisheng_knowledge_file_tags_set` | `knowledge:write` | 开启写入后 | `knowledge_id`, `file_id`, `tag_ids[]`, `expected_tag_ids?` | `SpaceFileTagsData` |
| `bisheng_knowledge_upload_token` | `knowledge:write` | 开启写入后 | 无 | `UploadTokenData` |

三项均按当前身份的对象删除权限检查。确认所选空间和对象后再移入或恢复，每次最多 50 项。原目录不存在时返回失败。永久删除和清空由毕昇界面处理。
已经在回收站里（或正在删除）的对象再次移入，该项返回 `decision=invalid`，不会重复受理。

### 专家套件专用工具

`bisheng_knowledge_upload_token` 签发一把 10 分钟有效的上传令牌，用于在本机用命令行（`curl -F file=@本地文件 -F parent_id=…`）把大文件直接传到 `POST /api/v2/filelib/file/{knowledge_id}`，文件内容不经过大模型。令牌放在独立的槽位，不会顶掉连接器令牌；上传令牌不能再签发上传令牌；租户没有打开个人令牌写开关时不可用。

`bisheng_knowledge_folder_create`、`bisheng_knowledge_file_move`、`bisheng_knowledge_tag_list`、`bisheng_knowledge_tag_create`、`bisheng_knowledge_file_tags_set` 这 5 个工具，以及 PAT 对 `bisheng_knowledge_create`、`bisheng_knowledge_update`、`bisheng_knowledge_file_upload` 的写入，是**为中粮千问办公里的“知源 SeedMind 专家”套件开放的**，其他 MCP 客户端一般用不到。它们复用知识空间已有的权限、审批、回收站锁和审计，只对 `type=3` 的知识空间有效；写入同样要求租户打开个人令牌写开关，且令牌带 `knowledge:write`。

- `file_move` 的 `items[]` 为 `{id, type}`，`type` 是 `file` 或 `folder`，每次最多 50 项；`target_space_id` 省略时在原空间内移动，`target_folder_id` 省略表示空间根目录。逐项返回 `decision`：`direct` 已移动、`pending` 待审批、`queued` 已受理、`invalid` 失败。
- `file_tags_set` 是整体替换，不是追加，最多 10 个且不重复；文件必须解析完成才能打标签，否则返回 18074。标签名称在空间内唯一，同名标签已存在时 `tag_create` 返回业务错误 18050，调用方取已有标签的 ID 即可。
- 知识空间上传命中同名或相同内容时，`file_upload` 返回原文件和 `upload_outcome=confirmation_required`。立即停止，展示 `confirmation_prompt`，等待用户明确选择「取消 / 替换」。禁止自行移动、重命名或重试。
- 用户选择后用相同身份、原 `knowledge_id` 和 `parent_id` 再调用上传工具，传回 `confirmation_token` 和 `decision=cancel` 或 `replace`，不再传文件。确认有效期 15 分钟。取消保留原件，替换沿用页面操作，原件更新到上传目录。


完整的字段类型、枚举、默认值、上限和 `inputSchema` / `outputSchema` 由
`tools/list` 返回。每个成功输出字段都在 `outputSchema` 中带有 `description`，说明其
业务含义、枚举值以及只适用于知识库、知识空间、文件或文件夹的条件。下列约束容易被
客户端忽略：

- `type` 为 `0` 或 `1` 时，创建工具的 `model` 必填。
- 批量删除在 MCP 中为 object：`{"file_ids":[5001,5002]}`，不是顶层数组。
- 上传不接受服务器本地 `file_path`；`content_base64` 和 `file_url` 必须二选一。
- 成功返回的知识资源动作字段保留为 `actions`，文件标签保留为结构化
  `TagItem[]`，不转成 `permission_ids` 或标签名数组。
- 所有 `string(date-time)` 输出均为带时区的 RFC 3339 时间。现有业务数据中的无时区
  `DATETIME` 由 MCP 适配层按 BISHENG 默认部署时区 `Asia/Shanghai` 输出为 `+08:00`；
  已带时区的值保留原偏移量。此适配不改变现有 HTTP API 的时间格式。

### 关键输出字段语义

实际字段名是 `is_released` (不是 `is_release`)。资源类型不同但复用同一个
`KnowledgeResource` 输出模型时，不适用的字段会返回固定值或 `null`；客户端应先根据
`type` 判断资源形态，不应仅凭某个公共字段是否存在来推断能力。

| 字段 | 含义与适用范围 |
|---|---|
| `type` | `0`=文档知识库，`1`=问答知识库，`3`=知识空间 |
| `is_released` | 知识空间是否发布到知识广场；仅 `type=3` 有业务意义，`type=0/1` 不使用，调用方应忽略 |
| `auth_type` | 知识空间访问方式：`public/private/approval`；仅 `type=3` 有业务意义，`type=0/1` 不使用 |
| `model` | 文档/问答知识库使用的模型标识；知识空间不使用，通常为 `null` |
| `state` | 知识库状态：`0` 未发布、`1` 可用、`2` 复制中、`3` 重建中、`4` 重建失败；知识空间不使用 |
| `actions` | 当前身份对资源拥有的有效业务动作代码，不是角色 ID 或 `permission_ids` |
| `is_pinned/is_followed/subscription_status/user_role` | 当前身份在知识空间上的个人状态；仅 `type=3` 使用 |
| `file_type` | `0`=文件夹，`1`=文件 |
| `status` | 文件处理状态：`1` 处理中、`2` 成功、`3` 失败、`4` 重建中、`5` 排队中、`6` 超时、`7` 内容安全违规 |
| `writeable` | 当前身份是否可向本次文件列表所查询的目录上传文件 |
| `tags` | 文件关联的结构化标签列表 `TagItem[]`；不是标签名称数组 |
| `has_failed_files/has_abnormal_files` | 文件夹后代异常汇总；后者是知识空间创建者可见的提示，文件条目不适用 |
| `delete_status` | 仅知识空间条目：`pending` 删除申请审批中，`deleting` 删除正在处理，正常条目为 `null` |
| `already_exists` | 仅上传结果：为 `true` 表示已有同名或同内容文件，本次没有新建，按 upload_outcome 判断处理结果 |
| `approval_* / is_pending_approval` | 部门知识空间上传审批信息；无需审批的资源不适用 |
| `version_no/is_multi_version/has_similar` | 文件多版本和相似文件状态；文件夹不适用 |

其余存储对象名、目录路径、元数据、分页游标和检索分段字段的含义，以客户端实际收到的
`outputSchema.properties.<field>.description` 为准。

## 成功与错误输出

成功时，业务结果直接放入 MCP `structuredContent`，并同时返回内容等价的 JSON
`TextContent`。不会复制 HTTP API 的 `status_code/status_message/data` 信封。例如列表结果：

```json
{
  "data": [],
  "page_size": 10,
  "has_more": false,
  "next_cursor": null
}
```

参数错误、权限拒绝或业务失败是 MCP tool error：`isError=true`，不返回
`structuredContent`，模型可见的 `TextContent` 至少包含稳定错误码和安全错误信息：

```json
{
  "error": {
    "code": "INVALID_ARGUMENT",
    "message": "knowledge_id: Input should be greater than 0"
  }
}
```

已有业务错误码会优先保留。无已有业务码时，可能返回
`INVALID_ARGUMENT`、`UNAUTHENTICATED`、`PERMISSION_DENIED`、`NOT_FOUND`、
`CONFLICT`、`RATE_LIMITED`、`DEPENDENCY_UNAVAILABLE` 或 `TOOL_EXECUTION_FAILED`。
错误输出不包含 HTTP status 字段、请求头、堆栈或服务器路径。

还未进入 MCP handler 的凭据错误和请求体超限分别使用 transport HTTP
`401/403/503` 和 `413`。无效 JSON-RPC、未知方法和协议内部错误使用标准
JSON-RPC `error.code/error.message`，不伪装成 HTTP API 错误信封。

## 文件上传安全限制

base64 路径的默认上限为 50 MiB（解码后），实际上限是
`min(open_mcp.max_inline_upload_bytes, 该文件类型的业务上传上限)`。服务端在
JSON 解析前限制整个 MCP body，严格校验 base64，并流式写入临时文件。

`file_url` 默认仅允许 HTTPS，host 必须精确命中平台 MinIO share origin 或
`open_mcp.file_url_allowed_hosts`。初始 URL、DNS 结果和每次重定向都会重新校验，
禁止 userinfo、loopback、link-local、metadata 和未明确允许的私网地址。下载同时
检查 `Content-Length` 和实际流式读取字节数，并有固定连接/读取超时和
重定向次数。

本版 MCP 上传不暴露 `callback_url`。现有 HTTP API 的异步回调行为保持不变；MCP
为了在不改旧 API 逻辑的前提下避免延迟发送时的 DNS 重绑定和重定向风险，明确收窄
这一可选参数。无论成功、失败或取消，MCP 受管临时文件都会清理。

可在服务配置中设置：

```yaml
open_mcp:
  max_inline_upload_bytes: 52428800
  file_url_allowed_hosts:
    - files.example.com
  enable_dns_rebinding_protection: false
  transport_allowed_hosts:
    - bisheng.example.com
  transport_allowed_origins:
    - https://bisheng.example.com
  connect_timeout_seconds: 5
  read_timeout_seconds: 60
  max_redirects: 3
```

`enable_dns_rebinding_protection` 默认为 `false`，避免默认部署在多级反向代理改写
`Host` 时拒绝 MCP 请求。若后端直接对客户端开放，或前置代理未校验 `Host` / `Origin`，
应显式设为 `true` 并配置精确白名单。关闭时 `transport_allowed_hosts` 与
`transport_allowed_origins` 保留配置但不参与 SDK 传输校验。

allowlist 只写 host，不带 scheme、路径、userinfo 或主机名通配符；仅支持
`example.com:*` 形式的端口通配。反向代理/商业网关的 body 上限应与后端保持一致，
并禁止无限请求缓冲。

## 客户端配置

常见 IDE、编码助手和智能体平台的逐项配置、支持边界及排障方法见
[第三方客户端接入 BISHENG MCP 指南](./open-mcp-third-party-clients.md)。

Streamable HTTP 客户端可使用如下配置：

```json
{
  "mcpServers": {
    "bisheng": {
      "type": "streamable-http",
      "url": "https://bisheng.example.com/api/v2/mcp",
      "headers": {
        "Authorization": "Bearer <BISHENG_API_KEY>"
      }
    }
  }
}
```

D 模式只在受信任的客户端配置中增加
`"X-On-Behalf-Of":"<BISHENG_PLATFORM_USER_ID>"`。该值必须是已配置到 Key 委托范围的
BISHENG 平台用户 ID；不要直接填第三方系统用户 ID。不要把真实凭据写进仓库、讨论区、
命令行参数或验证输出。

## 连通性验证

从 `src/backend/` 运行官方 MCP Python client 验证脚本：

```bash
export BISHENG_MCP_URL=https://bisheng.example.com/api/v2/mcp
export BISHENG_API_KEY='<full-scope-api-key>'
.venv/bin/python scripts/verify_open_mcp.py --expected-profile full
```

脚本会完成 `initialize` 和 `tools/list`，输出服务端信息、协议版本和当前可见工具，
并按 `--expected-profile full` 对 13 个工具做双向差集；任一工具缺失或多出都会失败。
脚本不会输出凭据。

可选执行只读 smoke call：

```bash
.venv/bin/python scripts/verify_open_mcp.py \
  --expected-profile full \
  --call-tool bisheng_knowledge_list \
  --arguments-json '{"type":0,"page_size":1}'
```

只读 PAT 使用 `--expected-profile pat`，已启用写入的 PAT 使用 `--expected-profile pat-write`。
对于有意收窄 scope 的 API Key，可使用 `--expected-profile scope-filtered` 诊断。


## 上传类型能力（Issue 151）

`bisheng_knowledge_upload_capabilities` 是只读工具，要求 `knowledge:read`，对当前身份可见的 `knowledge_id` 与可选 `parent_id` 返回 `UploadCapabilitiesData`；同一服务也供 `GET /api/v2/filelib/upload_capabilities` 使用。它不授予目标上传权限，不签发上传凭证。

输入：`knowledge_id` 是正整数；`parent_id` 为正整数或 null。输出字段为 `schema_version: 1`、`status: "known"`、`knowledge_id`、`parent_id`、`resource_type`、`supported_extensions`、`filename_rule: "last_suffix_case_insensitive"`、`rule_version`。扩展名小写且不含点，按文件名最后一段后缀比较，不按 MIME 猜测或转换格式。

有效空列表表示当前规则明确零支持；无法读取配置或声明异常返回已有配置错误码 10031，不能当作空列表或全部支持。类型不支持返回已有业务码 10914。`rule_version` 是规则摘要，不能当作上传授权；身份、租户、环境或目标变化后须重新查询，服务端实际注册及替换时仍检查当前规则。配置沿用原有配置服务缓存与失效机制，不增加独立缓存。

权威列表位于 `bisheng/knowledge/domain/upload_types.json`。图片依赖 `KnowledgeConf.image_parser_enabled`；音视频依赖系统 `env.enable_media_upload`，与 GUI 当前环境声明同源。模型缺失、文件损坏或后续解析失败仍由原管线处理，支持扩展名不代表解析已成功。GUI 回退快照由仓库根目录 `scripts/generate-knowledge-upload-types.py` 生成，使用 `--check` 验证不分叉；运行时优先使用 `/env.uns_support`。
