# BiSheng 全新部署

按需查看 [Compose 与 Helm 网络拓扑和可选组件](deployment-topology.md) 及 [3.2.0-beta2 部署评审与优化方案](../features/v3.2.0-beta2/027-deployment-optimization/design.md)。

> v3.2.0-beta2 默认关闭知识库网页导入和 OpenAPI `file_url` 的内网访问。依赖内部站点或内网签名链接的部署请先阅读[升级说明](../docs/upgrades/v3.2.0-beta2.md)。

> 3.2.0-beta2 配套镜像内置 Vibe 默认环境，install.sh 自动准备当前架构镜像，后端迁移后自动登记环境。无需 catalog 文件、宿主隔离工具、descriptor 或证明。该行为需使用包含本次改动的成套镜像；旧 tag 不会因更新脚本自动获得能力。

既有部署保留应用、密钥和默认环境，需成套更新镜像；曾安装宿主 timer 的节点须由运维先停用。具体步骤和回退要求见 [F003 升级手册](../features/v3.2.0-beta1/003-vibe-deployment/deployment.md)。

2026-11-14验收说明：原入口逐项改密及重复部署已在192.168.106.166独立全栈验证，登录、知识文件上传下载检索、权限和Worker回归通过。验收增量镜像仅本地构建，未发布到现有标签；DM与完整交付待验。详见[验证记录](../features/v3.1.0-beta2/003-middleware-credential-security/verification.md#11-原入口逐项改密增量验收2026-11-1314)。Redis秘密文件降权读取由配套入口自动处理，不需要运维手工修改权限。

联网电脑下载、拷贝至隔离服务器部署，使用统一 `deploy.sh download/install`，见[离线包部署使用说明](offline-install.md)。

需要已启动的 Docker 和 Docker Compose。推荐 Compose V2；也支持具备 profiles 和完成依赖能力的 `docker-compose`。

从代码根目录执行：

```bash
bash docker/install.sh
```

脚本首次将 `.env.example` 复制为 `.env`，按提示隐藏输入本公司的五项中间件密码，自动生成外置密钥和加密配置，使用默认公共账号登录 `cr.dataelem.com`，拉取镜像并执行 `up -d`。默认启用 Vibe App 运行服务、沙箱和 BS Client；Gateway 和 FT 默认关闭，也不会询问是否启用。已有 `.env` 的开关、镜像、来源与凭据保留；启用 app-runtime 时仅补齐缺失的独立运行时密钥。部署需要 Bash 和常用系统命令，无需宿主机 Python。

账号在 `.env` 的 `CR_REGISTRY_USERNAME` / `CR_REGISTRY_PASSWORD` 中配置；默认使用提供的公共账号，密码通过 `--password-stdin` 传入 Docker。`--prepare-only` 首次只准备参数（含首次生成的独立运行时密钥）并校验 Compose 结构，不要求密码和工具镜像；不登录、不拉取、不启动服务。正式安装才进行凭据和新连接检查。

## Gateway（可选）

准备可读、非空的 license 文件后执行：

```bash
bash docker/install.sh --gateway \
  --license-file /secure/path/license.txt \
  --public-url http://服务器IP:3001
```

Gateway 与基础服务位于同一个 Compose 文件，通过 `gateway` profile 启用。脚本配置 license、共享密钥、数据库初始化及 Nginx 的 API/WebSocket 转发。显式启用时必须提供可读、非空的 license；交互终端缺少路径时提示输入，非交互缺失则停止。安装器等待 Gateway 授权状态接口就绪，许可无效或过期时不会报告部署成功。

标准 Nginx 在 `3001` 同时处理 HTTP 和 WebSocket。启用 Gateway 后，`/api/` 与 `/workspace/api/` 的微调请求也经过 Gateway。只有发往 `/api/v1/finetune/job/file`、`/api/v1/finetune/dataset-catalog/files` 的 POST 表单文件上传使用独立的 `bisheng-ft-upload` 路由，避免将整个文件缓存为字符串。建任务、导入和转换仍用通用路由。Backend 直接访问登记的 FT 地址。宿主机 `7860` 的现有直连映射保持不变。

升级请使用本版安装器与配套模板，备份 `.env`、凭据目录和原代理配置。正式运行时，安装器用后端镜像在无网络的临时容器中检查已挂载的 Gateway 配置。旧包缺少上传路由时，安装器会把它插在通用路由 `bisheng-http` 的正前方，沿用该路由的优先级和上游。原先优先匹配的现场规则仍然生效。安装器在凭据目录另存路由列表，通过 `BISHENG_GATEWAY_ROUTES_FILE` 只读挂载到 `/gateway-routes.yml`。原 `/application.yml`、密码和凭据版本不变。安装器遇到冲突的同名路由或自定义通用过滤器会停止，请核对现场策略。`--prepare-only` 只做预检。正式启动先检查 Gateway 许可，再重建 frontend。验证时要通过 `3001` 上传，检查授权结果、Gateway 路由及后端收到的文件，避免记录敏感请求体。

跨目录升级会复用原数据目录的 `nginx/conf.d`。若旧版微调规则只匹配 `/api/`，请对照[新版模板](nginx/conf.d/default.conf)补齐 `/workspace/api/` 路径和重写规则，否则工作台上传仍受旧通用规则的大小和超时限制。

新安装包已取消额外的 `8443` 监听。旧目录如含 `websocket.conf`，安装器保留并兼容该文件。升级时将自定义转发和 `env.websocket_url` 指向可处理 Upgrade 的公开入口，确认 HTTP 与双向 WebSocket 正常后，将旧文件备份在 `conf.d` 之外。回退时配套恢复旧 Compose、`.env` 与代理目录。

后续重复执行会保留 `.env` 中的 Gateway 配置。使用 `--no-gateway` 可恢复直接转发；该选项不会删除数据，也不停止已经运行的 Gateway。

### Gateway 2.1.0 与数据库初始化

Compose 默认 Gateway 镜像为 `cr.dataelem.com/dataelement/gateway:v2.1.0`，
版本在 `.env.example` 的 `BISHENG_GATEWAY_IMAGE` 中配置。已有部署不会被安装脚本
自动覆盖，升级时先将 `docker/.env` 中的该变量改为上述镜像。

Gateway `v2.1.0`（`236f6d01`）沿用 2.0.0 的 SQL 和配置契约。Compose 和 Helm
使用相同的 8 张表，已有完整 1.9.3 或 2.0.0 表结构的数据库无需新增 SQL。
更早的部署仍需按下文补齐历史表和索引。

Gateway 使用独立的 `bisheng_gateway` 数据库。MySQL 需为 **8.0.16 或更新版本**；
MySQL 5.7 不支持 DSH outbox 查询使用的窗口函数。新安装的 `gateway-db-init`
会执行 [gateway/init.sql](gateway/init.sql)，完整创建以下 8 张表：

- `gt_group_resource`、`gt_sensitive_words`、`gt_user_group`：历史用户组及技能/助手敏感词配置。
- `gt_block_record`：技能/助手敏感词拦截记录。
- `gt_department`、`gt_department_resource`：部门及资源限流。
- `gt_dsh_sensitive_policy`：DSH 租户敏感词策略。
- `gt_dsh_safety_outbox`：DSH 安全事件持久化与投递。

已有部署升级前先备份数据库并停止所有 Gateway 副本，在 Gateway 数据库中核对表结构。
若只缺两张 DSH 表，可单独执行
[gateway/f111_dsh_content_safety_mysql.sql](gateway/f111_dsh_content_safety_mysql.sql)。
该脚本仅创建缺失表，不修改已有数据，也不会修复已有表的字段或索引差异。
同栈 MySQL 可在代码根目录执行以下命令补表，读取安装器生成的受限客户端凭据文件，无需在命令中填写 root 密码：

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml exec -T \
  mysql mysql --defaults-extra-file=/run/secrets/mysql-client.cnf --host=127.0.0.1 bisheng_gateway \
  < docker/gateway/f111_dsh_content_safety_mysql.sql
```

首次安装已包含多副本唯一索引。已有数据库若尚未升级这些索引，先在
`bisheng_gateway` 中执行只读的
[gateway/multi_node_preflight.sql](gateway/multi_node_preflight.sql)，处理前三项检查
返回的冲突，再执行一次
[gateway/multi_node_mysql.sql](gateway/multi_node_mysql.sql)。已包含对应索引、约束
或生成列的数据库不要重复执行；不要自动删除或合并冲突数据。

补表完成并更新 `.env` 后，重新创建初始化容器并更新 Gateway：

```bash
cd docker
docker compose --profile gateway pull gateway
docker compose --profile gateway up --force-recreate gateway-db-init
docker compose --profile gateway up -d gateway
docker compose --profile gateway logs --tail=100 gateway-db-init gateway
```

若初始化容器失败，先修复初始化错误，成功后再启动 Gateway。仅更换镜像不会修复已有表结构。

BS Client 检测开关为 `bs_client.content-safety.enabled`，旧 `dsh` 根配置仍兼容。
Gateway 2.1.0 镜像内置配置默认开启检测，但本仓库 Compose/Helm 模板显式关闭，
沿用原部署行为。启用前须设置稳定的 `backend-namespace`、`source-id`，并与后端
共用 `bisheng.gateway-hmac-secret`，同时确认两张安全检测表已初始化。同一后端
各副本共用 namespace，source-id 标识这套 Gateway 部署。自定义 Helm ConfigMap
也需明确配置该开关，避免继承镜像内置的启用状态却缺少部署标识。

Compose 的 [application.yml](gateway/config/application.yml) 和 Helm 的 `gateway.config.contentSafety` 使用相同的参数名和默认值。即使检测关闭，模型转发仍受请求大小和编码缓冲上限约束。

| 参数 | 默认值 | 用途 |
| --- | --- | --- |
| `profile-timeout` | `5s` | 获取检测配置的超时，最长 10 秒 |
| `check-concurrency` | 16 | 每个实例同时执行的检测数上限 |
| `compile-concurrency` | 2 | 每个实例同时编译的规则数上限 |
| `drain-concurrency` | 8 | 每个实例命中后继续读取响应的并发上限 |
| `drain-timeout` | `30s` | 命中后继续读取响应的超时，最长 30 秒 |
| `request-max-bytes` | 33554432 | 单个请求上限，32 MiB |
| `response-max-bytes` | 33554432 | 单个响应上限，32 MiB |
| `responses-event-max-bytes` | 8388608 | Responses 流式单事件上限，8 MiB |
| `encoded-buffer-max-bytes` | 67108864 | 编码缓冲上限，64 MiB |
| `matcher-cache-max-bytes` | 134217728 | 规则匹配器缓存上限，128 MiB |

超时、并发和字节数均须大于零。单事件上限不能超过响应上限或编码缓冲上限，请求上限不能超过编码缓冲上限。Gateway 启动时会校验这些约束。

新旧根节点整块选择：同一配置源中 `bs_client` 优先，不能混用两者的字段；
外部旧 `dsh` 配置仍优先于镜像内置配置。已有凭据包中的 `gateway-application.yml`
会保留，更新源码模板不会自动覆盖它；需按原凭据维护流程更新实际挂载文件并重启。
仅设为 `false` 不会停止历史安全事件投递：
当 `backend-namespace`、`source-id` 和共享 HMAC 均已配置时，后台仍会访问 outbox 表。
出现 `BadSqlGrammarException`、`DSH outbox delivery unavailable code=claim_failed` 时，
先检查 MySQL 版本、outbox 表及字段是否齐全，再结合底层 SQL 异常定位。

原 `bisheng.license` 字符串和共享 HMAC 配置继续兼容，无需因升级改成文件授权。
看板统计默认关闭，单纯升级 Gateway 无需新增统计库配置或迁移历史统计数据；
如要启用，按 Gateway 项目的 `docs/dashboard-module.md` 单独配置和接管。


## 镜像与部署配置

所有镜像地址集中在 `.env.example`，默认使用 `cr.dataelem.com`。需要修改镜像时，先执行 `bash docker/install.sh --prepare-only`，编辑生成的 `.env` 中完整的 `*_IMAGE` 地址，再执行安装脚本。下载源码不会重新构建镜像。

目标机不能访问镜像仓库时，先在能访问 Nexus 的机器下载离线包并校验，再拷到目标机。外层 tar 解开后先校验，再解出 `docker/`：

```bash
sha256sum -c SHA256SUMS
tar xzf docker.tar.gz
bash docker/install.sh --offline
```

`--offline` 导入基础镜像并设置禁止拉取策略，继续复用凭据准备和就绪检查。需要 Gateway 时优先使用 [统一离线入口](offline-install.md) 的 `deploy.sh install --gateway`，它会先导入并固定随包 Gateway 镜像；直接调用 `install.sh --offline --gateway` 则需要提前将匹配镜像导入本地。FT 不在基础包内。新包使用 gzip 压缩镜像，目标机需要 `gzip`；旧版 zstd 包仍需 `zstd`。

ARM 主机需要将每个启用服务的镜像替换为兼容 ARM 的 tag 或多架构镜像。Gateway 的 CR 镜像按架构发布，ARM64 部署设置 `BISHENG_GATEWAY_IMAGE=cr.dataelem.com/dataelement/gateway:v2.1.0-arm64`。Socket proxy 的 AMD64 tag 为 `0.3.0`，ARM64 部署需设置 `DOCKER_SOCKET_PROXY_IMAGE=cr.dataelem.com/tecnativa/docker-socket-proxy:0.3.0-arm64`；沙箱必须使用可用的对应架构镜像。

## OnlyOffice 报告编辑的 JWT 配置

使用报告编辑时，OnlyOffice 的 `JWT_ENABLED` 应设为 `"true"`，`JWT_SECRET` 与毕昇系统配置中的 `office_jwt_secret` 保持一致。

`docker-compose-office.yml` 挂载 `office/config/local-production-linux.json`，仅对以 `/api/v1/report/callback` 或 `/api/v1/workflow/report/callback` 结尾的回调地址发送出站 JWT。规则兼容不同域名、IP、端口、部署路径前缀及回调查询参数。其他出站请求（包括文档下载）不附加 Bearer 头，避免与 MinIO 预签名 URL 的认证冲突；编辑器和命令接口的 JWT 校验继续保留。

已有部署需合并这一文件挂载；自定义 `DOCKER_VOLUME_DIRECTORY` 时，先将覆盖文件复制到该目录的 `office/config/local-production-linux.json`。文件缺失会直接报错，不会自动创建同名目录。保留现有 `local.json`、密钥、插件及全部数据卷；覆盖文件只包含出站 URL 规则，不包含凭据。OnlyOffice 初始化会调整配置文件属主，因此该挂载保留可写。

配置更新后只重建 `office` 服务，沿用原 Compose 项目与数据卷。验收需覆盖新建、导入、打开已有报告，以及编辑、保存后重新打开；同时确认回调签名校验仍然生效。回退时撤销该覆盖文件的挂载并重新加载原配置。

## 模型微调 bisheng-ft（可选）

FT 默认关闭，按需启用 `ft` profile。安装器以 `docker/.env` 和命令行开关为准，忽略宿主机导出的 `COMPOSE_PROFILES`。请在文件中写明需要的 profile，安装器不接受通配符 `*`。下面的命令从仓库根目录执行。Kubernetes 用户见 [Helm 微调部署](helm/bisheng/README.md#模型微调-ft)。

| 部署项 | 规则 |
| --- | --- |
| 镜像 | 直接使用 `cr.dataelem.com/dataelement/bisheng-ft:v1.0.0`（Linux amd64）或 `:v1.0.0-arm64`（Linux arm64）。FT 单独发版，不随平台换标签。2026-12-29 复核时 `latest` 仍是旧入口。 |
| GPU | Linux 主机需 NVIDIA 驱动与 NVIDIA Container Toolkit。每个实例分配一张卡，`BISHENG_FT_GPU_ID` 默认 `0`。保持镜像自带的单进程入口。 |
| 模型 | `${DOCKER_VOLUME_DIRECTORY:-.}/data/llm/<模型名>` 放完整权重，父目录只读挂到 `/models`。默认目录相对 `docker/`。`BISHENG_FT_MODELS` 可填逗号分隔的模型名，留空使用镜像目录中的全部候选模型。 |
| 任务 | `data/finetune_output` 可写挂到 `/data/jobs`，保存任务状态、上传文件和训练产物。文件系统须支持文件锁，每实例独占任务目录。 |
| 网络 | 默认只向宿主机 `127.0.0.1:8000` 发布。同栈后端走 `http://ft_server:8000`，不经过宿主机端口。跨主机时设置 `BISHENG_FT_BIND_IP` 为受控内网地址并限制访问来源，`BISHENG_FT_PORT` 可改发布端口。不要把训练接口发布到公网。 |

```bash
# 可选，先准备 .env，再按上表配置 GPU 和模型
bash docker/install.sh --ft --prepare-only
# 已有模型可直接启动，镜像不会自动下载权重
bash docker/install.sh --ft
docker compose -f docker/docker-compose.yml --profile ft ps ft_server
docker compose -f docker/docker-compose.yml --profile ft logs --tail 100 ft_server
```

`--ft` 只追加 FT 开关，保留已有的 Gateway 和 app-runtime 选择。默认官方镜像在准备时按本机、正式安装和 `update ft` 时按 Docker 服务端架构选择。自定义镜像和已导出的 `BISHENG_FT_IMAGE` 优先，手工 Compose 请显式核对架构。基础离线包不含 FT，`--offline` 不与 FT 同用。离线 GPU 环境应另行导入相同架构的发布镜像与模型，按[独立部署指南](../docs/PRD/multimodal-finetune/毕昇模型微调部署与使用指南.md)接入。

**验收和登记**　先从后端容器检查连通性、协议、GPU 及已就绪模型。`/health` 正常并不表示模型文件齐全。

```bash
docker compose -f docker/docker-compose.yml exec -T backend python - <<'PY'
import json, urllib.request
for path in ("/health", "/v2.1/sft/gpu", "/v2.1/sft/model"):
    with urllib.request.urlopen("http://ft_server:8000" + path, timeout=15) as r:
        data = json.load(r)["data"]
    if path == "/health":
        assert data["contract_version"] == 2
    elif not data:
        raise SystemExit(f"{path} 未就绪")
    print(path, "OK" if path.endswith("/gpu") else data)
PY
```

用平台超级管理员或租户管理员进入「模型 → 模型微调 → 训练服务管理」，登记完整地址 `http://ft_server:8000`，点击「检测并同步模型」。外置训练服务器填写后端实际可达的 HTTP(S) 地址。不要填写容器内的 `localhost`、接口路径或凭据。每个租户使用独立训练服务及任务目录。上线前用小样本完成训练、重新加载和推理。

**升级和停用**　旧版 `v0.5.0` 的 Redis 配置、启动脚本及容器目录已退出编排。先停止新任务，确认训练、推理都结束，备份旧配置、基座模型、训练输出和平台记录，保留旧镜像与旧编排用于回退。核对旧权重布局和历史产物兼容性，必要时给新服务单独分配目录。修改已有 `docker/.env` 的 `BISHENG_FT_IMAGE`，再执行下列相应命令。安装及更新脚本会拒绝已知旧标签，不会转换历史任务。

```bash
# 已部署平台仅更新 FT，先确认仓库已登录
bash scripts/deploy.sh update ft
# 停用时先停止现有容器，再移除持久化开关
docker compose -f docker/docker-compose.yml --profile ft stop ft_server
bash docker/install.sh --no-ft --prepare-only
```

## 基础服务配置

全新部署由客户提供 MySQL、Redis、MinIO、Elasticsearch、Milvus 密码，不内置可用默认密码。MySQL、Redis、Elasticsearch、Milvus（及统计 ES）至少 6 位；MinIO 原生密钥至少 8 位；不要求数字、字母和符号组合，仍拒绝占位符。数据目录默认位于 `docker/` 下，由 `DOCKER_VOLUME_DIRECTORY` 控制。平台使用专用网络 `bisheng-network`（可通过 `BISHENG_NETWORK_NAME` 修改），沙箱使用 `bisheng-runner`。

端口和资源需要满足 Compose 配置；Elasticsearch 的宿主机配置、外部模型及文档服务按实际环境准备。首次启动后仍需注册用户、配置模型。

## 隔离执行与端口安全变更

中间件宿主机端口默认只绑定 `127.0.0.1`（`BISHENG_MIDDLEWARE_BIND_IP` / `BISHENG_MINIO_BIND_IP`）。远程维护走受保护的入口、防火墙和 TLS，不把 MySQL、Redis、Elasticsearch、Milvus、OpenFGA 直接暴露到公网。`install.sh` 会生成 32 字节私有 `SANDBOX_TOKEN`，并拒绝空值、公开默认值和过短值。代码节点不再回退到进程内本地执行器。

## 查看启动状态

```bash
cd docker
docker compose ps
docker compose logs -f backend backend_worker
# 启用 Gateway 时检查授权结果：
docker compose logs gateway
```

`up -d` 返回表示已执行后台启动，服务是否就绪需查看状态和日志。默认入口为 `http://服务器IP:3001`。

`backend_worker` 等待 `backend` 健康后启动，确保首次建表和迁移已完成。旧部署若在首次启动时出现 `permission_catalog_release` 表不存在，随后文件处理报 `knowledge_model_read_runtime_unconfigured`，应先确认 `backend` 已健康，再执行 `docker compose restart backend_worker`。仅容器显示运行不能证明 Worker 初始化成功。

在仓库根目录执行 `bash scripts/deploy.sh help` 可查看服务、别名及对应 profile。`mysql-init`、`openfga-migrate`、`gateway-db-init` 是一次性任务。默认 `restart` 和 `update` 的目标仍为 `backend`、`backend_worker`、`frontend`，更新 backend 仍须提供知识工具升级确认参数。`logs` 和 `exec` 保留 backend 与 worker 两个目标。

**单机 Worker 检查**　Compose 的 `backend_worker` 在同一容器启动 Celery、灵思和 Beat。后台进程退出后，Beat 仍可能让容器保持 `running`。在 `docker` 目录执行 `docker compose top backend_worker`，核对 `min_worker`、`bisheng/linsight/worker.py` 和 `celery … beat`，再用 `docker compose exec backend_worker celery -A bisheng.worker.main inspect active_queues -t 10` 检查四个队列。不要直接扩容整个容器，否则也会复制调度器。

## 其他部署方式

- Vibe App 的 `app-runtime` profile 在全新部署默认启用。宿主隔离、基础运行镜像和容量等实际运行前提见[应用工场部署说明](../docs/architecture/14-app-factory-deployment.md)与[宿主隔离说明](../deploy/runtime-manager/README.md)。这些条件尚未满足时操作会明确失败，默认开关不替代运行准入。
- Kubernetes 部署见 [Helm 说明](helm/README.md)。
- Office 可选服务使用 `docker-compose-office.yml`。

## 默认客户端与依赖下载

部署 YAML 使用 `bs_client`，旧 `dsh` 仍兼容，同时存在时新块整块优先。后端忽略旧的 `enabled` 字段，客户端基本接入始终开启。`platform_public_url` 可留空，登录、Chat、会话、Work 工具和技能按当前请求地址工作。需要固定公开地址时才配置它，URL 为不带路径的 HTTP(S) origin。

标准代理保留公开 Host 与端口。外部 TLS 终止代理应覆盖客户端转发头，并在 `nginx/conf.d/default.conf` 的 `geo $bs_trusted_edge` 中登记其真实 IP/CIDR；无需为此填写客户端部署地址。后端仅信任 `bs_client.trusted_proxy_hosts` 声明的代理，默认 Compose 为 frontend/gateway。直接访问后端时不会相信任意客户端传入的转发头。

全新在线部署在受控准备阶段从 PyPI（含 wheel 文件域名）与 npm 下载基础镜像未预装的包；`.env` 中 `BISHENG_RTM_BUILD_INDEX_URL`、`BISHENG_RTM_BUILD_NPM_REGISTRY` 可改为企业源。`BISHENG_RUNTIME_OFFLINE=true` 选择离线，缺包明确失败，不自动改用公网。安装/编译和正式运行继续使用既有出站限制。

首次运行 install.sh 为各运行时身份生成不同随机密钥，重跑不会轮换。关闭 Vibe 时将实际 YAML 的 `app_runtime.enabled` 改为 false，并从 `.env` 的 `COMPOSE_PROFILES` 移除 app-runtime；保留数据。仅修改 profile 不会修改用户自管 YAML。沙箱按现有 endpoints/执行器配置关闭，已有会话的停用需要单独安排。

模板服务 tag 跟随 v3.2.0-beta2，实际安装需使用包含本次变更的后端/运行时发行镜像。源码验证不表示镜像已构建、已推送或线上已更新。

## 中间件凭据配置（v3.2.0-beta2）

仍使用本文开头的原命令。首次在同一安装过程中输入并确认密码；密钥、加密配置、组件凭据文件和版本参数由安装器自动管理。再次执行逐项选择是否改密，直接回车保留；选中项按提示隐藏输入并确认维护。失败修复后仍用原命令续跑，无需手动执行 keygen/prepare 或填写 bundle/key/revision。

标准单机部署将受限文件保存在固定目录 `/opt/bisheng/.credential-security/`（目录不存在时自动创建，权限 0700），`.env` 自动记录其中的当前凭据包和密钥路径。代码目录下不再存放凭据。纳入现有公司备份制度。密钥缺失时按提示提供匹配备份，不会生成新密钥覆盖。无需宿主机 Python，但需要含 credential_tool 的配套后端镜像及能访问本机路径的 Docker daemon。

发现受管 v1 凭据包时，安装器提示维护确认，将原生文件、输入和历史材料转换为 v2 密文；验证连接、应用就绪和全部容器旧文件引用后，才清理已核验的旧文件。已有 ES 无认证时，原命令询问是否启用：回车或 n 保留当前状态，y 隐藏输入新密码并在维护窗口内保留原数据卷、索引和镜像完成切换；服务端已认证但客户端缺少凭据时引导录入现用 elastic 密码。未知状态、未经验证的原生旧布局、非单节点 8.12.0 或已有 TLS 升级路径明确拒绝，不猜测或关闭现有安全设置。失败保留加密状态与恢复备份，重新执行原命令恢复。多节点停写需要由维护负责人统一协调。

正常部署与失败处理见 [HTML 运维手册](中间件凭据运维手册.html)。无人值守仅需由自动化平台在 `.env` 配置 `BISHENG_CREDENTIAL_INPUTS_FILE` 指向受限密码文件清单，执行命令不变。辅助 `credentials.sh` 的显式路径参数保留用于专项维护。

应用配置中的受管密码字段加密保存，原生中间件文件以受限明文挂载。主密钥不写入代码或镜像，不可对所有人放开。普通部署账号需要 Docker 授权和文件访问权；rootless 仍明确拒绝。Gateway 使用相同安装入口，读取受限配置中的 Redis 凭据和 MySQL 客户端文件；业务账号密码和 HMAC 密钥按已有 `.env` 约定生成并保留，重复部署不隐式修改既有 Gateway 数据库账号。本次不修改 Helm Chart。Milvus 原生内部消息中的 Base64 凭据按用户确认保留例外，不视为加密。标准新装 ES 为单机 HTTP 策略；集群、TLS、外部组件和多节点按专项方案验证。

### 重新部署时修改密码

仍执行 `bash docker/install.sh` 或 `bash scripts/deploy.sh install`。每项 `[y/N]` 提示中回车保留，输入 y 后填写新密码；可选择任意子集。全部组件预检通过后统一确认维护窗口，脚本暂停应用、修改真实账号、保留原数据和原生配置、更新消费者并验证新旧密码。未选择的弱密码继续显示待治理，不影响其他已选项。

中断时保留 `.env`、整个 `/opt/bisheng/.credential-security`、现用密钥和原数据，修复后重新执行原命令，选择继续原计划并重新确认维护；不会反复猜密码。交互恢复可申请配对回退，仅在原材料、权限、账号和旧密码规则满足条件时执行，其他情况保持维护并交专人处理。

本地验收使用已经缓存的私有覆盖镜像时，可在新交付目录的 `.env` 设置 `BISHENG_IMAGE_PULL_POLICY=missing`，原命令只拉取不存在的镜像；默认值 `always` 沿用原镜像拉取行为。`never` 仅在明确要求完全离线且所需镜像均已缓存时使用。新交付目录会从当前同项目的 Compose 后端容器只读识别原凭据包和数据目录，不覆盖旧代码目录；若存在多个不同来源，停止并要求人工核对。

标准受管范围为 MySQL8.0.43、Redis default账号、MinIO root、已认证的 ES 与 Milvus root。外部/未知模式、当前运行的 Gateway/独立消费者、DM及独立统计ES尚无完整适配，改密前拒绝；不自动降级认证或 TLS。具体证据和待验证项见验证记录。

自动化平台可在 `.env` 设置 `BISHENG_CREDENTIAL_ROTATION_INPUTS_FILE` 为受限 version=1 输入清单，环境变量 `BISHENG_ALLOW_CREDENTIAL_ROTATION=yes` 表示本次维护授权。未提供请求时保持复用；同内容请求已完成后不重复改密。普通人工部署不需要新增参数。
