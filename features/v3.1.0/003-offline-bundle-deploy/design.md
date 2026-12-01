# F003 统一离线下载与部署设计

## 1. 基线与确认

基线 `origin/feat/3.1.0-offline-bundle`：`cf8de9c0dc`。方案已在本会话中确认并授权实施；Gateway 的来源按用户最新要求使用发行包的 `docker/docker-compose.yml` 解析结果（仓库实际扩展名为 `.yml`）。不改业务接口、数据库或权限。Constitution C6：凭据使用 CI Secret / 环境变量或终端输入，不硬编码、不写入交付目录。

## 2. 流程

构建 `make-bundle.sh` → `prepare-offline-delivery.sh` 完成可选 Gateway 及索引 → `nexus-upload.sh` 文件校验上传 → 最后发布版本 `download.json` → 电脑 `deploy.sh download` → 拷贝整目录 → Linux `deploy.sh install`。

## 3. 决策

- 一个根目录 `deploy.sh` 作为用户入口，Bash 调度嵌入的 Python 标准库逻辑，curl 使用 stdin 配置接收认证。无额外运行时 `.py` 文件。跨端脚本若将来提供原生 Windows 可执行程序再重审 Bash 前提。
- 固定版本索引代替枚举 Nexus 或逐个探测分卷；清单包含准确顺序、字节数和 SHA256，不使用 latest。发行路径 `deploy/bisheng/<version>/<arch>/download.json`。
- Gateway 单独保存为可选组件，版本从同一发行 docker 目录的 `.env.example` 与 Compose 实际解析结果读取；由 `docker pull --platform`、image inspect 和 RepoDigest 校验后归档。不假设 ARM 后缀；需要其他镜像时先改发行 Compose 配置。
- 对含凭据安装器的发行包，`install` 先用同一安装器准备参数，导入并固定 Gateway 镜像，然后将原终端交给 `install.sh --offline` 完成凭据准备与启动；不绕过安装器。旧版发行包保留原有本地导入及 Compose 禁拉取启动分支。
- 分卷以连续流解 tar，解到临时目录并验证内层归档后原子移动。重复安装保留已展开的 docker 配置与数据，不重新覆盖 `.env` 或轮换运行时密钥。

## 4.1 数据流

Nexus 下载凭据仅在电脑内存/进程环境中使用；curl 凭据由 stdin 传入，不进入 argv。所有选定文件先校验，随后生成本地 SHA256SUMS.download。服务器不需要 Nexus 账号、curl 下载或网络访问。同一交付目录通过 `.delivery.lock` 拒绝并发下载/安装，正常退出删除锁；异常终止遗留锁时提示人工确认无任务后清理，不自动抢占。Linux 架构校验后，对全部已选文件重新计算校验，拒绝链接与越界归档成员；最后检查 Compose 全部启用镜像都已在本地。

## 4.2 文件契约

`download.json`：`schema_version=1`、`product=bisheng`、`version`（不带v）、`arch`、`bundle`、`files[]`，可选 `gateway`。

`files[]`：`name` 为 Nexus 版本目录内相对源文件名；`path` 为本地交付目录内目标路径；`component` 为 base/gateway；`size`、`sha256` 为大小及摘要。base 包含 `deploy.sh` 和 `packages/<bundle>.tar` 或连续 `part.00..NN`；gateway 包含 `gateway-addon/images.tar.gz`、`gateway-addon/manifest.json`。Gateway manifest 记录 image、arch、digest。不允许重复/绝对/父目录路径。

构建 dist 中基础 tar 保持原有平铺文件名，下载器按 path 放入 packages；新索引清单与 legacy 上传路径兼容。上传脚本使用索引精确选择新产物，旧无索引产物保留原行为。

## 4.3 职责

