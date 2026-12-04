# 租户部门知识空间与 Vibe 个人积分修复记录

日期：2026-12-04。分支：`codex/fix-tenant-space-vibe-credits-20261204`；合入目标：`feat/3.1.0`。

部门知识空间修复已由 `b805f6128f` 经 `ab15303ae8` 合入。后续积分修复基线为 `ec8c510fba`，按用户确认的方案更新现有 F001 spec、design、tasks、测试用例和版本契约。无新增接口参数、数据库字段或依赖。

## 部门知识空间入口（已合入）

`KnowledgeSpace.tsx` 对绑定列表读取、管理区块和弹窗挂载均误用 `isGlobalSuperUser`；后端早已支持当前租户管理员。三处统一复用 `canManageWorkbenchConfig`，允许租户管理员创建；普通成员和仅部门管理员身份仍不显示管理入口。后端继续校验业务租户、目录边界和已有绑定，创建人仍为真实操作者。

前次验证：后端 21 项、前端 7 项通过，包含租户管理员从真实页签打开管理弹窗并提交创建、普通成员拒绝，以及基线失败对照。平台 lint、类型检查、i18n 和修改文件静态检查通过。此次未再修改前端。

## Vibe 跨租户个人扣费

根因：原实现取得了正确用户 ID，但 `chat_credits.start` 把账记在应用租户；全局超管还会走不比较个人额度的管理员路径。个人余额接口按账号所属租户读取，因而超管个人余额不减少。前次仅证明应用租户存在用量，未满足个人扣分要求；本次更正该结论和实现。

| 场景 | 扣费责任人及账户 |
| --- | --- |
| 有效访问人令牌，包括跨租户访问 | 访问人唯一当前所属租户的个人账户 |
| 管理预览，包括全局超管预览 | 预览人唯一当前所属租户的个人账户 |
| 上线审批预览 | 应用负责人唯一当前所属租户的个人账户 |
| 无访问人令牌的后台调用 | 应用负责人唯一当前所属租户的个人账户 |

模型声明、授权、执行及开放 API 调用记录仍属于应用租户。先在应用租户直读有效模型金额单价（含 Root 共享模型的应用租户价格副本），再按个人账户租户的币种、汇率、积分单价换算；账户、额度版本和价格快照在准入时冻结。个人扣费路径不使用超管或任务模式的免拦截标记，有限额度用完在执行提供方前返回 HTTP 429 / 26121。

复用 `read_current_person_records` 确认有效账号的唯一当前归属，历史成员行不能指定付款租户；归属失效、不唯一或应用模型不可用时拒绝，不改扣负责人。调用结束、流式关闭及取消按事件捕获的个人租户结算，明细、月汇总、重复投影和恢复沿用统一账本。非托管应用的管理调用与外部开放 API 计费行为保持原路径。

## 验证证据

新增 `test/e2e/test_e2e_vibe_personal_billing.py` 使用隔离 ASGI 路由、真实计费装饰器、独立 Redis 的生产 Lua 准入/结算/恢复、SQLite 明细和月度投影，以及真实 `/api/v1/dsh/me/credits` 接口。认证、应用授权及模型提供方为受控边界，未替换核心扣费、价格换算或账本逻辑。

- 基线复现：相同合成测试用例在修复前模型调用成功，个人余额仍为 `5`；修复后余额为 `4.6`，个人已用为 `0.4`，应用租户未重复扣费。该金额仅为测试夹具：应用模型输入/输出价为每百万 token `1.2/2.4 CNY`，usage 为 `1000/500`，个人账户为 `USD`、汇率 `6`、每积分 `0.001 USD`。
- 新增集成测试 **22 passed**：普通/管理预览、普通/流式、普通访问人与超管、0 额度及实际耗尽后拦截、审批/无令牌负责人、身份和模型失效、提供方失败、流式关闭/取消及中途上游错误、改价与迁移冻结、并发隔离、共享价格副本、幂等投影及 Redis 重建。
- 既有 10 个相关测试文件在基线和修复树分别执行，均为 **93 passed / 22 failed**，失败测试 ID 完全一致，无新增失败；集中在原有 `test_billing_scope.py`、`test_app_and_task_billing.py`、`test_model_gateway_hosted_app.py`。
- 排除上述已确认的 22 项基线失败后，新旧用例混合执行 **115 passed / 22 deselected**，验证上下文不会因测试顺序串用。未将基线失败算作通过。
- 修改 Python 文件的 Ruff format/check、架构守卫及 `git diff --check` 通过；无新增错误码和 UI 文案。

集成测试运行方式（从 `src/backend`；Redis URL 必须指向专用测试实例）：

```bash
DSH_TEST_REDIS_ISOLATED=1 DSH_TEST_REDIS_URL=redis://127.0.0.1:16387/15 \
  uv run pytest test/e2e/test_e2e_vibe_personal_billing.py -q
```

扩展回归文件：`test/dsh/{test_chat_credits,test_billing_scope,test_app_and_task_billing,test_unlimited_account_invocation,test_credit_billing_switch}.py`、`test/open_api/{test_gateway_credit_billing,test_model_gateway_stream,test_model_gateway_errors,test_model_gateway_hosted_app,test_model_gateway_switch}.py`。

## Code Review Report

Feature：F001 跨租户 Vibe 个人积分修复。Review scope：相对 `ec8c510fba` 的 12 个文件，目标分支 `feat/3.1.0`。审查依据为用户确认的 AC-23/AC-24、版本契约 INV-4、constitution C1–C8；采用 `sdd-code-review` 七维检查。

| 维度 | High | Medium | Low | 结论 |
| --- | --- | --- | --- | --- |
| 边界条件 | 0 | 0 | 0 | PASS：失效/不唯一归属拒绝；额度用完、失败及流关闭/取消有回归 |
| 权限与认证 | 0 | 0 | 0 | PASS：保留声明/OBO/预览验证链，应用目录在原租户复核；个人付款范围来自服务端当前归属，不以个人可选模型扩权 |
| 并发安全 | 0 | 0 | 0 | PASS：沿用 ContextVar 与 Redis 原子账本，捕获调用账户；验证并发分账、重复投影、恢复与归属迁移 |
| 信息泄漏 | 0 | 0 | 0 | PASS：无新响应字段、真实凭据或现场账单入库，测试数据均为合成数据 |
| 测试覆盖 | 0 | 0 | 0 | PASS：核心扣费走真实 Redis/SQL，22 项集成及混合回归通过；22 项既有失败有同集合基线对照 |
| 代码风格 | 0 | 0 | 0 | PASS：复用当前人员端口、profile_scope、价格及统一账本，不新增配置、表或依赖；静态门禁通过 |
| 文档同步 | 0 | 0 | 0 | PASS：同步 spec、design、tasks、测试用例、版本契约及托管应用开发文档，移除原应用租户扣分结论 |

Overall：**PASS**。保留远端同期提交后合并，不修改其他工作区。

## 验收边界

此次为本地隔离集成验证，未部署测试环境；真实 Gateway/OpenFGA、MySQL/DM8 与浏览器页面验收留待部署后执行。部署后按 TC-CBE-019～022 核对跨租户访问/管理预览的个人余额、耗尽拦截及流水账户。

仅改变部署后的新调用；没有迁移、重算或补扣历史用量。
