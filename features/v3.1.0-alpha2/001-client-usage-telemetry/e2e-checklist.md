# E2E手动验收清单：客户端使用分析

状态：**待测试环境执行**；本地API隔离链路结果见[validation](./validation.md)。本特性不新增整套Demo页面；这里只验证企业端实际行为、已有管理/看板入口和四指标展示接入。

前置条件：独立测试部署，安装双仓feature构建；配置statistics/business ES、Redis、MySQL或DM8及Celery/Beat，开启client_usage_telemetry.enabled并设实际start_date。准备租户1/6、超管/租管、普通成员、已有board visible成员和无visible成员，以及F066窄scope身份。使用临时Desktop/Headless profile与合成e2e-client-usage前缀资源；不得用生产对话或凭证造数。记录环境URL、双仓SHA、客户端版本、数据库类型和同步日期；结果另填QA主表。

## 企业Desktop与Headless（AC-04、20～28、41）

- [ ] 两种运行形态分别登录测试账号，确认/dsh/config能力为usage_telemetry version1；缺能力时采集关闭，旧模型调用仍工作。
- [ ] 选择第三方合成/测试模型发送一条新输入，确认Host接受；同步该日，主动轮数为1。仅点击但未到达Host的输入不计数。
- [ ] 已接受后排队取消，轮数仍为1；多次模型调用、内部标题/压缩、子Agent委派、空继续和纯工具问答不新增；人工子会话新RPC可新增。
- [ ] 同成员两个主对话同时执行10分钟：绝对1200秒、相对600秒；主子重叠不叠加。不得将登录session当业务根。
- [ ] 触发审批/用户问答/重试退避并恢复，排除等待；并行工具另一分路仍计有效时间，交互结果与模型回答不受统计影响。
- [ ] 跨Shanghai午夜运行，分日/小时与总量对回；挂起、逆时钟、缺根或缺边界显示partial/原因，不把尾段补到现在。
- [ ] 有pending和running turn时换账号/服务器、注销、重载；旧事件不由新凭证代发，无重复订阅。共享Host的foreign输入不归Host，混合turn提示缺口。
- [ ] 检查网络payload与日志，只有ID、版本、状态、时间等元数据，无正文、附件内容、工具参数、问题/答案和凭证。Windows实际发送/取消/退出另跑一遍。

## 既有管理与看板（AC-05～11、19、29～39）

- [ ] 管理员切租户1/6后查询固定API及旧组件/枚举：root见1/missing/null，子租户只见显式6，0不默认；历史离职/禁用/迁租成员未标tenant数据仍留root。
- [ ] 普通成员调用管理查询拒绝；无visible成员不能读board。原visible成员可读授权board；F066窄scope身份即使有管理员角色也拒绝导出。
- [ ] 既有数据集编辑器可选择三张新数据集。两时长虚拟提示下实际调用专用union；旧单虚拟指标限制、老调用次数含义保持，不将旧次数改名轮数。
- [ ] 选父/子部门与DIRECT/SUBTREE、多任职和成员交集，重叠行有说明，范围总量独立去重；补零/历史未归属行、当前全员人均与零分母符合口径。
- [ ] 逐四指标全局升降序分页，翻页不改total/列合计/peak，null置后；按成员/部门×日/24h查看相对时长并换算分钟，未知格不显示精确0。
- [ ] 概览、热力、对比使用不同日期/组织，互不污染；等长前期、零值、未知、before_support/not_synced、cache矛盾分别显示。
- [ ] I1000/R600/W100/O200展示总量1200、三分400/600/200、写100独立，不重复加总；模型过滤只影响Token。

## 真实生产链路与回归（AC-01～03、12～18、35、40）

- [ ] 在测试Celery逐tenant执行三个sync任务并确认header恢复；各表同日跑两次，旧key清理/迟到跨日结果正确，bulk失败明确后补跑成功，不重新发模型或扣费。
- [ ] 分别验证真实statistics/business ES不同地址与ObjectApiResponse、existing index additive mapping；危险unindexed tenant schema应拒绝，不能误读为missing历史。
- [ ] MySQL与DM8同一合成数据分别运行，确认started_at UTC/keyset分页、失败/取消/未知调用与目录挂载子树。
- [ ] 核对三个真实任务结果、Redis摘要、数据截止日；摘要过期/索引丢失不可伪造0。超预算与依赖失败返回明确错误。
- [ ] 原模型用量、配额/结算、已有看板页面正常；记录全局User旧增量source_tenant_unknown限制，不将其当新人数指标。
- [ ] 真实Electron原生截图回归及完整安装包通过后补充证据；本轮本机UnknownVizError不得标为通过。
- [ ] 只清理本次专用前缀资源，保留非测试业务数据与问题证据；不删除共享索引、不做历史回填。
