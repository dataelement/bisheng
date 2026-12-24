# Design: 对话回答统一渲染与表格复制

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md)
**版本**: v3.1.0（随后合入 v3.2.0-beta1）
**最后更新**: 2026-12-18

---

## 1. 目标与非目标

- **目标**：client 的日常模式和深度研究改用共享回答渲染 `ChatMarkdown`（`@bisheng/chat`），完成 F086 design §8 延后的迁移。迁移后所有 AI 对话回答只经过一个渲染器，表格复制只在这个渲染器里实现一次。
- **非目标**：不改 `MarkdownLite`（用户消息、工具输出、记忆详情、协议弹窗）。不改 platform 的 `MessageMarkDown`（知识库分段预览、旧表单弹窗）。不删除没有路由引用的旧消息列表（`Chat/Messages/MessagesView` 一支）。不改共享渲染器已有的样式基准。

---

## 2. 关键约束

- client 和 platform 是两个不能混用的应用（根 `AGENTS.md` §4）。共享行为放在 `packages/chat`；各应用只通过 services 注入自己的权限、接口和组件。`packages/chat` 不导入任何一个应用的代码。
- 样式基准是 client（F086 design §9）。共享样式 `packages/chat/src/styles/*.css` 只作用于 `.bs-mkdown.bisheng-chat-markdown`。
- 私有化部署常用 http 访问，此时 `navigator.clipboard` 不存在。复制必须在非安全上下文中可用，两端现有的 `copyText` 也是先用 `execCommand`。
- 宪法：本特性只改前端展示。C7（前端 store 不直接调 HTTP）适用，本特性不新增 store，也不新增接口调用；C1–C6、C8 不涉及。

---

## 3. 方案对比与选定

### 决策 1：迁移调用方，而不是在旧渲染器里再写一次表格复制

- **备选**：
  - A. 日常模式和深度研究改用 `ClientChatMarkdown`（client 对共享 `ChatMarkdown` 的封装），删除 client `Markdown.tsx` 的默认组件。
  - B. 保留两套渲染器，表格复制在两边各写一次。
- **选定**：A。
- **原因**：B 让同一个功能出现两份实现，之后每个渲染改动都要改两处，这正是 F086 想消除的问题。F086 已经证明共享渲染器与 client 的样式、代码块、图表、引用一致，剩下的差异只有 §4.3 所列的 3 项宿主能力。
- **何时该重新考虑**：如果某个调用方需要共享渲染器无法通过 services 注入的能力（例如要改 remark/rehype 插件链）。

### 决策 2：差异能力用宿主注入，不搬进共享包

- **备选**：
  - A. 共享渲染器新增 `renderImage` 服务和 `onOpenSourcePreview` 属性；产物链接、附件链接复用已有的 `renderLink`。深度研究的图片解析、产物匹配继续留在 client。
  - B. 把 `MarkdownImage`、`ArtifactLinkAnchor` 搬进 `packages/chat`。
- **选定**：A。
- **原因**：这些能力依赖 client 的工作区文件列表、Recoil 状态和深度研究的产物类型，搬进共享包会让共享包依赖 client。注入接口与现有 `renderLink`、`renderArtifact`、`renderCodeActions` 是同一种模式。
- **何时该重新考虑**：如果 platform 也需要显示深度研究报告。

### 决策 3：表格复制在共享包实现，剪贴板用 copy 事件写两种格式

- **备选**：
  - A. 在按钮点击时同步注册一次 `copy` 事件监听，在监听中 `setData('text/html')` 和 `setData('text/plain')`，然后调用 `document.execCommand('copy')`。如果返回 false，再尝试 `navigator.clipboard.write` 加 `ClipboardItem`。
  - B. 只用 `navigator.clipboard.write`。
  - C. 走宿主的 `copyText`，只写纯文本。
- **选定**：A。
- **原因**：B 在 http 部署下不可用。C 无法写 HTML，表格粘贴进 Excel 后会挤在一列（spec AC-02 要求两种格式）。A 在安全和非安全上下文中都能写两种格式，并且不需要新增 service。
- **何时该重新考虑**：浏览器移除 `execCommand('copy')` 时。

### 决策 4：Markdown 原文从 hast 位置截取

- **备选**：
  - A. 用表格节点的起止行号，从预处理前的回答中截取同样的行，再去掉引用标记。（3.1.1 起；最初按 offset 截取预处理后的文本，会把 `\(x+1\)` 复制成 `$x+1$`。）
  - B. 从 DOM 单元格的文字重新拼一张 Markdown 表格。
