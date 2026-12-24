# 首页空间搜索任务
范围和处理顺序按用户指示，分组计数改为无精确总数的滚动加载。

- [x] T001 测试 test/knowledge_unification/test_kn_list.py，覆盖 AC-01 至 AC-03。配对 T002。
- [x] T002 实现 knowledge_space 路由、服务和 knowledge_space_listing_repository，依赖 T001。
- [x] T003 测试 knowledge.test.ts 和 KnowledgeHomePage.test.tsx，覆盖 AC-01 至 AC-04。配对 T004。
- [x] T004 实现 Client knowledge API、首页及查询 hook，依赖 T002、T003。
- [x] T005 对比基线与改后数据，检查 AC-05、权限和完整性，依赖 T004。

## 自检影响
受影响文件匹配 IAM-023、KB-002、KB-009、KB-010、KB-014、KB-015、KB-017、KB-023。核对 v3.2.0 checks.json 和 e2e.json 后，已有检查覆盖审批、创建、文件及问答等路径，不依赖新增的首页导航检索协议。原自检与用例无需修改。

## 评审与验证
按 spec 和 design 复核权限分支、游标异常、取消与重试、旧浏览缓存和滚动。测试覆盖和未验证项见 [性能与回归](performance.md)。
