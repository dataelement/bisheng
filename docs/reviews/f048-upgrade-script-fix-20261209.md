# F048 内置升级脚本修复审查

日期：2026-12-09。Hotfix；提交目标 `feat/3.2.0-alpha1`，基线
`98eb227113`（提交前已快进到远端最新版本）。按用户本次指示，只将修复提交到此发版线；main 分支及其
工作区不改动。修复在独立工作树准备，并在 alpha1 代码背景下验证。
未修改 109 部署环境。

## 问题与修复

109 部署复现：旧升级脚本将动作 checksum 写入完整 CURRENT Catalog 的
checksum，且只补 app scope、不发布新模型的 Catalog 图。旧 verify 只查
app 动作 join，报告通过后 API 仍拒绝启动。

旧入口现委托已有 `publish_authorization_model_change.py`，保留
plan/apply/verify 入口，使用正式发布器的 Store、checksum 确认及 operator ID。
移除原地写 CURRENT、原地 rollback 和 allow-live 路径。正式发布通过原
CatalogService 的影响检查、写 fence、暂存、模型测试、原子指针切换和 SQL
完成确认，不手工更改 CURRENT checksum。

只给 Catalog 尚未出现的资源类型增加代码定义的范围，保留已有范围收窄、
标准模型显式动作选择和自定义模型可见性来源。模型匹配但 Catalog 缺少类型或
损坏时仍需发布；verify 使用实际 SQL 启动校验和物理 OpenFGA 最新模型发现。
apply 的正常及 no-op 成功出口均验证此状态。

幂等 key 绑定目标模型及来源 Catalog；自己的 PROJECTING/COMMITTED 操作可
续跑，其他 operator 的 fence 及 FAILED_CLOSED 仍拒绝。不得覆盖已有草稿的
影响摘要；超时、数据变化等保持原发布器的拒绝与恢复合同。

## 七维审查

| 维度 | High | Medium | Low | 结果 |
|---|---:|---:|---:|---|
| 边界条件 | 0 | 0 | 0 | PASS |
| 权限与认证 | 0 | 0 | 0 | PASS |
| 并发安全 | 0 | 0 | 0 | PASS |
| 信息泄漏 | 0 | 0 | 0 | PASS |
| 测试覆盖 | 0 | 0 | 0 | PASS |
| 代码风格 | 0 | 0 | 0 | PASS |
| 文档同步 | 0 | 0 | 0 | PASS |

检查了入口调用点、SQL/FGA 发布与恢复路径、非管理员授权检查、无变更成本、
取消后恢复及 CLI 确认。无新依赖、表结构或在线 API 变更。脚本说明、shell
包装器、权限架构、F054 设计现状及旧升级 runbook 已同步。

## 验证

- main 背景：78 passed，1 skipped；跳过的市场类型场景尚未在该分支注册。
- alpha1 背景：89 passed，包含已存在 app scope、缺少两个市场类型的完整
  发布及该分支 F022 测试。旧 verify mock 增加物理 discovery 输入以符合新合同。
- Ruff format/check、架构守卫、`bash -n`、`git diff --check` 通过。
- 回归使用真实 SQLite 表和原 CatalogService/SqlPermissionControlState，
  OpenFGA 传输由内存模型语义执行器替代。覆盖动作 checksum 损坏、显式模型
  选择及 F118 来源、普通用户允许/拒绝、匹配模型的目录修复、模型版本切换、
  取消后同一发布续跑、其他 operator 拒绝及重复执行。

规模记录（包含 apply、verify、重复 apply）：

| 授权数 | SQL 调用 | Grant 影响扫描行 | tuple 写批次 | 峰值内存 | 时间 |
|---:|---:|---:|---:|---:|---:|
| 200 | 279 | 600 | 5 | 7.0 MiB | 0.54 s |
| 400 | 282 | 1200 | 5 | 6.7 MiB | 0.59 s |

三轮影响扫描用于构建及两次提交前核对，每页最多 200 行；无变更路径不再扫描
Grant 影响或重发模型 tuple。模型影响绑定仍按原发布器读取 Grant 引用，不做
用户与资源的笛卡尔积。本地时间不能用于承诺生产维护窗口。

## Overall: PASS

未运行真实 MySQL/DM8、Redis/OpenFGA 网络服务或部署回归。本提交仅修复源码，
未构建或部署新镜像；后续部署需要先构建包含本提交的镜像。
