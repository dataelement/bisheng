# F001 检索溯源任务

[规格](spec.md) · [设计](design.md) · [验收用例](test-cases.md)

| 步骤 | 状态 | 备注 |
| --- | --- | --- |
| spec.md | ✅ 已评审 | 用户确认 |
| design.md | ✅ 已评审 | 用户确认 |
| tasks.md | ✅ 已拆解 | 19 项 AC 均有测试映射 |
| 实现 | 定向验证完成 | 三个独立工作区，未合入或发布 |

## 自检影响

按 validate.py --affected 核对。KB-002 仍以只读方式检查工具权限，在两份清单同步新增代码定位与 E2E-095 的可选溯源验收步骤。KB-010 继续使用无协议头的检索。IAM-023、KB-009、KB-014、KB-015、KB-017、KB-018、WS-023 命中共享文件，原接口语义不变。无新表、配置、Worker、Platform 功能，不新增部署依赖。

## Wave 1　测试和合同（依赖无）

- [x] **T001** 后端 Domain / API 测试，src/backend/test/citation/test_work_citations.py。检索登记、隔离、详情、过期、版本、票据及失败路径。覆盖 AC: AC-01, AC-04, AC-05, AC-07, AC-08, AC-09, AC-10, AC-11, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19
- [x] **T002** Desktop 运行时测试，test/enterprise-work-citations*.test.mjs。工具结果、meta 回放、切换和旧端。覆盖 AC: AC-01, AC-05, AC-06, AC-13, AC-14, AC-16, AC-17, AC-18, AC-19
- [x] **T003** 底座与 Desktop UI 测试，test/ 下通用行内文本及企业引用测试。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-10, AC-11, AC-12, AC-13, AC-17
- [x] **T004** Client 和企业预览测试，src/frontend/client 及 test/enterprise-*。票据兑换、坐标和撤权。覆盖 AC: AC-02, AC-07, AC-08, AC-09, AC-15, AC-16

## Wave 2　按已定协议并行

- [x] **T005** 后端 Domain / API，依赖 T001。src/backend/bisheng/{citation,knowledge,dsh,tool}。接入直连和 MCP，按租户用户和范围隔离缓存，批查 resolve 与 work-preview 票据，验证无范围兼容。
- [x] **T006** Desktop 运行时，依赖 T002。企业插件 work-resources、work-capabilities、enterprise-client、index、desktop/work-* 和 enterprise-service。工具附加范围头及 ref，投影绑定日志和消息，提供本地来源操作。
- [x] **T007** 上游底座及企业界面，依赖 T003。公共 ui-chat、ui-primitives 的通用行内接口，企业 client.js 组装编号、面板、复制及浏览器交互，核对首段和末段分片。
- [x] **T008** Client 预览，依赖 T004。src/frontend/client 的 routes、api 及 FilePreview 复用；企业 desktop 的 preload、runtime、chat-view 打开固定预览页并销毁。点击第二个片段验证授权定位。

## Wave 3　集成

- [x] **T009** 测试，依赖 T005、T006、T007、T008。运行设计 §7 的后端、真实 Harness、边界和 UI 检查，核对两类检索和回放。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19

## 实际偏差记录

- T005 在 Work 服务生成分组 ID，网页端默认 ID 生成不变。编号器只增加可选身份参数，见设计 §4.1。
- T006 复用 SDK 已持久化的子调用展示元数据，未改根调用结果。T007 配对提供正文和复制插槽，见设计 §4.2、§4.3。
- T009 在隔离环境使用已重放的上游补丁联调。未改客户端公共补丁或 CI 基线。测试范围按用户要求收敛至相关变更。

## 定向验证

| 层次 | 已验证 | 边界 |
| --- | --- | --- |
| API 和检索 | 94 项通过，包括真实 MCP 传输、直连检索、同名工具隔离、编号分配、快照过期、撤权、版本、单次兑换和认证 | 来源、身份和存储按测试用例使用替身，未连接真实业务库或模型 |
| 企业插件 | 新增 5 个文件共 27 项及独立 Broker 用例 1 项通过。真实 Harness 执行、磁盘 JSONL 恢复、分支隔离及提示词选择状态均验证 | 模型和检索响应为夹具 |
| 插槽和界面 | 上游 13 项通过。独立 Web 以真实 React 和 MarkdownText 在 1280 和 390 像素宽度验证编号、复制、分组、聚焦、Enter、Esc | Chromium 采用模拟来源，未依赖生产账号 |
| 网页预览 | 5 组 62 项通过，含第二段 Markdown 定位、PDF 定位入参和版本降级。类型检查和 lint 通过 | Jest 临时屏蔽未编译的可选 canvas，未用真实 PDF 验证高亮 |
| 构建和检查 | 企业代码边界、架构守卫、清单校验通过。隔离环境已完成 Desktop 构建和 macOS arm64 Web 试打包 | 试打包早于最后的校验和 UI 调整，不作为发布包。全量回归按要求停止，未复验无关的登录和启动器用例 |

### 2026-12-29 评审修复复验

- 上游补丁在临时副本全新安装并重放，11 项通过。新增实体、转义、列表续行与引用块的流式、最终显示和复制检查。
- 企业插件定向测试 32 项通过。新增文件级撤权、在途响应失效、分支别名去重与独立授权、嵌套列表和预览重试检查。
- API、检索和认证定向测试 99 项通过，覆盖版本证据缺失、Hash 路由、跨范围去重、对象存在性和暂时失败。权限和存储使用测试替身。
- Web 预览 15 项通过。Jest 以可选 canvas 缺失方式运行，未验证真实 PDF 绘制。客户端严格类型检查、改动文件 ESLint、三语一致性检查通过。
- 两条预览接口的租户策略由后端实际路由生成。租户准入 78 项、API 客户端 133 项及类型检查通过。共享配置复验 265 项通过，既有 E2E-006 的工具页标识缺失，相关组件、清单和测试与目标分支一致。

## 交付依赖

1. 服务端和网页端随 `feat/3.2.0-alpha4-001-desktop-search-citations` 交付，无需迁移。
2. 上游 `dsh-desktop` 的 `feat/v017-inline-markdown` 提供 ui-chat 与 ui-primitives 两份 0.3.0-rc.4 补丁。[上游 PR #1054](https://github.com/dataelement/dsh-desktop/pull/1054) 提供通用扩展，当前本地 Desktop 的 node_modules 已重放该版本。
3. `bisheng-work` 以 `v1.8.0` 为目标，功能分支 `feat/v180-work-search-citations` 仅含企业插件和测试。正式交付前须先合入上游，再按仓库流程同步已评审基线。当前下游独立执行 npm ci 会还原旧插槽。
4. 尚待真实测试租户验证两端登录、模型出标、文件预览和撤权。详细操作见 [设计 §7](design.md#7-测试与可观测) 和 [QA 用例](test-cases.md)。本记录不代表已合并、部署或发布。
