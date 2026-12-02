# E2E覆盖报告：客户端使用分析

日期：2026-12-02。**API隔离链路PASS，真实环境整体PARTIAL**；本表为开发证据，不是QA/上线签收。实际环境、命令与失败限制见[validation](./validation.md)，页面/真机步骤见[e2e-checklist](./e2e-checklist.md)。

API链路使用真实HTTP、DTO、logger、ES SDK、DshModelCall SQL导出和指标服务，身份/目录/Redis/ES服务transport为隔离边界替身；源SQL是独立SQLite，不替代MySQL/DM8/Celery实测。10个方法、写缓存参数化2例及ES错误路径参数化6例，artifact模式16通过。默认无跨仓artifact时该方法显式skip。未改技能或业务路由来强行套旧GET/错误响应模板。

方法代号均在[test_e2e_client_usage.py](../../../src/backend/test/e2e/test_e2e_client_usage.py)：

| 代号 | 方法 |
| --- | --- |
| E1 | test_concurrent_roots_failed_tokens_and_replay |
| E2 | test_cache_write_unknown_and_contradiction |
| E3 | test_hour_groups_department_intersection_and_global_paging |
| E4 | test_legacy_missing_null_and_explicit_tenants |
| E5 | test_permission_and_metadata_only_contract_are_paired |
| E6 | test_unknown_usage_gap_and_unsynced_period_are_not_zero |
| E7 | test_cross_day_waits_and_half_open_ranges |
| E8 | test_external_failures_keep_queued_semantics_and_replay |
| E9 | test_public_client_owner_artifact |

专项源文件：后端test/telemetry、test/telemetry_search、test/dsh/test_usage_*和公共logger/安全回归；客户端test/enterprise-usage-harness.test.mjs、enterprise-usage-telemetry.test.mjs、enterprise-usage-transport.test.ts。内部状态不冒充页面E2E；无新增完整Demo UI。

