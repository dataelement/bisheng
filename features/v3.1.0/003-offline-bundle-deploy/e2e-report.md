# F003 E2E 覆盖报告

日期：2026-11-27。平台：本地 macOS / Python 3.10；Linux amd64/aarch64 安装主机与 Docker 操作用受限模拟器验证，不访问生产环境。HTTP 上传/下载、multipart、真实 tar、逐文件流式 SHA256 和目录拷贝均实际执行。

| AC | 自动覆盖 | 结果 |
| --- | --- | --- |
| AC-01 | 电脑无 Docker 下载；显式指定 arm64，与本机架构无关 | PASS |
| AC-02 | 完整包、分卷全量下载；缺远端分卷不误判结束 | PASS |
| AC-03 | 下载重试跳过已校验文件，交付内容不含下载凭据 | PASS |
| AC-04 | 整目录拷贝，禁止网络安装，分卷不落地合并；重复安装保留密钥，互斥锁阻止并发操作 | PASS（Docker 模拟） |
| AC-05 | Gateway 可选下载，复制后配置，启动顺序与镜像引用 | PASS（Docker 模拟） |
| AC-06 | Compose变量/字面镜像引用，架构不匹配拒绝；真实 Compose 解析当前配置为 gateway:v1.9.3 | PASS（拉取/保存模拟） |
| AC-07 | 下载损坏、拷贝损坏、错版本/架构、重复路径、越界tar和目录锁均拒绝 | PASS |
| AC-08 | PUT 与 REST multipart 上传；嵌套目录正确；上传失败不发布固定版本清单 | PASS（本地 HTTP 仓库） |

验证命令与结果：

- `python3 -m unittest discover -s scripts/tests -p test_offline_deploy.py -v`：15/15 通过。
- `bash scripts/tests/offline-bundle.sh`：原有打包、架构、上传幂等与覆盖拒绝、通知回归通过。
- `bash scripts/tests/compose/test-install.sh`：23/23 通过。
- `docker compose --env-file docker/.env.example -f docker/docker-compose.yml --profile gateway config --format json`：实际 CLI 解析通过。
- 所有变更 shell / 内嵌 Python 语法、三个 CI YAML、arch-guard、八列 QA 主表与文档命令检查通过；`git diff --check` 通过。

## 初次报告时尚需实机验收（2026-11-27）

- [ ] 实际 CI 拉取并保存两个目标架构的全部发行镜像（含 Compose 指定 Gateway），向真实 Nexus 发布新版本。
- [ ] 使用只读账号在真实用户电脑下载、拷贝到禁止外网的 Linux 服务器。
- [ ] 验证实际 Docker load、全套服务健康、数据库初始化、license 授权及平台登录/WebSocket。
- [ ] 根据实际需求另行交付模型、文档服务及 Vibe App 的额外运行镜像/依赖材料。

自动化范围内 PASS；整套发行与实机断网部署验收为 PARTIAL，未宣称已发布可下载产物或已完成生产验收。

## 2026-11-30 gzip 交付回归

按用户确认将基础镜像与 Gateway 镜像默认归档改为 tar/gzip。CLI E2E 16/16、Compose 安装检查 24/24 通过，测试中 zstd 命令被替换为失败桩，证实新格式全链路不调用 zstd。归档版本协议通过 Gateway manifest 的 archive 字段明确格式；旧 zstd 仍保留读取兼容。新增附注 tag 提取的实际 Git 回归通过。

## 2026-11-30 真实 amd64 打包与 Nexus 发布

