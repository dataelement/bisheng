# 控制服务 IP 自动刷新修复与审查

日期：2026-12-03。目标分支：`feat/3.1.0`。基线：`a17313d65e81eab9c09509d7b4fb1952136f3bba`。

用户已确认范围：自动刷新 IP 绑定，正常重启不误停应用，保留隔离校验。本次只修改代码与升级说明，未连接或变更生产环境。

## 实现

复用现有 30 秒宿主 timer、独立 HMAC 报告、60 秒有效期和 manager 准入校验。

1. 宿主从实际 Engine 读取已登记控制容器和出口的当前 IP，应用并读回精确规则，完成 canary 后上报实际 descriptor。backend 在现有报告表新增 nullable JsonType `descriptor`，跨进程返回当前有效绑定；登记配置只允许 `proxy_ip`、`ingress[].ip` 变化，其他字段精确匹配。地址必须属于已登记 IPv4 子网，不能重复或占用网关/保留地址。
2. 控制服务缺席或未就绪时，撤掉缺席地址的例外，验证限制规则并继续做宿主拒绝探测；仅上报失败状态等待下一轮，不停已有应用。正常恢复后重新完成全部检查，无须手工修改 IP。探测中变址也不能签发旧绑定为有效报告。
3. 真实规则/读回错误、宿主负向探测意外成功、控制身份或网络异常，仍停止本节点受管应用。manager 创建、启动仍将实际完整 descriptor 的摘要与最新报告比较，不能以忽略 IP 的方式通过准入。应用自身变址不进入控制入口白名单。

升级顺序与操作边界见 [部署说明](../../deploy/runtime-manager/README.md)。迁移 `v310_host_isolation_descriptor` 接在当前唯一 head `v310_f025_merge_catalog_release` 后，仅增列，无数据回填；旧报告没有 descriptor 时继续要求登记摘要完全一致。必须先升级 backend/schema，再更新宿主工具与匹配的 manager。

## 定向验证

在独立工作区运行，使用现有项目 venv，并将 PYTHONPATH 指向该工作区源代码。没有修改主工作区或安装测试依赖。

| 范围 | 结果 |
|---|---|
| runtime-manager：host isolation、egress、Docker executor、v2 operations、v2 platform client | 236 passed，4 skipped |
| backend：host isolation、v2 protocol、delivery repository/API、迁移单 head、descriptor 迁移、JsonType 方言测试 | 57 passed |
| 9 个改动 Python 文件的 Ruff format/check | 通过 |
| 9 个改动 Python 文件的架构守卫 | 无输出/无违规 |
| git diff --check | 通过 |

```bash
cd src/runtime-manager
python -m pytest tests/test_host_isolation.py tests/test_egress.py tests/test_docker_executor.py tests/test_operations_v2.py tests/test_platform_client_v2.py -q

cd ../backend
python -m pytest test/app_runtime/test_host_isolation.py test/app_runtime/test_runtime_protocol_v2.py test/app_runtime/test_runtime_delivery_repository.py test/app_runtime/test_runtime_delivery_api.py test/database/test_alembic_single_head.py test/database/test_host_isolation_descriptor_migration.py test/database/test_dm_dialect_helpers.py::TestJsonType -q
```

关键回归覆盖：

- manager、入口、出口分别缺席后以新 IP 恢复，不停应用；应用自身重启不改变控制绑定。
- iptables/nftables 撤销缺席入口与出口旧地址的例外，保留 INPUT/FORWARD 拒绝。
- 完整与部分拓扑下，入口/出口未就绪不能跳过宿主负向检查；发现宿主可达仍停止受管实例。
- 探测期间变址不签发有效报告；未刷新前实际 Docker create/start 都拒绝旧报告，刷新后恢复。
- 后端接受地址交换、持久化当前 descriptor，拒绝身份、网络、bridge、网关、子网及摘要篡改，拒绝冲突/越界地址。
- 真实内部 API 签名 POST → SQLite 持久化 → manager 签名 GET 返回当前地址；manager 无上报权，同 nonce 重放拒绝。
- 已有表真实 SQLite 增列可重复执行，旧报告保留且 descriptor 为 NULL；新结构可直接通过迁移；JSON 读写和重复降级验证通过。

## 扩大测试的限制

全量不声明通过。初次扩大执行：runtime-manager 1984 passed / 72 failed / 90 skipped / 11 errors；backend app_runtime 等 1062 passed / 360 failed / 19 skipped / 6 errors。失败包含本机沙箱禁止回环端口监听、缺少测试默认路径的 Helm、OCI 特殊权限位与后端测试夹具问题。

已在未修改基线 `a17313d65e` 的独立工作区复现 OCI `setuid`、JWT 测试数据库缺少 `config` 表、`runtime_management_service.resolve_permission_actor` 旧夹具错误；未逐项归因所有全量失败。允许本机回环端口后，本次最终定向运行时测试全通过。没有为扩大测试修改业务代码或测试基础设施。

本轮未在真实 Linux Docker/iptables/nftables、MySQL/DM8 上执行故障恢复验收；4 个专用环境用例按原标记跳过。真实规则仅生成与读回逻辑测试，不能视为宿主内核隔离验收。没有发布镜像、打 tag 或升级生产。

## 七维审查

按仓库 `sdd-code-review`，对照 F054 AC-66～69、当前 design 与本次已确认修复范围审查。

| 维度 | 结论 | 依据 |
|---|---|---|
| 边界条件 | PASS | 缺席/停止、部分拓扑、IP 冲突/越界、探测中变址与旧报告均有拒绝/恢复路径 |
| 权限与认证 | PASS | 独立 node-bound host 角色、HMAC、nonce、revision、TTL 与 manager 完整摘要核对保留；backend 无编排权限 |
| 并发安全 | PASS | 复用宿主独占锁及报告行锁/递增 revision；持久化当前报告，发布前重新发现拓扑 |
| 信息泄漏 | PASS | descriptor 只含既有拓扑；返回限内部签名 manager；无新增密钥、用户数据或完整环境日志 |
| 测试覆盖 | PASS_WITH_WARNINGS | 定向 293 项通过；全量既有/环境失败、真实宿主与 MySQL/DM8 验收限制如上 |
| 代码风格 | PASS | 复用现有 timer/协议/摘要/规则/报告表，无新依赖、服务或旁路；Ruff、架构守卫通过 |
| 文档同步 | PASS | 更新 F054 决策、报告字段、动态地址合同、已知坑与修订记录，部署说明明确兼容顺序 |

Overall：**PASS_WITH_WARNINGS**。没有未修复的 HIGH；保留上述验证范围限制，不据本次本地测试宣称生产验收完成。
