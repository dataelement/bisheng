# F003 安装、升级与回退

本文件对应包含 F003 的 3.2.0-beta1 **开发候选**。当前尚未发布配套镜像；不要将现有同名 tag 当作已包含改动。正式发行必须一起提供 backend/worker、runtime-manager、app-proxy、egress-proxy（使用 manager 镜像）、runtime/preparer，以及 K8s 所用 helper/assembler。

## 首次安装

发行后使用对应版本的安装包，按原部署流程准备中间件/模型服务参数：

```bash
bash docker/install.sh
```

无需宿主隔离 Python、systemd、descriptor、catalog 文件或外置清单挂载。安装器读取 backend 内置的本架构镜像列表并准备材料，API 在迁移后自动登记三语言环境；内部密钥沿用标准安装器生成和持久化流程。直接手写 `docker run backend` 仍需提供其依赖服务、密钥、配置和持久化目录。

Helm 使用正式发行的 `bisheng-0.3.0.tgz` 和真实集群参数，按 [标准手册](../../../docker/helm/bisheng/README.md) 安装。保留 CNI/CSI、NetworkPolicy、Admission、拉取凭据等原要求；不再创建 official-catalog ConfigMap。离线包包含默认环境所需目标架构镜像；应用额外 Python/npm 依赖仍须提前准备，断网不会自动生成缺失材料。

## 既有部署升级

1. 备份数据库、对象存储、应用数据与 `.env`、密钥目录、Helm values/Secret，以及旧镜像和依赖材料。保留原节点 ID、数据根路径、镜像引用和内部密钥，不执行数据目录清空或镜像 prune。
2. 暂停接收新构建/发布，等待在途操作结束。曾安装宿主工具的 Linux 节点由运维执行 `sudo systemctl disable --now bisheng-host-isolation.timer`，确认 `bisheng-host-isolation.service` 已停止执行。若仍 active，等待结束并检查日志后再升级；不要强行清理规则。未安装工具的环境跳过。
3. 不执行旧 `host_isolation --remove`：它会停止托管应用。原规则先保留，是否调整由运维审查，仅处理工具自有规则。业务镜像不停止 systemd、不改 iptables/nftables。
4. 在同一维护窗口先换成配套新 runtime-manager/egress-proxy，再更新 backend/worker/app-proxy 等控制面；最后恢复发布。旧 backend 仍消费旧报告，停 timer 后旧报告可过期，因此此窗口不承诺入口零中断。新 backend 遇旧 manager 显示 `runtime_image_upgrade_required`，不会接受新执行；原 serving 路由不因该能力标记失效。
5. **已有 `.env` 的镜像不会自动改写。** 将全部相关 `*_IMAGE` 改成此次发布的匹配版本/架构，再运行原安装入口；不要只替换后端。保留现有 `COMPOSE_PROFILES` 与密钥。在线可保留旧 `never` 策略前提是已导入所有新旧材料，否则改为 `if-not-present`；离线保持 `never`。
6. 查看初始化日志确认成功。系统仅补缺项，所有原默认、已有 profile、已冻结 delivery、节点、密钥、应用数据均保持原值。原默认若仍指向旧镜像，继续保留相应旧镜像/材料；切换语言默认走原超管 API，影响未来解析，不改写冻结应用。
7. 验证已有入口、预览、三语言构建/发布、重启、数据读写，观察超过旧报告 60 秒有效期。检查无宿主工具依赖、代理身份/声明域名拒绝仍有效，以及无权/跨租户访问仍被拒绝。按 test-cases.md 记录真实环境结果。

`BISHENG_RUNTIME_CATALOG_REGISTRY` 默认 cr，可选择镜像内 dockerhub 种子；切换它仅补新环境，不将已有默认/冻结镜像自动迁移到另一个仓库。目标 Registry 的拉取身份仍由安装器/节点/K8s Secret 提供，不写进 catalog 或应用环境。

## 回退

先暂停新操作并等待在途任务结束。原版本会重新要求宿主证明，必须成套恢复旧镜像、部署配置和对应的宿主工具/descriptor/密钥，验证旧报告有效，再恢复业务；只回退 backend 无法保证可用。现有数据无破坏性迁移，新种子行可保留，但回退前仍需验证旧应用与旧镜像/材料可用。任何数据库备份恢复必须按实际数据回退计划进行，不在脚本中自动覆盖。

## 开发与发行

正式标签 CI 先完成两架构 native runtime 构建和材料验证，再把 CR/Hub 产物下载到 `src/backend/bisheng/app_runtime/data/runtime-catalog/{cr,dockerhub}`，构建 backend 时传 release/source/SHA 参数；镜像用标签记录清单 SHA。Helm 的 image-set.runtime_catalog_registry 明确选择 cr/dockerhub，打包器写入 config.runtimeCatalogRegistry，并供初始化 Job 和所有服务使用。`package_helm.py` 读取发行 image-set 中的能力和嵌入摘要，拒绝缺项/错配，Chart 本身不携带 JSON 清单。

普通不传发行参数的源码/Drone 开发构建继续可构建基础平台；需要测试 Vibe 时，必须先在构建上下文放入真实生成的清单并使用配套执行镜像，不能将空清单开发镜像作为正式发行。正式双架构流水线仍须在 CI 中实际运行验证，本地测试不会发布或重写远端 tag。
