# 109 TXT 附件埋点修复与失败分类

2026-12-03（Asia/Taipei）。原报告的 **U07 纯 TXT、U09 文本加 TXT 均已修复，并在真实客户端连接 109 后复测通过**。服务端项目的独立采集开关已改为默认开启，显式 false 仍有效。修复没有增加审计关联、正文能力协商、投影、历史回填或新的采集字段。

## 代码与环境

| 项目 | 本轮基线与交付 |
| --- | --- |
| BiSheng 基线 | origin/feat/3.1.0-alpha2：04829b91542aa50b6380f79e320406bae0f72046 |
| BiSheng 修复分支 | codex/enable-client-usage-default-20261203 |
| 客户端基线 | origin/V1.4.0：4e2444db8cf1c60d41afdb5c05ee6ace5fa12bb1 |
| 客户端修复分支、提交 | codex/fix-client-usage-attachments-20261203；91f230cea5326b76e7aaf105de8d5ff9b04dbc9b |
| 客户端构建与运行 | npm ci、npm run build、npm run preview；真实 Electron；独立 Profile e2e-dsh109-usage-20261203 |
| 服务端实测 | http://192.168.106.109:13001；沿用原部署，只临时开启采集并重启 Backend；本次默认值代码修改尚未部署 |
| 租户模式 | multi_tenant.enabled=false 全程保留 |

两仓均使用最新远端基线创建独立工作区，原主工作区及其他未提交修改保留。本轮本地 Node 为 24.15.0、后端 Python 为 3.11；没有更新锁文件或增加依赖。

## 根因与修复

Desktop 的输入组件在取得本地路径且附件不是图片时，将文件构造成 reference chip，随后序列化为 `@path` 或 `@"path with spaces"`。图片及无本地路径桥的 Web 上传仍可表现为结构化 file/image 内容块。

原采集器只认 file/image，错误假设“接受点的附件一定仍为结构化内容”。因此同一 TXT 的路径被当作正文，has_attachment=false。旧用例仅构造结构化附件，漏掉了 Desktop 实际格式。这是**客户端采集代码 Bug**，不是 109 环境、审计开关、ES 或 T+1 的问题。

修复只改变企业插件 usage-harness.js 的采集字段提取：

- 按当前文件引用语法剔除 @文件引用，并标记 has_attachment=true；保留原 file/image 处理。
- 连接同一次输入的 text 块后识别，覆盖引用跨块及邮件跨块；规范会话引用、邮件和未使用 @文件语法的普通正文路径保留。
- 引用之外的空白、换行及标点保留；纯文件引用及空白得到 query_text=""。超预算时正文仍为 null，附件标记保留。
- 不修改发给模型的消息、不读取附件，不改变 submission_id、接受时点、可信身份、owner/generation、重试或队列规则。
- 复核补充顺序扫描，避免大量未闭合会话标记反复扫描尾部；支持会话标题中的嵌套括号、转义及引号。64 KiB 同步诊断从约 947ms 降到约 2.75ms，详见 scan-boundary.json；该测量不是 SLA。

混合场景保留的引用外尾空格不被反推为用户或编辑器所加；本轮没有通过 trim 改写剩余正文。

后端 ClientUsageTelemetryConf.enabled 从 False 改为 True。省略配置、空 mapping、仅指定 start_date 均默认开启；显式 enabled:false 保持关闭。仍通过原 usage_telemetry.version=1 声明能力，与审计设置独立。原 T+1 任务、租户过滤与“缺/null tenant 仅归租户 1”的读取规则保持原实现；不改写部署中已有显式 false。

## 真实客户端复测

使用上轮同一个合成 TXT，经过原生“添加文件”入口发送，直接读取服务端原始提交事件。未使用直接构造 HTTP 事件代替这两次 UI 操作。

| 场景 | submission_id | 服务端 query_text | has_attachment | 业务结果 |
| --- | --- | --- | --- | --- |
| U07 纯 TXT | e3a0a64d-1cbf-4c41-b029-5497f9ec0f1e | "" | true | 模型完成读取合成文件，12 秒完成 |
| U09 文本加 TXT | 2fc164b5-2b7f-4be8-b742-9eebe152b226 | 本次 U09 文本及一个保留的尾空格；无文件名、路径或 @文件引用 | true | 4 秒完成，回复 FINAL-MIXED-OK |

