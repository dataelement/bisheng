# F003 开发候选验证

日期：2026-12-11。基线 `origin/feat/3.2.0-beta1 @ 7076b97718`，开发分支 `codex/feat-3.2.0-beta1-vibe-deployment`。本记录证明本地实现与组件验证，不代表正式镜像已发布或客户安装已通过。

## 已执行

| 范围 | 结果 | 证据与限制 |
| --- | --- | --- |
| manager 全套 | **2092 passed / 93 skipped**，43.56s | 独立 frozen venv；Helm 已配置，本机临时 HTTP/代理端口可用。默认跳过须显式启用的原生/集群测试 |
| backend 本次核心 | **63 passed**，2.53s | 原生 SQLite、自动种子/事务/默认、不依赖平台配置的纯加载器、内容校验、能力混搭、签名内部 API、无/过期/失败宿主报告、操作/入口围栏 |
| selfcheck APP | **45 passed** | 自检不再读已移除的证明门禁；配套能力仍检查。配置清单两处同步 |
| Helm | **52 passed**，15.81s | 真实 Helm 3 渲染/打包、CR/Hub 种子选择到 Job/服务、lookup 保留已有密钥、发行摘要/架构/版本/能力拒绝；包内无外置 catalog。镜像引用使用显式测试值，未访问真实集群 |
| Compose | **23 installer checks + 接线校验全部通过** | 安装器命令边界、密钥保留、准备镜像、离线行为、内部网络、socket proxy、env 与服务配置 |
| 离线打包 | **8 个场景通过** | 模拟 Docker/本机 HTTP 仓库；新增从 backend 元数据自动收集 runtime 材料、按内容 ID 保存别名；重传/摘要冲突保护。不是完整大型离线包现场安装 |
| 原生 MySQL 8 | **1 passed**，0.31s（服务准备后） | 本机 Docker Linux/ARM64，独立 tmpfs 测试库；首次/升级各六并发收敛；三语言默认、generation=11、旧冻结交付 JSON 保持；仅清理专用容器 |
| 原生 Linux Docker / ARM64 | **3 passed**，63.42s | 本地实际构建 Python/Node/Static 基础镜像，使用 production prepare_image 与 BundleLauncher/Engine 创建/启动/重启；无宿主工具/报告；检查 UID、只读 rootfs、无 capabilities、无端口发布；Python v1→v2→重启 SQLite 哨兵数据保留。没有将本地 tag 作为官方 Registry digest 证据 |
| 静态检查 | **通过** | 全部本次 Python Ruff format/check、Shell bash -n、git diff --check、逐文件 arch-guard，无 VIOLATION；默认路径无宿主证明消费调用，无 systemd/防火墙操作 |

原生验证发现并已修复两类 SQLite/fake 测试难以证明的问题：MySQL 重复读下通用 merge/refresh 导致并发种子刷新失败，改为 insert-only；官方基础镜像已有 UID10001/Static 为 Debian，模板改成预置用户分支，最终保持非 root。

最后将本次 backend 核心和 selfcheck 放在同一进程复验：**108 passed，3.63s**，未出现跨测试状态泄漏。

## 与干净基线比较

对 runtime_*、k8s_*、host/system_profiles/egress/entry/F114/F115，以及交付/审批相关测试采用相同选择在独立干净 worktree 比较（候选额外包含新增用例）：

- 基线：793 passed / 91 failed / 6 errors / 6 skipped。
- 候选：819 passed / 87 failed / 6 errors / 7 skipped。
- **无新增失败或错误**，修正四个 coordinator 测试缺少 authorization_context 的 fixture 后转绿。存量失败包括旧测试导入已不存在的 require_natural_owner、环境注入旧 fixture、不完整 DB/config/权限模型等；本次未改变其业务代码。
- 完整共同失败 ID 和差异保存在 [baseline-failures.json](baseline-failures.json)。此比较说明未新增已观测回归，不能将基线失败解释为整体通过。

## AC 覆盖

