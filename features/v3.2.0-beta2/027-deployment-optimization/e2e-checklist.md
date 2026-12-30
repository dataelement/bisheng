# 部署验收清单

适用于独立测试环境。先使用默认配置，再逐项启用可选组件。真实集群的测试需准备可用的 CNI、存储、配套镜像和测试数据，FT 场景另需具备 NVIDIA GPU 的节点。

## 本地可复验项目

| 验收条件 | 复验入口 | 检查内容 |
| --- | --- | --- |
| AC-01 | `bash scripts/tests/compose/test-install.sh`、`scripts/tests/compose/test_ft_compose.py` | 模拟安装器启停、离线拒绝、架构选择和旧镜像保护。真实 Compose 配置渲染只增加 FT，单卡、挂载、入口与镜像一致 |
| AC-01 | `scripts/tests/test_standard_helm.py` 的 `test_ft_*` | 双架构摘要选择、默认关闭、单副本、存储、网络策略和错误配置拒绝 |
| AC-02 | `test_nodeport_backend_port_and_database_volume_permissions_are_parameters` | 旧参数不再暴露第二个入口，保留工作台与内部 TLS |
| AC-03、AC-04 | `test_worker_roles_and_workflow_queue_identity`、`test_ocr_worker_*`、`test_invalid_worker_*`、`src/backend/test/deploy/test_credential_helm.py` | 启动检查、凭据、缓存、角色选择器、旧路由兼容。用记录实参的 Celery 替身执行渲染出的 shell，检查 0、1、2、重复的 1、12 和非法序号 |
| AC-05 | [评审与优化方案](design.md)、[部署拓扑](../../../docker/deployment-topology.md) | 同参对比原 Chart 和现有 Chart，列出迁移顺序、资源差异、清理优先级和回退条件 |
| AC-06 | `test_gateway_install.py` 和 `test_standard_helm.py` | 两条 POST 表单上传路由、原上游和定制路由、配置重试及不兼容策略中止，受管配置变化只更新网关摘要 |
| AC-07、AC-08 | `test_beat_is_the_only_recreate_backend_role`、`test_unused_storage_values_are_ignored_on_upgrade` | Beat 单副本重建，前端旧 RWO 参数不阻塞扩容。其他真实卷保留校验 |
| AC-09 | `test-install.sh`、`test_public_origin_nginx.py`、`test_k8s_material_ingress_contract.py` | 标准目录只监听 3001，兼容旧模板，真实 HTTP / HTTPS 代理保留公开地址和内部签名路径 |
| AC-10 | `test_work_knowledge_deploy.py`、`test_entrypoints.py` | 21 个服务与 Compose 对齐。核对两套启动命令、队列、进程数、初始化顺序和失败退出码 |
| AC-11 | `test_standard_helm.py`、`test_credit_billing_switch.py`、`test_public_origin.py` | 仅移除客户端旧开关，保留旧输入、优先级、回调、代理与计费 |

## 2026-12-30 本轮结果

下表所列本地回归共 928 项通过、32 项基线失败、2 项跳过。每个用例按最后一次执行计数，未重复累计，额外的手工传输验证不计入总数。

| 检查范围 | 通过 | 其他结果 |
| --- | ---: | --- |
| Helm、Compose、离线交付和两套入口 | 122 | 另有 3 个子场景通过 |
| 安装器脚本 | 31 | 覆盖跨目录接管、旧微调路径、外部 profile 干扰和通配符拦截 |
| 凭据、Gateway 安装与运维命令 | 71 | Docker 边界使用替身，运行真实配置生成器 |
| 微调、验收条目和登记表一致性 | 605 | 不包含 GPU 训练 |
| 桌面端配置、地址、会话、计费和扩展鉴权 | 91 | 32 项基线失败，2 项跳过 |
| 真实 Nginx 的桌面回调和内部材料入口 | 8 | 单机回环服务 |