- **选定**：A。
- **原因**：A 保留单元格里的加粗、链接、行内代码。B 会丢掉这些格式。
- **何时该重新考虑**：如果改了插件链，导致 hast 位置不再对应传给 `ReactMarkdown` 的那段文本。

---

## 4. 系统现状（接手必读）

### 4.1 数据流（迁移后）

`调用方（AiMessageBubble / ResultSection / PreviewBody / AnswerFallback / 应用对话）` → `ClientChatMarkdown`（注入 client 的权限、接口、组件）→ `ChatMarkdown`（预处理 LaTeX 和引用标记，得到 `transformedContent`）→ `ReactMarkdown`（`components.table = MarkdownTable`）→ `MarkdownTable`（外层容器加复制按钮）。

platform 的助手、工作流测试面板经过 `PlatformChatMarkdown` 到达同一个 `ChatMarkdown`，因此同样获得表格复制。

### 4.2 新增和修改的接口

| 接口 | 位置 | 说明 | 谁会消费 |
|---|---|---|---|
| `MarkdownServices.renderImage?(props: { src?, alt?, title? }) => ReactNode \| undefined` | `packages/chat/src/content/types.ts` | 返回 `undefined` 时用默认 `<img>` | client：紧凑图片、深度研究相对路径图片 |
| `ChatMarkdownProps.onOpenSourcePreview?(preview)` | `ChatMarkdown.tsx` | 提供时，点击引用原文直接交给宿主，优先于引用面板和抽屉 | 深度研究报告预览 |
| `ClientChatMarkdown` 新增 `renderLink?`、`renderImage?`（`onOpenSourcePreview` 本来就在 `ChatMarkdownProps` 里）；删除 `latexParsing` 属性，改为内部调用 `useLaTeXParsing()` | `client/src/pages/appChat/components/ClientChatMarkdown.tsx` | 原样转给 `ChatMarkdown` | §4.3 的调用方、应用对话 |
| `useLaTeXParsing()` | `client/src/store/settings.ts` | 只读 LaTeX 设置。client 禁止新文件导入 Recoil（eslint `no-restricted-imports`），这个钩子放在已导入 Recoil 的 store 文件里 | `ClientChatMarkdown` |
| `copyTable(html, text)` | `packages/chat/src/content/copyTable.ts` | 决策 3 的实现，返回是否成功 | `MarkdownTable` |
| `MarkdownSourceContext` | `packages/chat/src/content/MarkdownTable.tsx` | 提供预处理前的回答和引用，供表格截取原文 | `MarkdownTable` |

### 4.3 调用方迁移对照

| 调用方 | 场景 | 现在传给 client `Markdown` 的特有属性 | 迁移后 |
|---|---|---|---|
| `components/Chat/AiMessageBubble.tsx`（主回答和中间文本） | 日常模式、分享页、知识空间和订阅的 AI 助手面板 | `compactImages`、`renderFileLink`、`showCursor` | `renderImage` 返回 `CompactMarkdownImage`；`renderLink` 直接用 `renderFileLink`；`showCursor` 和只为它服务的 `liveRunWaiting` 删除（见 §5 #4） |
| `components/Linsight/Artifacts/ResultSection.tsx` | 深度研究回答摘要 | `resolveArtifactLink`、`onArtifactPreview` | `renderLink` 返回 `ArtifactLinkAnchor` |
| `components/Linsight/Artifacts/PreviewBody.tsx` | 深度研究报告预览 | `resolveImageSrc`、`resolveArtifactLink`、`onArtifactPreview`、`onOpenSourcePreview` | `renderImage` 返回 `MarkdownImage`；`renderLink` 同上；`onOpenSourcePreview` 透传 |
| `components/Linsight/Execution/AnswerFallback.tsx` | 深度研究无交付物时的回答 | 无 | 直接替换 |
| `components/Linsight/Execution/LegacySopRow.tsx` | 深度研究历史会话的 SOP 文档 | 无 | 直接替换 |

产物链接由 `components/Linsight/Artifacts/DeliverableLink.tsx` 的 `renderDeliverableLink` 实现（逻辑取自 `Markdown.tsx` 的 `ArtifactLinkAnchor`）：匹配到产物时返回按钮，链接像交付物但没匹配到时返回"未生成"标记，其他链接返回 `undefined`，交给共享渲染器的默认链接。默认链接的附件下载行为由 `ClientChatMarkdown.onLinkClick` 实现，这是 F086 已经对齐过的部分。

