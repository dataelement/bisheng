# 109 离线包部署验证（2026-11-30）

## 本轮范围与状态

用户授权在 `192.168.106.109:/opt/server/offline-bundle` 验证包含 Gateway 的离线部署；仅允许手工调整部署 YAML 中冲突的宿主端口、容器名，不在机器上修补交付脚本或业务代码。

本轮结果：**包含 Gateway 的 amd64 离线安装及 API 注册、登录验收通过**。安装退出码 0；17 个常驻服务运行、重启次数均为 0，7 个具备健康检查的常驻服务均 healthy；两个一次性初始化任务退出码均为 0。服务保持运行，可从 `http://192.168.106.109:3001` 访问。

## 交付版本

- 版本：`3.1.0-offline-test-20261130.2`，架构 `amd64`。
- 应用 tag：`v3.1.0-offline-test-20261130.2`，提交 `41bc9c8942d89e784085c5567e4bb9c45d63b84d`。
- 打包 tag：`offline-bundle/v3.1.0-offline-test-20261130.2`，提交 `0530ac9e32`。
- [实际成功的构建与上传任务](https://github.com/dataelement/bisheng/actions/runs/46382629709/job/141725123695)。CI 已对上传文件做完整回读 SHA256 校验。
- 下载目录：`https://nexus.dataelem.com/repository/raw-hosted/deploy/bisheng/3.1.0-offline-test-20261130.2/amd64/`。
- 三个基础包分卷合计 4,559,011,840 字节，Gateway 镜像归档 278,847,145 字节；镜像归档均使用 gzip，无需 zstd。
- Gateway：`cr.dataelem.com/dataelement/gateway:v1.9.3`，digest `sha256:ce68e50fe2847ebb66396a97ee7ffb904a1b909183d1a7f72c22f7b30ace63f1`。

## 本轮宿主预检

- CentOS 7.9 / x86_64；Docker 24.0.5；Compose v2.20.2。
- `python3` 为此前经用户授权准备的 Python 3.11.15；gzip、tar、sha256sum 均可用。本轮未安装宿主依赖。
- 传输前目标目录为空；根分区约 54 GiB 可用，内存约 27 GiB available。
- 默认 Compose 项目 `bisheng` 不存在，交付使用的固定网络均不存在；默认 runtime 数据目录 `/opt/bisheng/app-data` 不存在。
- 存在其他项目的六个同名容器及七处宿主端口冲突，需要在本次 YAML 中调整；不修改已有项目。
- 从同机现有 DSH Gateway 配置只读提取许可，作为本次部署的 `license.txt`（0600）；未改原配置，报告不记录许可明文。

## 证据目录

部署目录下 `.validation/`（0700）保存安装前容器列表、容器 ID / StartedAt / image ID 以及镜像列表。后续安装日志、允许的 YAML 差异及验证结果保存在同目录。

## 执行命令

```bash
bash /opt/server/offline-bundle/deploy.sh install --gateway --license-file /opt/server/offline-bundle/license.txt --public-url http://192.168.106.109:3001
```

原版入口自动读取连续分卷、解包、校验、导入镜像并启动。禁止手工修改入口或包内安装脚本以绕过失败。


## 实际安装与验收

1. 联网 Mac 从仓库取得发布文件，经 SSH 传入 109。为避免 Mac 空间不足，逐文件流式中转；109 没有连接 Nexus 下载。脚本、三个分卷、Gateway 镜像及 manifest 在本机与 109 两端逐文件 SHA256 校验通过，目标目录总校验再次通过。
2. 原版 `deploy.sh` 自动连续读取三卷并解包，无手工合并；包内镜像、部署归档校验通过。使用 gzip 导入 13 个基础镜像及 Gateway v1.9.3，安装过程未运行镜像拉取。
3. 第一次启动在既有 `bisheng-redis` 容器名冲突处停止。随后只修改下表列出的六个容器名、七处宿主端口；再次运行同一安装命令，退出码 0。原 YAML 和完整 diff 保存在 `.validation/`。
4. MySQL、Redis、MinIO、etcd、Milvus、OpenFGA、后端健康检查通过；Gateway、前端、Worker、runtime-manager、代理、两个 code-runner 均运行且无重启。`gateway-db-init` 与 `openfga-migrate` 正常退出 0。后者继承镜像健康检查，Exited 状态下的 unhealthy 不表示迁移失败，应以退出码判断。
5. 后端 `/health`：HTTP 200、`{"status":"OK"}`。平台首页和 `/workspace/`：HTTP 200；从 Mac 访问首页、workspace 及各自脚本资源也返回 200。
6. 经平台入口 `/api/v1/web/config`：HTTP 200；未登录 `/api/v1/user/info`：HTTP 401。实际生成的 Nginx 配置把相应 API 代理到 `gateway:8080`。
7. `/api/license/status`：HTTP 200，`version=pro`、`expired=false`；`/api/v1/env` 返回 `pro=true`。
8. 在新库 0 用户的状态下，通过正常验证码、RSA 加密注册接口创建 `offline_admin`（user_id=1），再通过验证码登录；携带返回的会话访问 `/api/v1/user/info`，HTTP 200、业务状态 200，返回同一用户。未通过 SQL 写用户、关闭验证码或绕过 Gateway。
9. 重新核对全部 69 个交付文件：只有 `docker/docker-compose.yml` 与原归档不同；入口 `deploy.sh` SHA256 与发布索引相同。生成的 `.env` 为 `app-runtime,gateway`，`BISHENG_PRO=true`，runtime offline=true、pull policy=never。

验证管理员随机凭据保存在 109 的 `/opt/server/offline-bundle/.validation/admin-credentials.json`，权限 0600；报告和代码库不包含密码或许可明文。

## 允许的 YAML 变更

| 原容器名 | 本次部署容器名 |
| --- | --- |
| bisheng-mysql | bisheng-offline-mysql |
| bisheng-redis | bisheng-offline-redis |
| bisheng-milvus-etcd | bisheng-offline-milvus-etcd |
| bisheng-milvus-minio | bisheng-offline-milvus-minio |
| bisheng-milvus-standalone | bisheng-offline-milvus-standalone |
| bisheng-gateway | bisheng-offline-gateway |

| 原宿主端口 | 新宿主端口 | 容器端口 |
| --- | --- | --- |
| 3306 | 23306 | 3306 |
| 6379 | 26379 | 6379 |
| 8080 | 28080 | 8080 |
| 8081 | 28081 | 8081 |
| 9100 | 29100 | 9000 |
| 19530 | 29530 | 19530 |
| 9091 | 29091 | 9091 |

替换前逐项确认原名称/端口被其他项目占用，新名称/端口空闲；服务名、内部通信端口、项目名、网络与业务配置未手工调整。

## 既有服务与资源

- 安装前记录 76 个既有容器。最终仍在的 75 个，容器 ID、StartedAt、镜像 ID 均保持不变；预检时的一个 `bisheng-isolation-*` 临时容器最终已不存在，未核实其删除原因，本轮未对它发出停止或删除命令。
- 本轮未停止、删除、重建其他 Compose 项目的容器，未安装依赖，也未修改原 DSH Gateway 配置。
- 验收后根分区约 40 GiB 可用，内存约 19 GiB available。

## 验收边界

本轮验证的是已发布的 amd64 测试包、真实 Docker 导入及包含 Gateway 的新部署/API 登录。安装使用本地材料与 `--pull never --no-build`；没有调整宿主防火墙或物理断网，因此不能等同于已完成真正隔绝外网的全部业务验收。ARM、WebSocket、模型调用、文档解析与实际 Vibe App 构建/运行等业务不在本轮覆盖内。

应用 `/api/v1/version` 仍显示源码内的 `3.1.0-beta1`；本次工件版本由固定下载索引、镜像 tag 与镜像 ID 确认，没有现场修改应用版本标识。
