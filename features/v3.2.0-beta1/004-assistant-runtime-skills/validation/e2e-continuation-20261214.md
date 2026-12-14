# 2026-12-14 E2E 继续验收

后续更新：独立假模型批量已通过；Client 文件响应解包/multipart 缺陷已修复并部署 43f34a06a4，页面真实复制和历史预览通过，单条评测两次仍过载；最终 110 个工作区全部关闭。见 [最新验收](./e2e-batch-and-client-20261214.md)。下文 18 项、真实批量阻塞、选择器限制和 101 个工作区均为上一轮快照，不代表最新完整结果。

本轮先在 `fd48cb95049033355738aa362a8e85598171a3db` 上继续验收，随后修复工作流开放事件丢失文件数组的问题，当前业务代码为 `727bae96afbd381c750fb3f6a8b2508580152819`。四个后端角色均使用新镜像 `sha256:6a002840494e08bc752bf4b21d6965fec273ac3fa053dd32f8ee6f2b74af9609`；它在原镜像上只覆盖 `workflow.py`，前端、数据库、配置、启动命令、队列、租户模式和沙箱保持原值。模型调用串行，每次发起轮次前等待 60 秒；图内正常工具续答保持原行为。[部署收据](./evidence/109-native-openapi-files-deployment-20261214.json)

## 已完成的新增检查

| 场景 | 结果 | 证据及限制 |
| --- | --- | --- |
| 服务账号应用授权 | 通过 | 允许账号 GET 助手成功，无应用授权账号 HTTP 403/业务 403；临时账号及密钥完成后删除 |
| OpenAI 图片 URL，非流式 | 通过 | 使用安全下载器确认可达的公网 PNG；标准 chat.completion 文字结果，不返回 files |
| OpenAI Base64 图片，流式 | 通过 | 真实图片请求返回 SSE 分块和 `[DONE]`，无错误、无 files；未将两项写成四种组合全覆盖 |
| 非法远程协议和坏 Base64 | 两项通过 | HTTP 400/10429；没有触发模型执行 |
| 助手开放 WebSocket，同一连接两轮 | 通过 | 第一轮执行器返回 CREATED_109；第二轮执行器返回 EMPTY_109，确认第一轮文件未继承；均无文件卡片 |
| Word/PPT 原包真实图 | 通过 | 读取技能 5/6 的原 SKILL.md，分别带对应 skill_id 执行，生成真实 docx/pptx；主 API 和两个节点下载字节/hash 一致，检查 ZIP 内正文、幻灯片文字和 Word 表格；协作者拒绝 10427 |
| 公开访客首轮上传及复制 | 通过 | 两个 nonce/context 隔离，三种互换/篡改上传拒绝；真实代码执行器复制 12,400 字节原件，存储字节及 hash 一致，匿名预览/下载均拒绝；字节核验通过 owner service，未宣称匿名下载成功 |
| 工作流开放接口 | 修复后通过 | 新构建真实 Worker 产物出现在 output_schema.files；两个节点完整及 Range 下载正确，同账号不同 X-End-User 拒绝 10427，其他账号拒绝 403，关闭会话后旧凭据不能读取 |
| 页面 A/B/E 协作模型 | 已执行保存/刷新部分 | A 三候选，B 两候选，临时编辑者 E 零候选；B/E 均显示并保留 M3，页面保存 HTTP 200；模型、温度、提示词及技能绑定不变，E 完整刷新仍显示 M3 |

七项新增 pytest 用例分批取得通过，不是单次全绿批次。结合此前 11 项，当前已有 **18 个不同 pytest 用例的通过观察**，另有 **2 个独立公开/开放通道探针通过**。pytest 共收集 19 项，真实批量项仍被过载阻断；没有重新跑全套 19 项或全部本地核心回归。既有各批次保留其实际 SHA，新镜像另以修复投影的 6 项定向回归和工作流开放接口真实复验验证，不把旧收据重标为新构建全绿。

证据：[通道各次收据](./evidence/109-native-continuation-channels-20261214.json)、[Office 三次记录](./evidence/109-native-continuation-office-20261214.json)、[公开访客](./evidence/109-native-continuation-public-20261214.json)、[工作流开放接口](./evidence/109-native-continuation-workflow-openapi-20261214.json)、[页面与权限恢复](./evidence/109-native-continuation-ui-20261214.json)。这些不是全部 AC、QA 参考表或完整页面验收通过。

工作流缺陷属于本次新交付路径的代码问题：Worker 已生成文件，落库 stream_msg.files 已有完整描述，下游文本变量也含受保护地址，但 `WorkFlowService.convert_chat_response_to_workflow_event` 的 StreamMsg 分支遗漏 files。先新增回归复现 1 failed/1 passed，再补一行映射；新用例及既有工作流运行测试共 6 passed，普通无文件消息仍为 null。按 Ponytail Review 检查了唯一调用方、回调 DTO、输出 schema 及下载主体鉴权；部署后实际文件输出、跨节点下载及配对拒绝均通过。[修复评审](./openapi-file-projection-review.md)、[复现/回归证据](./evidence/109-native-openapi-projection-unit-20261214.json)

