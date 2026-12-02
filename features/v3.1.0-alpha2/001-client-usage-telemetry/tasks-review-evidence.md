# Tasks 评审记录

2026-12-02；根据当前alpha2契约、已确认spec S1/design D1，执行sdd-review tasks现行21项清单。初版52项，实施文件落点细化后59项，每项最多2个生产/测试文件，测试先于实现；未采用skill旧v2.5.0引用和模板旧DAO/测试根路径惯例。

| # | 检查 | 结果 |
| --- | --- | --- |
| 1 | 41条AC均有测试任务追溯 | PASS；测试任务明确列举，E2E再按API类别组合验证 |
| 2 | 测试任务有AC标注 | PASS；每个测试任务有覆盖AC |
| 3 | 后端Test-first | PASS；schema/scope/logger/旧查询/ingest/interval/mid/query/API/adapter均先写红测再实现 |
| 4 | 依赖存在且DAG无环 | PASS；59个ID唯一、依赖均存在且无环 |
| 5 | 原子化 | PASS；每项1～2文件，locale/注册/组合单独增量 |
| 6 | 自包含 | PASS；有文件、逻辑与验收、依赖、测试上下文 |
| 7 | 粒度/分区 | PASS；不跨两个SPA，client明确为另一仓企业模块 |
| 8 | 顺序有效 | PASS；shared接口先建立，API/任务/数据集后注册 |
| 9 | 无重复重写 | PASS；共用文件仅后续增量装配 |
| 10 | 设计范围完整 | PASS；三事件/三表、scope全入口、固定API、企业传输、目录/用量seam均有任务 |
| 11 | 接口清晰 | PASS；以D1 DTO/索引/API为契约，query_usage显式scope |
| 12 | 无额外工程 | PASS；无SQL统计账本/强一致发布/任务分类/整页UI |
| 13 | AC格式逐条 | PASS；无省略范围写法 |
| 14 | 测试任务纯净 | PASS；只测试，不混业务实现 |
| 15 | 无功能延期TODO | PASS；不把本期能力留为延期项 |
| 16 | 数据库回滚 | N/A；无SQL schema或历史回填；ES/开关回滚边界已说明 |
| 17 | 跨领域副作用 | PASS；计量只读，组织/用户所属application，shared logger/查询回归明确 |
| 18 | 前端分区 | PASS；只locale与企业插件，无platform/client页面混用 |
| 19 | Worker tenant | PASS；Beat枚举后逐tenant headers→execution_scope/strict，补跑不全局bypass |
| 20 | 基础设施优先 | PASS；errors/locale先行，DTO/schema先于业务；含行为校验先测 |
| 21 | 测试降级理由 | N/A；不预设降级；真实中间件/DM8/真机与本地验证区分报告 |

已按实际源码修正settings/identity能力响应、admin_scope管理路径与domain/init_dataset登记入口；这是文件落点细节，不推翻D1决策。QA八列表格已先于任务编写生成并保存检查，未用其作为自动测试/任务输入。没有新的人工确认要求，评审后直接推进。

实施收尾再次核对：T053～T059只细化原定领域接缝和回归文件；T030/T041/T048/T051各补第二个测试文件。59个ID唯一，依赖无环，双仓所有增量生产/测试文件均有归属；按依赖而非编号执行。受影响旧fixture回归属于适配mandatory scope，未改原业务断言。

## 复评修复任务增补检查（2026-12-02）

T060～T067对应用户已授权修复的2个P1/1个P2；测试先落盘复现，再修改配对实现。按上方21项清单复核新增任务，未发现新的架构/功能范围：67个唯一ID、DAG无环、依赖均已完成，每项最多两个生产/测试文件，新增8个相对基线文件和本轮触及的旧文件均有归属。新增来源契约由owning用户领域导出，普通T+1、无成员关系猜测、无新schema/投影/回填；登录与中间件修复仅可信tenant参数及精确路径。L1逐项结果见task-reviews，整体复评见code-review，原QA35条仍待执行；本次不增加用户确认停点。
