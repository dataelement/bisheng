> 历史评审快照：评审对象为 `f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761` 的 Discovery/方案输入。用户随后已明确采用普通埋点与现有 T+1 同步：B1 的落盘保证、S2 的强一致发布要求已取消；S1 保留为租户隔离改动并沿用既有访问权限。见 [当前方案](../../../docs/architecture/proposals/2026-12-01-client-usage-telemetry.md) 和 [Discovery 修订](./discovery.md)。下文保留原评审结论；方案锚点已改为评审时的固定提交，不表示当前修订仍有同样阻断，也不表示已经重新评审或实现。

REVISE — 本次 Discovery/方案输入的指标方向成立，但“已接受即已持久”的复用前提不成立；新数据集的旧查询入口及 ES 修正发布方式也需明确。此结论是评审建议，不是阶段审批。

| 维度 | 评分 | 理由 |
| --- | --- | --- |
| 1. 需求与质量属性 | 🟢 | 指标、排除项及兼容边界清楚，可对账、数据隔离和故障恢复得到充分重视。 |
| 2. 边界质量 | 🟡 | 计量、组织和企业插件的所有权清楚，但注册新 dataset 后的既有查询消费者尚未闭合。 |
| 3. 模式克制 | 🟢 | 复用现有计量及开源中间表链路有明确约束；独立服务、通用计算框架等额外结构受到限制。 |
| 4. 数据与状态建模 | 🔴 | 接受事实把内存事件提交当作可靠持久化依据，无法支撑已接受提交的崩溃后完整计数。 |
| 5. 变化容忍度 | 🟢 | 固定查询语义优先，通用看板计算分派和小时预计算均按实际需要引入。 |
| 6. 故障与规模现实性 | 🟡 | 缺口、迟到和重试处理较完整，但 ES 物理快照与业务修订发布仍被混为可替代方案。 |
| 7. 决策记录与可读性 | 🟢 | 公式、反例、复用限制及待确认项明确；缺少正式 spec/design 本身不构成本次发现。 |

### blocker

**B1｜维度 4、6：现有 inbox 日志不足以保证“接受后崩溃仍不丢轮数”。**

- **方案锚点：**[方案第 160 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L160) 将锁定版本描述为已经提供“持久 inbox 接受日志”，据此优先排除另一套 admission/WAL；[第 463 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L463) 又要求接受后崩溃不丢、不重。
- **核查事实：**[commands.ts 第 372 行](/private/tmp/bisheng-usage-harness-022rc5/dsh-api-session-controller/package/src/commands.ts:372) 在 `followup/steer` 后直接返回 `accepted:true`；[Session.append 第 812 行](/private/tmp/bisheng-usage-harness-022rc5/dsh-session/package/src/index.ts:812) 明确声明不等待 I/O，持久化插件异步缓冲。真正等待持久化的是另一个 [session/flush 边界，第 80 行](/private/tmp/bisheng-usage-harness-022rc5/dsh-session/package/src/index.ts:80)。已核对 V1.4.0 的 controller、persistence 和 agent-loop 补丁，未发现为 prompt ACK 增加该等待边界。
- **影响：**ACK 已返回而源日志及上报队列尚未持久时崩溃，恢复扫描无从补回；`hasPromptRequest()` 证明的是保留下来的日志能够去重，不能证明每个已 ACK 的提交都已保留。这会静默少算主动轮数。
- **方向：**先纠正“现成持久接受保证”的事实描述，再确定最小的生产端持久化边界。优先验证能否通过公开机制在接受 ACK 前确认日志；若不能，应明确登记上游契约改动，旁路企业插件订阅无法独自提供此保证。

### should-fix

**S1｜维度 2、4：注册新 dataset 会激活既有查询消费者，固定查询接口的授权不足以覆盖它们。**

- **方案锚点：**[第 326 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L326) 要求注册新 dataset，并让 Token、提交计数沿用标准聚合；[第 348 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L348) 将明确的数据范围授权放在新使用分析服务。
- **核查事实：**既有 [组件查询入口，第 111 行](/private/tmp/bisheng-alpha2-client-usage-telemetry-20261201/src/backend/bisheng/telemetry_search/api/endpoints/dashboard.py:111) 接受请求提供的组件配置；[DashboardService 第 439 行](/private/tmp/bisheng-alpha2-client-usage-telemetry-20261201/src/backend/bisheng/telemetry_search/domain/services/dashboard.py:439) 仅检查看板 `visible`，随后按 `dataset_code` 调用 `DataQueryService`，没有传入使用分析授权范围。
- **影响：**新事实一旦注册，旧入口便能读取它们。仅保护新接口仍可能让看板可见者借组件配置读取超出统计授权范围的数据；这也是方案自己指出“看板权限不等于数据权限”的具体落点。
- **方向：**把既有组件查询、枚举等消费者列为新 dataset 上线的必改项，统一经过服务端强制 scope；若本期只交付固定接口，则明确拒绝旧通用入口访问这些 dataset。无需为此建设通用授权框架。

**S2｜维度 4、6：PIT 不能替代历史重算结果的发布协议。**

- **方案锚点：**[第 321 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L321) 采用确定性 ID 批量覆盖写，[第 324 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L324) 要求重算历史桶，[第 422 行](https://github.com/dataelement/bisheng/blob/f8bb1d054cb85bbcefa98e8d0e43b2eaa6845761/docs/architecture/proposals/2026-12-01-client-usage-telemetry.md?plain=1#L422) 将 PIT 与已发布固定投影代并列为一致性方案。
- **核查事实：**[BaseMidTable.insert_records_sync，第 140 行](/private/tmp/bisheng-alpha2-client-usage-telemetry-20261201/src/backend/bisheng/telemetry/domain/mid_table/base.py:140) 只是生成 bulk index 操作，没有修订发布、旧结果撤销或防止旧任务覆盖新结果的机制。
- **影响：**PIT 可以固定查询打开时可见的文档，却可能正好固定在多个 bulk 或数据集更新到一半时。若区间重算还改变文档集合，确定性 ID 本身也不能撤销已失效结果；响应携带 `projection_version` 不会自动消除这些混合状态。
- **方向：**明确最小发布单位，以及替换旧结果和拒绝过期写入的规则。可选择方案已提到的固定投影代；初期也可继续使用同一 SQL 事务读路径，待 ES 修订完整发布后再开放读取。不要将 PIT 单独视为同等保证。

没有单列 nit。以上基于双仓基线、锁定依赖及相关补丁的只读静态核查，未执行功能或故障注入测试。

保留现有总体结构，优先修正接受持久化前提，并补齐数据集消费者与投影发布边界。
