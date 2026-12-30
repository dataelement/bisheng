# Work 桌面对接说明

对应 [F028](028-image-generation-references/spec.md) 与 [F029](029-mcp-user-oauth/spec.md)。本轮只交付毕昇主仓。未修改或发布 `bisheng-work`，以下操作由后续桌面版本接入后验收。服务端接口均以现有平台公开地址为根，使用已登录员工在本租户下的会话。HTTP 业务接口沿用 `status_code / status_message / data` 响应，MCP 使用 Streamable HTTP。

## F028 选图、调用和取回成图

1. 在 `/api/v1/dsh/work/mcp` 调用 `tools/list`，读取 `image_generation` 的 `_meta["bisheng.tool_id"]`。Work 对模型的完整名为 `mcp__bisheng__image_generation`。旧预置名称 `dalle_image_generator` 与其旧前缀名只作调用兼容。禁止按展示名选同名自定义工具。
2. 宿主选择或读取用户明确指定的本地图片，按发送顺序列出缩略图、来源、文件名和图号，允许重排、移除、取消。发送前说明将原图交给管理员配置的图像服务。只读图或提取文字时不调用此工具。宿主为每次新操作生成独立的 32 位小写十六进制 `operation_id`，在外发前保存到本地会话。
3. 有图时发送 `POST /api/v1/dsh/work/image-inputs`，使用 multipart，表单含 `operation_id`、整数 `tool_id`，按顺序重复字段 `files`。单次 1 至 8 张静态 PNG、JPEG 或 WebP，单张最多 10 MiB 和 2400 万像素，合计最多 32 MiB。服务返回 `{operation_id, image_refs}`。不能修改、截短或调序。引用不含路径和文件字节。
4. 对同一 MCP 入口执行 `tools/call`，名称为 `image_generation`。宿主请求头 `X-Bisheng-Operation-Id` 使用原操作号。参数为 `{"query":"把图 1 的杯子放在图 2 的海边","image_refs":["<图1引用>","<图2引用>"]}`。纯文字请求省略 `image_refs`，仍发送操作号以支持找回。省略操作号的旧版纯文字调用仍按原协议返回。试点多图模型为 `gpt-image-2.5-flare`。
5. 从 `structuredContent.result` 或 `GET /api/v1/dsh/work/image-results/{operation_id}` 读取 `status` 和有序 `files`。仅 `saved` 表示可按序用 `GET /api/v1/dsh/work/image-results/{operation_id}/{file_id}` 读取图片流。按 `file_id` 去重，用 `file_name` 和 `size` 呈现。保留每一版，继续编辑时选定具体成图，作为新操作重新选入。
6. `not_submitted` 表示未发出，`pending` 表示已有请求，`failed` 表示明确失败，`unknown` 需要先核对服务记录。网络中断或宿主超时时先查状态，不生成新操作号自动重投。服务端票据有效期为 24 小时，临时文件与权限也须有效。过期、撤权和找不到结果不能作为重投依据。

## F029 本人连接和继续

- 宿主需能提供可撤销的本人平台登录会话。未绑定平台会话的旧客户端、匿名访问和应用密钥无法启动个人授权。不得使用管理员连接、代填用户编号、通过模型传递登录信息或把平台凭据放进跳转地址。
- 调用个人 MCP 工具时，由宿主在 `tools/call` 请求头设置 `X-Bisheng-Conversation-Id` 和 `X-Bisheng-Operation-Id`，两者分别是本地会话与本次操作对应的 32 位小写十六进制 ID。保持会话 ID 稳定。同一操作重试时必须保持工具和参数不变。服务端以已认证员工和会话确定所有权，头字段只用于关联。
- 切回原会话或进入等待状态时，请求 `GET /api/v1/tool/mcp/pending?chat_id=work%3A<会话ID>`。只展示 `chat_id` 为 `work:<会话ID>` 的卡片。后续路径使用该卡片的 **服务端 id**，不可混用宿主操作号。等待时低频轮询，切换账号、退出或关闭原会话后停止，清空旧卡片。
- 对 `connect` 展示服务、用途和申请范围 `scopes`。存在 `additional_scopes` 时单独列出新增范围，并允许取消。超过批准上限时提示联系管理员，不能循环申请。用户选择连接后，调 `POST /api/v1/tool/mcp/pending/{id}/authorize`，仅在系统浏览器打开返回的 HTTPS `authorization_url`。回调为平台固定地址 `/api/v1/tool/mcp/oauth/callback`。浏览器必须能核实同一平台登录会话。后续桌面版本需验证浏览器和宿主的会话衔接。普通独立浏览器中另一次登录无法代替发起会话。回调本身不触发业务。
- `connected` 展示服务、企业和脱敏账号。用户主动继续才向 `POST /api/v1/tool/mcp/pending/{id}/resume` 发送 `{"confirm_write":false}`。若返回 `confirm`，单独展示冻结的工具名、对象及操作内容，经第二次确认后向同一地址发送 `{"confirm_write":true}`。不允许宿主传入新业务参数。取消或暂不查询使用 `POST /api/v1/tool/mcp/pending/{id}/cancel`，已完成的连接会保留。
- `running` 继续查询状态，`completed` 将结果只显示在原会话，`cancelled / expired / failed` 终止本次请求，`unknown` 提醒用户先核对第三方系统。等待期限为 15 分钟。不要自动重复写入。使用 `GET /api/v1/tool/mcp/oauth/connections` 及 `POST /api/v1/tool/mcp/oauth/connections/{group_id}/disconnect` 查询和断开本人连接。未确认远端撤销时提示员工去第三方系统撤销。

## 联调记录

主仓自动化覆盖见 [图像 REST 与 MCP 测试](../../src/backend/test/e2e/test_e2e_image_references.py) 和 [用户授权测试](../../src/backend/test/e2e/test_e2e_mcp_user_oauth.py)。分别核对两名测试员工、调序与移除、切换账号、撤权、取消、刷新、超时和重新打开原会话。记录操作号、服务端状态、远端实际调用次数和计费次数。日志不记录原图编码、访问令牌、授权 URL 或本机路径。
