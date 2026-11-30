# 中航原生参谋应用

三个应用由毕昇的构建中心发布。`apps.json` 保存各应用的画像和引导，复用同一版本的查询引擎。部署时为当前环境分别配置模型、API 工具以及应用和工具的使用权限。

| 应用 | 入口和配置 |
| --- | --- |
| 中航采购参谋 | [`procurement/service.py`](procurement/service.py) 和 [`采购配置`](procurement/README.md)，操作 `procurement_execute` |
| 中航运输参谋 | `python3 -B transport/bridge.py --snapshot /data/transport.json --state /state --token-file /run/secrets/transport-bridge-token`，操作 `transport_execute` |
| 中航报关参谋 | `CUSTOMS_SERVICE_TOKEN_FILE` 指向专用密钥文件，运行 `python3 -B customs/service.py --client-config /run/secrets/customs-client.json --state /state`，操作 `customs_execute` |

运输快照使用仓库中 `services/transport-history` 的合同。报关私有客户端配置包含 `base_url` 和 `token`。令 `base_url` 与部署运维设置的 `CUSTOMS_UPSTREAM_ORIGIN` 完全相同。各服务以专用运行用户读取配置和快照，只有隔离状态目录需要写权限。运行容器需保留本目录与 `integrations/zhgyl/services`、`integrations/zhgyl/skills` 的相对目录结构。

将各场景 `openapi.json` 的服务地址设为平台后端可达的私网地址，导入构建中心并配置 `Authorization` 的完整 Bearer 值。将 `apps.json` 的画像、开场白和引导问法填入对应原生应用，每个应用只绑定同名操作。工具密钥、真实数据、采购名录和运行目录由环境管理。

本机合成数据可用 [`seed_local_acceptance.py`](../seed_local_acceptance.py) 生成。分开运行三个测试模块，避免各业务引擎的同名模块互相影响。

```sh
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/procurement -p test_service.py
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/transport -p test_bridge.py
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/customs -p test_service.py
```
