# 中粮 1125 → 1130 升级说明

**需停服。** 适用于 Kubernetes、ARM64。除导入镜像外，在运维机执行。命名空间和 Helm release 均为 `bisheng`。第 1～3 步不停服。任一步失败立即停止，已停服时按文末“异常回退”处理。

## 1. 核对环境，导入升级镜像

准备本环境的 1125 回退包、1130 Chart、前端、后端和网关镜像包及 `SHA256SUMS`。先备份两个 Chart 目录，仅修改工作副本。

执行以下命令，记录当前版本、镜像和副本数。生产域名应为 `seedmind.cofco.com`，测试为 `seedmindtest.cofco.com`。

```bash
kubectl -n bisheng get ingress cofco-ingress
helm history bisheng -n bisheng --max 3
kubectl -n bisheng get deploy -o custom-columns='服务:.metadata.name,副本:.spec.replicas,镜像:.spec.template.spec.containers[*].image'
kubectl -n bisheng exec deploy/backend-api -- sh -c 'cd /app && PYTHONPATH=/app /app/.venv/bin/alembic current'
```

数据库仅允许单个版本 `f076_subject_id_search_indexes` 或 `f279_pat_write_switch`。

在每个可调度节点进入交付镜像目录，确认清单仅含本次三个包。执行后核对三个包均为 `OK`，记录导入的完整镜像名。

```bash
(
set -eo pipefail
sudo -v
sha256sum -c SHA256SUMS
while read -r hash file; do
  gzip -dc -- "${file#\*}" | sudo /usr/local/bin/ctr -n k8s.io images import -
done < SHA256SUMS
)
```

## 2. 配置网关 Secret

**① 复用当前环境的 MCP Secret**　生产和测试均引用 `gateway-mcp-oauth` 的 `pat-encryption-key`，各用本环境原密钥。执行以下命令，输出 `OK` 后继续，其他结果停止并联系运维核对。

```bash
kubectl -n bisheng get secret gateway-mcp-oauth \
  -o go-template='{{if index .data "pat-encryption-key"}}OK{{else}}MISSING{{end}}{{"\n"}}'
```

**② 检查 WorkBuddy Secret**　以下命令在同一 Bash 终端执行。若已有其他名称，先替换第一行的名称。

```bash
WB_SECRET=gateway-workbuddy
kubectl -n bisheng get secret "$WB_SECRET"
```

已存在时直接跳到第 ③ 项。仅返回 `NotFound` 且确认没有其他在用的 WorkBuddy Secret 时才按下面步骤创建。权限报错时停止。

1. 在运维机上，进入代码仓库外仅本人可访问的目录，新建文本文件 `workbuddy.env`。
2. 将下面 8 行完整复制到新文件里，用国强提供的生产参数替换 `<待填写>`，核对目标地址后保存。

```
WORKBUDDY_ENABLED=true
WORKBUDDY_CLIENTID=<待填写>
WORKBUDDY_CLIENTSECRET=<待填写>
WORKBUDDY_ISSUER=https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2/1487262515720103140
WORKBUDDY_TOKENURI=https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2/1487262515720103140/token
WORKBUDDY_JWKSURI=https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2/1487262515720103140/keys
WORKBUDDY_USERINFOURI=https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2/1487262515720103140/userinfo
WORKBUDDY_TARGETURI=https://seedmind.cofco.com
```

在 `workbuddy.env` 所在目录的 Bash 终端执行以下命令，创建 WorkBuddy Secret。

```bash
(
set -eo pipefail
chmod 600 workbuddy.env
for k in ENABLED CLIENTID CLIENTSECRET ISSUER TOKENURI JWKSURI USERINFOURI TARGETURI; do
  grep -Eq "^WORKBUDDY_${k}=[^[:space:]<]" workbuddy.env || { echo "请填写 WORKBUDDY_$k"; exit 1; }
done
kubectl -n bisheng create secret generic "${WB_SECRET:?}" --from-env-file=workbuddy.env
)
```

**③ 验证 WorkBuddy Secret**　核对以下命令列出的非空键名与上面 8 项一致。若键名不同，在第 3 步填写实际键名。验证后清理临时明文文件，勿提交到 Git。

```bash
kubectl -n bisheng get secret "$WB_SECRET" \
  -o go-template='{{range $k,$v := .data}}{{if $v}}{{$k}}{{"\n"}}{{end}}{{end}}'
```

## 3. 配置 Helm values.yaml

只改 1130 Chart 根目录的 `values.yaml`。以下按生产域名填写。**复制时保留缩进，已有同名字段就替换，其他字段保留。** 缺少对应模板时先向交付方领取完整 Chart。

### 3.1 镜像

将导入的镜像名按最后一个 `:` 拆成仓库和标签，分别替换以下位置的两行。

