> 本页为原生工作流接口的既有联调工具说明。新增 Redis v1 适配器的配置、受支持能力和切换步骤见 [Redis v1 启用说明](./redis-v1-adapter.md)；两者分别验收，不把原生接口通过当作统一执行凭证通过。

# 昆联工作流联调工具使用

从 `src/backend/` 运行 `scripts/kunlian_workflow_integration.py`。工具作为外部调用方检查登记接口，不加载应用配置、不访问业务数据库。

## 只读预检

Redis 交接文件为当前用户拥有的普通 JSON 文件，权限 0600。字段为 `host`、`port`、`db`、`username`、`password`、`ssl_ca_certs`、`ssl_certfile`、`ssl_keyfile`。TLS 的三个文件字段引用独立私有文件。当前工具限定工作流测试账户、DB 0 和 `kl:integration:v1:test:bisheng-workflow:*`，不接受关闭证书或主机名校验。

```bash
python scripts/kunlian_workflow_integration.py --output /tmp/kunlian-preflight.json preflight   --redis-credentials-file /run/secrets/kunlian-workflow-redis.json   --idp-origin http://ai-idp.comlansh.com:30001   --gateway-origin http://ai-gateway.comlansh.com:30001   --workflow-origin http://110.16.193.170:50055
```

预检执行 HTTP GET、Redis PING 和 XPENDING，不建立新组，不发布、认领、读取或确认共享 Stream 消息。未来 Redis 查询路由的 404 和缺目录 Key 分别记为 blocked，不会误报该能力已经部署。

## 带身份的工作流运行

先由昆联交付该应用已登记的 `workflow_execution` Token，并确认测试工作流、固定发布版本和文本输入。Token 文件仅包含原始 Token，不含 `Bearer ` 前缀，权限 0600。

在私有文件中创建下面的显式测试清单。替换占位 Workflow ID、版本、输入和 Token 路径；`operation_key` 为本次逻辑调用分配一次，后续恢复必须保留原键和全部输入。

```json
{
  "workflow_origin": "http://110.16.193.170:50055",
  "token_file": "/run/secrets/kunlian-workflow-execution.token",
  "workflow_id": "00000000000000000000000000000000",
  "workflow_version_id": 1,
  "input": {"question": "合成工作流联调输入"},
  "operation_key": "e2e-kunlian-20261204-smoke-01"
}
```

```bash
python scripts/kunlian_workflow_integration.py --output /tmp/kunlian-workflow-run.json run   --manifest /run/secrets/kunlian-workflow-run.json --wait-seconds 30
```

工具先查原操作，仅在已确认的 200／404 响应后以同一个调用键提交。已有操作也通过同键提交，由服务端确认参数摘要一致，防止把参数不同的旧结果误当成当前成功。响应丢失时只查原调用并记录 pending；原操作存在并不单独证明本次输入已经匹配，之后用同一份清单恢复验证。永远不生成替代调用键，不自动切换执行协议、身份或资源版本。

工具核对返回的工作流、固定版本与运行 ID，再按原操作轮询。等待输入或执行尚未结束时返回 pending，不自行提交人工答案或取消其他运行。证据仅记录状态和关联标识，不输出 Token、输入、业务输出或上游原始错误。

退出码：0 检查通过，1 检查失败，2 存在 blocked／pending。本次真实检查和 Redis 新业务适配范围见 `docs/reviews/kunlian-workflow-integration-20261204.md`。
