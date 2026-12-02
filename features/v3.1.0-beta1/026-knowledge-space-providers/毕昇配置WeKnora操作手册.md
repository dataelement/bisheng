# 毕昇配置 WeKnora 操作手册

适用于当前 F026 分支。租户管理员可在毕昇管理台登记连接，部署人员也可以通过后端 YAML 覆盖已登记实例的访问地址、API Key 和超时。配置后，在毕昇创建 WeKnora 类型知识空间时选择模型、分块参数和实体关系抽取配置。

## 1. 准备连接信息

| 信息 | 从哪里获取 | 填写示例 |
|---|---|---|
| WeKnora 服务地址 | 使用毕昇 API 和 Worker 所在网络能访问的地址。可填写服务基址，也可带末尾 `/api/v1`，毕昇会统一拼接 API 路径。 | `http://192.168.106.243:18080/api/v1` |
| WeKnora 空间 ID | 登录 WeKnora，切换目标空间，在右上角头像的空间设置中查看数字 ID。 | `7`，仅示例 |
| WeKnora API Key | 从目标 WeKnora 空间获取有相应权限的 API Key。毕昇通过 `X-API-Key` 发送。 | 使用新生成的 Key |
| 上传签名密钥 | 使用 BiSheng 外部用户签名接入时，向 WeKnora 管理员获取该空间 API 主体 `signed_token` 模式的 HMAC 共享密钥。 | 通过受控渠道获取 |