| 位置 | `repository` | `tag` |
|---|---|---|
| `backendImage` | 后端仓库 | `v3.0.0-beta1-113011-arm64` |
| `frontend.image` | 前端仓库 | `v3.0.0-beta1-113010-arm64` |
| `gateway.image` | 网关仓库 | 交付清单中的网关标签 |

### 3.2 网关免登和请求头过滤

找到顶层 `gateway:`，把下面整段粘贴到它下面，与 `image:` 对齐。若已有同名列表，保留其他用途的条目。同名环境变量只留一条。别改 `configMaps.gatewayAppConf` 里的模板。

```yaml
  extraEnv:
    - {name: WORKBUDDY_SOURCE, value: "wecom"}
    - {name: WORKBUDDY_TENANTID, value: "REPLACE_TENANT_ID"}
    - {name: WORKBUDDY_ALLOWALLWECOM, value: "true"}
  secretEnv:
    - {name: WORKBUDDY_ENABLED,     secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_ENABLED}
    - {name: WORKBUDDY_CLIENTID,    secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_CLIENTID}
    - {name: WORKBUDDY_CLIENTSECRET, secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_CLIENTSECRET}
    - {name: WORKBUDDY_ISSUER,      secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_ISSUER}
    - {name: WORKBUDDY_TOKENURI,    secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_TOKENURI}
    - {name: WORKBUDDY_JWKSURI,     secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_JWKSURI}
    - {name: WORKBUDDY_USERINFOURI, secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_USERINFOURI}
    - {name: WORKBUDDY_TARGETURI,   secretName: REPLACE_WB_SECRET, secretKey: WORKBUDDY_TARGETURI}
    - {name: BISHENG_MCP_OAUTH_KEY, secretName: gateway-mcp-oauth, secretKey: pat-encryption-key}
  mcpOAuth:
    enabled: true
    secretName: gateway-mcp-oauth
    secretKey: pat-encryption-key
  defaultFilters:
    - RemoveRequestHeader=X-Qwenwork-SSO-Token
```

用编辑器“全部替换”以下 2 项。只填引用，不粘贴密钥原文。

| 搜索 | 替换为 |
|---|---|
| `REPLACE_TENANT_ID` | 腾讯企业 ID，保留双引号，例如 `"1487262515720103140"` |
| `REPLACE_WB_SECRET` | 第 2 步 `WB_SECRET` 的值。示例假定键名与变量名一致，若不同只改对应的 `secretKey` |

模板通过 `mcpOAuth` 注入 `MCP_OAUTH_PAT_ENCRYPTION_KEY`。仅当预演中网关缺少该变量时，在 `secretEnv` 下补一行：

```yaml
    - {name: MCP_OAUTH_PAT_ENCRYPTION_KEY, secretName: gateway-mcp-oauth, secretKey: pat-encryption-key}
```

预演和发布后都要核对网关容器中 `MCP_OAUTH_PAT_ENCRYPTION_KEY` 和 `BISHENG_MCP_OAUTH_KEY` 各出现一次，均引用 `gateway-mcp-oauth/pat-encryption-key`。确认 Secret 中 `WORKBUDDY_ENABLED` 为 `true`，`WORKBUDDY_TARGETURI` 与腾讯菜单目标一致。保留 HMAC 密钥，移除 `workbuddy.test-users`。网关 Secret 轮换时递增 `gateway.secretVersion`。

### 3.3 千问授权

在 `gateway:` 下找到 `mcp:`，将下面整段贴在其内部，替换同名字段。保留 `loginPath`、`successUrl` 和已批准的回调列表，确认列表包含 `^qwenwork-cn://mcp-oauth$`。

```yaml
    enabled: true
    publicUrl: "https://seedmind.cofco.com"
    loginWait: true
    autoApprove: false
    refreshTtlSeconds: 604800
    passThroughBishengToken: false
    publicToolPrefix: "seedmind_"
    toolRenameMaxBodyBytes: 104857600
```

生产默认手动确认，刷新有效期 7 天，MCP 请求体上限 100 MB。219 测试环境将 `autoApprove` 改为 `true`，并将本节和下节的域名统一替换为 `seedmindtest.cofco.com`。

### 3.4 后端套件地址

找到 `configMaps.backendConf` 下的 `config.yaml: |` 文本块，在块内与其他顶层配置对齐粘贴。已有 `open_api` 时仅更新下列字段，保留其余 IAM 参数。

```yaml
      open_api:
        public_base_url: "https://seedmind.cofco.com"
        qwenwork_sso:
          enabled: false
          allow_session: false
```

保存后搜索 `REPLACE_`，结果应为 0。核对 `configMaps.defaultConf` 中 `/mcp`、`/authorize`、`/token`、`/register`、两组 OAuth 元数据及 `/api/` 均转发到网关。外部 `cofco-ingress` 和 Nginx 上传上限须覆盖业务上限。

