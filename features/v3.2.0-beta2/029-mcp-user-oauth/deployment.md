# F029 部署与回退

本节供运维及试点方执行。默认 `mcp_oauth` 为空，现有服务身份不需要此配置。首次接入先用两个获准测试员工和可回滚的测试工单，勿在生产工单上验证写入。

## 1. 部署前准备

- 对同一环境的 API、工作流和研究 Worker 配置同一份外部密钥环 `BS_SECRET_KEYS_FILE`，沿用平台密钥轮换流程。旧版密钥模式不能启用个人授权。不同环境隔离密钥、数据库和 Redis。确保 Redis 支持原子比较更新，并在等待期内保留数据。
- 在毕昇后端配置中登记资源。以下示例为占位值，域名、企业、人员来源和范围需与试点方核实。先登记租户和资源即可保存草稿，验证和启用前补齐其余必填项。每个租户与资源的组合只登记一次。

```yaml
open_api:
  public_base_url: https://work.example
mcp_oauth:
  - tenant_id: 42
    resource: https://tickets.example/mcp
    issuer: https://login.example
    authorization_endpoint: https://login.example/authorize
    token_endpoint: https://login.example/token
    identity_endpoint: https://tickets.example/me
    revocation_endpoint: https://login.example/revoke
    enterprise: example
    source: hr
    initial_scopes: [tickets.read]
```

- 预登记回调 `https://work.example/api/v1/tool/mcp/oauth/callback`。反向代理放行回调并保留原平台登录会话，关闭此路径的查询串记录。授权、换令牌、撤销和身份端点从部署资料取得，均需通过出站策略。回调需带匹配的 `iss`，并由发起员工的同一可撤销平台会话接收。
- 资源的 `/.well-known/oauth-protected-resource/mcp` 必须声明对应资源和授权方。路径版 404 才查询根路径元数据。授权方的 `/.well-known/oauth-authorization-server` 需声明对应端点、授权码、S256 及 `authorization_response_iss_parameter_supported: true`。可用客户端认证方式为 `client_secret_basic`、`client_secret_post` 或 `none`。访问令牌为带正数有效期的 Bearer。撤销端点可省略，断开时将提示到第三方处理。
- 身份端点须与资源同源，使用该资源授权返回如 `{"enterprise":"example","employee_id":"E42","sub":"user-42","active":true}`。平台已启用员工的 `source` 须与配置相同且非本地来源，`external_id` 唯一并与 employee_id 相等。邮箱、昵称、管理员填写的工号均不能代替此核验。
- `initial_scopes` 可选，须包含读取本人和工具目录的最小范围，且为发布批准范围的子集。未配置时使用发布范围。客户端 ID 和密钥在工具草稿中按登记方式填入，勿写入上述部署样例。

## 2. 升级和验证

1. 备份数据库和密钥环。执行平台现有升级及启动建表流程，核对 `t_mcp_oauth_version`、`t_mcp_oauth_connection`、`t_mcp_oauth_transaction`、租户索引和个人连接唯一约束。分别在 MySQL 与 DM8 预演并记录结果。此变更新增三张表，原工具记录不批量切换模式。
2. 统一更新 API、Worker、管理端和应用端，核对登录、个人路由和请求范围清单。确认相同租户的受信配置一致。变更受信目标、回调或人员映射后须重新验证版本。
3. 在「构建 → 工具与技能 → MCP 工具」保留旧服务并创建测试草稿。管理员用本人测试账号验证目录，核对影响范围和工具清单后再启用。APP-028 只验证个人模式元数据，无法证明员工授权或业务权限可用。
4. 按 [联调清单](e2e-checklist.md) 验证连接、退出、断开、第三方撤权、重放保护及跨 Worker 恢复。将第三方停用传播时限、实际观察时长和调用号附到联调记录。禁止保存授权 URL、口令、令牌或敏感业务参数。

## 3. 回退

先停止个人工具的新请求，等待在途写入完成并按调用号核对未知结果，取消等待中的请求。停用已发布的个人模式工具，确认不会以其他人或固定身份重试。需要服务身份时，须独立配置、验证并确认发布，原请求不得改用该身份。个人模式使用专属传输标记 `streamable_user_oauth`，不能手工改回普通传输类型。再协调回退前后端与 Worker。保留新增表和密钥环以供核查，旧版本不消费个人授权数据。
