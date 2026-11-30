# F001 E2E 覆盖报告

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

## 尚需实机验收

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
