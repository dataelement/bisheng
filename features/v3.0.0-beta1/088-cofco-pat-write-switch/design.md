# Design — F088 个人令牌写开关与千问办公授权完成页

**关联规格**: [spec.md](./spec.md)

## 1. 怎么改

在 F087 的两个令牌位基础上，把「能不能写」做成租户开关，并限定只有 MCP 专用位能带写权限。

## 2. 租户写开关

`open_api_tenant_setting` 增加 `pat_write_enabled`（SMALLINT，默认 0）。`TenantSettingService.get_policy` 的返回值增加 `write_enabled`，缓存键沿用 `oapi:tenant:{id}:pat`（5 秒），**缺字段读成关**：滚动升级期间旧进程会把没有该字段的缓存写回，不能把它读成开。设置接口 `PersonalTokenSettingUpdate.write_enabled` 缺省时保留原值，避免过期的管理端无意中改开关；变更进审计字段 `pat_write_enabled`。

## 3. 谁能带写权限

| 令牌 | 开关关 | 开关开 |
|---|---|---|
| MCP 专用位（`MCP access token`） | `knowledge:read` | `knowledge:read` + `knowledge:write` |
| 员工自签位（`Personal access token`） | `knowledge:read` | `knowledge:read` |

规则落在两处：`PersonalTokenService._scopes_for` 决定签发什么；`CredentialService._validate_personal_token` 在凭据层再守一遍（只有名称为 `MCP access token` 才允许带写权限），以后有人改凭据更新入口时不会悄悄放开自签位。

## 4. 每次调用检查开关

`open_api_access_context` 在自然人令牌的路径上读取租户策略后，若开关关闭且令牌带 `knowledge:write`，把写权限从当次请求的主体里去掉：写类请求返回 `26003`，MCP 工具列表随之隐藏写工具。令牌本身不改，开关打开后无需重新签发（但开关打开前签发的令牌没有写权限，员工要重新「连接」）。缓存的凭据主体保持原样，裁剪发生在每次请求，所以开关关闭立即生效。

## 5. 开放哪些接口

HTTP 路由 `@open_api_scope(..., pat=True)` 与 MCP 注册表 `allow_pat` 必须一致，对等性测试校验两者集合相同。个人令牌可写的只有 `POST /api/v2/filelib/`（创建）、`PUT /api/v2/filelib/`（更新）、`POST /api/v2/filelib/file/{knowledge_id}`（上传）。删除类 4 个及其余写入路由（分段、问答等）保持不开放。测试扫描 `open_endpoints` 下全部 router 模块，不只是 MCP 工具对应的三个。

## 6. HTTP 上传的远程来源

HTTP 上传路由的 `file_url` 会让服务器请求任意网址甚至读本地路径，`callback_url` 会让工作进程向任意地址回发请求，MCP 路径有域名白名单、HTTPS、公网地址检查，HTTP 路径没有。个人令牌是最低信任的凭据，因此对个人令牌只接受文件本身，带这两个参数返回 400，校验在下载与入库之前。服务账号保持原有行为。

## 7. 授权完成页

知源前端新增 `/mcp-authorized`（platform）：网关在未登录授权完成后把原标签带到这里，URL 里带 `callback=<千问本地回调地址>`。页面显示图标、对勾和成功提示，并用隐藏 iframe 把授权码交给千问本地回调，4 秒内没有确认就露出保底链接。`callback` 只接受 `127.0.0.1`、`localhost`、`[::1]` 上的 http 地址，带账号密码、外部域名、`javascript:` 都拒绝，否则这个页面会变成能把授权码发到外部服务器的开放跳转。网关侧的配置见 bisheng-gateway 的 `success-url`。

## 8. 测试

后端先写失败测试再实现：写开关与签发（`test_pat_write_switch.py`）、访问上下文（`test_pat_write_access.py`）、HTTP 上传远程来源（`test_pat_upload_remote_sources.py`）、对等性（`test_personal_token_parity.py`）。前端 `mcpAuthorized.test.tsx` 20 项。

## 9. 风险与回滚

- 打开写开关前已签发的 MCP 令牌不会自动获得写权限，员工要重新点「连接」；已写入 `open-mcp.md`。
- 开关打开后个人令牌可以创建、更新、上传，写操作按令牌持有人的权限和数据范围判断，只能改自己有权限的资源。
- 审计是尽力而为的批量写入，队列满时会丢；写开关不在工作进程里再读一次，开关关闭前已入队的上传仍会完成。
- 回滚：关闭写开关即回到只读；迁移只加一列，下线不需要删除。

## 10. 验证结果

见 PR 描述。
