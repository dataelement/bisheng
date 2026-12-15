# Design: F003 Vibe 部署简化

版本：3.2.0-beta1；更新：2026-12-15。用户在本会话确认以镜像地址/tag 环境变量替代默认 catalog 读取，并授权在发版线实施。

## 1. 范围与约束

遵守 [宪章](../../../docs/constitution.md) C1/C2/C3/C4/C8。保留可信代码边界、审批、权限、租户隔离、代理出网、资源限制、Kubernetes Admission/存储围栏和旧交付数据。不新增宿主工具、表或迁移。

## 2. 默认环境来源

标准默认只读取 BISHENG_APP_PYTHON_IMAGE、BISHENG_APP_PYTHON_PREPARER_IMAGE、BISHENG_APP_NODE_IMAGE、BISHENG_APP_NODE_PREPARER_IMAGE、BISHENG_APP_STATIC_IMAGE。静态应用需要前端构建时使用 Node preparer。默认值指向 CR 的 v3.2.0-beta1；可配置私有仓库、架构 tag 或多架构 tag。

不读取 catalog.json/catalog.lock.json，不访问 Registry，不要求预填 digest、Image ID、ABI 或工具链清单。基本地址格式在初始化时检查；可获得性和架构在实际构建时检查。

schemas/runtime_images.py 提供默认值及生成逻辑；Compose 共享环境映射及 Helm config.appImages 将配置传入 API、后台进程和初始化 Job。所有副本应使用一致配置。

## 3. 方案对比与选定

- 默认来源：保留目录内嵌、启动查 Registry、镜像变量三种方案中，用户选定镜像变量。原因是独立文件和发行指纹增加部署复杂度；若以后需要可分发的高级环境目录，再使用显式导入能力，不恢复默认文件依赖。
- 身份冻结：在启动预填 digest 或在实际构建时取得，选后者；保持离线启动并记录实际内容。若需要强制每次获取最新 tag，应单独明确拉取策略，现有 if-not-present 不自动刷新缓存。
- 历史兼容：不删除原 profile/交付表、不迁移已冻结产物；保留显式自定义环境接口。删除旧格式仅在明确停止支持旧材料时再处理。

### 数据库初始化与升级

复用 RuntimeProfile/RuntimeProfileDefault，无新表。镜像地址组合生成稳定内容编号，插入缺失修订；重复执行不增加记录。唯一键竞争回滚后重读。RuntimeProfile.definition 是配置模板，镜像 ID 此时为空，不伪造摘要。

配置变更生成新模板并更新系统来源的语言默认；用户导入的自定义默认保留。系统来源默认由部署配置管理。历史 profile、RuntimeDelivery 和应用数据不回写；显式引用旧修订仍读取原定义。

system_profile_service 函数名及显式目录参数保留给旧工具；仅显式旧目录导入使用旧文件格式，不参与标准启动、发行和安装。

## 4. 系统现状与数据流

### 4.1 构建解析与冻结

RuntimeDeliveryCoordinator 优先复用已有交付，新操作冻结环境模板和镜像地址。

OperationExecutor 在 prepare 前解析缺失身份。Docker 使用现有 Engine inspect/pull，检查节点架构，记录实际 Image ID 和 RepoDigest；离线无 RepoDigest 时记录本地 Image ID。Kubernetes 复用只读 image-check Job，将 tag 解析为目标架构 digest 和配置 ID，后续 Pod 继续使用不可变引用。

结果通过已有带节点身份、generation、owner_epoch 和序列围栏的 preparing observation 写入 RuntimeOperation.payload，再执行依赖缓存和构建。后端只接受镜像身份字段冻结，拒绝更改平台、UID、来源仓库或已冻结身份。tag 被覆盖不会改变原操作和发布产物。

Kubernetes 的 profile_images_resolved 记录已有检查结果，防止冻结前后使用同一资源引用提交不同 Job spec。控制器租约、Pod 所有权和运行权限保持。

