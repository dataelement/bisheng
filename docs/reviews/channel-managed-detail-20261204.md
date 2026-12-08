# 超管切换子租户后频道详情退回列表修复

日期：2026-12-04。基线：`feat/3.1.0@04a1fecc9a`。范围为一个业务判据，按无接口/数据库契约变化的 hotfix 处理。

## 根因与修复

频道列表从当前业务上下文读取租户内的记录，登录身份仍保留操作者真实主属。`ChannelService.get_channel_detail` 在取得频道后却比较 `channel.tenant_id != login_user.tenant_id`，因此 Root 超管管理子租户时，列表可以出现频道，详情却返回 `ChannelNotFoundError`。客户端 `Subscription/index.tsx` 在详情失败时导航回 `/channel`，表现为点击后退出。

详情租户围栏改为比较频道与现有 `_current_tenant_id(login_user)`，复用服务内已经使用的当前租户解析：有已验证的上下文时使用上下文；没有上下文的既有内部调用保留主属取值。不会把登录用户主属改写为子租户，也没有新增超管跨租户放行分支。

资源动作、私有频道准入、订阅状态、知识同步配置的原授权与披露流程保持。即使 SQL 返回较宽候选，当前目标外的频道（包括超管本人主属 Root 的频道）也在成员及动作查询前拒绝。个人订阅写入规则未改变；未修改前端跳转、目录、成员、Grant 或现场数据。

## 验证

基线组合命令（`src/backend`）：

```bash
python -m pytest -q test/channel/test_discovery_tenant_scope.py test/channel/test_subscription_state_consistency.py test/channel/test_get_my_channels.py test/channel/test_f048_channel_permissions.py test/channel/test_channel_sub_filter_runtime.py test/channel/test_channel_square_repository.py test/channel/test_channel_square_status.py test/channel/test_channel_recommend.py test/knowledge_unification/test_channel_source_disclosure.py test/permission/test_management_target_batch_filtering.py
```

- 修复前以上组合 **107 passed**，没有失败或跳过。
- 新增 `test/channel/test_channel_managed_detail.py` 的 8 项回归在逻辑修复前为 **6 passed / 2 failed**：Root 超管选择子租户后详情错误返回不存在；较宽 SQL 候选中的 Root 频道又错误进入成员查询。两项均直达原租户比较，证明修复的双向边界。
- 修复后，以上组合加新增文件同跑为 **115 passed**，没有失败或跳过。
- 新增测试使用真实 SQLite `Channel` / 成员仓储、实际租户 SQLAlchemy 事件和 FastAPI 路由。Root→Root、Root→子租户、子租户本人均可从实际列表打开详情；响应保留 `visible`，真实主属不变，不将管理查看伪装成个人订阅。
- 4 项跨租户反例显式使用宽候选，覆盖 Root 选中子租户时的 Root/其他子租户，以及普通租户用户的外租户 ID；在成员及权限查询前拒绝。另覆盖本租户私有频道没有可见权限时仍拒绝。
- 原订阅状态用例显式进入其预期的租户 7 上下文；AST 夹具加载实际 `_current_tenant_id` helper。新 SQL 夹具显式登记 Channel 为租户表，保证混合测试中也执行真实隔离，不依赖其它测试留下的模型发现缓存。未为测试放宽生产围栏。
- 4 个变更 Python 文件 Ruff format/check、架构守卫、`git diff --check` 通过。

合入核对：修复提交 `c742dc2d05` 合入最新发行线 `9b14d279dc` 无冲突；发行线额外提交仅修改记忆整合的内容读取和配对测试。本次 4 个 Python 文件与通过 115 项回归的版本逐文件完全一致，保留远端独立改动。

HTTP 回归隔离登录身份、已准入管理上下文、F048 动作结果和缓存/头像等外部依赖；详情业务判断、路由和 SQL 读取是真实实现。同一组合继续运行原 F048 适配器、订阅状态、发现、列表及来源披露回归。没有把该范围描述为真实 Gateway/OpenFGA、MySQL/DM8 或浏览器验收。

## 七维审查

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS：沿用上下文及内部调用缺省规则，不存在资源仍拒绝 |
| Permission & Auth | 0 | 0 | 0 | PASS：目标租户围栏先行，保留原资源动作和私有准入；普通用户、宽候选和 Root 非当前目标均覆盖 |
| Concurrency Safety | 0 | 0 | 0 | PASS：单次只读比较，无新写入、缓存或事务协议 |
| Information Leakage | 0 | 0 | 0 | PASS：外租户频道在成员/权限和富化查询前拒绝，无新增响应字段或现场数据 |
| Test Coverage | 0 | 0 | 0 | PASS：真实 SQL 列表→HTTP 详情、双向红测和 115 项混合回归 |
| Code Style | 0 | 0 | 0 | PASS：复用既有租户解析，一行业务逻辑，无新增接口、依赖或 schema |
| Docs Sync | 0 | 0 | 0 | PASS：hotfix 的根因、边界、夹具调整与验收范围记录于本文 |

**Overall: PASS。** 未部署 116，未更改线上业务数据。部署后需在当前选定子租户重新打开频道，继续核对文章列表、未读计数、文章详情和设置入口；验证切换到另一租户后旧频道链接仍不能越界打开。
