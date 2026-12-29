# 迭代发布失败回归记录

本地验证基于 659fdeadd0，交付前快进到 9a2c50806b。期间仅新增聊天字段迁移及其测试。没有连接生产服务或操作历史单。

## 定向回归

| 范围 | 结果 | 验证方式 |
|---|---|---|
| 后端 | 113 通过 | pytest 运行 test_failed_iteration、test_runtime_public_diagnostics、test_decision_security 和 test_approval_outbox_service。修复前首个复现用例因 16228 失败。新增 34 项覆盖重提、状态竞争、超时复核、回执补记、旧版恢复、首发、停服、容量及登记失败。 |
| MySQL 8 | 36 通过 | 本机临时容器，每例独立库。复跑 34 项并额外用两个会话并发领取重试和取消，交换发起顺序。只允许一方成功。临时实例已移除。 |
| Worker 入口 | 1 通过 | 临时进程内脚本用空库及合成历史报价复现缺少 re。模拟运行节点返回 startup_exited，调用实际 wait、异步 Worker 回调与 SQL 结算，验证 16228、executed 和空待发布指针。 |
| 运行管理器 | 102 通过 | pytest tests/test_operations_v2.py。覆盖数据变化、链接、重启、未完成清理及可恢复情况。 |
| CLI | 27 通过 | pytest tests/test_command_deploy_wait.py，执行已完成且发布失败时返回非零及重提交提示。 |
| 平台端 | 38 通过 | Vitest 运行 publishVocabulary、VersionsTab、approvalPage。同步测试门禁、审批页头部挂载点、候选人接口及刷新行为。 |
| 客户端 | 58 通过 | Jest 运行 AppPublishDetailPanel、hostedAppNotificationTable、notificationContent。使用无可选 canvas 的 jsdom，验证通知历史记录不附带待处理任务。 |

## 扩大回归

同一环境逐个比较 pytest 的失败与报错用例名，以下四组均无增加或减少。各组包含定向测试，不累加计数。

| 目录 | 修改前通过 | 修改后通过 | 失败 | 报错 | 跳过 |
|---|---:|---:|---:|---:|---:|
| app_publish | 708 | 742 | 283 | 0 | 0 |
| approval | 291 | 291 | 32 | 0 | 0 |
| app_runtime | 1168 | 1168 | 319 | 6 | 20 |
| runtime-manager | 2016 | 2021 | 74 | 11 | 93 |

既有问题包括测试缺少 permission_runtime、SQLite 连接池参数、过时接口替身和本地 Helm 缺失。运行管理器的 11 个端口绑定错误在允许回环端口后消失，相关两文件复跑为 94 通过、4 跳过、1 项缺 Helm 失败。客户端类型检查在干净的 9a2c50806b 和本改动均报告 Avator 的 ExternalApp 及 AppRoot 的 appSidebarVisible、toggleSidebar 三项错误。没有修改这些文件。两端 lint、平台类型检查、国际化检查、改动 Python 文件 Ruff 与架构守卫通过。

## 验证边界

测试替身覆盖运行节点、用户授权与审批人选择等外部依赖。并发 MySQL 和进程内 Worker 检查使用临时测试夹具。未验证 DM8 或独立 Celery、真实容器、浏览器全链路。上表不能替代[测试用例](test-cases.md)的环境验收。部署前应验证维护中的修复版切换、旧版探活与路由访问，检查 IAM-002 和 IAM-006。
