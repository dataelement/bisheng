# 方案 B 一期研发交接：研发完成，待独立验收

对应 [需求 v0.4](requirements.md)、[已确认的 B 设计 v0.1](design-b.md)、[开发用例](test-cases-b.md)。基线 `63e3814370`，交付为未提交的当前工作区；22 个 `src/` 改动文件（含测试、语言资源和测试发现配置）的内容清单指纹 `6f941f87cd5a4b39af8ec6e205cbef6e8a57aeb0a0037c5991ca18ad94b382ea`。算法：按相对路径排序串联各 UTF-8 路径＋NUL＋文件 SHA-256 原始 32 字节，再做 SHA-256。未推送或部署。

## 交付行为

- 只在知识空间的指定词条启用本地中文边界／独立英文代号检查；默认及历史异常规则走严格计数。规则不增加词表条目。租户设置、其他提示语与扩展字段保持兼容；无 DB 迁移，无新端点。
- 预检、名称、常规及共享文件解析、从原件重建、标签复查接入。jieba 独立实例冷启动同步、原文坐标稀疏映射；不修改全局词典。
- 管理台原策略编辑器支持两种非默认方式；冲突拒绝保存，历史冲突不能因一次保存意外放宽。正文违规仍是状态 7 与原 remark。门户预检遇业务错误/无效结果不会解释为无命中。未做字段值校验、允许名单、大模型或新审批状态。

## VI-B-01 开发验证记录

| 范围 | 当前工作区结果 | 能证明什么／不能证明什么 |
|---|---|---|
| 后端聚焦 pytest | **37 passed，1 deselected**。运行 `python -m pytest -q test/sensitive_word/test_word_boundaries.py test/knowledge/test_space_word_boundary_integration.py test/test_sensitive_word_policy_service.py test/workstation/test_platform_operator_tag_and_sensitive.py -k 'not flow_mysql'`，在 `src/backend/`、`PYTHONPATH=.`、现有 Python 3.10 依赖环境下。| 实际 AC／jieba、并发初建、0/1/1、D1、Unicode、先过滤再限种数、旧模式、租户与权限、进程内 HTTP、临时 SQLite 及 TXT/CSV 解析路径；外部存储和索引写入由替身观察，不证明实际生产运行。一次较宽的测试误包含真实 MySQL fixture，在连接建立前因配置解密报错；未修改配置或重试真实数据库，不计通过。 |
| 管理台 Vitest | **8 passed**：`vitest run --environment node test/knowledgeSpaceSensitivePolicy.test.ts` | 配置往返、原字段保留、历史冲突、序列化后特殊词条仍在实际 Axios adapter 的请求体；未使用浏览器。受影响 TS 目标诊断及中英日文案检查通过。 |
| 门户 Jest 聚焦 | **11 passed**，两份测试文件按 `checkSensitiveWordsApi\|a content check request failure\|an unreadable local file` 过滤 | 检查失败与无命中分离、真实违规按文件跳过、错误时无成功提示或上传副作用；不是门户 UI 验收。 |
| 较宽回归 | 门户上述两文件全跑 **72 passed、4 failed**；同一基线副本原文件 **61 passed、同 4 failed**（重命名、删除、批量下载的业务错误旧断言，音视频选件）。后端相邻旧回归 55 项中 50 通过、5 失败；基线同样复现（4 项 worker 子模块被公共 mock 遮蔽，1 项回收站 fixture 缺 document_id）。 | 不能称整仓全绿。未为消除无关失败扩大改动。 |
| 静态与评审 | `git diff --check` 和最终改动的仓库架构守卫通过。两个新增 Python 测试文件 Ruff 检查通过；核心旧文件仍有基线类型标注／标点等告警。 | 独立上下文阅读实际 diff、检查契约与回归；初审修复后独立复核在本范围无剩余阻塞，不是外部 QA 已签字。 |

## 复核与实际偏差

- 修复并复核：分词器并发首次初始化；长文本小写展开稀疏坐标（50 万字符含 1 个展开，无命中，隔离 tracemalloc 实测计数路径新增峰值 3,400 字节，输入/归一化文本不计）；严格模式直接计数；特殊词条经 Axios 序列化不丢失及历史冲突回存不放宽。复核方对稀疏映射与 ASCII 边界做 4,096 组独立原文坐标对照。
- REQ-05 要求检查故障不能当作通过。为此在设计之外局部修正两个门户文件及其现有测试：`src/frontend/client/src/api/knowledge.ts` 对未成功或形状错误的预检响应抛错；`src/frontend/client/src/pages/knowledge/portal/hooks/usePortalUploadDialog.ts` 区分本地读文件失败与后端错误。后端同步预检由 FastAPI 线程池执行；集成测试核实异常及租户上下文。未改全局拦截器。管理台请求文件另有必要的类型和序列化处理；测试发现配置让项目 `test/` 可被 Vitest 找到。
- 直接在用户现有分支 `feat/2.5.0-sg` 的工作区开发，未新建正式发行版特性分支（发布版本未定），未提交、未部署。若需发行登记，由维护者安排。

## 独立验收待办／回退

QA 在获准环境验证门户 UI 首次配置／删除匹配方式、不同权限与租户、预检失败及可重试反馈、真实 MySQL/DM8 与普通/共享索引可见性、版本重建、既有提示和错误展示。测试用户只用合成或经授权文本。16 核/32 GB、500 份上传/分钟仅是风险评估条件；本次没有测得这种负载下的生产容量，需按需求并列观测等待、吞吐、误拦与硬规则误放。

需要回退时先将词条匹配方式恢复为严格；若撤回代码，整体撤回本次后端、平台及门户差异，不清除租户其他 extra_config。回退不自动撤销已入库文件；有误放迹象须按权限核查、定向重审或下架。未自动启动独立验收流程。
