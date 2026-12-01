# Code Review Report

> 最新修复结论见末尾 Gateway 部署恢复复核及 `docs/reviews/gateway-deploy-fix-20261201.md`；早期报告保留各自基线和验证范围。

Feature：F003 unified offline delivery。Base：origin/feat/3.1.0-offline-bundle（cf8de9c0dc）。首轮审查包含完整实现提交 41bf5d60cd 及随后边界修正。实现与 CI 修复已推送 `codex/offline-bundle-deploy-20261127`，未合入目标发版线。

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 0 | 0 | PASS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

审查方式：逐项对照 spec/design/tasks，查看基线到实现提交的完整变更及边界修正 diff；核对单脚本下载与安装、Gateway 镜像来源、文件协议、发布顺序、凭据处理、异常清理及回归证据。部署脚本属于发行工具，不承载后端租户或业务权限操作。

已修正：打包器的版本号此前在路径使用前未严格拒绝路径字符；现已统一入口校验，并增加“不触碰 Docker/输出目录即拒绝路径版本”的用例。分卷大小要求正整数，awk 按十进制输出以保持跨平台兼容。没有剩余阻断发现。

证据：15项 CLI E2E、23项既有安装边界检查、原有打包/上传回归通过；实际 Compose 配置解析、shell及内嵌Python语法、CI YAML、arch-guard、文档命令与八列 QA 表检查通过。自动测试的 Docker 为模拟器、Nexus 为本地 HTTP 仓库，不能据此宣称真实全栈离线验收或正式包已发布，详见 e2e-report.md。

2026-11-30 更新：最新 CLI E2E 20/20 与既有打包上传回归通过；真实 amd64 CI 已成功拉取并保存 13 个基础镜像与 Compose 指定的 Gateway，生成 gzip 三分卷，在 Nexus 对全部文件回读 SHA256 后发布固定版本清单。独立验证下载清单、文件大小和脚本/Gateway 元数据通过。具体 CI 来源、产物大小和验证边界见 e2e-report.md。本次按单发布任务顺序验证，未验收多个任务并行发布同一版本。

Overall：PASS（实现、自动化与真实 amd64 测试包发布范围）；ARM 全量发行与 Linux 实机断网部署仍待验收。


## 2026-12-01 合并复核

复核 `014d915834` 到本次合并树的完整 diff，重点检查安装器调用链、凭据准备/就绪检查、镜像禁止拉取、Gateway 限制、发布索引顺序和路径校验。保留发版线凭据流程；新版安装目录委托原 install.sh，原终端由 fd 3 传递，不再直接 Compose 绕过凭据准备。中间件配置种子缺镜像时也遵守 never 策略。构建 Compose 占位仅用于镜像解析，不进入交付凭据。Unicode 仅对归档成员放行，索引路径限制未放宽，拒绝越界和链接的用例继续通过。

复核结果：无新增阻断发现，可以合并。专项 CLI 与安装器均 22/22 通过，原有凭据 17 项 fixture 失败与原始目标完全一致；详情见 e2e-report.md。本次不声称新版 Gateway/ARM/全栈实机已验收，原有 Gateway 拒绝条件保持。


## 2026-12-01 Gateway 部署恢复复核

基线 `23d5f237c1`。按七维度检查普通/离线入口、共享凭据和 HMAC、受限 MySQL 客户端、初始化、重试、许可状态及 Nginx 路由。修正初始化中未使用密码文件、缺失许可/密钥/路由、启动初始未知许可误报和重复部署静态 DNS 缓存等问题。保留密码与密钥，不隐式 ALTER USER；原自动改密流程未恢复 Gateway 消费者时在账号写入前拒绝该维护操作。

95 项组合回归、23 项离线 CLI、23 项 Bash 安装器与既有打包上传回归通过；实际 Compose 解析 20 个服务及共享配置通过。Ruff、语法、QA 八列与差异检查通过，无架构 VIOLATION。七维度无剩余 HIGH/MEDIUM 发现，Overall PASS（代码及本地自动化范围）。未重新出包或部署 109，实机边界和具体记录见 `docs/reviews/gateway-deploy-fix-20261201.md`。