- **自检与首次配置**　复查 `test/selfcheck` 和 `test/onboarding`，962 项通过，14 项界面验证因未配置测试地址或缺少 Chromium 跳过。此组单列，不叠加到上表。部署自检清单 246 项通过校验，文档与后端内置清单一致。
- **请求转发**　使用真实 Nginx 和 Spring Cloud Gateway 4.1.2 核心组件，以回环服务模拟上游。原 Compose 通用路由要等上传结束才向上游发数据。分别接入新装 Compose、存量路由升级和 Helm 渲染配置后，根路径 2,047 MiB、工作台路径 205 MiB 的合成 multipart 请求均在发送完毕前到达上游，收到的长度和 SHA-256 一致。中断后重新请求成功。声明 2,101 MiB 的请求在入口被拒绝，返回 413。非上传 POST、PUT、JSON 和相似路径均保持通用路由。另在旧包加入两条带请求头条件的现场微调规则，一条优先级高于通用路由，另一条与通用路由同优先级且排在其前。升级后，两种请求仍分别命中原规则。
- **测试边界**　以上检查传输层，使用了测试文件、模拟后端和探测路由的测试过滤器。未启动商业 Gateway 全套鉴权、真实业务存储或训练服务。只加载 Helm 路由的独立 Spring 测试里，1 MiB 普通请求在基线和本版都触发默认 256 KiB 缓冲上限。实际镜像配置需单独核实。本次保留全局限制。
- **WebSocket 与内部调用**　使用隔离容器内的 Nginx 1.27.5，开关 Gateway 两种模式下 8443 均不可连接，3001 上工作流、助手、灵思和桌面桥共 5 条路径均完成 101 握手并双向传帧。另用本机临时 Nginx 验证单层 HTTP、双层 HTTPS 的动态和固定公开地址及内部材料签名路径。
- **Helm**　默认、FT 与工作流三副本、Gateway 与 ARM64 FT 及 OCR、旧 beta2 values 升级共四组，通过 `helm lint --strict` 和 Kubernetes 1.28.15 OpenAPI 结构检查，资源数分别为 83、45、94、90。未连接真实集群。
- **进程与脚本**　容器中用替身模拟后台进程异常和停止，发现前台 Beat 仍可保持容器运行。结果和检查方法见[进程风险](design.md#单机进程风险)。本轮不改进程监管。
- **桌面端**　对同一组 94 项用例按测试标识逐项比较。`0f919f7d7d47` 有 39 项失败，本分支消除了公开地址测试里 7 个过时的 `enabled` 参数错误，没有新增失败。剩余 32 项均在 [test_authenticated_entrypoints.py](../../../src/backend/test/dsh/test_authenticated_entrypoints.py)，涉及旧鉴权数据、测试配置表、已移除的构造参数和业务替身，未修改业务鉴权。缺少 v1.2.0 桌面端导出包的两项解析器检查跳过。

## 2026-12-29 前序验证


- 2026-12-29 本地回归通过 1,425 项。Helm、Chart 发行流程与 Compose 68 项，安装脚本 26 项，凭据相关 15 项，平台自检、首次配置与微调 1,316 项。另有 13 项 UI 用例因未配置 `SELFCHECK_UI_BASE_URL` 跳过。发行流程仅测试临时 Chart，未构建 FT 镜像。
- 以 6 种 profile 组合渲染 Compose，FT 只增加 `ft_server`。用模拟响应运行健康检查，协议 2 通过、协议 1 失败。
- 将旧版 values 叠加到新版 Chart，核对单入口和三个 Worker。以测试集群参数渲染三组配置，分别为默认组合（83 份资源）、关闭 Vibe 并启用 FT、Ingress 及三个工作流副本（45 份）、启用 Gateway、ARM64 FT、OCR 和 NodePort（94 份）。全部 222 份资源通过 Kubernetes 1.28.15 OpenAPI 结构校验。此项不覆盖集群准入策略、调度与卷挂载。
- 用真实 Celery 命令配合内存 broker 检查启动后的订阅，另用模拟 Redis 检查异步会话绑定。结果与同步评测的已知问题见[评审记录](design.md)。

## 现场待验

自检与 QA 用例对应关系见 [部署验收库](../../../docs/deploy-checklist/v3.2.0/e2e.json)。以下项目没有使用线上环境执行。

- [ ] **AC-01 · INF-019 · E2E-020**　默认安装不申请 FT 显卡。按[启用规则](../../../docker/README.md#模型微调-bisheng-ft可选)分别启用 Compose 和 Helm FT，确认仅分到一张卡，服务使用预期镜像，模型卷只读、任务卷可写。由后端检查健康状态、GPU 和已就绪模型，通用 Worker 执行自检。集群另验证知识、工作流和其他 release 的 Pod 不能访问 FT。
- [ ] **AC-01 · E2E-020**　管理员登记训练地址并同步模型，用小样本执行训练和推理。验证接口可达但权重缺失时无法误选。确认无活动任务后重建 FT，检查已完成的任务产物仍可加载。停用后数据卷仍在。
- [ ] **AC-02 · MDL-001 · E2E-001**　用相同域名和端口访问 `/`、`/workspace/`、`/api/v1/env` 和 `/workspace/api/v1/env`，验证登录、流式对话及 WebSocket。核对无旧客户端端口，Vibe 内部 TLS 回调正常。
- [ ] **AC-03 · INF-011、INF-033 · E2E-022、E2E-024、E2E-065**　上传普通文档和扫描件并触发一项审批。确认知识、通用、启用时的 OCR 队列各自有消费者。积压知识任务时，通用和工作流仍独立处理。Beat 仅有一个调度进程。
- [ ] **AC-04 · INF-011、INF-041**　先运行 1 个工作流副本，再扩为 3 个。在 Worker 容器内执行 `celery -A bisheng.worker.main inspect active_queues -t 10`，核对三个队列一一对应。创建多轮会话并等待输入，核对恢复时仍由绑定进程处理。排空后重建同序号 Pod，确认 `-Q` 不变。缩容前检查所有后缀队列与等待会话都已排空。
- [ ] **AC-05**　按[升级与回退步骤](../../../docker/helm/bisheng/README.md#worker-和入口迁移)演练旧版迁移。若有 Gateway，分别验证普通 API、微调上传和建任务的路由与日志。回退后检查无重复消费者、原入口和凭据可用。
- [ ] **AC-06、AC-09**　核对 7860 直连和自定义 8443 的实际使用方。核对网关启停后普通 API、微调上传、建任务、WebSocket 与内部回调各跳日志。以真实镜像分别验证未登录、权限不足、合法压缩包、超限包、长时间建任务及断线重试。禁止记录令牌或请求正文。
- [ ] **AC-07、AC-08**　维护窗口观察更新前后 Beat 的 Pod 与调度记录，确认没有两个调度器同时运行。核实漏调周期。对比旧值升级前后的卷、挂载和前端副本。
- [ ] **AC-10、AC-11**　核对实际容器的进程、退出与停止行为。验证客户端登录、续期、反代回调和计费开关两个状态。对自管 ConfigMap 单独验证。