client `Markdown.tsx` 的默认组件暂时保留，并加了 `shortcut:` 注释：只有没有路由引用的旧消息列表（`Messages/Content/MessageContent`、`Parts/Text`）还在使用它，随那一支一起删除（§8）。线上入口已经全部不再使用它。`MarkdownLite` 用到的 `a`、`p`、`code`、`codeNoExecution` 仍从原文件导出。

### 4.4 模块职责

| 模块 | 做什么 | 不做什么 |
|---|---|---|
| `packages/chat` 的 `ChatMarkdown`、`MarkdownTable` | 解析和渲染回答；表格复制 | 不导入 client 或 platform 代码；不知道深度研究的产物和工作区 |
| client 的 `ClientChatMarkdown` | 注入 client 权限、接口、引用预览、代码运行 | 不自己渲染 Markdown |
| 深度研究和日常模式的调用方 | 提供 `renderLink`、`renderImage`、`onOpenSourcePreview` 的具体实现 | 不再直接使用 react-markdown |

### 4.5 表格复制组件 `MarkdownTable`

- **结构**：`<div class="bs-md-table group">` 包住 `<table>` 和复制按钮。容器 `position: relative; width: fit-content; max-width: 100%`。表格原有的上下 margin 移到容器上，表格自身的 margin 设为 0。按钮绝对定位在容器右上角，所以表格横向滚动时按钮不动（AC-04）。
- **显示**：细指针设备上，按钮默认 `opacity: 0`；容器 `:hover` 或 `:focus-within` 时变为 1，过渡 150ms，并尊重 `prefers-reduced-motion`。`services.finePointer` 为 false 时常驻显示（AC-05、AC-06）。
- **按钮**：复用 `CopyMessageAction`。提示文字新增"复制表格"一个键，与 `shared:app_chat.copy_code` 同级；"已复制"复用 `shared:app_chat.copied`（AC-03）。按钮带浅色底和边框，盖在表头右侧时与文字区分开。
- **复制内容**：HTML 取自表格 DOM 的克隆，去掉 `[data-citation-trigger]` 元素和 Radix 弹层节点。纯文本取自 `transformedContent.slice(start, end)`，去掉 `[citation:N]`、`[citationref:...]` 和私有区引用标记（spec §3）。

---

## 5. 已知坑 / 反直觉事实

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 1 | 共享样式把 `table` 设为 `display:block; overflow-x:auto`，表格自身就是滚动容器（`layout.css` 第 1 行） | 按钮放在表格里会随内容滚走 | 按钮放在外层容器上（§4.5） |
| 2 | `ChatMarkdown` 的 `components` 中多数项是渲染时新建的箭头函数，每次重渲染都会让对应子树重新挂载 | 如果 `table` 也用内联函数，流式输出每来一个 token，表格就重新挂载一次，按钮的"已复制"状态也会被清掉 | `table` 注册稳定的 `MarkdownTable`，原文通过 context 传入 |
| 3 | hast 位置对应的是 `transformedContent`（经过 LaTeX 预处理和引用标记转换后的文本），不是调用方传入的 `content` | 用 offset 截取 `content` 会错位 | 预处理只改行内文字、不增减行，所以按行号截取 `content`；跨行的残缺引用标记会减少行数，所以 `transformPrivateCitations` 同时返回 `lineStarts`，把渲染后的行号映射回原文 |
| 3a | 引用块里的表格，每一行都带 `>` 前缀 | 只去掉首行前缀，粘贴后解析不出表格 | 按首行前缀里 `>` 的层数，去掉其余各行的前缀和缩进 |
| 4 | client `Markdown.tsx` 的流式光标只是在内容后面追加一个普通空格（已用 `od -c` 确认），没有任何元素挂 `result-streaming` class | 迁移时以为要在共享包实现光标 | 删除 `showCursor`，不实现光标；`AiMessageBubble.unified.test.tsx` 中断言该属性的用例一并删除（F004 的 spec 没有光标的 AC） |
| 5 | 深度研究和日常模式的外层容器已经带 `.bs-mkdown`，`ChatMarkdown` 内部又加一层 `.bs-mkdown.bisheng-chat-markdown`；client 的 `markdown.css` 对两层都会生效 | 可能出现字号或颜色差异 | 共享样式选择器的优先级更高（F086 §9 已验证）；本特性在报告预览和日常气泡上再做一次截图与 computed style 对比（§7） |
| 6 | http 部署下 `navigator.clipboard` 为 `undefined` | 只用 Clipboard API 时，内网部署点了没反应 | 决策 3 |
| 7 | `ChatMarkdown` 按 `[scopeKey, messageId]` 作为 key 重挂载内容；日常模式中间文本的 `messageId` 是 `${messageId}-intermediate-${i}` | 无影响，记录在此，避免误以为需要改 key | — |
| 8 | `ClientChatMarkdown` 先用 `splitMessageContent` 处理内容：去掉 `<think>` 块、拆出 `:::web` 块，并 `trim()` | 日常模式和深度研究的内容迁移后也经过这一步；首行缩进四格的回答不再被当成代码块 | 接受。应用对话一直如此；日常模式的思考内容已由气泡另行拆出 |
| 9 | 共享渲染器的代码块（`MarkdownCode`）比 client 旧 `CodeBlock` 整体高 4px | 迁移前后对比时看到代码块高度不同 | 接受。助手和工作流从 F086 起就是这个样子，样式基准以共享渲染器为准 |
| 10 | 表格容器的 margin 规则排在"标题后的表格"规则之后时会覆盖它，标题和表格的间距会从 12.25px 变成 28px | 标题下的表格离得过远 | `layout.css` 中"标题后的表格"规则放在容器规则之后 |

