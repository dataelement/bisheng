# 109 批量与页面继续验收

本轮按用户指示停止真实模型批量重试，改用独立假模型验证批量功能。后端仍为 `727bae96afbd381c750fb3f6a8b2508580152819`；现场另发现并修复 Client 文件 API 的响应解包及上传编码问题，正式前端已更新到 `43f34a06a4da4148eb0809ebd77eb072cf557175`。结果保持 **PARTIAL**：批量功能已通过，单条真实评测仍过载，完整页面和专项矩阵未完成。

## 批量：确定性模型，真实执行链

专用服务只接受两条合成输入，返回原生 `bisheng_code_interpreter` 调用；不访问第三方模型，也不替代执行器或直接创建业务产物。服务没有宿主机端口，仅接专用沙箱网络，非 root、只读根文件系统。脚本位于 [测试目录](../../../../src/backend/test/e2e/helpers/assistant_batch_model_stub.py)，不进入产品运行路径。六项本地合同检查通过。

仅新建专用供应商 5 / 模型 7 和独立 profile，JUnit 标记 `model_environment.kind=deterministic_test_stub`。M1/M2/M3 的端点、密钥和 SDK 参数均未改。既有 `batch_worker` 用例的业务断言不变，结果 **1 passed，68.387 秒**：

- WebSocket 正常派发到真实 Celery Worker，目标 Worker 日志命中该 flow 和 `source=workflow_debug`。
- 两个批次执行真实沙箱，生成相同文件名、不同 file_id 的 15/16 字节文件，分别匹配 FIRST/SECOND 标记及 hash。
- 每键交付变量、用户帧、主 API/两个节点的实际下载、越权拒绝、关闭后撤权全部由原用例验证；本次批量用例未单独请求 Range。
- 模型服务收到两次工具调用、两次续答；另一次不符合夹具的请求被拒绝，不把它解释为产品故障。

结束后通过正常 API 删除临时供应商，GET 确认不存在；测试租户五类模型设置与执行前相同，原真实 profile 未改，临时容器已移除。此前三次真实批量过载记录保留，不再追加真实批量调用。

[批量运行、部署和清理收据](./evidence/109-batch-stub-20261214.json) · [本地六项检查](./evidence/batch-stub-unit.log)

当前 19 个 opt-in pytest 用例均已有逐项通过观察：此前真实配置下的 18 项，加本轮假模型驱动的 1 项批量。它们来自不同实际 SHA 和批次，**不是单次 19 项全绿，也不是 19 项真实模型通过**。另两个公开/开放通道探针保持此前证据；本轮页面操作不计入 pytest 数量。

## Client 上传缺陷及修复

普通使用者页面首次上传实际请求了 `contexts/undefined/attachments`。后端正常返回 `data.context_id`，但 Client 共用助手文件 API 把整个响应 envelope 当成上下文；同一问题也影响上传结果及当前文件 metadata。上传方法另把 FormData 交给了 JSON 请求方法。这是本轮交付路径的代码问题。

在共用 API 中解包 `response.data`，上传改用既有 `postMultiPart`。调用方、公开回执、取消信号、错误透传、会话授权和预览组件保持原合同。回归先复现 **6 failed / 2 passed**，修复后 API/输入/旧文件预览三个套件 **12 passed**；Client 2,101 个严格文件类型检查、变更文件 ESLint 和架构守卫通过。应用全量 lint 仍有未改动的 `ToolCallDisplay.summary.test.tsx` 六处中文硬编码错误，未放宽规则。

只重建 Client 静态产物，在原前端镜像上替换 Client 目录。正式前端镜像为 `sha256:be3a7aab5f3b2b40edfc1c8e4591a06445450437251b843b5fa341eb6152fa4e`；Platform 目录与原 f8b43f7948 镜像的聚合 hash 相同。四后端角色、沙箱、配置及队列未改。

