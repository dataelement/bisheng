# Vibe 默认镜像环境变量验证（2026-12-15）

目标分支：feat/3.2.0-beta1；修改前基线：9d05437072。用户在本会话确认以镜像地址/tag 变量替代标准 catalog 并授权实施。

## 已验证

- 后端定向 pytest：98 passed。覆盖无目录文件初始化、配置变化、幂等、自定义默认保留、原生 SQLite/连接池生命周期、镜像身份持久化与冲突事务回滚、授权及 K8s 资源规则。
- runtime-manager 定向 pytest：348 passed；追加发行覆盖测试 3 passed，共 351 项。覆盖 Docker tag 解析、缺镜像拉取/错误架构、操作重试保存、K8s 只读 tag 解析到完整准备、原有执行器及 OCI 组装回归。涉及文件特殊权限的既有用例在沙箱外运行通过。
- Helm 模板/打包 pytest：48 passed。使用本机 Helm，在临时目录和本地子 Chart 中验证；无需任何 catalog 输入，五个变量传播到初始化和后台进程。
- scripts/tests/compose/test-install.sh：23 installer checks passed。验证已有配置/密钥保留、在线/离线入口和缺失镜像处理。
- scripts/tests/offline-bundle.sh：全部通过。使用本机 fake Docker 和临时 HTTP 测试服务；归档配置引用、架构校验、checksum、上传幂等通过，不调用 backend catalog CLI。
- 修改 Python 文件 Ruff format/check、逐文件 arch-guard、git diff --check 通过；修改工作流依赖引用和 shell bash -n 通过。

后端命令目标：test_runtime_images.py、test_system_profiles.py、test_runtime_startup.py、test_runtime_catalog.py、test_f114_execution_authorization.py、test_runtime_management.py、test_runtime_kubernetes_service.py。
manager 命令目标：test_configured_images.py、test_delivery_image_preflight.py、test_operations_v2.py、test_k8s_image_preflight.py、test_kubernetes_executor.py、test_oci_assembler.py，另追加 test_delivery_images.py 三项。
显式旧格式 catalog 测试保留，只证明高级导入兼容，标准启动不读取该目录。

## 已复现的基线失败

额外运行旧 test_runtime_profiles/test_runtime_lifecycle_v2 时，下列三个失败在未修改基线 9d05437072 的独立工作树中逐项复现：

1. test_legacy_build_marker_survives_operation_reads：旧身份 fixture 缺少 roles。
2. test_execution_failure_keeps_publish_stage_and_machine_readable_reason[failed]：旧用例预期与现有 AppStartupProbeFailedError 不一致。
3. test_private_material_and_restore_owner_guard：旧用例导入已不存在的 require_natural_owner。

本次没有修改这些无关生产逻辑来迁就旧测试。

## 审查与真实环境边界

按 sdd-code-review 七维度复核，详见 code-review-env-images-20261215.md。审查发现并修复 K8s 冻结前后重复使用 image-check 资源引用导致不同 spec 的重试冲突，并新增完整准备回归。另补齐五个应用镜像正式 tag 发布/CR 同步/拉取覆盖，避免默认地址无发行产物。

未构建或推送发布镜像，未部署 116。未执行真实 MySQL/DM8 并发、双架构 Docker 镜像、真实 Kubernetes 集群、应用审批/发布 UI 的完整业务 E2E；QA 用例保持待执行。本机 fake Engine/K8s/HTTP 测试不代表这些验收通过。
