# 实施与验证

- [x] 原子保护助手/工作流生成标题；覆盖 NULL、空字符串、New Chat、并发重命名、删除与租户隔离。
- [x] 前端保护迟到标题，立即展示保存的手工名称。
- [x] 软删除返回 13013，生成三语错误文案；无记录保留草稿行为。
- [x] 旧链接清理缓存、流和 ID，进入应用空态；过期初始化/侧栏响应不能恢复旧会话。
- [x] 执行相关后端、React 回归，Ruff、架构守卫、client lint/typecheck、i18n 检查与最终代码审查。

实际实现与边界见 [design.md](./design.md)，验证结果见 [review.md](./review.md)。交付目标为 feat/3.2.0-alpha1，提交推送以 Git 历史为准。真实环境验收见 [e2e-checklist.md](./e2e-checklist.md)。
