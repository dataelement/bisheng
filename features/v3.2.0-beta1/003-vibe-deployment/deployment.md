# F003 安装、升级与回退

本文件对应包含 F003 的 3.2.0-beta1 **开发候选**。当前尚未发布配套镜像；不要将现有同名 tag 当作已包含改动。正式发行必须一起提供 backend/worker、runtime-manager、app-proxy、egress-proxy（使用 manager 镜像）、runtime/preparer，以及 K8s 所用 helper/assembler。

## 首次安装

发行后使用对应版本的安装包，按原部署流程准备中间件/模型服务参数：

```bash
bash docker/install.sh
```

无需宿主隔离 Python、systemd、descriptor、catalog 文件或外置清单挂载。API 在迁移后从五个镜像环境变量登记默认模板；实际构建时按节点架构取得镜像并记录身份；内部密钥沿用标准安装器生成和持久化流程。直接手写 `docker run backend` 仍需提供其依赖服务、密钥、配置和持久化目录。

Helm 使用正式发行的 `bisheng-0.3.0.tgz` 和真实集群参数，按 [标准手册](../../../docker/helm/bisheng/README.md) 安装。保留 CNI/CSI、NetworkPolicy、Admission、拉取凭据等原要求；不再创建 official-catalog ConfigMap。离线包包含默认环境所需目标架构镜像；应用额外 Python/npm 依赖仍须提前准备，断网不会自动生成缺失材料。

## 既有部署升级

1. 备份数据库、对象存储、应用数据与 `.env`、密钥目录、Helm values/Secret，以及旧镜像和依赖材料。保留原节点 ID、数据根路径、镜像引用和内部密钥，不执行数据目录清空或镜像 prune。
2. 暂停接收新构建/发布，等待在途操作结束。曾安装宿主工具的 Linux 节点由运维执行 `sudo systemctl disable --now bisheng-host-isolation.timer`，确认 `bisheng-host-isolation.service` 已停止执行。若仍 active，等待结束并检查日志后再升级；不要强行清理规则。未安装工具的环境跳过。
3. 不执行旧 `host_isolation --remove`：它会停止托管应用。原规则先保留，是否调整由运维审查，仅处理工具自有规则。业务镜像不停止 systemd、不改 iptables/nftables。
4. 在同一维护窗口先换成配套新 runtime-manager/egress-proxy，再更新 backend/worker/app-proxy 等控制面；最后恢复发布。旧 backend 仍消费旧报告，停 timer 后旧报告可过期，因此此窗口不承诺入口零中断。新 backend 遇旧 manager 显示 `runtime_image_upgrade_required`，不会接受新执行；原 serving 路由不因该能力标记失效。
5. **已有 `.env` 的镜像不会自动改写。** 将全部相关 `*_IMAGE` 改成此次发布的匹配版本/架构，再运行原安装入口；不要只替换后端。保留现有 `COMPOSE_PROFILES` 与密钥。在线可保留旧 `never` 策略前提是已导入所有新旧材料，否则改为 `if-not-present`；离线保持 `never`。
6. 查看初始化日志确认成功。系统默认由部署配置管理，变化供新构建使用；保留自定义导入环境默认、历史 profile、已冻结 delivery、节点、密钥和应用数据。
7. 验证已有入口、预览、三语言构建/发布、重启、数据读写，观察超过旧报告 60 秒有效期。检查无宿主工具依赖、代理身份/声明域名拒绝仍有效，以及无权/跨租户访问仍被拒绝。按 test-cases.md 记录真实环境结果。

配置五个变量：BISHENG_APP_PYTHON_IMAGE、BISHENG_APP_PYTHON_PREPARER_IMAGE、BISHENG_APP_NODE_IMAGE、BISHENG_APP_NODE_PREPARER_IMAGE、BISHENG_APP_STATIC_IMAGE。Compose 写入 .env；Helm 写入 config.appImages 同名键。支持私有仓库、多架构或目标架构 tag。所有平台进程保持一致配置。Registry 凭据仍由原安装器/节点/K8s Secret 提供。

在线 if-not-present 按需拉取，已有缓存 tag 不自动更新；升级建议换新 tag。离线包直接归档这些变量对应的镜像，不运行 backend 提取 catalog。

## 回退

先暂停新操作并等待在途任务结束。原版本会重新要求宿主证明，必须成套恢复旧镜像、部署配置和对应的宿主工具/descriptor/密钥，验证旧报告有效，再恢复业务；只回退 backend 无法保证可用。现有数据无破坏性迁移，新种子行可保留，但回退前仍需验证旧应用与旧镜像/材料可用。任何数据库备份恢复必须按实际数据回退计划进行，不在脚本中自动覆盖。

## 开发与发行

backend 和 runtime 镜像独立构建，不再下载/内嵌 catalog 或传入目录指纹。普通源码/Drone 构建也可通过镜像变量启用 Vibe。

Helm 打包：python scripts/package_helm.py --image-set release/image-set.json --output dist/helm。image-set.app_images 包含五个变量的地址/tag，服务镜像保留原来源和合同检查。collect-images.sh 按版本和架构列入基础镜像，make-bundle.sh 保存引用和镜像归档。

本次修改不代表已发布新镜像或更新 116。完整双架构、数据库和集群验收以真实运行记录为准。