## 4. 停服与备份

按表中版本依次修改对应 `values.yaml` 的 **`replicas`**。保持各组件启用状态，中间件不停。恢复时使用第 1 步记录的副本数。

| 配置位置 | 停服（1125） | 迁移（1130） | 恢复服务 | 最后启动 |
|---|---:|---:|---:|---:|
| `backendApi.replicas` | 0 | 1 | 恢复 | 保持 |
| 各 `backendWorker*` 下的 `replicas`，Beat 除外 | 0 | 0 | 恢复 | 保持 |
| `frontend.replicas`、`gateway.replicas` | 0 | 0 | 恢复 | 保持 |
| `backendWorkerBeat.replicas` | 0 | 0 | 0 | 1 |

1. 确认 1125 工作副本与第 1 步记录一致，1130 Chart 仅有 `backend-migrate` 迁移钩子，`backendApi.enabled: true`。在同一 Bash 会话定义下方命令。每次在对应 Chart 根目录执行，先核对镜像、挂载、Secret 引用及副本数。`--reset-values` 会清除历史覆盖值，缺少现场配置时停止。

```bash
publish_bisheng() {
  helm lint . &&
  helm upgrade bisheng . -n bisheng --reset-values "$@" --dry-run >/dev/null &&
  helm upgrade bisheng . -n bisheng --reset-values "$@" --wait --timeout 10m
}
```

2. 关闭入口和写入。在 **1125 Chart** 先只把 Beat 改为 0，执行 `publish_bisheng --no-hooks`。等任务完成，再按停服列设为 0，重复该命令。确认业务 Pod 已退出。
3. 备份业务库、OpenFGA 库、对象存储和 Redis 队列。保留修改前的 Chart、values、Secret、腾讯配置和旧镜像，确认可恢复。

## 5. 升级数据库，启动 1 个 API

进入 **1130 Chart**，按第 4 步表格的“迁移”列设置副本，执行 **`publish_bisheng`**。本次必须运行迁移钩子。发布成功后检查数据库和 API。

```bash
kubectl -n bisheng get job backend-migrate
kubectl -n bisheng exec deploy/backend-api -- sh -c 'cd /app && PYTHONPATH=/app /app/.venv/bin/alembic current'
kubectl -n bisheng exec deploy/backend-api -- /app/.venv/bin/python -c 'from urllib.request import urlopen; print(urlopen("http://127.0.0.1:7860/health",timeout=10).read().decode())'
```

若 API 尚未监听，稍后重试健康检查。确认 Job 完成、数据库为 `f090_space_recycle (head)`、健康检查返回 `{"status":"OK"}`。DBA 核对 `open_api_tenant_setting.pat_write_enabled` 及下表。未通过则保持停服。

| 新增表 | 普通索引数 | 唯一约束 |
|---|---:|---|
| `knowledge_space_recycle_entry` | 2 | `uq_ks_recycle_operation` |
| `knowledge_space_recycle_member` | 2 | — |
| `knowledge_space_recycle_index_state` | 1 | — |

## 6. 恢复部署并验收

在 1130 Chart 按第 4 步表格的“恢复服务”列设置副本，执行 `publish_bisheng --no-hooks`。服务就绪后按“最后启动”列再执行一次。仅开放测试流量。

- [ ] **部署**　`kubectl -n bisheng get pods` 确认副本就绪、无持续重启。将同配置预演清单与本次发布清单做脱敏比对，确认无意外变化。
- [ ] **登录**　原登录正常。WorkBuddy 已同步员工直达知识库，未同步或仅有本地账号返回 `10620`，禁用账号仍被拒绝。
- [ ] **回收站**　`celery`、`knowledge_celery` 有消费者。测试文件删除后仅回收站可见，恢复后回到原目录且可检索。
- [ ] **千问**　`/api/v1/env` 返回 200，OAuth issuer 与对外地址一致，授权回跳成功。用有写权限的账号验证根目录和子目录上传、解析、标签写入。租户须开启个人令牌写入。凭证不可复用，同名文件确认前不移动。

通过后开放流量。归档脱敏 Chart 和 values，记录发布目录、修订号及 Secret 恢复方式。

## 异常回退

- **仅免登或上传异常**　暂停对应入口。用 1130 Chart 恢复备份中的相关配置，执行 `publish_bisheng --no-hooks` 并复验。
- **迁移失败**　保持停服，由 DBA 核对达梦版本、字段、表和索引。禁止手改版本号或删表。
- **退回 1125**　停写停服，备份新增数据，隔离新版队列任务。已开始迁移时由 DBA 恢复升级前数据库并核对对象和索引。用备份的 1125 Chart 和原副本数执行 `publish_bisheng --no-hooks`，验证登录、检索后开放流量。禁止直接回退到缺少现场配置的历史修订。
