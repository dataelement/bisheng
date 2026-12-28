# 错误知识库

## Issue 152：内部 Request 缺少网络客户端

错误签名：`AttributeError: 'NoneType' object has no attribute 'host'`，位于 `get_request_ip`。原生助手重命名经过真实 `build_file_change_command` 时触发；只有工具工厂或适配器被模拟的测试无法发现。

根因：内部调用可以合法没有网络 client，但通用审计 IP 提取函数假定它始终存在。业务变更命令的审计 IP 原本已允许为空。

修正：没有 client 时返回 `None`，不伪造员工地址或本机地址；有网络客户端或既有请求头时保留原行为。不改变登录身份、权限或审批，不增加迁移。

预防：原生入口至少保留一条实际命令构建器的组合回归；不能只模拟组合工厂后就证明真实业务链路已连通。检查内部 HTTPConnection 的审计、追踪及请求上下文字段是否可缺省。

验证：先用真实命令构建器复现，再进行相关回归；当前后端组合 575 项通过，补充 Codex 局部复核关闭该项。规定双轮审查状态见[助手接入说明](../../docs/suite-assistant-integration.md)；没有在 105 验收，不能记为已发布修复。
