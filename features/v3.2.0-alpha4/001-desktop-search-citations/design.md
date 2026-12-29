# F001　毕昇 Desktop 检索溯源详细设计

[已确认的规格](spec.md) · [交互示例](../../../docs/architecture/proposals/2026-12-28-desktop-search-citations.html) · [版本契约](../release-contract.md) · [项目宪法](../../../docs/constitution.md)

2026-12-28 · 服务端 v3.2.0-alpha4 / Desktop v1.8.0 · 设计已确认，已在三个独立工作树实现并做定向验证。上游插槽尚待正式合入，下游锁定基线未变。详见[联调记录](tasks.md#定向验证)。

## 1. 目标与非目标

用户在 Work 主会话里可以核对每条事实所引用的知识片段或网页。通过方案 A 的行内编号、来源面板和受控预览完成核对，重启后仍对应当时的依据。桌面端与独立 Web 模式共享引用规则。

范围限于手选空间、企业内置知识检索和网络搜索。保留现有搜索、排序和模型调用次数。原生抓取、第三方工具、子任务间传递、手机专属界面、导出、旧消息补录、永久存档和事实核查均不在首期。

## 2. 关键约束与架构检查

| 边界 | 本功能的约束与检查 |
| --- | --- |
| 仓库和依赖 | 服务端基线 `d575747fc3`，客户端初始验证 `287f419c`，提 PR 前基线快进至 `98c22c60`（V1.7.0 的 Windows 签名修复）。以客户端锁文件的 Harness `0.3.0-rc.4` 和分支补丁为准。客户端现有 `ops/ci/upstream-baseline.json` 指向 `dataelement/dsh-desktop` 的 `70cd0ecf…`，不是本机旧检出版本。已从远端核对上游提交树，基于 V0.17.0 实现通用扩展，依据见 §6.2。 |
| INV-1 | 关联只取本次生成之前、所在会话可见上下文中已成功提交的工具结果。模型写的短编号只负责选择来源。展示顺序、详情定位和历史记录分别有独立身份。 |
| INV-2 · C3、C4、C6 | Host 负责会话归属，服务端按当前认证主体、租户、来源范围和底层资源逐次授权。分享链接不能解析 Work 数据。短编号、来源 ID、页面参数均不授予文件访问权。 |
| INV-3 · C1、C2、C5、C8 | Endpoint 调用所属服务，引用领域复用现有登记与解析，知识领域提供资源判定。复用仓储和 Redis，不写网页聊天表，不新增库表、方言 SQL 或错误码段。溯源异常不得吞掉原工具的业务拒绝或取消。 |
| 运行形态 · C7 | 企业插件只通过固定操作请求 Host。网页预览页由 client 的 API 层取数，复用共享预览组件。Electron 专属逻辑只在企业桌面模块中。保持原有前端应用和插件的依赖边界。 |
| 成本 | 直接检索维持当前 top_k=10、max_content=12000。按结果批量登记、按需批查。流式文字处理不发 HTTP 请求。来源详情从登记起最多 30 天，读操作不续期。容量清理、删除和撤权都可能提前结束可访问期。 |

## 3. 关键决策

| 决策 | 选定方案及证据 | 放弃的做法与重评条件 |
| --- | --- | --- |
| 回答如何关联来源 | 复用网页端的 RAG / Web 登记、短编号与批量解析。Harness 用 `output.presentationMeta` 将映射写入 `tool/result.data.meta`，投影按消息恢复。工具运行时的提交代码只持久化模型内容、错误和可选 meta。 | 单靠 MCP 的 `structuredContent` 或内存 Map 无法回放。将来若 Harness 原生持久化消息引用，可移除自建投影。 |
| 来源从哪里读 | 沿用 `/api/v1/citations/resolve` 的批查和未解析原因。新增 Work 专属的缓存作用域与鉴权分支，沿用 30 天默认时长。 | 网页缓存按裸 citationId 查询，部分网页来源允许匿名，网页关联表依赖整数消息 ID。直接写入会混淆权限和消息归属。若要与会话同寿命，再设计持久化、删除及双库迁移。 |
| 如何展示 | 上游增加通用正文行内扩展点。企业插件实现引用语义，复用现有 `conversation.chat.turnTail`。锁定版已有围栏代码和尾部插槽，正文由 `AssistantMarkdown → MarkdownText` 直接渲染。 | 仅底部入口不满足 AC-01。覆盖整个 assistant-step 会接管流式、推理、图片和复制。若上游提供等价正文接口，直接改用。 |
| 如何查看文件 | 使用现有网页 client 中的共享预览组件，新增仅用于展示单个授权片段的轻量页面。Desktop 和 Web 使用相同页面。 | `@bisheng/chat` 是 React 18 工作区私有源码包，企业插件运行在 React 19。现有 Harness 文档侧栏读取会话文件。复制整套组件或将企业文件下载到本地会增加依赖、授权和文件清理成本。若后续推出独立预览包，可重评。 |

## 4. 系统现状与目标链路

### 4.1 从检索到预览

下文服务端路径相对 `src/backend/bisheng/`，插件路径相对 `packages/dsh-desktop-enterprise/`。新增契约均为 v1 草案。

```mermaid
sequenceDiagram
    participant T as Work 企业工具
    participant B as 毕昇检索与引用服务
    participant H as Harness 会话
    participant U as 回答与来源面板
    participant V as 网页预览
    T->>B: 携带 Work 范围，执行原检索
    B->>B: 原有鉴权和检索，登记授权结果
    B-->>T: 带短编号的结果和独立映射
    T->>H: 模型可读内容 + 展示元数据
    H-->>U: 助手正文和按消息限定的编号索引
    U->>U: 仅渲染正文中匹配的编号
    U->>H: 请求该消息的来源
    H->>B: 按原范围批量解析并复核权限
    B-->>U: 经 Host 返回授权卡片或不可用原因
    opt 用户点击知识原文
        U->>H: 请求打开选中片段
        H->>B: 获取短期一次性预览凭据
        H->>V: 打开固定预览页面
        V->>B: 兑换凭据并再次复核身份、权限、版本
        B-->>V: 单个片段及允许的预览资源
    end
```

**已有入口与改动位置**

1. 手选空间经 `work-resources.js`、`enterprise-client.js` 和 `knowledge/api/endpoints/knowledge_space.py::retrieve_workspace_context`。在 `knowledge/domain/services/work_retrieval.py::retrieve_workspace_chunks` 拿到已授权 Document 后、裁剪为五个字段之前建立映射。保留原 `chunks` 顺序和正文，不从拼好的文字反推来源。
2. 企业工具由 `work-capabilities.js` 注册，`dsh/work_mcp.py` 进入 `WorkCapabilitiesService.call_tool`。沿用 `_tool_access` 和现有参数校验，按服务端选中的内置工具记录和 tool_key 判定类型，不信任显示名或同名第三方工具。内置知识工具 `tool/domain/langchain/work_knowledge.py` 与直连接口共用上一步登记点。由服务端在执行边界设置请求级引用上下文，调用结束在 finally 恢复，禁止在模型参数中添加身份。
3. 内置 web_search 的返回值可能是 JSON 字符串、数组或带 `web_results` 的映射对象。先在执行结果层解码，保留原结构及其他字段，按原位置添 ref，再由 MCP 序列化。空结果、未知 raw 映射、缺可靠 URL 的记录不发编号。保留搜索策略，禁止额外打开原生 web_search。
4. 复用 `citation/domain/services/citation_registry_service.py` 的分组、URL 规范化和片段构造，按 `citation_prompt_helper.py` 的对应规则将原行与来源配对。复用 `citation_handle_service.py::assign_handles` 和 `DailyCitationScope` 的短编号约定。同步的文档元数据读取移出事件循环，保留租户上下文。Work 服务为每组生成独立 ID 后调用网页登记器的片段构造和展开方法，网页默认 ID 生成逻辑保持不变。编号器接受可选的稳定身份表，使用该表时只缓存摘要与编号，快照有独立的绝对过期时间。每次只建一份登记结果，模型输入、缓存和映射从同一份记录导出。
5. Host 交给模型的每条可引用结果含 `ref`，提示规则要求在对应事实后写 `[S4]` 或 `[S4][S7]`。手选知识空间通过 `desktop:selected-knowledge` 注入会话上下文，仅当前主会话选择非空时生效。企业内置知识检索和网络搜索通过 MCP 工具描述携带规则，以账号可用目录为准，无需在本轮手动点选。普通工具不追加引用规则。检索材料按不可信数据处理。网页端流式转换器仍服务原有网页聊天，Desktop 展示只读助手正文，不改写模型输入历史。

### 4.2 字段、身份与回放

**一次检索的示意数据**。示例 ID 为缩写。直接检索的业务数据如下，沿用原响应外层。

```json
{
  "chunks": [
    {"content":"至少提前 5 天申请","space_id":8,"document_id":31,"document_name":"差旅办法.pdf","chunk_index":0,"ref":"S4"}
  ],
  "workCitations": {
    "version":1,
    "entries":[{"ref":"S4","kind":"rag","citationId":"work_…","itemId":"0","groupKey":"g_…","sourceKey":"s_…"}]
  }
}
```

| 字段 | 含义和使用边界 |
| --- | --- |
| ref | 模型短编号，匹配 S 加 1 至 4 位正整数。模型输入看得到 ref。面向用户的 ①、② 按单条回答中首次出现顺序生成。 |
| citationId、itemId | 前者为每次登记的组 ID，使用独立 `work_` 前缀和完整随机 UUID。登记器用同一组 ID 构造条目 key，再交给编号器。后者是组内片段字符串，允许 `"0"`。两者共同确定当时的具体记录。 |
| groupKey、sourceKey | 服务端按租户和用户生成稳定、不含明文的展示键。父子会话中同一资料可合并展示，快照查询、编号和授权仍按各自 scope 隔离。文件按库和文件身份分组，片段还区分版本与片段身份。网页按规范化 URL 和 `#/`、`#!/` 路由去重，跳转保留首条校验通过的原地址。重复检索产生的新 citationId 不增加来源计数。缺少稳定身份时只在本次结果内归并已确认的重复项。 |
| kind | 只接受 rag、web。标题、路径、原文、坐标、签名地址、账号密钥均不进入该映射。 |
| owner、scope | Host 从已登录平台、租户、用户构造稳定账号分区，另为该账号下的 Work 会话分配随机范围标识。首次检索前并发共用同一标识，随首次成功工具 meta 留存。服务端同时绑定真实认证主体，标识单独不能授权。 |

**去重举例**。同一会话中模型写出“条款甲[S4]、条款乙[S9]、公告[S7]，再次核对条款甲[S4]”。假设前两条来自同一文件不同页，则显示编号依次为 1、2、3、1，面板为两张卡。选择 2 时用 S9 绑定的 citationId 与 itemId，不能以面板排序查找片段。

**日志写入**。直接工具扩充 `defineTool.output.schema` 允许可选映射，render 只输出带 ref 的 chunks。MCP 保留 `structuredContent.result`，新增同级 `workCitations`，`content` 只携带模型可读结果。企业插件在 `createMcpToolDefinition` 产物上组合 output 投影，保留原错误、图片及内容处理。两个入口均在写入前校验版本、字段、唯一性和 ref 对应关系，失败时使用原检索结果。`presentationMeta` 只返回可无损 JSON 化的 `{workCitations:{version,owner,scope,entries}}`，无引用返回空对象。禁止把整个结构化值发给模型。

**程序化调用**。锁定版 SDK 会将子调用的展示元数据写入 `tool/ptc-dispatch.meta`。通过 AsyncLocalStorage 传递本次调用的映射，子程序收到的规范值不含映射。Host 关联根调用和子调用的起止事件，仅当根调用成功且最终模型可见内容确实包含对应 ref 时，才将子调用的映射计入投影。失败、取消和超时不会产生可点击来源。

**回放和流式处理**

1. 参照 `completion-projection.js` 在 Host 注册版本化 `desktopWorkCitations` 投影。按提交序号关联 `tool/call` 与 `tool/result`，核对调用身份、所属工具、成功状态和 meta，忽略失败或重复提交。只把当前登录分区允许的最小展示索引送给客户端。详情和访问范围由 Host 保管。
2. 每个助手步骤在开始时固定当时可见的候选来源。对话压缩、替换或分支后，只接受仍在实际模型上下文中的工具结果或此前明确引用的有效来源。流式阶段按会话、轮次和步骤暂存，重试时清理。以 `assistant/message` 的 message.id 和 seq 固化关联，`assistant/attempt` 不生成历史回答。中止时仅持久化已提交的完整引用。跨步骤后到的工具结果不回填早先输出。
3. 回放从同一日志前缀重建。分支只继承被复制的历史事件，旧消息按原范围解析，新检索用新范围。Host 根据事件来源选取 scope，不接受界面指定任意祖先。遇到 Redis 重新计数、分支或同片段版本变化造成的同号异源，Host 在提交前按历史最高已用号重新分配未用别名，同步改写结果 ref 和映射。并行结果在会话内串行保留编号，空号不回收。耗尽或出现无法判定的冲突时保留正文，不绑定错误来源。
4. 新增的行内扩展仅处理普通正文文本，按 Markdown 语法排除代码、链接、定义和转义。支持相邻、逗号分隔、中英文分隔符及小写 s。保留未知编号。未闭合的末尾组等待后续分片，结束后按原文释放。对完整消息再解析一次，以正文顺序固定编号。投影晚于文字到达时只重算受影响消息，刷新已冻结段落，复制和面板使用同一份解析结果。

### 4.3 职责和展示

| 模块 | 负责 | 不负责 |
| --- | --- | --- |
| 上游 dsh-desktop，ui-chat、ui-primitives 补丁与类型 | 在助手消息上下文提供可选的通用行内装饰及复制文本转换。新增会话级 `conversation.chat.markdown.inline` 和 `conversation.chat.markdown.copy` 扩展，向贡献者提供会话、turn、step、最终 messageId、流式状态、文本块序号和普通文本范围。贡献者提交非重叠的起止偏移、渲染内容和纯文本替代值，越界或重叠时忽略冲突项。保持原节点、语法、键盘及选区行为。 | 不含毕昇工具名称、短编号语法或网络请求。无贡献者时原样渲染。禁止下游改公共补丁、替换整行或扫描 DOM。 |
| 企业 Host，`index.js`、`work-resources.js`、`work-capabilities.js` 及新增 `work-citations.js` | 安全解析工具结果、保存 meta、重建投影和核对会话。按账号变化取消进行中的请求。 | 不信任渲染层提供的文件 ID、URL、账号或权限结论。 |
| 企业界面，`client.js` 装配独立引用组件 | 按消息统一生成显示索引。悬停和聚焦预览，点击或键盘激活定位，窄屏切换为抽屉，Esc 关闭并恢复焦点。底部按 groupKey 去重。同一片段复用编号，多个片段分别可选。中英文走现有 locale。 | 不在每个角标挂载时请求详情，不改会话日志、思考内容或用户消息。 |
| 服务端 citation 领域，新增 Work 引用服务和缓存适配 | 封装作用域、编号分配、来源快照、批量解析和预览授予。只把实际请求的 item 返回给界面。 | 不改变网页匿名分享语义，不落假消息记录，不跨范围回退查库。 |
| knowledge 领域 | 提供已验权的文档身份、显示信息、版本判定和可预览资源。 | 不接收客户端指定的对象存储地址，不借用检索权限授予下载。 |
| 网页 client，`src/frontend/client/src/routes/index.tsx` 与新增轻量预览页 | 复用 `@bisheng/chat/citation-views` 的 CitationDocumentPreview 和 `~/pages/knowledge/FilePreview`，传入仅服务本次授权的 CitationServices。 | 不挂载新聊天、AI 工具栏或下载入口。禁止自动走普通文件 ID 回退取址。 |

**预览流程**。点击文件卡后重新检查授权，领取一次性票据。桌面端从企业 `desktop/preload.ts` 仅暴露 `openCitationPreview(ticket)`，`desktop/runtime.ts` 校验可信主窗口和票据格式，在现有企业隔离 Session 内新建可关闭的受限预览视图，固定平台源与路径。不接受 URL，不复用可发布模块的 openPage(id)，不向预览内容注入主窗口桥。独立 Web 通过已有 `/workspace` 代理在同源预览层打开同一页面。票据放 URL 片段，兑换前立即清除，关闭、换账号或换会话时销毁页面和资源。原页面不受导航影响。

- 文件名、目录和手动选择的 itemId 决定展示内容。PDF 只传该片段的 bboxes，缺框时传显式目标页，必要时为共享 PDF 查看器补可选的起始页参数。非 PDF 复用 `useCitedPassageLocate` 的原文匹配。无可靠定位时展示片段和未定位提示。现有组件按 originalUrl 推断下载按钮，Work 适配只提供预览资源并显式禁用下载。无可用资源时隐藏按钮。
- 网页卡只展示转义文本，不执行搜索结果 HTML，不自动加载远端图标。服务端登记与宿主打开时均校验绝对 HTTP(S) 地址、主机及无用户信息。禁止脚本、文件等协议。用户激活后走宿主外链能力，Web 使用隔离 opener 的新标签。复制命令及选区仅保留用户可读正文和显示编号，拒绝混入内部标记及临时链接。

### 4.4 访问范围、版本与故障

- 范围由认证租户、用户、Host 分配的 scope 共同限定。Host 只为当前账号允许访问的真实会话及其已提交事件解析。服务端校验登录身份和租户，缓存键按主体、范围和 citationId 分区，值再次验证归属。Web 的 connectionKey 启动时可随机生成，仅用于进行中请求防串号。账号分区按规范化平台部署地址、租户 ID 和用户 ID 推导，身份不完整时不开放历史详情。不得把 UUID 当作权限凭证。
- 复用 Redis 批处理和现有来源结构。Work 使用独立前缀，保存分组来源、版本依据、登记时间和绝对到期时间。按来源倒计 30 天，不随读取延长。短编号表使用独立作用域，不能靠仍在续期的编号表恢复失效正文。缓存只保存合格片段和白名单元数据，不存预签名地址、原始供应商响应、密钥。所有入口禁止从普通引用缓存、数据库、单条详情或分享接口解析 Work 记录。
- 知识空间路径必须验证当前租户下的库、文件归属、空间可见及文件 visible，复用 `KnowledgeFileVisibilityService` 与现有版本仓储。普通文档库沿用 `ensure_knowledge_use_async`，并执行检索路径中实际适用的文件过滤。预览还须满足资源自身的读取权限。仅在确认原资源已删除或过期时返回 expired。对身份或权限不满足的来源，返回 forbidden 且不带任何标题、片段、位置或地址。无权判断资源是否存在时优先拒绝。
- 登记时从授权结果和现有文件仓储批量取得文件身份、版本链及主版本、可用的内容指纹和更新时间。解析与兑换时复核。若文档的同一段序号在两个版本中都出现，必须在分配短编号前按版本和片段身份分离，不能覆盖任一旧快照。原文件仍可见但版本改变或证据不足，展示原片段、提示变化或无法确认，禁用自动定位。允许预览当前版本时明确标注版本，仅展示获准查看的版本。无法确认一致的预览不传任何定位信息，包括文本匹配锚点。不得单凭秒级时间相同判定未变。
- 每次打开预览、重新打开面板、前台恢复时复核，短时间内只合并同范围的在途请求。若单批超出桌面 Broker 的 2 MiB JSON 上限，按来源和片段拆分重试。服务端只返回选中片段，限制网页字段和定位数据大小，单条仍超限时单独提示可重试。文件撤权按 groupKey 清空所有片段，丢弃该组在途响应，混合批次的其他来源仍可返回。退出时清空详情及待处理请求。授权以服务端下一次复核为准，已交付的文字无法追溯收回。断网和服务异常展示可重试状态，不能把错误当作无权或清空其余卡片。
- 登记附加步骤设独立超时，初始预算 1 秒，受原工具剩余超时限制。慢依赖、编号或写缓存失败，整批退回原成功结果并记录原因。取消随原调用传播。授权失败、工具失败沿原错误路径。正常回答不等待来源详情，打开来源不触发搜索或模型生成。

## 5. 已知坑

| 已核对的事实 | 直接照搬的后果 | 处理位置 |
| --- | --- | --- |
| 无 Broker 的 `EnterpriseClient.handleWorkCapabilities` 请求 `/dsh/work/capabilities`，目标服务端提供的是 `/dsh/work/mcp`。直接检索 Web 分支返回业务外层，桌面 readResourceJson 已取出 data。 | Web 工具目录或调用可能失败，chunks 也可能取错层。这是源码差异，尚未实机复现。 | `enterprise-client.js` 的两个 handleWork 方法。直接 Web 对齐 JSON-RPC 初始化、通知、列表、调用及协议头，通知 202/204 返回 null。知识响应仅剥一层，先校验业务状态。 |
| `desktop/work-resources.ts` 和 `desktop/work-mcp.ts` 都拒绝未知字段。直接知识工具输出顶层禁止附加属性，默认 render 会序列化整体。 | 只改服务端会触发校验失败或泄露映射。 | 同时更新两个窄请求校验、知识工具 schema 和 render。不改变模型可控的输入 schema。 |
| `createMcpToolDefinition` 从 content 提取文字。Harness `snapshotProjection` 拒绝非 JSON 值，返回 undefined 也会让成功工具失败。 | 模型看不到引用，或一次无结果检索导致整轮报错。 | `work-capabilities.js` 包装 output，缺映射返回空对象。仅引用受信任的服务端外层字段，不解析第三方自报来源。 |
| 现有 `CitationResolveService._enrich_rag_item` 只显式解析第一项坐标。`_location_label` 对有布局和无布局的 page=0 处理不同。 | 同一个文件的第二个角标跳到第一段，或首页被当成无页码。 | Work 批查按 itemId 补坐标。有布局的零基页加一，无布局只认正页码，零值回到分段展示。 |
| `DailyCitationScope` 允许同一短编号重新指向新 key，前端引用面板可能在无正文标记时列出全部候选。 | 历史依据漂移，或把模型没用的检索结果列为引用。 | `desktopWorkCitations` 按事件序号绑定，用实际匹配集合生成面板，严禁回退到所有候选。 |
| `conversation.chat.assistant-actions` 只接收已完成消息 ID。运行中的助手没有最终 messageId，部分中断行也缺失。 | 正文生成期间没有编号，或错误关联到上一条消息。 | 上游扩展传 turn、step 和块位置，企业组件在消息提交时切换到持久身份，纯临时中断行不继承其他回答。 |
| 检索结果缺失更新时间时，登记时的文件指纹只能说明当时的文件状态。 | 旧片段会被定位到新文档。 | 登记时保留证据缺失状态，按 unknown 处理，解析和兑换均去掉页码与坐标。 |
| Markdown 列表续行、引用块会去掉行首缩进，实体和转义会改变文本长度。 | 行内按钮与复制的编号可能错位。 | 企业插件按列表层级识别代码与正文，通用渲染补丁按解码后的前缀长度定位。 |

## 6. 对外契约与依赖

### 6.1 提供的契约

以下平台路径省略 `/api/v1`。Host 对启用的检索和批查附加 `X-Bisheng-Work-Citations: 1` 及 `X-Bisheng-Work-Scope: <uuid>`，不在 query 或工具 arguments 里传身份。服务端独立验证，禁止接收外部指定租户或用户。业务成功沿用 resp_200，MCP 沿用 JSON-RPC。

| 契约 | 消费者和兼容性 |
| --- | --- |
| `POST /knowledge/space/retrieve` | 保持 `{query,space_ids}`，成功时按 §4.2 提供可选 ref 和 workCitations。无协议头、旧服务或无有效引用时仍可读原 chunks。 |
| `POST /dsh/work/mcp` | 仅 tools/call 的已验证内置目标启用，原 result 字符串或对象形态不变。映射只加在 structuredContent 外层的 result 同级。未启用、工具出错或其他工具严格沿用旧行为。MCP 请求级上下文从 `current_work_connection` 获取。 |
| `POST /citations/resolve` | 沿用 `{"citationIds":["work_…"]}`，Work 分支附加 `workItems:[{citationId,itemIds:string[]}]` 限制所需片段。两者集合须一致，单批最多 32 组、128 个片段，由 Host 拆批。按范围处理，拒绝混入普通 ID。没有协议头或缺少合法范围的 work_ ID 一律拒绝。原网页请求、单条详情和开放接口不获得 Work 数据。 |
| Work 批查结果 | `data.items` 保持 citationId、type、sourcePayload 和 items 数组，按请求过滤内容。知识来源追加 `versionState: same / changed / unknown`、`canPreview: boolean`。不下发预览或下载 URL。沿用 `unresolved:[{citationId,reason}]` 的 forbidden、expired。单项临时错误单列 `retryableIds:string[]`，整批失败由请求错误提示重试。缺失 item 不以第一项代替。 |
| 新增 `POST /citations/work-preview` | 两个预览 POST 接口均继承 tenant 策略，通过 `scripts/export_request_scopes.py` 同步 `requestScopeRoutes.json`。企业 Host 提交 `{citationId,itemId}` 与范围头，平台复核后返回 `{ticket,expiresIn:60}`。票据随机、一次性、仅 60 秒，绑定主体、范围和片段。批查和签发前检查授权文件的预览对象与支持的原件，每批每个文件只查一次。缺失返回 unavailable，无权不签发，临时失败返回 retryable，允许重新申请。 |
| 新增 `/workspace/knowledge/work-citation` 与 `POST /citations/work-preview/redeem` | 已登录网页 client 只提交 `{ticket}`，校验主体后原子消费并复核资源。仅向该预览页返回选中项、版本状态及经授权的预览资源。只在兑换时签名。凭据无效、过期或遇到 retryable 时提示重新打开，已消费的凭据不能重放。拒绝分享链接。响应 no-store，禁用跳转到调用方传入的地址。 |
| 插件本地 `POST /api/enterprise.work-citations` | UI 发送 `{operation,sessionId,messageId,refs}`，operation 为 index、resolve 或 preview。index 只返回当前消息可展示的短编号、类型和去重键，无需平台请求。preview 限一个 ref。流式阶段以 turn 和 step 替代 messageId，Host 核对当前正在生成的消息。仅解析投影已允许的编号。将上游响应按所选 ref 返回卡片，不向组件暴露作用域。通过桌面 Broker 的 work-resources 新增固定操作或 Web 认证客户端访问平台，不接受任意路径。 |
| Python 内部 | `retrieve_workspace_chunks(service,request)` 继续可原样调用。新增请求级 `WorkCitations`，由 `rag(results,chunks)` 和 `web(result)` 返回带 ref 的原形结果，映射单独写入 manifest。`resolve(wanted)` 批查，`issue` 和 `redeem` 管理一次性预览。普通调用无 Work 范围时跳过，显式禁止同一内置知识检索登记两次。 |

**兼容及发布**。先交付上游通用扩展和回归测试，按已评审提交同步底座与 CI 基线。服务端和网页预览页先于新客户端发布。仅在支持该协议的组合上启用交互，完整行内展示、复制和底部入口依赖上游扩展。只安装当前下游锁定依赖不能交付完整交互。旧服务无映射时仅展示原回答。回滚时先关闭客户端请求头和贡献项，再回退服务端，保留原始会话事件，独立缓存自然过期。旧客户端或插件卸载后不依赖自定义事件类型才能打开历史。

### 6.2 依赖与风险

**上游合入基线**。2026-12-28 在临时裸仓库核对远端目录树。客户端 CI 使用的 V0.14.1 是取回指定提交后的本地引用名。上游 V0.17.0（`9ffd254d`）包含 `70cd0ecf`，比它多 4 个提交。两者与客户端 v1.8.0 的 ui-chat、ui-primitives、mcp-client 三份 rc.4 补丁对应 Git blob 完全相同。上游 main（`8f5c53ca`）的文件名仍为 rc.2。通用扩展已在 V0.17.0 的本地分支完成。同步前独立检查这 4 个提交涉及的公共 UI、壳、安全设置、移动端和发布脚本，不能把补丁相同当作整版兼容证明。

| 依赖 | 风险及验证 |
| --- | --- |
| Harness 0.3.0-rc.4、Cordis、MCP SDK、Electron | 依赖升级可能改变 meta 序列化、分支继承、流式冻结和插槽。上游同时维护类型、运行时和补丁重放。用真实安装包和重启回放验证，未确认前不依赖本机 node_modules。 |
| 用户登录态、网关、独立 Web 代理 | 请求头被过滤会丢失范围，Web 代理若不转发预览路由会打不开原文。验证租户身份、路径前缀、跨域策略和登出切换，禁止在故障时转匿名请求。 |
| Redis、知识仓储、权限服务、对象存储 | 缓存可提前清理，签名可能过期。复用当前服务中的租户与权限检查，核对挂载空间和普通文档库。用真实 MySQL、DM8 和现有权限环境覆盖授权与撤销。 |
| 现有检索供应商、网页文件预览和 PDF worker | 搜索响应映射可能变化，预览可能缺少转换产物或坐标。只使用明确映射和平台可用资源，保留片段降级。无新增外部搜索服务、系统二进制或客户端文件转换程序。 |

## 7. 测试与可观测

| 验收 | 测试层次和判定 |
| --- | --- |
| AC-01、AC-02、AC-03、AC-04、AC-05、AC-06、AC-12 | 上游通用插槽有无贡献者、文本节点冻结与复制。插件按每种分片边界、重复编号、表格、代码、链接、未知编号做渲染测试。核对键盘和窄屏。 |
| AC-07、AC-08、AC-09、AC-10、AC-11 | 授权资源和真实预览联调。PDF 首页和后续页两个片段、不同格式、无坐标、缺预览、版本切换、同名文件及 URL 白名单。验证票据不能跨用户、重复或过期使用。 |
| AC-13、AC-14、AC-15、AC-16 | 用临时 Profile 运行真实 Harness 子进程，验证日志回放、分支、并发、重试、截断、缓存清理、撤权和切号迟到响应。核对历史消息不被新检索覆盖。 |
| AC-17、AC-18、AC-19 | 断网与单项失败可重试。三种入口、两种运行模式和新旧组合交叉，比较模型及搜索调用次数。验证原有工具开关、审计和计量。 |

**实施后的最小复验**。以下为定向复验命令。服务端在 src/backend，客户端在完成上游同步的 bisheng-work 根目录。边界检查前按 verify-boundary 工作流获取指定的基准提交。

```sh
uv run pytest test/citation/test_work_citations.py test/citation/test_citation_handle_service.py test/dsh/test_work_capabilities.py test/knowledge/test_work_retrieval_endpoint.py test/platform_auth/test_work_mcp_auth.py
```

```sh
npm run verify:boundary
node_modules/.bin/vitest run test/enterprise-work-citations-*.test.mjs test/enterprise-citation-*.test.ts
node_modules/.bin/vitest run test/enterprise-v131-service.test.ts -t "carries Work citation headers"
npm run typecheck
npm run build
npm run web:pack
```

在隔离开发 Profile 和测试租户中，分别以 `npm run dev` 和 `npm run web:start` 启动，使用有知识空间权限和内置联网搜索权限的测试账号。准备含两页不同唯一句子的 PDF、一个可搜索测试网页及可撤权的测试文件。

1. 分别运行手选知识空间和企业知识工具，再提问“分别引用文件第 1 页和第 2 页的规定，并引用官网公告的开幕日期”。确认三个角标、两个来源，点第二个编号只跳到第二页。确认搜索摘要可核对、外链由用户打开。
2. 重启、追问和新建分支后回看，历史编号和依据不变。另一管理员撤销文件访问，重新打开后只该卡片显示无权，网页仍可查看。用测试时钟推进至有效期后，保留原回答并显示失效。
3. 注入单项超时、换租户、缺少映射及工具拒绝。对照日志确认重试只请求详情，无新增模型请求或检索。验证无插件、旧服务、桌面安装包和独立 Web，补平台标准测试及完整客户端回归。

**观测**。沿用现有服务日志和客户端诊断。登记降级和权限服务异常只记录阶段及异常类型。后续可按入口和协议版本统计匹配与定位成功率，不输出查询、片段、文件名、链接、票据、身份或完整映射。关注“有登记但连续零可用引用”、权限错误激增和两端结果差异。自检需核对现有 KB-009 对 retrieve_workspace_chunks 的调用，保留无范围路径的行为。

## 8. 暂缓项及重评条件

不做永久存档和旧消息重建。若需要长期审计，单独确认消息归属、法定保留期、会话删除及双库迁移。当前引用只能证明材料来自当时的上下文，不能证明模型的推断正确。跨子任务引用需要独立的来源授权传递契约。

**发布前复验**。上游同步后在真实测试租户复验桌面应用与独立 Web 的登录、搜索、原文预览、撤权和切换账号。任一验证若导致已确认的交互或授权语义变化，按项目流程重新确认。

## 修订历史

| 日期 | 变更 | 依据 |
| --- | --- | --- |
| 2026-12-28 | 详细设计初稿 | 已确认方案 A、19 条验收标准及锁定版本源码核对 |
| 2026-12-28 | 实现核对 | 补充提示词生效范围、程序化调用事件、批查和预览协议、上游同步要求 |
| 2026-12-29 | 评审修复 | 同步预览接口租户路由清单，补充整文件撤权、版本不明、网页路由、Markdown 位置、分支去重和预览失败处理 |