- 发行版本：`3.1.0-offline-test-20261130.2`，应用/Docker 配置 tag 为 `v3.1.0-offline-test-20261130.2`（`41bc9c8942`）。
- 打包工具 tag：`offline-bundle/v3.1.0-offline-test-20261130.2`（`0530ac9e32`）。[真实 CI 运行](https://github.com/dataelement/bisheng/actions/runs/46382629709/job/141725123695) 成功，耗时 1h31m34s；实际 Docker 拉取、架构/RepoDigest 检查、保存归档、gzip、分卷、Gateway 组件构建和 Nexus 发布均已执行。
- 基础镜像 13 个，外层 tar 共 `4559011840` 字节，分为 `2147483648 / 2147483648 / 264044544` 字节三卷。
- Gateway 为 Compose 实际配置的 `cr.dataelem.com/dataelement/gateway:v1.9.3`，amd64，digest 为 `sha256:ce68e50fe2847ebb66396a97ee7ffb904a1b909183d1a7f72c22f7b30ace63f1`；镜像归档为 `gateway-addon/images.tar.gz`（`278847145` 字节）。
- CI 对脚本、三卷、Gateway 镜像归档、Gateway manifest 和最后发布的 `download.json` 均整文件回读并通过 SHA256；本次测试未更新 latest。
- [固定版本下载清单](https://nexus.dataelem.com/repository/raw-hosted/deploy/bisheng/3.1.0-offline-test-20261130.2/amd64/download.json) 已独立 GET 200 验证，全部六个 payload 的 HEAD 大小与清单一致；脚本和 Gateway manifest 的下载 SHA256 再次通过，脚本字节与发行 tag 完全一致。
- 本地最新 CLI E2E `20/20` 通过，含仅打包 tag 的版本解析/原应用 commit 失败检测、Nexus 预检及“部分上传失败时不发布固定清单或 latest，成功后先固定清单再 latest”的回归；既有打包/上传回归通过。Docker 启动相关用例仍使用模拟器。

后续条件化磁盘清理、编号 `/retry-<数字>` tag 和上传完成提示修正已推送分支并完成本地回归；此已发布版本没有重新构建或覆盖。此次真实验收范围为单任务 amd64 打包发布，ARM 全量发行、用户电脑全包下载拷贝和 Linux 实机部署仍待验收。本轮按用户要求未访问或修改 109。


## 2026-11-30 109 实机部署验收

用户本轮恢复 109 验证，授权仅修改冲突的容器名、宿主端口 YAML。测试包 `3.1.0-offline-test-20261130.2 / amd64` 包含 Compose 指定的 Gateway v1.9.3，联网 Mac 中转至 `/opt/server/offline-bundle`，逐文件两端 SHA256 与目录总校验通过。

- 原版入口实际完成自动分卷解包、包内校验、gzip/Docker load（13 个基础镜像 + Gateway）、配置生成和禁止拉取启动。第一次遇容器名冲突；仅改六个冲突名称、七处宿主端口后，原命令重跑退出 0。
- 17 个常驻服务运行且无重启，其中七个带健康检查的服务 healthy；两个初始化任务退出 0。
- 首页、workspace、前端脚本、后端 health、经 Gateway 的公开 API 实测 200；未登录 user/info 返回 401；Gateway 许可为 pro、expired=false。
- 正常验证码注册初始验证管理员、RSA 加密登录、携带会话读取 user/info，HTTP 与业务状态均 200。
- 69 个交付文件逐一对照原归档，仅 Compose YAML 改动；入口与发布 SHA256 相同。仍存在的 75 个既有容器 ID、启动时间与镜像 ID 不变；一个预检时的临时隔离容器消失，未核实原因，本轮未操作它。
- 服务保留运行，访问 `http://192.168.106.109:3001`。详细命令、允许的变更、凭据位置和证据见 `docs/reviews/offline-bundle-109-validation-20261130.md`；目标机 `.validation/` 保存日志和差异。

该实测补齐 amd64 的实际发布、传输、Docker 导入和 Gateway/API 登录验收。没有通过防火墙或物理措施隔绝外网；不宣称完整断网业务、ARM 或 WebSocket 已验收。


## 2026-12-01 发版线合并验证

目标基线 `origin/feat/3.1.0=014d915834`，源为 `codex/offline-bundle-deploy-20261127=e168146dd4`，包含 `feat/3.1.0-offline-bundle=cf8de9c0dc` 的全部提交。合并只在独立工作树完成，没有操作 109。

- 离线 CLI：22/22 通过，真实本地 HTTP、tar、分卷、SHA256；Docker/安装边界使用替身。新增新版凭据安装器委托/终端输入/失败传播、实际目标安装器 Gateway 拒绝及 Unicode 文档解档覆盖。
- Compose 安装器：22/22 通过，使用实际合并后的 install.sh 与 Docker 替身，包含无拉取、本地镜像导入、重试稳定、离线 prepare-only、原有凭据及 Gateway 拒绝边界。
- 既有离线构建/上传回归通过；实际 Docker Compose 解析通过，Gateway 镜像仍为 v1.9.3。
- 额外运行原有 `test/deploy/test_credential_one_command.py`：合并版和原始目标基线均为 4 passed / 17 failed，失败集合完全相同。测试 fixture 在读取现有 .env.example 后再次追加同名 BS_* 拓扑键，触发 dotenv 重复键拒绝；本轮未扩大范围修改该既有 fixture 或放宽生产校验。
- Shell/内嵌 Python/CI YAML 语法、arch-guard、冲突标记与差异空白检查通过。

本轮没有重新构建发行包或在服务器上验收合并版。目标发版线原有 Gateway 凭据适配拒绝条件保留；已发布并在 109 通过的旧安装契约测试包不变，不能将旧包的实机证据当成新版 Gateway 已通过。


## 2026-12-01 Gateway 部署恢复

在最新发版线 `23d5f237c1` 上补齐普通/运维/离线入口的 Gateway 接线，移除部署拒绝；保留自动改密编排尚未恢复 Gateway 消费者时的写前拒绝。许可、HMAC、受限 MySQL 客户端、Redis 配置、代理与初始化/启动顺序已复核。

Gateway 专项 14 项、离线 CLI 23 项、Bash 安装器 23 项通过；实际 Compose 解析 20 个服务并确认 Gateway v1.9.3 及共享配置。原生凭据、改密与 Gateway 组合回归 95 项通过；七维度审查见 `docs/reviews/gateway-deploy-fix-20261201.md`。本次未重新发布包、未部署 109；Docker/MySQL 外部进程仍是替身，实际执行凭据生成/加密和下载归档链路，不冒充实机验证。