两条记录的 tenant_id=1、user_id=1；主会话均为 session-b57ccdd4-52aa-465f-b8bf-f1efca2f2c3d。两条实际字段逐项断言通过，原始查询仅导出指定会话、用户、时间范围及明确字段白名单。

证据：[原始提交](./evidence/dsh109-usage-txt-fix-20261203/raw-submissions.json)、[UI 观察](./evidence/dsh109-usage-txt-fix-20261203/ui-observations.json)。

今日两条实发消息尚未自然 T+1，本轮未提前声明它们已出现在次日明细接口。本轮没有新增历史合成事件或临时账号，也没有重跑历史生产任务；两轮共 4 条实际提交保留；本表及 raw-submissions.json 使用最终版本的 2 条，第一轮见 raw-submissions-pre-boundary.json。

## 失败分类

| 失败或限制 | 判断 | 依据与处置 |
| --- | --- | --- |
| 原 U07/U09 | **产品代码 Bug，已修复** | 同文件、同客户端输入入口复现；原实现的 8 项引用负例失败，修复后专项及真实 109 两场景通过 |
| 上轮采集开关默认关闭 | **原默认配置行为** | 是独立埋点开关，不依赖审计；本次按要求改项目默认值，保留显式关闭 |
| 原 U14：今日并发消息未自然 T+1 | **观察时间限制** | 原始区间已有验证，但同批次次日报表尚未自然产出；不能计为完整通过 |
| 原 U25/U26/U27/U33：租户、权限及兼容矩阵 | **环境与样本覆盖限制** | 109 多租户关闭，未建立完整真实租户和异常 tenant 样本矩阵；现有负例及旧数据读取不能替代剩余正例 |
| 原 U11/U13/U37：技术重试、人工等待及 Desktop 畸形批次 | **测试场景未完成** | 未制造或执行完整流程，不是已证实的代码 Bug；仍待补测，不能归为环境修复后自动通过 |
| 原 U15/U17/U18 | **自动化受阻，结论未定** | 当时未取得可确认的实际操作结果，不能说产品通过或产品有 Bug；本轮未扩展重测这些业务场景 |
| 本轮原生文件框输入延迟 | **自动化窗口焦点问题** | 重新绑定并 Raise 原生文件窗口后完成选择；没有为此修改产品 |
| 首次局部回归的 loopback EPERM、预准备阶段 DNS 拒绝 | **执行沙箱权限/网络限制** | 允许本机临时监听及网络准备后，原命令所需资源准备和 82 项专项通过 |
| 后端 shipped Compose YAML 测试 | **既有测试夹具 Bug** | 未修改 alpha2 上相同选择也失败；测试将 database_url、Milvus/ES 结构化环境项替成通用字符串，触发类型校验；本次不放宽产品配置校验或修改无关用例 |
| 全量客户端默认并发运行中的登录准备超时 | **本轮测试时序波动，无新增稳定回归** | 默认并发出现过 1/3 项变化的 5 秒准备等待超时；原 V1.4.0 整文件 43 项及当前单项通过，最终固定 4 worker 保留全部断言，完整结果 5286/11/0；未改登录代码或等待上限 |
| 全仓 boundary | **既有仓库门禁问题** | 当前与原 V1.4.0 都只报 .tmp-work/create_holiday_notice.py；本次三条路径经官方 checkPaths 无违规，未删除无关文件或改门禁 |
| Web 打包 ENOSPC | **本机磁盘空间不足，打包验收未完成** | copyfile 报 ENOSPC，检查时可用空间约 170 MiB；仅清理本轮失败暂存约 1.8 GiB，恢复约 2 GiB，未动其他工作区 |
| 一次 Office 预准备读取失败 | **本轮并行构建安排造成的生成目录竞争** | 开发启动与 pretest 同时重建资源；停止并行后原预览文件可正常解码，串行正式构建与完整测试准备通过，未改 Office 代码 |

