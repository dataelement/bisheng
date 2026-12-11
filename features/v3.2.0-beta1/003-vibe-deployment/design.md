# Design: F003 Vibe 部署简化

**关联**：[spec.md](spec.md) · [tasks.md](tasks.md) · [已确认方案](../../../docs/PRD/3.1/Vibe部署简化方案.md)
**版本**：3.2.0-beta1；**最后更新**：2026-12-11。

## 1. 目标与非目标

标准安装启动成套镜像后自动提供 Vibe 环境。默认执行组织信任的开发者及其依赖代码，正式上线沿用审批。取消默认宿主工具与证明消费，保留应用权限、身份、容器限制、执行围栏和数据保护。

本次不建立任意恶意代码沙箱、不代运维操作宿主防火墙、不迁移或删除存量应用/表，也不新增环境管理页面。

## 2. 关键约束

遵守宪章 C1/C2/C3/C4/C8 和本版本 release-contract。环境定义是全局发行元数据，应用/操作依旧按租户隔离；全局环境人工管理仍仅限超管。无 schema 变化，双数据库使用通用 ORM/事务与唯一约束。

审批前已有依赖构建、探活与预览，组织信任边界必须覆盖这些代码，不能把正式审批解释为首次执行屏障。代理策略只保证经过代理的访问；internal bridge 不保证宿主及同网应用完全隔离。Kubernetes 的 Admission、Pod 身份、NetworkPolicy、存储证明等现有合同保留。

## 3. 方案对比与选定

### 决策 1：直接取消默认宿主证明消费

- 备选：增加关闭开关或伪造 valid 报告；直接移除默认消费者并保留历史兼容接口。
- 选定：后者。backend 心跳/操作/路由和 manager create/start/build 不调用证明服务；Engine 仍检查实际配置网络为 internal bridge，允许显式 none。
- 原因：证明不再是产品前提，不引入第二套状态或绕过开关。旧表/API/独立工具先保留兼容，标准安装不配置它们。
- 何时重新考虑：产品明确支持执行组织不信任的代码时，单独设计基础设施执行边界。

### 决策 2：默认环境打入 backend 镜像

- 备选：用户挂载 catalog/ConfigMap；启动查询 Registry；发行时内置双架构真实材料。
- 选定：内置 CR、Docker Hub 两套 catalog 及锁，Compose 默认选择 CR；Helm 源码默认 Docker Hub，正式包从 image-set 固定选择。纯解析器不加载平台配置，安装器可在无网络、无凭据挂载的容器中读取镜像列表。
- 原因：部署不依赖用户制作文件；清单 SHA、source revision、发行号、语言及双架构完整性可在构建阶段校验。
- 何时重新考虑：发行仓库或语言集合变化。自建环境仍复用既有超管导入 API。

### 决策 3：插入式幂等种子，保留所有默认

- 备选：upsert 覆盖默认；判断默认 generation 再升级；仅插入缺失项。
- 选定：单事务、普通读取、insert-only，唯一键冲突回滚后整体重读一次并核验不可变内容。原默认无论来源/generation 都保留。
- 原因：避免猜测用户意图。原生 MySQL 六并发暴露通用 merge/refresh 在重复读快照下的刷新失败，种子改用 insert/flush；不改变其他业务 save 语义。
- 何时重新考虑：需要明确、可审计的默认升级产品流程时另行设计。

### 决策 4：新环境编号包含内容摘要，已冻结交付不回写

- 备选：继续独用工作流运行序号；在语言 code 上加镜像平台定义的内容摘要。
- 选定：`<language-standard>-<32位摘要>@<revision>`。相同材料稳定，不同镜像/仓库不会因工作流计数重用撞旧主键。仍使用现有 profile 表和 revision。
- 原因：独立工作流的 run_number 可重复；已有 profile 名称/默认/交付必须保持有效。Docker source-image 新操作也解析并冻结 profile，旧 RuntimeDelivery 直接复用；旧在途无 profile 操作保留历史 BASE_IMAGES 回退。
- 何时重新考虑：发行修订采用集中唯一分配时可简化命名，但不可修改已有定义。

### 决策 5：成套维护升级，以真实能力标记拒绝混搭

