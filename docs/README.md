# BiSheng 文档导航

> 找文档从这里开始。原则:**规范看根目录、架构看 `architecture/`、功能文档看 `../features/`**。

## 规范(开发前必读)

| 文档 | 内容 |
|------|------|
| [`constitution.md`](constitution.md) | 架构铁律 C1–C7(双 DB / 多租户 / 权限 / 分层 / 错误码 / 安全)——不可违反 |
| [`SDD-Guide.md`](SDD-Guide.md) | 开发流程总纲:流程分级、★ 暂停点、偏差处理、测试分层、harness 现状 |
| `../AGENTS.md` | 全局 agent 规则入口(各子项目规则按目录自动加载) |
| [`cofco-merge-playbook.md`](cofco-merge-playbook.md) | **中粮分支合并手册**:合并顺序、必冲突清单与处理原则、验证清单。只在 `feat/cofco-909-3.0.0-beta1` 维护,合并前必读 |

## 架构(子系统深度)

[`architecture/`](architecture/) — 13 篇:总览 / 后端模块 / 工作流引擎 / RAG / Linsight / 双前端 / 数据模型 / 部署 / 开发指南 / 权限 ReBAC / 商业网关 / 多租户 / 游标分页 + 数据库表结构。子系统架构的唯一正文。

## 功能文档(SDD 产出)

[`../features/`](../features/) — 按 `v{X.Y.Z}/{NNN}-{name}/` 组织,每个功能含 `spec.md` / `design.md` / `tasks.md`(及按需 `testcases.md`,如 F025)。模板见 [`../features/_templates/`](../features/_templates/)。

## 接口 · 测试 · 部署 · 科普

| 目录 | 内容 |
|------|------|
| [`api/`](api/) | 接口文档(filelib 纯检索、知识空间/知识库接口) |
| [`api/expert-suite-rename-upload-types.openapi.yaml`](api/expert-suite-rename-upload-types.openapi.yaml) | 本轮新增上传能力 HTTP 查询、上传能力 MCP 工具、文件/文件夹重命名 MCP 工具的 OpenAPI 源码；3 页均为 developing，尚未导入或发布 |
| [`PRD/`](PRD/) | 现行迭代的产品 PRD 与技术方案(按 `{版本} {主题} PRD/` 组织) |
| [`observability/`](observability/) | BS_METRIC 指标日志契约(监控团队解析依据) |
| [`私有化部署/`](私有化部署/) | 部署文档 |
| [`cofco-upgrade-0920-to-909r1.md`](cofco-upgrade-0920-to-909r1.md) | 中粮生产0920到909r1升级：数据库、权限发布、E+ Worker、K8s验收及回退 |
| [`cofco-upgrade-1125-to-1130.md`](cofco-upgrade-1125-to-1130.md) | 中粮 1125 → 1130 升级、达梦建表、回收站验收及回退 |
| [`cofco-upgrade-1130-to-1207.md`](cofco-upgrade-1130-to-1207.md) | 中粮 1130 → 1207 升级、Helm 发布、解析记录表验收及回退 |
| [`blog/`](blog/) | 设计科普(如"企业权限体系的前世今生") |