服务账号首次只有应用授权，缺少独立代码工具授权，运行正确发出缺少执行器提示，不能据此判定沙箱未接线。`ToolExecutor` 的这段权限逻辑与原基线相同；仅给自建服务账号通过正常资源授权 API 增加专用租户代码工具类别的 viewer 授权后，两轮真实执行通过。保留前两次失败及第三次成功，不在产品中放宽工具权限或改为应用创建者身份。

图片 URL 初次在本地代理 TLS 校验阶段失败；第二次 GitHub 资源在服务端安全下载时失败。换用同一下载器验证可达的公网图片后通过，未关闭 TLS、SSRF 或下载大小检查。测试临时开启测试模型 6 的 vision 标志，结束通过 GET 确认恢复原 false。

## 阻塞、既有问题和未验范围

| 类型 | 事项 | 当前判断 |
| --- | --- | --- |
| 第三方模型 | 工作流真实批量执行 | 三次均为 `gpt-6.2-sol: Our servers are currently overloaded`，图错误 10541；没有真实批次通过证据，不追加第四次 |
| 已解除的第三方阻塞 | 公开访客、Office、工作流开放接口 | 历史过载保留；公开访客第二次、Office 第三次通过；工作流开放接口三次实际业务调用分别为过载、暴露代码遗漏、修复后通过；另一次探针导入失败发生在 API 请求之前 |
| 已修正的测试脚本 | Word/PPT 参数校验 | 初次把 LangChain 工具参数的 Python 字典字符串误当 JSON 解析；改为安全的 literal_eval，第二次过载、第三次完整通过；首次不计通过 |
| 既有角色模块 | 角色绑定后审计 500 | 当前与精确旧基线均可复现 HTTP 500/业务 500/message 2；绑定已提交，审计钩子查不到原 Root 默认角色。临时角色及用户绑定均恢复，并用 GET 验证；未将 500 计为成功接口，也未修改角色模块 |
| 测试工具 | Client 原生文件选择器 | DevTools 拒绝读取已创建的合成测试文件，报告不在 configured workspace roots；可见上传按钮、允许类型及 multiple 已检查，但不能记为真实选择器上传/历史卡片通过 |
| 尚未执行 | 其余功能矩阵 | 应用评测、SQL/临时知识专项、个人/同名技能更新边界、完整浏览器清单及三语交互仍需现场验收；工作流开放接口不再列为待执行 |

公开验收只临时发布本任务测试应用，并设置其运营者为无个人模型的普通测试用户 4；未修改 Root 全局访客配置。匿名回执和 nonce 只在进程内使用，不能当作历史文件下载凭据。自建公开工作区及会话通过限定租户、应用和 journal ID 的 owner service 清理；该清理不冒充公开删除 HTTP 接口的证据。[公开探针](./scripts/public_guest_probe.py) 必须在专用 API 容器内执行，并先通过正常管理 API 完成上述测试应用设置。

测试应用原访客设置为 enabled=true、user_id=null，但系统默认运营者属于 Root，正常 PATCH 会拒绝恢复这个原本不可用的状态。仅对本任务应用用现有 guest-link owner service 恢复原语义，再由正常 GET 核验；不修改 Root 默认运营者，不放宽在线运营者校验。

用户已确认的暂缓项继续保持：文字 Action 协议已移除；既有 Excel Calc 崩溃及问答效果优化不作为本轮新增阻塞；免真实 DM8 测试但遵循双库模型、DAO 和接口规范。T034 与完整 Feature 仍为 PARTIAL。

## 最终恢复核验

专用租户 2 的 **101 个工作区全部 closed，cleanup_pending=0、cleanup_errors=0、剩余对象=0**；两个前缀的临时服务账号已全部删除。模型候选仍为 A3/B2/C0，应用为原下线状态/M3/技能 5、6、7，C 恢复 viewer，B/C 恢复原角色且无后台入口，临时角色、页面容器、远端探针源码和临时 owner token 均不存在。模型 6 的 vision 恢复 false，应用访客配置恢复原语义。

Root 五类系统模型配置 raw hash 与此前完全相同，Word/PPT/Excel 三个包 hash 仍与原发行包相同。四后端角色均为 727bae96af 镜像并连接沙箱，三个 health 均 HTTP 200；新 Worker 日志命中修复后工作流的 `source=workflow_openapi`。历史 DM 数据原路径仍指向批准迁移的独立盘位置。见 [最终审计及 API 恢复](./evidence/109-native-continuation-final-audit-20261214.json) 和 [版本化功能索引](./evidence/109-native-functional-index-20261214.json)。本地提交及 109 部署完成，未推送或合入。

本轮新增/改动的 6 个 Python 文件 Ruff 与架构守卫通过；未给 profile 时 19 项均显式 skipped，不访问真实环境。公开 JSON、相对文档链接与凭据字面值检查通过；未额外重跑全量核心套件。[本地检查收据](./evidence/109-native-continuation-checks-20261214.json)
