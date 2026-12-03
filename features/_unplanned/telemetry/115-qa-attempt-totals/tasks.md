# 实施任务：115-qa-attempt-totals

依据：需求 0.4、设计 0.1，均已确认。不预置成功率，不回补历史失败。

| 任务 | 行为 | 验证 |
| --- | --- | --- |
| T1 | 毕昇事实增加 `qa_status` 和搜索助手类型；成功指标过滤失败，总数、提问人数、首页不过滤 | 已通过 `test/test_realtime_dashboard.py` |
| T2 | 门户事件接受失败；未知场景不投影；我的知识单文档失败也记一笔 | 已通过 `test/test_knowledge_space_chat_service.py` |
| T3 | 科室导出四列之和等于总问答数，失败和搜索助手计入 | 已通过 `test/scripts/test_export_office_metrics.py` |
| T4 | 门户按场景上报成功和失败；智能问答和文档问答的用户重试使用新问题标识 | 重试源码测试已通过。门户接口测试因本机连不上毕昇，未执行 |

真实 Elasticsearch、已发布看板和浏览器走独立验收，不在本轮执行。
