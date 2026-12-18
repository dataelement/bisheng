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
| 实现 | 🔲 未开始 | 0 / 8 完成 |

---

## 自检影响

- `git diff --name-only origin/feat/3.1.0 | python3 docs/deploy-checklist/validate.py --affected`：实现完成后填写结果。

---

## Tasks

### Wave 1：共享包（`src/frontend/packages/chat`）

- [ ] **T001**: `renderImage` 服务与 `onOpenSourcePreview` 属性
  **文件**: `packages/chat/src/content/types.ts`、`packages/chat/src/content/ChatMarkdown.tsx`、`packages/chat/src/content/ChatMarkdown.test.tsx`
  **逻辑**: `MarkdownServices` 新增可选 `renderImage`；`components.img` 在服务返回 `undefined` 时渲染默认 `<img>`。`ChatMarkdownProps` 新增可选 `onOpenSourcePreview`，`handleOpen` 中优先调用它（design §4.2）。
  **测试**: `renderImage` 返回节点时替换图片、返回 `undefined` 时用默认图片；提供 `onOpenSourcePreview` 时不打开引用面板。
  **覆盖 AC**: AC-10, AC-11, AC-14
  **依赖**: 无

- [ ] **T002**: 表格复制 `MarkdownTable` 与 `copyTable`
  **文件**: `packages/chat/src/content/MarkdownTable.tsx`（新）、`packages/chat/src/content/copyTable.ts`（新）、`ChatMarkdown.tsx`、`packages/chat/src/styles/layout.css`、shared 命名空间的三份 locale、`MarkdownTable.test.tsx`（新）
  **逻辑**: 按 design §4.5 和决策 3、决策 4 实现；`table` 注册稳定组件，原文通过 `MarkdownSourceContext` 传入（design §5 #2、#3）；表格 margin 移到容器上。
  **测试**: 写入的 `text/html` 和 `text/plain` 正确；两张表格各复制各的；引用标记被去掉；`finePointer=false` 时按钮带常驻 class；`execCommand` 失败时回退 Clipboard API。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08
  **依赖**: 无

### Wave 2：client 迁移（`src/frontend/client`）

- [ ] **T003**: `ClientChatMarkdown` 透传新属性
  **文件**: `client/src/pages/appChat/components/ClientChatMarkdown.tsx`
  **逻辑**: 新增可选 `renderLink`、`renderImage`、`onOpenSourcePreview`，原样传给 `ChatMarkdown`。
  **覆盖 AC**: AC-10, AC-11, AC-12, AC-13, AC-14
  **依赖**: T001

- [ ] **T004**: 日常模式气泡改用 `ClientChatMarkdown`
  **文件**: `client/src/components/Chat/AiMessageBubble.tsx` 及其测试
  **逻辑**: 主回答和中间文本两处替换（design §4.3）；`compactImages` 转为 `renderImage`，`renderFileLink` 转为 `renderLink`，传入 Recoil `store.LaTeXParsing`，删除 `showCursor`（design §5 #4）。
  **覆盖 AC**: AC-09, AC-13, AC-14, AC-15, AC-16, AC-17
  **依赖**: T003

- [ ] **T005**: 深度研究三处改用 `ClientChatMarkdown`
  **文件**: `client/src/components/Linsight/Artifacts/{ResultSection,PreviewBody}.tsx`、`client/src/components/Linsight/Execution/AnswerFallback.tsx`、`client/src/components/Linsight/Artifacts/ArtifactLinkAnchor.tsx`（从 `Markdown.tsx` 移出），及其测试
  **逻辑**: 按 design §4.3 对照表替换；`ArtifactLinkAnchor` 兜底分支返回 `undefined`。
  **覆盖 AC**: AC-09, AC-10, AC-11, AC-12, AC-16
  **依赖**: T003

- [ ] **T006**: 删除 client `Markdown` 默认组件
  **文件**: `client/src/components/Chat/Messages/Content/Markdown.tsx`
  **逻辑**: 删除默认组件和只被它使用的代码；保留 `MarkdownLite` 用到的 `a`、`p`、`code`、`codeNoExecution` 导出。删除前 grep 确认没有其他引用。
  **依赖**: T004, T005

### Wave 3：验证

- [ ] **T007**: 自动检查
  **逻辑**: `packages/chat` vitest；client jest（受影响的测试文件）；client、platform、`packages/chat` 的 `tsc-strict`；client 和 platform 生产构建；eslint 只查改动文件。
  **依赖**: T001, T002, T003, T004, T005, T006

- [ ] **T008**: 浏览器验证
  **逻辑**: 按 design §7 执行；结果写入下方"验证记录"。无法完成的项写明原因。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17
  **依赖**: T007

---

## 验证记录

（实现后填写）

---

## 实际偏差记录

（无）