生产部署使用 HTTPS。当前代码接受 RFC1918 私有 IPv4 的 HTTP 地址，例如本手册中的 `192.168.106.243`。HTTP 仅允许直接访问该 IP 与端口，末尾可以带标准 `/api/v1`。HTTP 会明文传输凭据和内容，适用于可信隔离内网。地址中不要附带凭据、查询参数或片段。此前在对话中分享过的 Key 和管理员密码请轮换。 [地址校验逻辑](<../../../src/backend/bisheng/core/config/weknora.py#L24-L40>)

## 2. 在毕昇管理台登记连接

1. 使用目标毕昇租户的管理员账号登录 Platform，并确认已切换到需要接入的租户。
2. 打开 **知识空间 → WeKnora 连接**，选择 **新建连接**。在当前租户已经登记过连接时，点列表中的 **连接编号** 编辑原记录。创建知识空间要求当前租户恰好有一个就绪的 WeKnora 实例。
3. 填写 **服务地址**、**空间 ID**、**API Key**。若启用了远端外部用户签名或需要使用毕昇上传，再填 **上传签名密钥**。该密钥必须与 WeKnora 端一致。启用签名后，签名请求还需要有效的操作人身份。
4. 点击 **保存**，记下页面显示的连接编号。后续更新时，两个密钥字段留空会保留各自已有值。保存成功表示连接信息已登记，还需按第 5 节核对模型和实际请求。

[管理台连接页面](<../../../src/frontend/platform/src/pages/KnowledgePage/ProviderInstancesPage.tsx>) · [实例登记逻辑](<../../../src/backend/bisheng/knowledge/application/provider_instance_admin.py#L56-L99>)

## 3. 用 YAML 管理连接参数（可选）

如果希望通过部署配置管理地址和 Key，先在管理台登记实例，再在毕昇后端实际加载的配置文件中添加 `weknora` 段。本地源码启动脚本选择仓库根目录下的配置。API 和执行知识空间任务的 Worker 应读取同一套配置。 [本地启动脚本](<../../../start_backend.sh#L8>) · [本地后端配置](<../../../3.0/config.yaml>)

```yaml
weknora:
  endpoint: "http://192.168.106.243:18080/api/v1"
  api_key: !env BS_WEKNORA_DEMO_API_KEY
  tenant_id: 101         # 替换为当前毕昇租户 ID
  instance_id: 4        # 替换为管理台显示的连接编号
  remote_scope_id: "7" # 替换为登记时使用的 WeKnora 空间 ID
  timeout_seconds: 30
  connect_timeout_seconds: 5
```

- `api_key` 可以读取部署环境注入的变量，也支持 YAML 字符串。使用 `!env` 时，在启动 API 和 Worker 前给相应进程注入变量。请通过部署的密钥管理机制保管真实值。
- `tenant_id` 与 `instance_id` 命中时，YAML 中的地址和 Key 优先于登记的连接参数。`remote_scope_id` 必须与登记值一致，否则请求会被拒绝。YAML 只覆盖访问参数，实例登记和上传签名密钥仍通过管理台维护。
- 修改 YAML 后重启相关进程。只使用管理台时，可省略整个 `weknora` 段。若只想调整建库时模型探测的等待时间，可以单独设置顶层 `weknora_probe_timeout_seconds`。查询、预览等请求仍使用普通超时。

[凭据和超时选择逻辑](<../../../src/backend/bisheng/knowledge/application/provider_v1_runtime.py#L83-L110>) · [模型探测超时](<../../../src/backend/bisheng/knowledge/application/provider_provision_runtime.py#L82-L97>)

## 4. 创建 WeKnora 知识空间

1. 在毕昇知识空间页面新建空间，后端类型选择 **WeKnora**。
2. 从当前 WeKnora 空间的模型列表选择摘要、向量和视觉模型，并填写分块参数。分块重叠需小于分块大小。
3. 配置实体关系抽取，**从模板导入**和**自定义填写**二选一。使用模板时，在 WeKnora 的同一空间先准备一个已经配置实体关系抽取的知识库，再在毕昇创建页面选择该模板。需要实际生成实体图谱时，确认 WeKnora 已部署 Neo4j 和 APOC，并开启图谱能力。
4. 提交并等待创建结果。当前版本从租户的就绪连接读取建库目标，并从创建页面获得模型和抽取选择。可以省略旧版的 `BS_WEKNORA_PRESET_<租户ID>` 和 `weknora.deployment`，旧的 `deployment` 字段应从 YAML 中移除。

[建库实例选择](<../../../src/backend/bisheng/knowledge/application/provider_provision_runtime.py#L62-L79>) · [建库参数](<../../../src/backend/bisheng/knowledge/application/provider_provision_runtime.py#L302-L333>) · [WeKnora 知识图谱说明](<../../../dist/WeKnora/website-docs/03-features/09-knowledge-graph.md>)

## 5. 验证与排查

先在创建页面确认能看到目标空间的模型和预期模板，再创建测试知识空间。用普通成员验证可见资料的检索和引用预览，并用另一名无文件权限的普通成员核对同一引用会被拒绝。若需要验收上传，用小文件单独核对签名认证、用户和租户配额、接收回执以及后续解析结果。

| 现象 | 优先检查 |
|---|---|
| 看不到 **WeKnora 连接** | 确认当前租户、租户管理员身份和知识空间管理权限，确认运行版本包含该入口。 |
| 保存后无法创建 WeKnora 空间 | 查看当前租户是否有且仅有一个就绪连接，检查后端和 Worker 到远端的网络、API Key 权限，以及 YAML 覆盖的三个 ID。 |
| 取不到模型或模板 | 核对 WeKnora 空间 ID，确认对应模型与文档模板属于该空间。确认模型服务可用，模型探测超时时检查远端推理耗时。 |
| 能检索但不能上传 | 核对双方 `signed_token` 模式和共享签名密钥、上传能力及配额。仅配置 API Key 无法完成外部用户签名。 |
| 文档已入库但看不到图谱 | 检查知识库抽取设置、Neo4j 和 APOC，以及图谱后台任务。已有资料需确认是否已经重新处理。 |

完整验收与已记录的实测范围见 [实服验收清单](<./e2e-checklist.md>) 和 [Wave 6 验证记录](<./verification.md>)。
