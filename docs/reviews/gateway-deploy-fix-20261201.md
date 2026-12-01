# Gateway 部署恢复与审查（2026-12-01）

## 问题与结果

基于 `origin/feat/3.1.0=23d5f237c17722d0d29cc22c50cb687d8f045431`，恢复既有 Gateway 部署能力。原安装器直接拒绝 Gateway；旧许可/HMAC/业务账号与 Nginx 生成逻辑被移除，初始化仍尝试无密码 MySQL root 连接。此次修复普通 `docker/install.sh`、运维包装入口和新版离线 `deploy.sh install --gateway`，沿用当前凭据安装流程。

## 改动与边界

- `docker/lib/gateway-install.sh`：校验许可文件与公开地址，稳定保存 HMAC 和业务账号密码，生成 API/WebSocket 代理配置，启动 Gateway，等待授权状态有效。未知/尚未加载的许可状态继续等待，明确过期或无效则失败。
- `docker/gateway/init.sh`：使用挂载的 `mysql-client.cnf` 认证 root；创建缺失业务账号并授予自有库权限，以保存密码验证业务连接。不执行隐式 `ALTER USER`，错误保留现场供原命令重试。
- Redis 密码复用既有 `gateway-application.yml`；后端 HMAC 的 `!env` 引用继续生效，可在普通新装完成后启用 Gateway而不重新生成中间件凭据。
- 重复部署保留密码、密钥、凭据版本和相同内容的 Nginx 挂载路径；因安装器会重建后端，Gateway 部署同时重建 frontend，刷新 Nginx 静态 upstream 地址。
- 离线入口先导入并校验随包 Gateway 镜像、固定其引用，再携带同样参数和原终端调用 `install.sh --offline`。缺少本地 Gateway 镜像、架构不符或初始化失败不会继续拉取/启动。
- 不扩展现有自动中间件改密：该编排当前只恢复 backend/worker/frontend，无法完整恢复 Gateway 消费者，因此启用 Gateway 时在账号写入前拒绝选中改密，普通部署/全保留不受影响。
- 修正两处已有测试夹具：读取当前模板后追加同名 BS_* 造成 dotenv 重复键；直接准备配置包的改密夹具缺少当前模板所需绑定。生产 dotenv 校验与密码规则未放宽。

## 验证

| 项目 | 结果 |
| --- | --- |
| 最终后端/部署组合回归 | 95 passed，0 failed，0 skipped；7 条既有依赖弃用警告 |
| Gateway 专项 | 14 passed，真实凭据准备与加密，Docker/MySQL 边界替身 |
| 离线 CLI | 23/23，通过本地真实 HTTP、归档、SHA256；Docker/安装器边界替身 |
| Bash 安装器 | 23/23，实际 install.sh 配合 Docker 替身 |
| 既有离线包/上传 | 通过，本地仓库，检查架构、不可覆盖、幂等上传及通知回归 |
| 实际 Docker Compose 配置 | 20 个服务解析通过，Gateway v1.9.3；核对 license、共享 HMAC、受限挂载、初始化依赖、代理路径 |
| 格式/语法/守卫 | Ruff、Shell、嵌入 Python、CI YAML、八列 QA 表与 diff 空白检查；无架构 VIOLATION，测试虚构密码触发 RULE-7 提示 |

后端组合命令（工作目录 src/backend）：

```bash
PYTHONPATH=. python -m pytest \
  test/deploy/test_gateway_install.py \
  test/deploy/test_credential_one_command.py \
  test/deploy/test_credential_install.py \
  test/deploy/test_credential_compose.py \
  test/deploy/test_credential_rotation_install.py \
  test/core/test_credential_bundle.py \
  test/core/test_credential_checks.py \
  test/core/test_credential_rotation.py -q
```

修复前基线中 one-command 夹具导致 17 个失败，另三个文件通过 31 项；本轮修正夹具后，相关路径均进入实际测试，不通过忽略失败、关闭校验或替换生产实现来计为通过。

## 七维度复核

| 维度 | 结论 | 核查依据 |
| --- | --- | --- |
| 边界条件 | PASS | 空/缺失许可、非法地址、加载中许可、明确无效许可、缺镜像、错误架构、初始化失败与重试 |
| 权限与认证 | PASS | root 凭据走受限文件；业务账号仅自有库；许可有效才报成功；无业务 API/租户/权限契约改动 |
| 并发与幂等 | PASS | 既有交付锁与凭据锁继续覆盖；账号 IF NOT EXISTS、无隐式改密；重试身份与配置稳定 |
| 信息泄漏 | PASS | 无真实硬编码凭据；关闭 xtrace；密码不进 MySQL argv；许可/HMAC 不输出；临时客户端文件 0600 并清理 |
| 测试覆盖 | PASS | 核心路径实际执行，外部进程边界替身；另有实际 Compose 解释 |
| 代码风格 | PASS | 复用当前安装/凭据机制，无新依赖或部署参数，Python 通过 Ruff |
| 文档同步 | PASS | 安装指南、离线指南、F003 design/tasks/QA/验证与版本契约同步 |

## 验证范围

本轮未重新构建发布离线包，也未访问或部署 109。没有实际启动新的 MySQL/Gateway 容器验证 SQL 或 Java 运行，不能把替身回归或此前旧包的 109 结果称为本次实机验收。已发布固定包不会随本次仓库修复自动变化；需用包含修复的新版本重新构建交付。

## Overall：PASS（代码与本地自动化验证范围）

最终组合回归 95 项通过（117.48 秒）；另有离线 CLI 23 项、Bash 安装器 23 项、既有打包上传回归与真实 Compose 配置解析通过。未将实际 MySQL/Gateway 服务运行或新包发布计为通过。
