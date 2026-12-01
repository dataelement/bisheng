# 中航原生参谋应用

三个应用由毕昇的构建中心发布。`apps.json` 保存各应用的画像和引导，复用同一版本的查询引擎。部署时为当前环境分别配置模型、API 工具以及应用和工具的使用权限。

| 应用 | 入口和配置 |
| --- | --- |
| 中航采购参谋 | [`procurement/service.py`](procurement/service.py) 和 [`采购配置`](procurement/README.md)，操作 `procurement_execute` |
| 中航运输参谋 | `python3 -B transport/bridge.py --snapshot /data/transport.json --state /state --token-file /run/secrets/transport-bridge-token`，操作 `transport_execute` |
| 中航报关参谋 | `CUSTOMS_SERVICE_TOKEN_FILE` 指向专用密钥文件，运行 `python3 -B customs/service.py --client-config /run/secrets/customs-client.json --state /state`，操作 `customs_execute` |

运输快照使用仓库中 `services/transport-history` 的合同。报关私有客户端配置包含 `base_url` 和 `token`。令 `base_url` 与部署运维设置的 `CUSTOMS_UPSTREAM_ORIGIN` 完全相同。各服务以专用运行用户读取配置和快照，只有隔离状态目录需要写权限。运行容器需保留本目录与 `integrations/zhgyl/services`、`integrations/zhgyl/skills` 的相对目录结构。

将各场景 `openapi.json` 的服务地址设为平台后端可达的私网地址，导入构建中心并配置 `Authorization` 的完整 Bearer 值。将 `apps.json` 的画像、开场白和引导问法填入对应原生应用，每个应用只绑定同名操作。工具密钥、真实数据、采购名录和运行目录由环境管理。

## AI+采购中心的可见范围

- 先在目标环境确认转包、特钢的部门记录和实际登录账号的归属。将目标环境部门管理 API 返回的两个数值 `id` 以半角逗号分隔，写入后端部署变量 `BISHENG_ZHGYL_PROCUREMENT_DEPARTMENT_IDS`。用 Compose 部署时，把变量写入目标环境的 `.env` 并更新后端容器。D 环境的 ID 仅用于 D。空值或无效配置会隐藏采购中心并拒绝访问。部门直属成员可访问，包含任职于该部门的兼岗人员。
- 在三个原生参谋的「构建 → 应用 → 权限管理」中向相同两个部门授予可见及使用权限。核对全员、公开分享和其他主体的授权来源，保留本次允许的范围。工具自身的权限仍按现有规则配置。应用中心和发现广场继续按平台授权返回结果。
- 将 [网关鉴权配置](../../forecast/bisheng-nginx.conf) 合入目标环境现有网关。给订单页面、现有订单数据路径及预测浏览器入口添加 `auth_request /_zhgyl_procurement_center_auth;`。核对 `/api/zhgyl/orders` 和 `/workspace/api/zhgyl/orders` 中实际开放的路径。保留目标环境的上游地址、回查代理和超时参数。预测原生工具继续走私网地址及运行令牌。
- 用转包、特钢和其他部门的普通账号核对导航、应用搜索、旧链接、订单数据和预测报告。变更部门后再核对已打开页面能否继续取数。

本机合成数据可用 [`seed_local_acceptance.py`](../seed_local_acceptance.py) 生成。分开运行三个测试模块，避免各业务引擎的同名模块互相影响。

```sh
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/procurement -p test_service.py
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/transport -p test_bridge.py
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/customs -p test_service.py
```
