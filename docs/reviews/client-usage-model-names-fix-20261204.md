# 使用分析模型名称修复与验证

2026-12-04，Asia/Taipei。用户确认分析功能尚未上线，按已确认方案修复：沿用模型调用埋点中的调用时名称，在原 T+1 阶段生产到新增分析中间表；不做旧分析数据兼容、历史迁移或按当前模型目录补名。

## 交付范围

- 基线：`origin/feat/3.1.0-alpha2=9152bf82ef615166859d9cbd2a0164ce077f5301`，本轮 fetch 核对后创建独立分支 `codex/fix-usage-model-names-20261204`。
- 工作区：`/private/tmp/bisheng-usage-model-names-20261204`；保留主工作区未提交内容。
- 本次只修改毕昇后端、相关测试及 F001 文档，客户端不需要修改。
- 不改 `dsh_model_call` 表结构、计费事件/价格/配额规则、客户端用户提交 DTO、旧成本性能中间表生成逻辑或租户归属规则。

## 实现

1. 既有 `model_invoke` 增加可选 `request_id`，原始字段 `model_invoke_request_id` 显式使用 keyword。模型名称继续使用既有调用时采集值，父 trace 保留原含义。
2. 平台 Chat 同步/异步及流式装饰器在每次调用的局部 capture 对象中传递真实计量请求 ID。该私有参数在执行模型前移除，不传给供应商，不存共享模型实例状态；不改变额度检查和结算顺序。Desktop Chat 沿已有服务端请求 trace 填写同一请求 ID。
3. Native Responses 绕过通用模型装饰器，因此在取得实际模型并通过原准入后保存局部名称等元数据，结束、失败、取消时只产生一次同类模型埋点。与审计独立；可选元数据不可用不阻断调用。原生未观测的 TTFT 为 null（字段允许空），原成本/性能表复制 null，ES AVG 忽略它，避免用伪造的 0 拉低旧性能指标；既有已观测整数值不变。
4. 原模型中间表同步每 500 笔 SQL 计量事实批量读取 statistics ES，只选择租户/用户、请求、模型 ID、名称字段。使用可信 tenant 及 request_id 查询，并按 request/user/model 匹配，不按当前模型表、相邻时间或同模型 ID 猜名称。无接收日截断，因此跨日或晚到的名称可在原日期重读时取得。
5. 同次调用重复同名可合并，多名冲突或缺失保持 `unknown_model:<id>`，已知 Token 和未知用量状态仍由原 SQL 计量事实决定。没有原始索引时仅缺名，不抹掉可靠用量；超时、失败分片、异常分页显式使同步失败，不误报成功空日。
6. 同模型分组有真实名称时优先展示真实名称，避免第一笔缺名记录遮住其余已知名称；全部缺失时继续显示占位名。查询仍只读取中间表。

普通 Chat 不新增第二份模型调用事件；Native Responses 从原来绕过采集变为有同类事件，旧成本/性能看板的数据覆盖会包含这些原生调用，指标含义不变。没有修改商业统计仓库。

## 验证

Python 3.11，复用既有 backend venv，未修改依赖/锁文件。

| 检查 | 结果 |
| --- | --- |
| 修复前新增名称读取/生产红测 | 8 项失败，确认旧实现不读取原始调用名称且会接受不可信的行内名称 |
| 最终受影响选集 | 457 通过、10 跳过、0 失败 |
| 本地 API E2E | 包含在上述选集；实际 DTO/前缀序列化、ES SDK 隔离传输、SQLite 计量事实、T+1、HTTP 使用分析查询和跨租户拒绝 |
| 采集并发 | 同一模型实例 8 路异步及流式调用，分别关联自己的计量 ID，保留父 trace；同步及同步流式也覆盖 |
| Native Responses | 真实 SDK HTTP 构造及流式矩阵；调用中模型名称改变后仍上报起始名称，成功/失败/未知用量及只上报一次均验证 |
| 日重读与计费 | 新中间表 ID 和 Token 幂等，原计量记录及 billed_tokens 不变；已知失败和未解析用量保持原值 |
| Ruff | 通过 |
| 架构守卫 | 无 VIOLATION；test_native_responses.py 的测试 SDK 虚构密钥触发既有 RULE-7 WARNING，对照基线相同 |
| QA 参考 | 50 条、八列、ID 唯一，结果均保持待执行；新增 TC-CU-046～050 |

最终选集命令：

```bash
python -m pytest test/telemetry test/telemetry_search \
  test/e2e/test_e2e_client_usage.py test/e2e/test_e2e_client_submission_details.py \
  test/llm/test_model_call_telemetry.py test/dsh/test_chat_credits.py \
  test/dsh/test_native_responses.py test/dsh/test_native_responses_middleware.py \
  test/dsh/test_model_service.py test/dsh/test_usage_repository.py test/dsh/test_usage_contract.py \
  test/common/test_telemetry_event_data_keys.py test/common/test_telemetry_thread_context.py \
  test/common/test_telemetry_user_context_cache.py -q
```

扩展对照：`test/dsh test/llm test/telemetry test/telemetry_search` 加上述 telemetry common/API E2E，初次收集在修复树和原基线均因缺少 fakeredis 阻断 `test_mobile_access.py`。仅从两边同样排除该模块后继续比较；没有放宽断言或改动无关用例。最终修复树 3244 通过、296 跳过、256 失败、109 error；原始基线 3221 通过、296 跳过、256 失败、109 error。358 个唯一失败/error节点集合完全一致，无新增失败节点，新增 23 项通过。随后 Native 埋点时间取值及未观测 TTFT 为空的小范围修正已由最终 457 项受影响选集复验。

主要日志：`/private/tmp/usage-model-names-validation-final.log`、`/private/tmp/usage-model-names-broad-final.log`、`/private/tmp/usage-model-names-broad-baseline-final.log`。

## 七维差异复核

| 维度 | 结论 |
| --- | --- |
| 边界 | 缺失/空名称、重复/冲突、500 条批次、分页、跨日、源索引尚无数据均有覆盖；缺名不改变 Token |
| 权限与租户 | 使用原 TelemetryReadScope；完整身份二次校验；保留缺/null tenant 仅归租户 1 的契约，无当前模型业务表访问 |
| 并发 | 调用 ID 使用局部对象；8 路共享模型实例不串 ID；Native 单次记录；中间表保持原稳定键与普通日重读 |
| 信息泄漏 | 源字段白名单不读消息正文/供应商配置；私有采集参数不上游；不新增用户提交字段或凭证 |
| 测试 | 457 项受影响测试及隔离 HTTP E2E 通过，真实部署/浏览器/DM8 验收未冒充已执行 |
| 风格与架构 | common 不新增 domain 依赖；无 ORM 跨层查询、新 SQL 列/迁移或依赖；Ruff 与架构检查通过 |
| 文档 | F001 设计决策、内部契约、已知坑、任务与 QA 清单同步；原 spec AC 不变 |

差异审查结论：PASS。扩大回归的既有阻断单列，不把本地验证等同于完整 CI 或部署验收。本轮不修改 109 环境，也不重写其历史测试数据。
