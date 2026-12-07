# F002 Code Review Report

**日期**：2026-12-03。**方式**：单 agent 按 sdd-code-review 七维检查；不是独立外部评审、GitHub CI 或云端自动评审。
**Feature**：客户端主动提交正文、附件标记及提交明细。
**Base**：BiSheng `origin/feat/3.1.0-alpha2=017c8976c0`；客户端 `origin/V1.4.0=e2141da3`。
**审查代码**：BiSheng `bb43f906db6de0e4979cd59500ca06a567d77cac`、客户端 `35d32366f721864d5d817e359752d73cd17f4bc1`。执行两仓 base...HEAD 的完整 diff/stat，逐项对照 spec S2、当前 design、tasks；收尾仅同步文档。
**范围**：后端 11 个生产 Python 文件、16 个测试/fixture 文件及 1 个官方生成的范围产物；客户端 3 个生产/声明文件和 3 个企业测试文件；另含本 feature SDD 与配套文档。

## 七维结果

| 维度 | High | Medium | Low | 结果 |
| --- | --- | --- | --- | --- |
| 边界条件 | 0 | 0 | 0 | PASS；正文空/null、64 KiB、控制字符 JSON、批次/队列及 2 MiB 完整响应、短页和过期游标 |
| 权限与认证 | 0 | 0 | 0 | PASS；共用原管理资格，受限数据范围先于管理员捷径，每页认证/可信 tenant/读取人及源行校验 |
| 并发与重试 | 0 | 0 | 0 | PASS；原 create-only 提交身份不变；原 T+1 日期替换/补跑，普通游标无快照承诺，旧连接异步代际不串号 |
| 信息泄漏 | 0 | 0 | 0 | PASS；原始/活动正文不索引，明细字段白名单/no-store，错误无输入回显，原聚合排除正文 |
| 测试覆盖 | 0 | 1 | 0 | PASS_WITH_WARNINGS；新行为及 API 链路通过，全量两项原生 UI 在未改基线同环境复现，真实环境验收待执行 |
| 代码风格与边界 | 0 | 1 | 0 | PASS_WITH_WARNINGS；Ruff/逐文件架构守卫/增量企业边界通过，全仓官方边界已有临时脚本漂移仍阻断 |
| 设计与文档同步 | 0 | 0 | 0 | PASS；设计为当前实现快照，契约/空值/大小/授权/同步与补跑口径一致；QA 保持待执行 |

## 重点结论

1. **租户隔离**：客户端不能覆盖 tenant/user；原服务器身份注入和 tenant+user+submission 去重不变。新仓储固定活动索引及 submission 种类，用同一可信 scope 过滤、计数、分页，再核对实际 source；cursor 仅定位。两租户/两用户复用同 ID、不一致源行、普通成员、受限凭证及跨租户/读取人/筛选游标的用例通过。
2. **旧数据**：仅延续既有缺/null tenant 归租户 1。显式其他租户或 0 不回退，历史已存记录不按当前成员目录剔除。两个新字段按尚未发版事件直接必带；没有 capability、协议协商、旧端降级或历史字段反推。
3. **原看板**：旧权限判定仅提取共用 helper，顺序和策略不变；Token/主动轮数/绝对及相对时长 reducer 没有变化。旧聚合读取显式排除 query_text，原组件及 F001 E2E 回归通过；不新增正文维度或来源分类。

## 已修复的问题

首轮复核发现：首屏精确 total=7、limit=2，但返回单条 hits 的不完整结果可能被误报末页。T032 的回归先得到 DID NOT RAISE，再把首屏改为要求 `len(hits)==min(total,limit+1)`，错误仍为静态依赖不可用；仓储/服务 25 项及最终后端 387 项组合通过。没有为此增加快照或投影机制。

## 保留的 Medium 项

- 客户端全量 **5269 通过、11 跳过、2 失败**：desktop-ui 缺成功 marker，native-overlay 的 UnknownVizError/截图 backing 缺失。未改 V1.4.0=e2141da3 与当前树串行各复现同样两项失败，没有将它们改成 skip 或放宽断言。未识别为本次新增回归；真实 GUI 验收仍未通过。
- `npm run verify:boundary` 全仓仍因 `.tmp-work/create_holiday_notice.py` 的已有删除失败；目标和当前均不存在、上游存在。本轮 7 个变化路径用官方 checkPaths 检查无越界，但不能替代全仓门禁。未修改无关路径或扩大白名单。

后端 **387 通过、5 个现有真实 ES 用例跳过**；客户端专项 **67 通过**，类型及 Desktop/Web 构建、真实分发 contract 核验通过。明细使用 T+1 现有同步状态，不承诺真实中间件、JWT/FGA、Celery 调度、Windows、正式安装或 QA 验收已通过。

## Overall: PASS_WITH_WARNINGS

没有未修复的 High 代码问题。当前特性已完成开发复核，保留两项全仓已有门禁问题及实际验收边界；不是“全部 CI 已通过/可以自动合并”的结论。详见 [validation](./validation.md)、[E2E 报告](./e2e-report.md) 及 [真实环境清单](./e2e-checklist.md)。本轮只本地提交，不自动推送、合入或部署。
