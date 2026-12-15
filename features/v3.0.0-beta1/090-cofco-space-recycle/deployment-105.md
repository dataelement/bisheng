# 105 环境 1125 → 1130 升级记录

客户现场请使用[中粮 1125 → 1130 升级说明](../../../docs/cofco-upgrade-1125-to-1130.md)。以下为 105 首次升级记录，临时挂载仅用于当时的旧镜像。后续版本 `5b3e39b5fd` 已包含达梦联合主键修复。

2026-12-11 从 `1125 / 0ed8b926af` 升至 `1130 / 15eb427aae`。迁移前备份业务库 123 张表、权限库 6 张表。两份快照回读通过，迁移后原有表行数一致。105 用两个只读修复文件挂载到一次性容器完成迁移，常驻服务仍用原镜像。

- API 健康、回收站接口和 Worker 任务已核对，`/workspace/` 与 `/mcp-authorized` 返回 200。本地回归 7 项通过。真实授权和回收站检索联动待现场验收。
- 备份及日志在 105 的 `/opt/server/dm/bisheng-dm/backups/cofco-105-20261211-225958-1130-15eb427aae/`。镜像见 `compose-after.json`，兼容修复见 `migration-compat/`，备份和核对结果见 `database-backup.log`、`database-verify.log`。105 的 Compose `2.27.1` 执行 `run` 时省略 `--pull never`。