- `deploy.sh`：命令解析、认证下载、精确清单校验、流式安全解包、离线配置与启动。
- `scripts/make-bundle.sh`：原有基础镜像归档，末尾生成交付材料；`--with-gateway` 选择构建 Gateway 组件。
- `scripts/prepare-offline-delivery.sh`：Compose Gateway 镜像归档、复制统一脚本、固定版本清单。
- `scripts/nexus-upload.sh`：逐文件校验/上传，固定清单最后发布，成功后才更新可选 latest 指针。
- CI：GitHub 原生双架构与 Drone amd64 均启用 `--with-gateway`；quality 工作流在 Ubuntu/macOS 运行 CLI 和既有回归。

## 5. 已知坑

| 行为 | 后果与处理 |
| --- | --- |
| Gateway 在有密码 MySQL 上初始化 | 必须用挂载的 mysql-client.cnf，禁止回退无密码 root；仅创建不存在的业务账号并核对保存密码，不隐式 ALTER USER。处理于 docker/gateway/init.sh |
| 重新生成 Nginx 目录 | 内容不变时复用原挂载路径，路由变更时切换新目录；Gateway 部署仍显式重建 frontend，刷新后端重建后的静态 upstream DNS，避免进程继续使用旧地址。处理于 gateway-install.sh |
| Python 源码通过 stdin heredoc 运行 | Python 的 stdin 不是交互终端；用户名/密码提示由外层 Bash 在进入 heredoc 前完成 |
| macOS tar 自动产生 AppleDouble 元数据 | 顶层额外文件不符合发行布局；构建时 COPYFILE_DISABLE=1，解包继续拒绝越界/链接 |
| macOS sha256sum 对格式错误的校验行可能返回0 | 回归用合法长度但摘要错误的数据验证失败路径；新统一脚本使用 Python 流式 SHA256 精确匹配 |
| 版本号进入构建输出和上传路径 | 在所有入口使用路径前拒绝路径字符；分卷大小必须为正整数，awk 输出固定十进制避免跨平台科学计数法 |
| Nexus REST 上传嵌套 Gateway 文件 | raw.directory 使用子目录，raw.asset filename 只传 basename，GET/PUT 使用完整相对路径 |

## 6. 依赖与边界

Incoming：固定版本 docker 目录、已发布平台镜像与 Compose 指定的 Gateway 镜像、CI Secret。Outgoing：Nexus raw 版本目录及交付文件；服务器侧仅本地 Docker/Compose，不调用 backend API。系统工具须预装或另行交付匹配 OS 的离线介质，当前不安装宿主软件。模型和任意应用的运行镜像/依赖不因基础包交付而自动齐备。

## 修订历史

2026-11-27：落实已确认单脚本方案与 Compose Gateway 来源要求，记录文件协议及验证边界。

## 测试 tag 构建（2026-11-27）

`v*-offline-test-*` 推送自动触发 Offline bundle，使用同 tag 的 `-amd64` 原生镜像，不需要创建 Release 或改写正式镜像 tag。等待 CI / Runtime delivery images 产物就绪；上游构建失败且缺镜像时提前退出。测试包只发布版本目录，不更新 Nexus latest。

已通过实际 `docker manifest inspect --verbose` 确认 Compose Gateway v1.9.3 仅支持 linux/amd64，因此测试 tag 只生成带 Gateway 的完整 amd64 包；手动正式打包仍保留原双架构矩阵及架构不符失败的行为。没有猜测或替换 Gateway tag。

## 2026-11-30：改用 gzip

用户明确确认基础包和 Gateway 镜像归档改用 tar/gzip，109 不安装 zstd；调整仅在仓库与 CI 完成，现场脚本和代码不热修。默认产物为 images.tar.gz，Gateway manifest 新增 archive 字段并列入下载索引校验。已有 zstd 包仍可读取，但新交付包不依赖 zstd。基础与 Gateway 镜像拉取均做最多三次重试，以应对已测得的 CR connection reset。

## 2026-11-30：CI 打包重试

