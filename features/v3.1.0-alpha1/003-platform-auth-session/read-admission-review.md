# 认证读取修复审查与验证

日期：2026-12-02。目标：`feat/3.1.0`；基线：`14507097d4e631d4b2543c33507107b003347ca6`。

## 交付范围

- 普通会话校验使用独立短事务中的无锁读取；身份读取合并查询，普通会话检查2次SELECT，host子会话3次。读取拒绝异常身份，但不顺带持久化REVOKED。
- HTTP中间件和身份依赖按同一请求、同一凭据、同一服务实例复用检查结果；当前角色和管理作用域仍由原准入链解析。新请求、WS消息和延后引用重新查权威状态。
- 普通认证取消固定2秒计时和`read_only`入参，保持存储异常503/10659映射；Desktop平台Refresh归属消费者同步调整入参，旧DSH协议未变。
- 登录、刷新、退出、bootstrap、票据消费及活动续期仍保留现有写事务锁序与轮换规则。`platform_stream.py`无改动，保持3秒周期、2秒复查预算及逐WS消息重新准入。
- 不修改Nginx、网关、手机或桌面客户端，不部署生产。

## 七维审查

按`.claude/skills/sdd-code-review/SKILL.md`对本轮diff及调用方执行本地自审；没有另行委派独立审查。

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 1 | 0 | PASS_WITH_WARNINGS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

整体：**PASS_WITH_WARNINGS**。唯一中等级限制为本机没有真实MySQL／DM8／隔离Redis集成环境；SQLite状态机和SQL语句检查不能替代真实行锁并发验收。源码继续使用跨方言ORM，没有新建表、迁移或数据库专用语法。

## 实际验证

使用Python 3.11.13和本地现有venv，`PYTHONPATH`指向本工作树的`src/backend`，测试配置与凭据由现有conftest创建，不使用生产数据。

1. 认证及直接消费者：`test/platform_auth/`、`test/oauth2_provider/test_platform_exchange{,_faults}.py`、`test/dsh/test_platform_ticket_exchange.py`、`test/dsh/test_platform_consumers.py`、`test/dsh/test_self_service.py`：**216 passed，2个集成用例因环境缺失未执行**。
2. 扩展中间件、管理作用域及运行身份：再加入`test/permission/test_middleware_token_version.py`、`test/admin/test_admin_scope_middleware.py`、`test/cloud_workbench/test_runtime_identity.py`：**253 passed，1 failed，2 deselected**。其中运行身份失败属于下述基线问题。
3. 对照基线：原始提交和修复代码分别执行`test/permission/test_auth_jwt_token_version.py`与`test/cloud_workbench/test_runtime_identity.py`，两边均为**9 passed，6 failed**，失败用例相同。5项旧JWT测试的settings替身缺少`platform_auth`；1项停用Desktop测试未隔离DSH设置存储，返回暂不可用。未为本次修复修改无关生产逻辑或既有用例。
4. 新增13项回归涵盖查询数量／不加行锁、不写入撤销、Home缺失／变化、停用身份／组织、身份版本、写锁保留、撤销后不复活、普通HTTP存储耗时2.1秒仍成功、实际存储超时／SQL错误仍503、同请求复用／换凭据重验／新请求重验、WS重验。
5. 修改Python文件的Ruff format/check、逐文件arch-guard、`git diff --check`通过；补充QA用例表头、八列及待执行状态校验通过。QA参考表没有以本地单元结果回填实际环境执行结果。
6. 将新增的三个关键回归用例分别运行在原始基线源码上：无锁读取、超过2秒HTTP读取、同请求复用均按预期失败（3 failed）；对应失败分别为仍有FOR UPDATE、返回503、重复调用inspect两次。修复代码中的这三项通过，证明回归用例覆盖本次缺陷。

缺少环境的两个用例：

- `test/dsh/test_platform_ticket_exchange.py::test_real_pkce_one_time_ticket_issues_unified_refresh_and_logout`：要求`DSH_TEST_REDIS_URL`及`DSH_TEST_REDIS_ISOLATED=1`。
- `test/dsh/test_self_service.py::test_primary_department_is_display_only_and_missing_is_null[external]`：要求隔离的`DSH_TEST_DATABASE_URL`。

首轮完整选择显式暴露上述两项环境错误；后续扩展使用精确`--deselect`排除这两项，没有修改测试默认行为。真实双DB竞争、真机WebView及部署Nginx断开行为留给集成验收，未宣称本地单元覆盖这些环境。

## 运行边界

新请求在新事务中确认会话；撤销完成后的新请求必须拒绝。并发中已经准入的请求按原边界处理，不能把无锁读取理解为跨请求缓存身份。Nginx断开不自动终止同步数据库线程；本次按用户要求取消普通认证内部计时，不引入新的统一deadline或客户端重试机制。
