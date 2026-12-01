# 3.1.0-alpha1-fix 版本及依赖构建校验

日期：2026-11-30。分支：`hotfix/3.1.0-alpha1-fix`。修改前提交：`e3f2ca4db3c3a8dbe3279fa87edae9f675b8662a`。

## 版本约定

产品版本、前后端展示版本、Runtime Manager / App Proxy 的 `__version__`、开发工具分发清单的平台版本、Compose 镜像默认值及 Chart 的 appVersion / 产品镜像标签统一为 `3.1.0-alpha1-fix`（镜像标签带 `v` 前缀）。当前安装说明、镜像构建示例、发行打包用例同步更新。

`3.1.0-alpha1-fix` 不是合法的 Python 包版本，直接写入 pyproject.toml 会被版本解析器拒绝。因此 Backend、Runtime Manager、App Proxy 的 `project.version` 及各自 uv.lock 的本项目条目使用 `3.1.0a1+fix`；其中 `+fix` 是 [PEP 440 本地版本标签](https://packaging.python.org/en/latest/specifications/version-specifiers/#local-version-identifiers)，用于本次镜像内的项目包，不发布到 PyPI。产品名称保留用户指定写法。

`update.sh` 同步处理两种写法，精确匹配旧版本末尾，避免再次执行时变成 `alpha1-fix-fix`。历史 feature / 迁移文档、独立 CLI / SDK 包及 wheel、共享前端组件、Chart 自身版本和依赖版本、Gateway、中间件版本均保留。

## 构建影响及验证

后端应用及基础镜像使用 `uv sync --frozen --no-dev`。后端在锁文件中是 virtual 项目；本次版本调整不改变其依赖包构建输入。逐项比较三个项目的 pyproject.toml 和 uv.lock，除了本项目版本外完全一致，第三方版本、来源、平台标记及哈希均未改变。

| 检查 | 结果 |
| --- | --- |
| Python 包版本解析及 pyproject / lock 一致性 | 三个项目均为合法的 `3.1.0a1+fix` |
| 后端生产依赖导出 | 修改前后逐字节相同；排除 uv 生成的命令注释 |
| Runtime Manager / App Proxy 生产依赖导出 | 修改前后完全相同 |
| 后端 Linux amd64 冻结安装预演 | 通过，246 个包的安装计划与基线完全一致 |
| 后端 Linux arm64 冻结安装预演 | 通过，244 个包的安装计划与基线完全一致 |
| Runtime Manager / App Proxy wheel 实际构建 | 两个 wheel 构建成功，METADATA Version 均为 `3.1.0a1+fix` |
| 产品版本、前端包版本及 CLI / SDK 清单 | 产品写法一致，独立 CLI / SDK 字段及哈希未变 |
| Helm 模板及发行打包用例 | 47 项通过 |
| 运行时镜像发行用例 | 42 项通过 |
| App Proxy 入口冒烟 | 3 项通过 |
| update.sh 从其他目录重复执行 | 所有已有文件内容保持不变 |
| bash -n、Ruff、架构守卫、git diff --check | 通过 |

使用 Python 3.11、uv 0.8.12、经官方 SHA-256 校验的 Helm 3.17.3。临时 wheel、依赖导出和安装预演日志在 `/private/tmp/bisheng-version-*`。涉及临时 HTTP / WebSocket 服务的测试首次被沙箱端口限制阻止，在沙箱外重跑后通过。

结论：版本格式不会阻断后端冻结依赖解析，且本次改动未改变第三方依赖的构建输入。未执行完整 Linux Docker 镜像构建、发布镜像、创建 tag 或部署；原生依赖实际编译和完整镜像结果仍由发行构建确认。