| AC | 行为 | 分类 | 开发结果 / 方法证据 | 真实环境 |
| --- | --- | --- | --- | --- |
| AC-01 | 截止日/未同步 | API/数据行为 | 通过：E1/E6；query同步截止专项 | 真实中间件待验收 |
| AC-02 | 历史重跑去重 | API/数据行为 | 通过：E1/E8；mid重跑/旧key删除 | 真实中间件待验收 |
| AC-03 | 失败不阻塞业务 | API/数据行为 | 通过：E8；logger失败专项 | 真实中间件待验收 |
| AC-04 | 双运行/旧端支持 | API/数据行为 | 通过：E9 + 客户端真apply/双传输 | 待按手动清单 |
| AC-05 | 可信新增归属 | API/数据行为 | 通过：E4/E5；HTTP ingest及新旧登录实际logger、外围Cookie/凭证专项 | 待按手动清单 |
| AC-06 | missing/null固定归1 | API/数据行为 | 通过：E4；tenant scope矩阵 | 真实中间件待验收 |
| AC-07 | 显式租户优先/0非法 | API/数据行为 | 通过：E4；显式0/6矩阵；旧用户表ID冲突保留/备用ID/未刷新拒绝专项 | 真实中间件待验收 |
| AC-08 | 子租户隔离 | API/数据行为 | 通过：E4/E5；DSL root AND | 待按手动清单 |
| AC-09 | 全部读取入口 | API/数据行为 | 通过：E4 + tenant_scope_queries/usage_component_adapter专项 | 待按手动清单 |
| AC-10 | 历史用户不经active白名单 | API/数据行为 | 通过：E4；history/枚举专项 | 待按手动清单 |
| AC-11 | 现有读取资格 | API/数据行为 | 通过：E5；旧board资格/HTTP普通及F066专项 | 待按手动清单 |
| AC-12 | 实际Token不重计 | API/数据行为 | 通过：E1/E2；metric oracle | 真实中间件待验收 |
| AC-13 | 失败/取消用量 | API/数据行为 | 通过：E1；failed/cancelled metric专项 | 真实中间件待验收 |
| AC-14 | 未知用量与小计 | API/数据行为 | 通过：E6；known subtotal/all unknown | 真实中间件待验收 |
| AC-15 | 三分及W不重复 | API/数据行为 | 通过：E1；1200及400/600/200 | 真实中间件待验收 |
| AC-16 | R未知 | API/数据行为 | 通过：E6；cache_read unknown | 真实中间件待验收 |
| AC-17 | W未知/缓存矛盾 | API/数据行为 | 通过：E2（参数化）；cache contradiction专项 | 真实中间件待验收 |
| AC-18 | 模型构成/未知名称 | API/数据行为 | 通过：E1；model name fallback专项 | 真实中间件待验收 |
| AC-19 | 模型筛选只影响Token | API/数据行为 | 通过：E5 + query model_filter专项 | 真实中间件待验收 |
| AC-20 | 接受即原始轮数 | API/数据行为 | 通过：E1/E8/E9；客户端accepted Hook | 待按手动清单 |
| AC-21 | 重复/子执行去重 | API/数据行为 | 通过：E1/E9；客户端去重/继承/子委派 | 待按手动清单 |
| AC-22 | 取消保留/未接受不计 | API/数据行为 | 通过：E6已接受取消fixture；客户端无live insert不产轮 | 待按手动清单 |
| AC-23 | 无新输入/内部消息抑制 | 客户端内部/公开Hook | 通过：客户端Hook专项：fresh/internal/retry/subagent replay抑制 | 待按手动清单 |
| AC-24 | 根内主子合并 | API/数据行为 | 通过：E1/E9；interval根内oracle | 待按手动清单 |
| AC-25 | 同成员跨根去重 | API/数据行为 | 通过：E1；root/user两层oracle | 待按手动清单 |
| AC-26 | 正向执行与等待扣除 | API/数据行为 | 通过：E7；客户端等待/并行工具/abort | 待按手动清单 |
| AC-27 | 跨日/小时交集 | API/数据行为 | 通过：E3/E7；overlap及跨日oracle | 待按手动清单 |
| AC-28 | 缺边界/根不补now | API/数据行为 | 通过：E6；gap/无根/无结束及非法边界专项 | 待按手动清单 |
| AC-29 | Shanghai半开归属 | API/数据行为 | 通过：E3/E7；终点新事实/上海小时 | 待按手动清单 |
| AC-30 | DIRECT/SUBTREE与交集 | API/数据行为 | 通过：E3；部门重叠/成员交集 | 待按手动清单 |
| AC-31 | 零行/历史未归属 | API/数据行为 | 通过：E3/E4；零成员/历史目录专项 | 待按手动清单 |
| AC-32 | 人均同一当前全员分母 | API/数据行为 | 通过：E3；固定当前目录分母专项 | 待按手动清单 |
| AC-33 | 全范围排序分页 | API/数据行为 | 通过：E3；global sort/page oracle | 待按手动清单 |
| AC-34 | 热力范围合计/peak | API/数据行为 | 通过：E3；全域peak/24h专项 | 待按手动清单 |
| AC-35 | 概览/分桶同口径 | API/数据行为 | 通过：E1/E3/E7；bucket oracle | 待按手动清单 |
| AC-36 | 等长前期/零与未知 | API/数据行为 | 通过：E6；previous unknown/zero专项 | 待按手动清单 |
| AC-37 | 独立panel | API/数据行为 | 通过：E3；independent_panel专项 | 待按手动清单 |
| AC-38 | 非法组合/资源预算 | API/数据行为 | 通过：E5/E6；DTO/预算/依赖错误专项 | 真实中间件待验收 |
| AC-39 | 旧计数含义 | 兼容专项 | 通过：旧DSH contract/repository/dispatch、旧模型聚合与dataset绑定、旧全局User创建任务、新旧登录及外围认证回归 | 待按手动清单 |
| AC-40 | 不改变计费/内置生产 | API/数据行为 | 通过：E1/E8；只读DSH导出/worker职责检查 | 待按手动清单 |
| AC-41 | 仅必要元数据 | API/数据行为 | 通过：E1/E5/E9；客户端严格DTO/隐私专项 | 待按手动清单 |

本期AC均有开发专项/隔离链路追溯；本轮没有把旧组件枚举入口、真实来源抑制或旧用量回归冒称由一个E2E文件全包。自动评审修复后最终后端选择602通过/27跳过；客户端57项埋点专项通过，最新全套5260通过/11跳过/1原生拖拽时序失败，未改动输入基线/当前串行各2通过，最新公开样本另跑API/SDK隔离E2E16项通过。真实环境E2E与QA44条仍待执行。新增实际router组件/枚举范围6项、模型搜索契约2项，客户端内部续跑8拒绝/8允许配对，自动复审quota限制另记PR。

复评补充链路见test/user/test_global_user_telemetry.py、test/user/test_login_telemetry_scope.py、test/telemetry/test_legacy_user_sync.py及test/dsh/test_usage_telemetry.py。SQL拥有层无UserTenant参与，旧全局User统计明确归Root；显式6/0旧记录不重归属。单独platform_auth 147通过后，与上述选择合跑仍通过；不能把隔离链路写成真实ES/Celery或旧看板页面已验收。

新增E10：test_incomplete_es_read_preserves_facts_and_rejects_success，raw/partition/query×timeout/failed shards共6项，实际SDK/HTTP注入；AC-02/03/08/38/40。补raw/partition/query分页矩阵24项，旧事实保留、任务failed、API503与补跑恢复通过。
