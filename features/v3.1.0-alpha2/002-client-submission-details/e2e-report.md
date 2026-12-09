# F002 E2E 覆盖报告

日期：2026-12-03。依据 spec S2 与已确认 design D1 生成，未以 QA 参考用例生成自动测试。

## 已执行的链路

客户端企业插件的真实公开 Agent/Web apply 测试产生合成事件；不修改 wire DTO，送入实际 FastAPI 接收路由，经 BaseTelemetryService、真实同步/异步 Elasticsearch SDK、原 T+1 日期替换、明细仓储/服务及实际查询路由，核对同一 submission_id、正文、附件和接受时间。SDK 的传输节点终止于本套件专用内存实现；Redis 和身份解析为明确的外部边界，模型来源表用本套件临时 SQLite。没有连接部署环境。

新 F002 API 贯通 5 项、原 F001 API 贯通 16 项，共 **21 项通过**；两项 public-owner 测试均消费本轮新客户端产生的样本，未跳过。客户端采集、队列、Desktop bearer transport **67 项通过**。

| AC | 自动覆盖位置与行为 | 结果 |
| --- | --- | --- |
| AC-01、AC-02、AC-03 | 新 E2E body/replay；原 F001 failed/cancelled/multiple spans；实际公开 Agent 样本 | 通过 |
| AC-04 | 客户端 harness retry/内部输入/子 Agent/空继续行为；原 owner 保护 | 通过（客户端行为） |
| AC-05、AC-06、AC-07 | 新 E2E text/file/mixed；harness 实际 text/file/image 内容块 | 通过 |
| AC-08 | harness UTF-8、非法 Unicode、控制字符 JSON 及超长正文 null；DTO 和响应预算 | 通过（组件/API） |
| AC-09、AC-10 | 新 E2E 毫秒/时区/会话；服务测试未知 root；原跨日半开范围 | 通过 |
| AC-11、AC-12、AC-13、AC-14 | 真实路由两租户/两用户同 ID；伪造身份、跨租户游标、普通成员及受限凭证拒绝 | 通过（外部身份为 fixture） |
| AC-15 | 新 E2E 缺目录历史成员 99；服务保留已存组织口径 | 通过 |
| AC-16、AC-17 | 首次同步前不可读 raw；原 T+1 后取得明细及同步说明 | 通过 |
| AC-18、AC-19、AC-20 | 同毫秒 7 条跨页、重复读取、身份/筛选/limit 变化拒绝；服务过期游标；迟到后日期首屏重读 | 通过 |
| AC-21 | 非法输入静态错误；源仓储 timeout/shard/short page；服务预算和失败；原 E2E 不完整 ES | 通过 |
| AC-22、AC-25 | 新明细和旧指标均保留缺/null tenant 仅归 1；显式其他/0 不回退，无回填 | 通过 |
| AC-23、AC-24 | 正文空串/null 及严格必带字段；客户端样本直接通过新版两端 DTO | 通过 |
| AC-26 | 原 F001 全链路指标不变；聚合请求排除正文；旧组件/枚举回归 | 通过 |
| AC-27 | 客户端 Web apply + Desktop loopback broker、原 bearer、generation/epoch 及注销迟到隔离 | 通过（行为/transport） |
| AC-28 | E2E 非法输入不回显；原聚合不带正文；SDK 模型输出/文件名/凭证不进入事件 | 通过 |

命令、完整数量及日志在 [validation.md](./validation.md)。新测试文件为 `test/e2e/test_e2e_client_submission_details.py`；原文件仅将未发版事件合成样本升级为新版要求，不改 F001 指标预期。共享 fixture 在 setup/teardown 只清理自己创建的内存命名空间及临时 SQLite，无外部删除。

## 适配模板与实际边界

本功能不是 CRUD；写入 queued 后用授权 POST 明细查询和实际存储请求验证结果，没有另造 GET 端点。错误沿用 DshRoute 的 HTTP 状态和机器码，成功校验 UnifiedResponseModel。身份替身由原共享 helper 提供，不声称 fixture cookie 是 JWT，不声称验证了真实登录/FGA、Redis、ES 节点执行或 Celery 调度。

开发 API 链路结论 **PASS**；部署环境及真实客户端人工验收状态 **PARTIAL**。后者见 [e2e-checklist.md](./e2e-checklist.md)，不能用本报告将 QA 的 24 条结果改为已执行。
