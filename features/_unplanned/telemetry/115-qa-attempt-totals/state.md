# 接续：115-qa-attempt-totals

- 任务：数据看板「实时问答统计」增加实际发生的问答总数和成功数。
- 需求：`requirements.md` 0.4 已闭环。确认依据是 2026-11-30 用户回复「确认」。
- 设计：`design.md` 0.1 已确认。确认依据是 2026-11-30 用户回复「确认。」。
- 计划：`tasks.md` 已拆成 T1–T4。
- 开发用例：`test-cases.md` 0.1 已定义。本轮只跑隔离测试，不跑真实 Elasticsearch 和浏览器。
- 版本：目标版本未定，产物在 `features/_unplanned/telemetry/115-qa-attempt-totals/`。
- 门户仓库：`shougang-group-knowledge-portal`。本地目录：`/Users/lkk/workplace/shougang-group-knowledge-portal`。
- 已确认决定：搜索助手是搜索页问答；文档内包含门户文档问答和我的知识单文档；按实际请求计数；不回补历史；首页等于不限时间的总问答数；提问人数和科室导出与总问答数同一范围；不预置成功率。
- 当前：毕昇和门户代码已按设计 0.1 改完。真实 Elasticsearch、已发布看板和浏览器未跑，留给独立验收。
- 隔离验证：毕昇 `test/test_realtime_dashboard.py`、`test/test_knowledge_space_chat_service.py`、`test/scripts/test_export_office_metrics.py` 共 60 项通过。门户问答重试源码测试 8 项通过。门户接口测试因本机连不上毕昇远程配置，未能执行。