- 备选：新后端默许旧 manager；检查新 manager 心跳 `execution_trust_model`。
- 选定：Docker manager 发送 `trusted-code`，新 backend 在心跳及新资源准入时对缺失标记的节点拒绝新执行，原因 `runtime_image_upgrade_required`；已有 serving 路由继续按原业务条件提供访问。协议版本仍为 2。
- 原因：旧 manager 仍会读证明，不能将其判成可执行新合同。先升级执行端，维护窗口成套更新控制面，不承诺无条件滚动零停机。
- 何时重新考虑：删除旧工具/协议兼容层时重新版本化接口。

## 4. 系统现状

### 4.1 数据流

发行：native runtime/preparer 构建与 smoke → 双架构 inventory → 两仓库 catalog/lock → backend 构建校验并记录 SHA 标签 → 成套镜像及部署包。普通无发行参数的开发构建可以构建基础平台；要开启 Vibe，仍须在构建上下文准备真实清单。缺少清单的开发镜像不能通过正式 Helm 打包校验。

Compose：install.sh 准备原密钥/网络 → 拉取服务镜像 → 从 backend 纯解析器读取本架构镜像及 Image ID → 准备镜像 → API entrypoint 执行 Alembic → initialize_enabled_runtime → seed_official_catalog → 启动 API。初始化失败退出，不伪造 ready。

Helm：版本化初始化 Job 执行相同种子服务；API/Worker 原 read-only 等待继续检查真实状态；移除 official-catalog ConfigMap/volume/mount。Chart 不携带用户环境清单。

业务：权限/操作授权 → coordinator 解析并冻结环境 → manager 以实际 Image ID 校验基础镜像 → source-image 或 bundle 准备 → 原交付/审批/启动链。已完成交付直接返回原记录。后台不查宿主报告，manager 仅做配置网络与实际 Engine 参数校验。

### 4.2 关键数据结构 / 字段约定

| 字段/文件 | 格式 | 消费方与含义 |
| --- | --- | --- |
| `data/runtime-catalog/{cr,dockerhub}/catalog.json` | profiles/defaults，官方定义覆盖三语言、两架构 | 发行与系统种子；不包含仓库密码 |
| `catalog.lock.json` | schema_version=1、release、source_revision、catalog_sha256 | 构建验证与加载完整性 |
| `BISHENG_RUNTIME_CATALOG_REGISTRY` | cr（默认）或 dockerhub | 仅选择镜像内发行种子，不重写已有默认/交付 |
| heartbeat.capabilities.execution_trust_model | trusted-code | Docker 节点新执行合同能力标记，不是安全证明 |
| `io.dataelement.bisheng.runtime-catalog.{cr,dockerhub}` | catalog 文件 SHA256 | 镜像标签/发行 image-set 中的摘要核对依据 |
| image-set.runtime_catalog_registry | cr 或 dockerhub | 打包写入 config.runtimeCatalogRegistry，所有初始化/服务进程同选种子 |
| image-set.execution_trust_model | trusted-code | 正式 Helm 打包要求 |
| image-set.images.{backend,worker,linsight,beat}.runtime_catalog_sha256 | 所选仓库 catalog SHA256 | 防止 Chart 配入缺少/错误清单的后端；发行者从镜像标签记录 |
| RuntimeProfile / Default / Delivery | 原 schema | 不删除表、字段、旧定义和已冻结内容 |

### 4.3 关键模块职责

| 模块 | 职责 |
| --- | --- |
| schemas/runtime_catalog.py | 不依赖 DB/平台配置的解析、发行验证、安装镜像列表 CLI |
| services/system_profile_service.py | 系统种子事务和 Compose 初始化资源生命周期 |
| runtime_delivery_repository.py | insert-only 及原业务围栏；不读宿主证明 |
| selfcheck/domain/checks/app/runtime.py | APP-001 使用真实执行能力，不再消费宿主报告 |
| runtime_operation_service.py | 真实能力心跳、执行计划、路由；不因报告状态阻塞 |
| docker_backend.py | Docker Engine、受信网络/挂载/资源约束 |
| legacy_prepare.py / templates | 新 source-image 使用冻结环境，兼容老在途操作 |
| runtime_materials.py / CI / package_helm.py | 生成、内置、验证发行材料 |
| install.sh / make-bundle.sh | 在线准备和离线保存清单声明的镜像；不生成环境定义 |

## 5. 已知坑 / 反直觉事实