[热修复评审](./client-file-envelope-review.md) · [红测](./evidence/client-file-envelope-red.log) · [回归](./evidence/client-file-envelope-green.log) · [类型检查](./evidence/client-file-envelope-typecheck.log) · [全量 lint 既有错误](./evidence/client-file-envelope-lint-baseline.log) · [部署收据](./evidence/109-client-file-deployment-20261214.json)

## 页面现场检查

各身份使用独立浏览器正常登录。合成附件由浏览器内的 File/DataTransfer 触发真实文件输入处理函数，经过实际上传 API；未读取被工具拒绝的本机文件。操作系统原生文件选择对话框仍未覆盖。

| 场景 | 实际结果 |
| --- | --- |
| 管理端两个调试窗口上传同名不同内容 | file_id/context 各自独立，两份实际字节正确；普通协作者读取拒绝 10427 |
| 刷新第一个窗口 | 该窗口附件及 metadata 立即 10427，另一个窗口文件仍可读 |
| 关闭第二个浏览器标签 | 第二份文件立即 10427；此观察前没有显式清理 API 调用 |
| 真实模型两轮覆盖同名调试产物 | file_id 保持，内容更新；点击第一轮旧卡片显示 SECOND 新内容，实际字节/hash 一致 |
| 离开调试页面 | 该输出撤权，原 owner 读取也返回 10427 |
| Client 普通用户零个人模型候选 | 仍可进入已发布 M3 助手；上传卡片可见，全部移除后消失，重新上传沿用同一 context |
| 首条附件消息及真实模型复制 | 用户消息上方有原件卡片；真实代码执行生成复制产物，两者各 5,250 字节且 hash 相同 |
| 复制产物预览及完整刷新 | 首次与历史卡片预览均显示 210 行合成标记，刷新保留原件/产物卡片 |
| 会话访问配对 | 无会话权的普通协作者 10427；测试租户管理员经既有审计会话读取规则允许，未错误要求管理员也拒绝 |
| 删除正式会话 | 正常 DELETE 后 GET info 为 null，原件和产物对使用者及管理员均立即 10427 |

管理端“清空”仅清消息，未把它记成关闭上下文或撤权证据。模型正文生成的相对链接不代替文件卡片证据。卡片对 txt 的通用预览辅助文案仍写“图片预览”，实际文本预览正常；完整三语交互仍待检查。

[页面及字节收据](./evidence/109-batch-client-ui-20261214.json)

## 单条真实评测与未验范围

正常评测 API 使用测试应用真实 M3 和原默认评分提示词、真实评分模型 3；两次均为单行 CSV，调用前等 60 秒，均因 `Our servers are currently overloaded` 失败。本轮不再追加重试，不用假模型替换其他真实场景。评测行及其本次对象均已清理。这两次不能证明评测结果下载、评分或完整一次性工作区成功链路。

[两次真实评测及清理](./evidence/109-evaluation-single-20261214.json) · [可复跑探针](./scripts/evaluation_probe.py)

仍待：完整页面清单、个人/同名技能现场边界、SQL/临时知识等节点专项及其余通道矩阵。既有 Calc、质量评分及本轮 DM8 实测保持用户确认的暂缓口径。T034 保持未完成，不把这些部分结果写成完整 Feature 或 L2 PASS。

## 恢复及部署核验

专用租户 2 的 **110 个工作区全部 closed**，cleanup_pending/errors/剩余对象均为 0；Root 五类模型配置和原 Word/PPT/Excel 包指纹不变。测试会话、临时模型与前端容器均清理，测试应用恢复原下线/M3/技能 5、6、7 等原配置语义。修复前失败上传遗留的 pending context 经限定应用/主体的只读查询定位，再用该用户正常 API 关闭，不等待 30 分钟超时，也不修改产品清理策略。

四后端角色仍为 727bae96af，正式前端为 43f34a06a4。历史 DM 数据原路径软链接保留；临时 owner token、评测探针和 journal 不存在。未推送或合入。

[最终工作区审计](./evidence/109-batch-client-final-audit-20261214.json) · [最终部署核验](./evidence/109-batch-client-final-deployment-20261214.json)