原 38 条用例报告保留其原构建和结果，不直接改写历史快照。本轮只关闭 U07/U09 的失败；原 8 条部分通过与 3 条阻塞不被批量提升为已通过。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| 原实现红测 | 8 失败、54 通过，包含真实公开 Agent 的纯文件与混合输入失败 |
| 客户端埋点专项 | **82 通过，0 失败**；包含结构化附件、Desktop 路径/引号/Windows 字符串、跨块、邮件/会话引用、预算及真实 Harness/Web 传输 |
| 客户端完整最终复跑 | **5286 通过、11 跳过、0 失败**，515 个测试文件；npm test -- --maxWorkers=4 |
| typecheck | 通过；插件 JS 另由行为回归覆盖 |
| 正式 Desktop 构建 | 通过；未生成或验收正式安装包、Windows 真机 |
| Web 分发打包 | 未通过，环境 ENOSPC；不能声称 Web 打包已验证 |
| 后端相同选择的回归 | 当前 **102 通过、2 跳过、1 既有失败**；未修改基线 **97 通过、2 跳过、同一失败**，无新增失败 |
| 新增开关用例 | 5 项均通过：省略、空 mapping、显式 true、显式 false、仅 start_date；走实际 YAML loader |
| Ruff、arch-guard | 通过 |
| boundary | 全仓既有阻断；本次增量路径通过官方规则 |
| 109 真实客户端采集 | **U07/U09：2/2 通过**，字段已在 ES 原始记录核对 |
| QA 参考表 | 保留原 ID，补充实际 Desktop 输入和 TC-CSD-025；25 条、每条八列、结果仍为待 QA 执行 |

后端选择包含 YAML 加载、采集 API、事件 DTO、同步边界及两组客户端使用/正文 API E2E 测试；本地依赖隔离测试不冒充真实多租户部署验收。汇总与源码哈希见 [checks.json](./evidence/dsh109-usage-txt-fix-20261203/checks.json)。

主要运行日志在本机 /private/tmp：

- dsh109-usage-attachment-red-direct.log、dsh109-usage-attachment-final-green.log、dsh109-usage-attachment-final-full-bounded.log
- dsh109-usage-attachment-final-typecheck.log、dsh109-usage-attachment-final-build.log、dsh109-usage-attachment-webpack.log
- dsh109-usage-default-regression.log、dsh109-usage-default-regression-baseline.log
- dsh109-usage-service-current-case.log、dsh109-usage-service-baseline.log

## 差异审查

按项目热修复流程及 sdd-code-review 七维清单复核两仓最终差异：

| 维度 | 结论 |
| --- | --- |
| 边界 | 纯附件为空、超限为 null、未知内容不冒称完整；引用外空白与跨 text 块有回归 |
| 权限与租户 | 接受资格和 principal 注入未改；不增加可上报身份字段；旧数据租户 1 规则未变 |
| 并发 | 没有新增共享状态；原 connection/generation、ID 去重和异步根解析边界保留 |
| 信息泄漏 | 原始记录无自动附件路径；模型消息保留原输入，跨度/诊断不新增正文 |
| 测试 | 专项、真实客户端和全量客户端通过；后端基线夹具失败与 Web 资源限制单列 |
| 风格与边界 | 企业包内修复，无 SDK/底座/锁文件修改；Python Ruff 与增量边界通过 |
| 文档 | F001 默认值、F002 输入事实/提取规则、QA 用例和两仓交付说明同步 |

结论：**修复专项通过，差异未发现新增阻断问题**。全仓既有门禁及 Web 打包验收仍有限制；不能把本地修复提交等同于全部 CI 通过、推送、合入或部署。

## 环境恢复

见 [恢复记录](./evidence/dsh109-usage-txt-fix-20261203/restoration.json)：

- 109 配置原位恢复，哈希回到 bc666d1e54536f3da8755796e22ec3ead47ee6c8ef1e1c377a4f259831332c8e，bind mount inode 保持。
- Backend 再次重启并 healthy，内部健康检查 HTTP 200；DSH enabled=true，usage_telemetry 声明撤下。当前旧部署的采集开关重新为 false，多租户仍 false。
- Worker 未因本次仅采集复测而重启，保持 running；未更改审计配置或生产代码。
- 本地预览进程已停止，43162/43163 无监听。两轮共 4 条真实测试提交留存；未使用或保存新的测试 API Cookie。
- 默认开启的项目代码修改仍在独立分支，尚未部署到 109。