GitHub runner 从 CR 拉取后端镜像时出现超过 20 分钟无输出的情况。测试包构建先从 Docker Hub 预拉取已发布的同版本五个业务镜像，作为 Docker 的本地内容寻址缓存；make-bundle.sh 继续拉取原 CR 引用并校验架构与该仓库的 RepoDigest。该缓存不改变交付镜像引用或离线安装行为。

`offline-bundle/v<版本>-offline-test-<标识>` tag 仅触发打包，解析为原始 `v<版本>-offline-test-<标识>`，复用其 Docker 配置和已发布原生镜像。后续 CI 修复可使用唯一的 `/retry-<数字>` 后缀，不覆盖已有 tag。它不触发 v* 业务镜像工作流，也不更新 latest。上游失败检查使用发行 tag 的实际 commit；manifest 的 git_commit/git_ref 也记录该发行来源，CI run_id 记录本次打包运行。该入口用于构建工具或 CI 修复后的重新打包；已有 download.json 的版本仍遵守同名不同内容拒绝覆盖规则。


## 2026-12-01：合入发版线的适配

发版线基线 `014d915834` 已切换凭据安装流程。含 `lib/credential-install.sh` 的包由 `deploy.sh` 保留原终端 stdin、设置禁止拉取策略后委托 `install.sh --offline` 完成密码、凭据、就绪检查与启动；旧版包继续使用已在 109 验证的安装分支。Gateway 拒绝条件现已由完整配置、凭据认证、启动及授权检查替代；离线入口不会直接 Compose 绕过凭据流程。此前成功的测试包固定不变，不将其旧实机结果冒充本次修复的实机验证。

构建时解析 Compose 镜像仅使用临时结构占位文件，不生成或携带真实凭据。解包允许 Unicode 文件名以兼容发版线中文运维手册，下载索引仍只接受原 ASCII 路径；绝对路径、父目录、符号链接和特殊文件仍拒绝。

F001 编号已被发版线积分功能使用，离线包文档统一调整为 F003，保留发版线 release-contract 全部业务归属和不变量，并加入 INV-OFFLINE-1 至 INV-OFFLINE-3。


## 2026-12-01：恢复 Gateway 部署

基于 `feat/3.1.0=23d5f237c1` 修复既有 AC-05 回归，不新增业务接口、表结构或部署参数。`docker/lib/gateway-install.sh` 负责许可/公开地址校验、稳定保存共享密钥及业务账号密码、API/WebSocket 路由生成、Gateway 启动与许可状态探针；普通入口、运维包装入口和新版离线包都复用它。

MySQL 初始化使用 `/run/secrets/mysql-client.cnf`，保留 `CREATE USER IF NOT EXISTS` 语义，验证保存的 Gateway 账号密码能连接其独立数据库；不通过重复安装自动轮换业务账号。受管 Redis 凭据沿用凭据包的 `gateway-application.yml`，业务配置的 HMAC `!env` 引用保留，支持普通部署后再启用 Gateway。

离线入口校验并导入 Gateway 归档、核对镜像架构、将实际镜像引用写入 `.env`，携带相同 Gateway 参数和原 stdin 调用 `install.sh --offline`。安装器拒绝缺少本地 Gateway 镜像，不登录或拉取；首次启动先完成数据库初始化和 Gateway，再启动全栈，全部应用及 Gateway 授权状态通过后才报告成功。

依赖保持 Bash/常用系统命令及 Docker；普通在线安装不依赖宿主 Python，授权探针使用已运行后端镜像内的 Python 标准库。未增加 Go 内存解密组件，也未改变原生文件的受限明文挂载策略。


补充边界：现有自动改密编排仅恢复 backend/worker/frontend；Gateway 模式选中改密时写前拒绝，避免消费者停下后无法完整恢复。普通新装、全部保留的重复部署和启用/关闭 Gateway 不受此限制。该专项扩展不属于本次部署修复。
