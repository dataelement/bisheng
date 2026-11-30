# 采购原生 API 桥接器

操作名 `procurement_execute`，入口 `POST /procurement/execute`。它把当前采购 Skill 的确定性引擎接到原生 API 工具，不修改 BISHENG，也不启动旧 MCP。

首次调用：

```json
{"request_json":{"action":"history","model":"完整规格型号"},"context_id":""}
```

后续同 Chat 原样传回响应的 `context_id`；直接展示 `answer` 并结束本轮。历史查询不自动推荐；显式选商、QPL/QSL、多型号、候选确认与撤销沿用现有 Skill。确认只记录当前服务会话的询价对象，不下单、不写客户系统。地址、凭据、原始文件和内部回执不得由模型提供。

## 来源与复用

来源为 2026-11-30 D 已部署采购桥接器的 `service.py`、`config.py`、`upstream.py`、`engine_runner.py` 和 OpenAPI。桥接业务行为保持；调整了默认引擎位置与测试定位，删除原工作区绝对路径。本目录不复制引擎、名录、客户数据、凭据或运行状态。

来源包的八个 `engine/scripts/*.py` 与本仓库 `integrations/zhgyl/skills/procurement-history/scripts/` 逐字一致，无需纳入 D 专有业务补丁。测试及默认源码运行直接复用该目录；部署时使用同一提交的脚本，不能从旧 D 包覆盖它们。

## 配置与启动

全部使用 Python 标准库。部署读取以下配置：

| 配置 | 默认/要求 |
| --- | --- |
| `PROCUREMENT_CLIENT_FILE` | `/run/secrets/procurement-client.json`；私密 JSON，恰含 `base_url`、`functionCode`、`appKey`、`appSecret` 四个字符串 |
| `PROCUREMENT_BRIDGE_TOKEN_FILE` | 必须显式设置；文件含24—512个无空白字符的专用桥密钥 |
| `PROCUREMENT_BRIDGE_TOKEN` | 文件方式的互斥备用；必须且只能配置一种来源，推荐文件 |
| `PROCUREMENT_ENGINE_DIR` | 默认本仓库 `integrations/zhgyl/skills/procurement-history`；部署可指定独立目录，含同版 `scripts/` 与获准的只读 `assets/` |
| `PROCUREMENT_STATE_DIR` | `/var/lib/zhgyl-procurement`；专用可写目录，运行 UID 所有、0700 |
| `PROCUREMENT_BIND` / `PROCUREMENT_PORT` | `127.0.0.1` / `8080`；仅绑定可信私网时使用 `0.0.0.0` |

两种私密文件必须为非符号链接普通文件，root 或运行 UID 所有、严格0600。引擎目录的 `assets/qualification-index.json` 及其引用资产由部署方按授权挂载，源码不附带。生产装配应将仓库 Skill 的 `scripts/` 复制到独立引擎目录，再挂只读名录到同级 `assets/`；不要向源码树写真实资产。桥接器代码与引擎均只读，只有专用 state 可写。

```sh
python3 -B integrations/zhgyl/platform/native-advisors/procurement/service.py
```

`GET /health` 和 `GET /openapi.json` 不回传秘密。导入 OpenAPI 前，把其中通用服务名 `zhgyl-procurement-bridge` 替换为部署平台后端可达的私网服务名；不使用 D 固定地址。保留 `ApiKeyAuth`、header `Authorization`，工具中心配置完整 `Bearer <专用桥密钥>`。将操作与当前采购 Skill/提示合同绑定到原生应用，按需分别授予应用和工具 `use` 权限。

上游 origin/functionCode 只能来自私密配置，HTTP 禁用代理和重定向。短令牌提前失效；遇401最多刷新并重放一次。单页4MiB、完整查询64MiB、最多100页、并发8、上下文256；失败明确终止，不以失败冒充无历史。上下文是能力标识，不能替代客户行级身份与租户授权；正式身份接入仍须另验。

## 验证

在仓库根运行：

```sh
python3 -B -m unittest discover -s integrations/zhgyl/platform/native-advisors/procurement -p test_service.py -v
```

测试仅在临时目录生成合成数据与临时凭据，启动本机随机端口 HTTP 服务，不访问 D 或正式接口。覆盖首次查询与续问、比价、显式QPL/QSL选商、确认/撤销、禁止内部参数、上下文隔离、服务鉴权、0600私密文件、401单次刷新及上游失败终态。测试通过不代表正式数据、普通用户权限或真实模型工具链验收。
