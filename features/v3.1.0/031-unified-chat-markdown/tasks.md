# Tasks: 对话回答统一渲染与表格复制

**关联规格**: [spec.md](./spec.md)
**版本**: v3.1.0（随后合入 v3.2.0-beta1）

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-18 用户确认；AC-03 措辞澄清 |
| design.md | ✅ 已评审 | 2026-12-18 用户确认 |
| test-cases.md | ✅ 已生成 | QA 参考，不作为开发门禁 |
| tasks.md | ✅ 已拆解 | /sdd-review tasks 自审 LGTM |
| 实现 | ✅ 完成 | 8 / 8 完成 |

---

## 自检影响

- `feat/3.1.0` 上没有自检清单（`docs/deploy-checklist/` 随 v3.2.0-beta1 F001 引入）。2026-12-18 合入 `feat/3.2.0-beta1`（ad50c680fc）后，在那边运行 `git diff --name-only HEAD^1 HEAD | python3 docs/deploy-checklist/validate.py --affected`，结果为空；`checks.json`、`e2e.json` 中也没有依赖前端 Markdown 渲染的检查项。无需修改自检。

---

## Tasks

### Wave 1：共享包（`src/frontend/packages/chat`）

- [x] **T001**: `renderImage` 服务与 `onOpenSourcePreview` 属性
  **文件**: `packages/chat/src/content/types.ts`、`packages/chat/src/content/ChatMarkdown.tsx`、`packages/chat/src/content/ChatMarkdown.test.tsx`
  **逻辑**: `MarkdownServices` 新增可选 `renderImage`；`components.img` 在服务返回 `undefined` 时渲染默认 `<img>`。`ChatMarkdownProps` 新增可选 `onOpenSourcePreview`，`handleOpen` 中优先调用它（design §4.2）。
  **测试**: `renderImage` 返回节点时替换图片、返回 `undefined` 时用默认图片；提供 `onOpenSourcePreview` 时不打开引用面板。
  **覆盖 AC**: AC-10, AC-11, AC-14
  **依赖**: 无

- [x] **T002**: 表格复制 `MarkdownTable` 与 `copyTable`
  **文件**: `packages/chat/src/content/MarkdownTable.tsx`（新）、`packages/chat/src/content/copyTable.ts`（新）、`ChatMarkdown.tsx`、`packages/chat/src/styles/layout.css`、shared 命名空间的三份 locale、`MarkdownTable.test.tsx`（新）
  **逻辑**: 按 design §4.5 和决策 3、决策 4 实现；`table` 注册稳定组件，原文通过 `MarkdownSourceContext` 传入（design §5 #2、#3）；表格 margin 移到容器上。
  **测试**: 写入的 `text/html` 和 `text/plain` 正确；两张表格各复制各的；引用标记被去掉；`finePointer=false` 时按钮带常驻 class；`execCommand` 失败时回退 Clipboard API。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08
  **依赖**: 无

### Wave 2：client 迁移（`src/frontend/client`）

- [x] **T003**: `ClientChatMarkdown` 透传新属性
  **文件**: `client/src/pages/appChat/components/ClientChatMarkdown.tsx`
  **逻辑**: 新增可选 `renderLink`、`renderImage`、`onOpenSourcePreview`，原样传给 `ChatMarkdown`。
  **覆盖 AC**: AC-10, AC-11, AC-12, AC-13, AC-14
  **依赖**: T001

- [x] **T004**: 日常模式气泡改用 `ClientChatMarkdown`
  **文件**: `client/src/components/Chat/AiMessageBubble.tsx` 及其测试
  **逻辑**: 主回答和中间文本两处替换（design §4.3）；`compactImages` 转为 `renderImage`，`renderFileLink` 转为 `renderLink`，传入 Recoil `store.LaTeXParsing`，删除 `showCursor`（design §5 #4）。
  **覆盖 AC**: AC-09, AC-13, AC-14, AC-15, AC-16, AC-17
  **依赖**: T003

- [x] **T005**: 深度研究三处改用 `ClientChatMarkdown`
  **文件**: `client/src/components/Linsight/Artifacts/{ResultSection,PreviewBody}.tsx`、`client/src/components/Linsight/Execution/AnswerFallback.tsx`、`client/src/components/Linsight/Artifacts/ArtifactLinkAnchor.tsx`（从 `Markdown.tsx` 移出），及其测试
  **逻辑**: 按 design §4.3 对照表替换；`ArtifactLinkAnchor` 兜底分支返回 `undefined`。
  **覆盖 AC**: AC-09, AC-10, AC-11, AC-12, AC-16
  **依赖**: T003

