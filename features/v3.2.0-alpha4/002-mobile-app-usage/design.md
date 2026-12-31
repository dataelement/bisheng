# 手机使用状态的读取

2026-12-31。基线 feat/3.2.0-alpha4，e05ab4221。

GET /api/v1/dsh/profile 在原有 user、tenant 旁增加 mobile_app.used。类型为 true、false 或 null。旧服务缺字段和 null 都表示未知，桌面端只有在明确 false 时才考虑推荐。旧客户端可忽略新增字段。

沿用 desktop_principal 与 principal_scope。IdentityService.profile 复核当前自然人身份和企业成员关系后，调用由 build_runtime 注入的资料读取函数。授权快照、登录响应与其他请求不调用该函数。

仓储按已核实的 tenant_id、user_id 查询 platform_session，仅计 bisheng-mobile 且已 BOUND 的记录。未命中再查询旧 dsh_mobile_session。两张表沿用现有索引，每次至多读取一个匹配用户编号。普通网页会话和配对状态不进入判断。退出、撤销或超时不抹掉历史。只依据平台保留的可识别记录，已物理删除的记录无法追溯。

按 C1、C2、C3、C4，采用 ORM、严格租户过滤和明确双键，复用现有本人资料权限。独立只读会话失败时记录降级并返回未知，不影响原资料读取，也不改变鉴权错误。无迁移和新依赖。回滚后桌面端沿用缺字段的兼容逻辑。