| 事实 | 如果不知道会怎样 | 处理位置 |
| --- | --- | --- |
| MySQL 重复读下，merge 后 refresh 可读不到其他事务刚插入的行 | SQLite 通过而并发首装失败 | seed 使用普通读 + insert/flush + 唯一冲突整事务重试；原生 MySQL 用例 |
| 环境 code/revision 不可变，不同流水线 run_number 不唯一 | 升级撞旧修订而拒绝启动 | 发行工具按平台镜像内容给 code 加摘要 |
| 官方镜像已包含 UID/GID 10001，Static runtime 是 Debian | 老 Dockerfile 创建同名用户/使用 adduser 参数失败 | prebuilt_runtime 模板分支以 root 构建、数字 chown，最终回到非 root |
| docker save/load 不保留 RepoDigests | 离线加载后按 digest 判断缺镜像 | 保存内容别名，执行器以预期 config Image ID 验证/使用 |
| 包内元数据读取时没有 config.yaml | 安装器在启动平台前就解析失败 | 纯 schema 模块，不导入 config_service/DB |
| 旧 timer 会周期重写规则并上报状态 | 单换业务镜像不足以完成迁移 | 运维维护窗口禁用 timer，业务容器不清规则 |
| 历史 f059 迁移允许 runtime_node.capabilities 为 NULL | 升级初始窗口的新资源准入/自检抛 AttributeError | 按空能力处理，返回配套镜像升级要求；不修改旧行 |
| 官方环境新增并不自动改变已有默认 | 旧默认环境仍需可取得的旧镜像材料 | 保留旧镜像/材料；不要在升级中 prune |

## 6. 对外契约与依赖

### 6.1 Outgoing

保留所有现有业务 HTTP API。内部心跳新增能力标记，旧 host_isolation_ready 被忽略并移除。元数据 CLI `python -m bisheng.app_runtime.domain.schemas.runtime_catalog --images-for-platform linux/{amd64,arm64}` 输出 `reference image_id` 两列供安装器/打包器消费。seed_official_catalog 的显式目录参数供旧工具兼容，标准路径不传目录。宿主报告接口仍接收旧工具数据，但不决定新合同的 ready/准入。

### 6.2 Incoming

依赖现有 Alembic 顺序、RuntimeProfile 唯一键、DB session、应用授权与发布审批、镜像 config ID 校验、Docker Engine internal bridge、K8s Admission/存储/网络合同。在线需要 Registry 与包源；离线需提前导入镜像与应用新增依赖材料。没有新增第三方包/系统二进制依赖，也不向应用传入平台管理凭据。

## 7. 测试与可观测

自动检查覆盖：无报告/失败报告的内部签名 API、能力混搭、事务/默认/冻结数据、实际 SQLite/原生 MySQL 六并发、Docker 三语言真实构建启动重启和 SQLite 数据保留、egress/权限/租户/围栏回归、Helm 渲染和 lookup 保留密钥、安装/离线脚本、Ruff/架构守卫。完整执行结果与基线失败比较见 [verification.md](verification.md)。

真实部署按 [升级手册](deployment.md) 和 test-cases.md 逐项验收；观察初始化 Job/API 日志、节点 blocked_reason、实际构建错误和应用入口。缺清单/不匹配内容直接报 official_catalog_invalid 或 immutable_profile_conflict，不能手工改有效标记。

## 8. 后续改进 / 暂不处理

本地开发候选不等于已发行。真实 AMD64、DM8 和 Kubernetes 安装、旧宿主工具环境维护升级、审批 UI 闭环由对应环境的发行/QA 验收完成；不能用本机 ARM、SQLite 或 Helm 模板替代。保留历史工具/API/表，后续删除另立兼容迁移。

## 修订历史

| 日期 | 改动 | 触发原因 |
| --- | --- | --- |
| 2026-12-11 | 默认取消宿主证明；环境内置/自动初始化；冻结环境接线与发行验证 | 用户确认方案并授权 3.2.0-beta1 实施 |
| 2026-12-11 | insert-only 并发种子、内容编号、预置 UID 模板、离线 Image ID | 原生 MySQL/Docker 与发行路径校验暴露的实现约束 |
| 2026-12-11 | 二次复评补历史 NULL 节点能力兼容及冻结交付复用回归 | 推送 PR 前的存量应用/数据专项复评 |