---

## 6. 对外契约与依赖

### 6.1 我提供给别人的（Outgoing）

| 契约 | 形式 | 谁在用 |
|---|---|---|
| `MarkdownServices.renderImage` | 共享包可选服务 | client（本特性）；platform 不传，行为不变 |
| `ChatMarkdownProps.onOpenSourcePreview` | 共享包可选属性 | client 深度研究报告预览 |
| `.bs-md-table` 容器 class | 共享样式 | 共享包内部；宿主不要依赖 |

两项新增都是可选的，platform 的 `PlatformChatMarkdown` 不需要修改。

### 6.2 我依赖别人的（Incoming）

| 依赖 | 形式 | 风险点 |
|---|---|---|
| react-markdown 给组件传 `node.position` | 库行为 | 升级 react-markdown 后需要复测 Markdown 原文截取 |
| `document.execCommand('copy')` 和 copy 事件 | 浏览器 API | 已废弃但所有主流浏览器仍支持 |
| `CopyMessageAction`、`Outlined.Copy/Copied` | 共享组件 | 无 |

宪法检查：见 §2，无违反。代码执行权限仍由 client 的 `useHasAccess` 判断，通过 `renderCodeActions` 注入，不变。

---

## 7. 测试与可观测

- **共享包单测（vitest，`packages/chat`）**：`MarkdownTable` 渲染容器和按钮；点击后写入的 HTML 和纯文本内容正确；同一回答中的两张表格各复制各的；引用标记被去掉；`finePointer=false` 时按钮常驻；`renderImage`、`onOpenSourcePreview` 被调用且优先级正确。
- **client 单测（jest）**：调用方的现有测试改为 mock `ClientChatMarkdown`；`DeliverableLink.test.tsx` 覆盖产物链接的三个分支（匹配、未生成、交给默认链接）。迁移前没有这部分的测试。
- **类型和构建**：client、platform、`packages/chat` 的 `tsc-strict` 和生产构建。
- **浏览器验证**：在本地 client（`cd src/frontend/client && npm run dev`，打开 `http://localhost:4001/workspace/c/` 和 `/workspace/linsight/`，后端连测试环境；测试环境地址记在主检出的本地文件 `.claude/docs/dev-environments.md`，不入库） 打开日常模式回答、深度研究报告预览、助手对话，分别在迁移前后比较截图，并比较 h1、h3、表格、代码块的 computed style。在 http 地址下验证表格复制，把结果粘贴进 Excel（或飞书表格）和纯文本编辑器各一次，并检查触屏模拟下按钮常驻。

---

## 8. 后续改进 / 不打算做的事

- `MarkdownLite` 和 platform `MessageMarkDown` 仍是独立渲染器。它们不渲染 AI 回答，本特性不处理。如果以后要给它们加表格复制，应先评估能否改用 `ChatMarkdown`。
- 没有路由引用的旧消息列表（`Chat/Messages/MessagesView`、`MultiMessage`、`ContentParts`、`Messages/Content/MessageContent`、`Parts/Text`，以及只被 `routes/Search.tsx` 引用、而该路由未注册的 `SearchMessage`）留作单独的清理任务；删除它们时一并删除 client `Markdown.tsx` 的默认组件和 `ArtifactLinkAnchor`。

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-18 | 初版 | spec 确认 |
| 2026-12-18 | §4.2、§4.3 补 `useLaTeXParsing`、`LegacySopRow`、`DeliverableLink`，`Markdown` 默认组件改为暂留；§5 增 #8–#10 | 实现与浏览器验证 |