- [x] **T006**: client `Markdown` 默认组件改为暂留（见偏差记录）
  **文件**: `client/src/components/Chat/Messages/Content/Markdown.tsx`
  **逻辑**: 删除默认组件和只被它使用的代码；保留 `MarkdownLite` 用到的 `a`、`p`、`code`、`codeNoExecution` 导出。删除前 grep 确认没有其他引用。
  **依赖**: T004, T005

### Wave 3：验证

- [x] **T007**: 自动检查
  **逻辑**: `packages/chat` vitest；client jest（受影响的测试文件）；client、platform、`packages/chat` 的 `tsc-strict`；client 和 platform 生产构建；eslint 只查改动文件。
  **依赖**: T001, T002, T003, T004, T005, T006

- [x] **T008**: 浏览器验证
  **逻辑**: 按 design §7 执行；结果写入下方"验证记录"。无法完成的项写明原因。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17
  **依赖**: T007

---

## 验证记录

2026-12-18，工作树 `bisheng-wt-031-markdown`，基线 `origin/feat/3.1.0` 2534ddcb65。工作树的 `node_modules` 逐项软链主检出，`@bisheng/*` 单独链到工作树自己的 `packages/`（已用 `fs.realpathSync` 确认）。

| 检查 | 结果 |
|---|---|
| `packages/chat` vitest 全量 | 18 个文件 117 个用例通过；新增 `MarkdownTable.test.tsx` 7 个用例 |
| client jest（`components/Chat`、`components/Linsight`、`pages/appChat`；另加 `DeliverableLink.test.tsx` 3 个用例） | 96 个文件中 94 个通过，905 个用例中 896 个通过。失败的 2 个文件与本特性无关：`importFailureContract.test.tsx` 的 mock 缺少 `ChatView` 本来就在用的 `taskModeSkillsState`；`appStreamStop.test.tsx` 需要调起后端 Python 脚本 |
| `tsc-strict` | client 2095 个文件、platform 1516 个文件全部通过；`packages/chat` `tsc --noEmit` 通过 |
| eslint（改动文件） | client、`packages/chat` 无错误 |
| 生产构建 | client、platform `vite build` 成功 |
| 浏览器：迁移前后对比 | 在本地 client dev（:4011）注入预览，并排渲染旧 `Markdown` 与新 `ClientChatMarkdown`。日常气泡容器和报告预览容器中，h2、两张表格、段落、h3 的位置、尺寸、字号完全一致；代码块高 4px（design §5 #9） |
| 浏览器：复制 | 真实点击后 copy 事件触发、`execCommand('copy')` 返回 true，按钮切到"已复制！"；粘贴到捕获区得到 `text/plain`（Markdown 原文，保留 `**9.9**`）和 `text/html`（`<table>…<strong>9.9</strong>…</table>`） |
| 浏览器：宽表 | 横向滚动到最右后，按钮距可见右边缘 4px、距顶部 4px |
| 浏览器：深色、触屏常驻 | 深色下按钮底色和边框可辨；加 `bs-md-table--touch` 后无需悬停即显示 |
| 未验证 | 真实后端下的日常模式、深度研究、助手、工作流对话；Excel/飞书表格中的粘贴效果；真机触屏；http 非 localhost 地址（复制走 copy 事件，不依赖 Clipboard API，与 localhost 同一路径） |

---

合入 `feat/3.2.0-beta1` 后复验（ad50c680fc）：`packages/chat` vitest 145 个用例通过；client jest 967 个用例中 959 个通过，失败的只有 `importFailureContract.test.tsx`（同上，与本特性无关）；client、platform 生产构建成功。client `tsc-strict` 报 2 个错误，都在 beta1 已有、本次未改动的 `AiChatInput.test.tsx`。

## 实际偏差记录

- T004 偏离 → design §4.2：`ClientChatMarkdown` 不能新增 Recoil 导入（lint 规则），改为在 `store/settings.ts` 提供 `useLaTeXParsing()`，并删掉 `latexParsing` 属性。
- T004 偏离 → design §5 #4：删除 `showCursor` 时一并删除只为它服务的 `liveRunWaiting` 及对应单测。
- T005 偏离 → design §4.3：另外发现线上在用的 `LegacySopRow` 也用旧 `Markdown`，一并迁移。
- T006 偏离 → design §4.3、§8：旧消息列表（无路由引用）仍引用 `Markdown` 默认组件，按 spec 不在本特性删除，改为加 `shortcut:` 注释暂留。