| AC | 自动或原生证据 | 仍需真实整套验收 |
| --- | --- | --- |
| 01/02 | host_isolation、签名 E2E、native Docker、repository/protocol | 标准入口全栈三语言创建→审批→访问 |
| 03/11 | manager 全套 egress/容器/执行围栏；backend 租户/权限/存储相关基线比较；内部角色拒绝 | 普通业务账号、跨租户、实际代理连通与拒绝 |
| 04/05 | runtime_catalog、system_profiles、startup 原生池关闭与 MySQL 六并发；构建校验负例 | 正式后端镜像从 entrypoint/Helm Job 完整首装；DM8 |
| 06 | MySQL 默认/冻结 JSON；native Docker SQLite 升级重启；Helm 密钥 lookup | 已运行旧平台成套升级与对象存储/密钥/节点保留 |
| 07 | coordinator prepare profile；manager 模板/冻结输入；native source-image 三语言 | 正式源镜像/bundle/K8s 发布审批产物一致 |
| 08 | metadata 构建门禁、inventory/catalog/打包 schema 和原生 ARM | 本次源码正式两架构 CI、实际 Registry/后端镜像 |
| 09 | Helm52、Compose23/接线；自动种子调用追踪 | 真实 K8s 安装/启动顺序 |
| 10 | 原交付/审批链路未改，相关回归与基线对比；冻结交付保持 | 审批 UI、不同审批决策、内容变更重新审批 |
| 12 | 默认路径静态检查；维护/回退手册 | 曾安装旧 timer 的真实维护升级及超过60秒观察 |

## 复验入口

在 backend 环境运行：

```bash
python -m pytest test/app_runtime/test_runtime_delivery_repository.py test/app_runtime/test_runtime_protocol_v2.py test/app_runtime/test_system_profiles.py test/app_runtime/test_runtime_startup.py test/app_runtime/test_runtime_catalog.py test/app_runtime/test_host_isolation.py test/e2e/test_e2e_vibe_deployment.py -q
python -m pytest test/selfcheck/checks/test_app.py -q
```

在 runtime-manager frozen 开发环境配置 HELM_BIN 后执行 `python -m pytest tests -q`。原生 Docker 用例显式设置 RTM_RUN_DOCKER_TESTS=1 和 F003_BASE_PYTHON/NODE/STATIC 为本地构建的 runtime 引用，运行 `tests/test_trusted_runtime_docker.py`；只允许本机 Unix Engine，测试创建并清理自己的资源。

MySQL 用例显式设置 F003_TEST_MYSQL_URL 为本机独立空 `f003_*` 库，运行 `test/app_runtime/test_runtime_startup_mysql.py`；拒绝非本机或已有表的数据库。凭据放环境变量，不写入结果文件。

仓库根目录：配置 HELM_BIN，执行 `python -m pytest scripts/tests/test_standard_helm.py scripts/tests/test_helm_package.py -q`；执行 `bash scripts/tests/compose/test-install.sh`、`bash scripts/tests/compose/verify-app-runtime-compose.sh`、`bash scripts/tests/offline-bundle.sh`。

## 发行与 QA 交接

开发主流程与定向检查完成；[test-cases.md](test-cases.md) 保留完整部署 QA 待执行状态。[deployment.md](deployment.md) 给出首次安装、旧 timer 退出、成套升级和回退步骤。正式镜像发布前仍需跑本次源码双架构 CI、MySQL/DM8 和实际 K8s/Compose 整套验收；旧工具维护升级及审批界面需要有相应真实环境。未推送、未部署、未修改远端镜像 tag。


## 推送前兼容性复评（2026-12-11）

目标分支已刷新到 `d82d044cf7561d23b88c12d03f90977a086d9e65`，新增改动为聊天/搜索展示相关文件，与本特性无重叠。PR 仍以原 `7076b97718` 为共同基线；未把目标分支的无关代码复制进本特性。

发现并修复一项 P2：历史 f059 迁移的 capabilities 为可空字段，新能力检查未处理 NULL，旧 ready 节点在首个新心跳前会在资源准入/自检抛 AttributeError。先使用原生 SQL fixture 复现失败，再按空能力处理；仍拒绝旧 manager 新执行，返回 runtime_image_upgrade_required，不篡改历史行。

扩大回归覆盖 NULL/空对象/旧 host_isolation_ready 三种历史能力，新增 source-image（无 profile）及 bundle（保留自定义 UID/GID 和旧编译材料）冻结交付复用测试。新清单不可解析时，已冻结交付仍直接返回，ID、内容摘要、profile_id、update_time 保持且不增加记录、不重新准备环境。连同原核心、自检、旧升级清单、发布 pipeline 共 **117 passed，2.40s**。原生 MySQL 独立空库的首次/升级各六并发复验 **1 passed，0.34s**，保留旧默认/generation 与冻结 JSON。

复核应用/版本与所有权、目录和密钥生成调用链：本次没有 schema 迁移，没有改动 app_data_dir/host_data_root 的解析，没有轮换原密钥；源镜像旧默认 UID/GID 与官方预置环境同为10001，历史在途无 profile 的准备分支保留；原镜像和已冻结材料不随新增环境改变。静态检查和逐文件架构守卫通过。正式镜像/DM8/真实 K8s、旧 timer 环境维护升级仍沿用前述 QA 边界。