### 4.2 启动和发行

Compose：Alembic → 环境变量种子 → API。Helm 原初始化 Job 调用相同种子，read-only 等待检查数据库状态。Registry 暂时离线或缺少镜像不阻断 backend；构建报告实际失败。

backend Dockerfile/GitHub CI 移除内嵌目录、指纹和构建参数；runtime 工作流不再生成默认 catalog。release.yml 将五个应用镜像纳入 Hub 多架构 tag、CR 默认/ARM tag 同步及发布检查。旧高级材料工具保留显式生成/导入能力。

在线安装器不再运行 backend 提取镜像列表。离线 collect-images.sh 列入五个应用镜像变量及目标架构 tag，make-bundle.sh 原流程拉取/归档并写配置；save/load 后 tag 仍可 inspect。

Helm package_helm.py 只接受 image-set；app_images 是五个变量地址映射并写入 config.appImages。移除 --catalog、目录指纹和 catalog_images 要求；原服务镜像发行来源和合同检查保留。

### 4.3 字段和模块职责

- schemas/runtime_images.py：五个变量到配置模板；runtime_image_id/preparer_image_id 在初始化时为空。
- RuntimeProfile/Default：模板和语言默认；RuntimeOperation.payload.profile：当前操作解析后的环境；RuntimeDelivery.content：已完成产物。
- preparing.detail.resolved_profile：manager 上报的镜像身份；payload.profile_images_resolved：已持久确认的解析事实。
- runtime_profile_service.validate_resolved_profile：限制冻结字段、原仓库与不可变身份；DockerExecutor/KubernetesExecutor.resolve_profile：各执行器读取真实镜像身份。
- collect-images/make-bundle：离线镜像和变量引用；package_helm：image-set.app_images 到 config.appImages。

## 5. 已知坑

| 事实 | 如果不知道会怎样 | 处理位置 |
| --- | --- | --- |
| K8s 同一检查资源引用不能更换 spec | tag 解析后再以 digest 提交同名 Job 会冲突 | payload.profile_images_resolved 与 KubernetesExecutor.prepare |
| save/load 不保留 RepoDigests | 离线镜像被误判缺失 | DockerExecutor.resolve_profile 使用实际本地 Image ID |
| 相同 tag 可被覆盖且 if-not-present 使用缓存 | 新构建不一定取得远端最新内容 | 使用新 tag 或显式拉取；原操作持久冻结身份 |

## 6. 对外契约与依赖

不新增 HTTP 路由、表或依赖。Compose/Helm 向所有平台角色提供相同五个镜像变量；旧 BISHENG_RUNTIME_CATALOG_REGISTRY 不再参与默认安装。内部 preparing fact 增加 resolved_profile，权限和执行围栏不变。旧显式目录导入参数保留，标准路径不传目录。

## 7. 测试与可观测

自动结果见 verification-env-images-20261215.md，特性审查见 code-review-env-images-20261215.md。backend 可在 Registry 不可达时完成环境登记；实际构建错误通过已有操作失败诊断返回。

## 8. 已知限制与后续验收

- if-not-present 复用节点已有 tag；采用新内容需换 tag 或显式拉取。已冻结交付继续使用原产物。
- Static 使用 Node preparer，不能把 nginx runtime 当作构建器。
- 配置变更管理系统默认；自定义导入的默认不被覆盖。历史应用和交付不迁移。
- 旧宿主工具停用/回退沿用 deployment.md，业务进程不操作宿主防火墙。
- 真实 DM8、双架构镜像和完整部署验收另行记录。

本次测试见 verification-env-images-20261215.md；历史 verification.md 保留为当时证据。

## 修订历史

| 日期 | 改动 | 触发原因 |
| --- | --- | --- |
| 2026-12-15 | 默认目录改镜像变量；构建时解析并冻结身份；同步安装、发行和验证 | 用户明确确认方案并授权在 beta1 修改 |
