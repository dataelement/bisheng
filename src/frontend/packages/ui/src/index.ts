// @bisheng/ui public API — presentation-only components + design-system utils.
// Contract (README): no state management, no HTTP, no i18n keys, no routing.
import type { CSSProperties } from 'react';

export { default as cn } from './utils/cn';
export const SEARCH_RESULT_HIGHLIGHT_DURATION_MS = 3000;
export const SEARCH_RESULT_HIGHLIGHT_CLASS_NAME =
  'motion-safe:[&>td]:animate-search-result-highlight motion-reduce:[&>td]:!bg-blue-50';
export const SEARCH_RESULT_HIGHLIGHT_STYLE = {
  '--search-result-highlight-duration': `${SEARCH_RESULT_HIGHLIGHT_DURATION_MS}ms`,
} as CSSProperties;
export * from './components/Avatar';
export { navigationAppIcons } from './components/Avatar/navigationAppIcons';
export { LoadingIndicatorProvider, useLoadingIndicatorRenderer } from './providers/LoadingIndicatorProvider';
export type { LoadingIndicatorProps, LoadingIndicatorRenderer } from './providers/LoadingIndicatorProvider';
export { Button, buttonVariants } from './components/Button/Button';
export type { ButtonProps, ButtonStyleProps } from './components/Button/Button';
// Toast — imperative `toast.*` API + the single <Toaster /> container
// (组件-Toast轻提示.md). Copy comes from the caller, so the contract holds.
export * from './components/Toast';
// Notification — the top-right card for things the user did NOT just do
// (组件-Notification通知提醒.md): imperative `notification.*` API + the single
// <Notifier /> container. Shares Toast's queue core; copy comes from the caller.
export * from './components/Notification';
// Alert — the notice that stays: one line embedded in the page saying what
// state this page or block is in (组件-Alert警告提示.md). JSX-mounted and
// driven by the host's state, unlike the imperative pair above — a condition
// that holds is not an event that happened.
export * from './components/Alert';
// Crash screen. Shared because the identifiers, the QR payload and the log file
// have to be identical across the apps for a support handover to work — the
// copy and the artwork are passed in, so the contract above still holds.
export * from './components/ErrorPage';
// Empty-state / status illustrations. Inline SVG driven by the --illus-* palette
// (blue ⇄ green + grey draft) — artwork only, so the contract above holds.
export * from './components/Illustration';
// Modal — the centered interrupting overlay (组件-Modal弹窗.md). Sizes, mask,
// z-tier, motion and the three exits are baked in; every string is a prop.
export * from './components/Modal';
// Input family — one shell for every single-line field plus the multi-line one
// (组件-Input输入框.md). Sizes, the gray focus chain, the four states and the
// touch rules are baked in; every string (placeholder, a11y labels) is a prop.
export * from './components/Input';
// InputNumber — one number to compute with (组件-InputNumber数字输入框.md). The
// Input shell plus a hover-only stepper column; never clamps or rounds what the
// user typed, reports range / precision on blur. Every string is a prop.
export * from './components/InputNumber';
// Slider — a rough value in a bounded range, live while dragging
// (组件-Slider滑块.md). One size, single + range, marks with optional snapping,
// and either a number box beside it or a tooltip bubble — never both.
export * from './components/Slider';
// State page shell — illustration + copy + buttons for an area with no normal
// content (组件-State状态页.md). Every string comes from the caller.
export * from './components/StateView';
// Tooltip — one line of plain text explaining a control
// (组件-Tooltip文字提示.md). The dark surface, the 100ms delay with its skip
// window, the disabled-trigger hot zone and the top overlay tier are baked in;
// the copy is a prop. `TooltipProvider` is optional (app root, shared skip).
export * from './components/Tooltip';
// Selection family — Checkbox (pick several, travels with the form), Radio
// (pick one from a visible set) and Switch (standalone setting, applies
// immediately) per 组件-Checkbox复选框.md §1's分工判定表. Sizes, the gray→brand
// state chain, the card shells and the touch rules are baked in; every string
// is a prop.
export * from './components/Checkbox';
export * from './components/Radio';
export * from './components/Switch';
// Tabs — peer content blocks in one area, switching changes WHERE you are
// (组件-Tabs标签页.md). Line type only; the brand indicator slide, the
// overflow fade + keep-visible scroll and the touch rules are baked in; every
// label is a prop. Same content shown a different WAY is the Segmented below
// (判别表 in 组件-Segmented分段控制器.md §1).
export * from './components/Tabs';
// Segmented — the same content shown a different way, applied immediately
// (组件-Segmented分段控制器.md). The translucent track + sliding thumb, content-sized
// segments (equal in block mode) and touch rules are baked in; every label is a prop.
export * from './components/Segmented';
// Badge — 「is there anything new」,「how many」and「which source」, in five
// forms: the corner count, the corner dot, the standalone number after a
// label, the unread dot in a list row's own column, and the 溯源角标 inside
// running text (组件-Badge徽标.md). One 16px size, the semantic colors, the
// no-99+ rule and「0 shows nothing」are baked in; only the citation form is
// clickable — everywhere else the click belongs to the host. What says「what
// this is」is the Tag below (判别表 in Badge §1).
export * from './components/Badge';
// Tag — one word stuck on an object: what it is, what state it is in
// (组件-Tag标签.md). Light tint + dark text only, the five semantic colors plus
// the two frozen exceptions (审批中 blue / 技能 purple), display / closable /
// checkable; a display tag deliberately has no hover, since it is not a button.
export * from './components/Tag';
// Breadcrumb — where the current page sits in the structure
// (组件-Breadcrumb面包屑.md). The collapse rules, the 96px name cap and the
// ellipsis menu are baked in; the page passes the full chain and the copy.
export * from './components/Breadcrumb';
// Select — pick one or several values from a given list and show the pick in
// the box (组件-Select选择器.md). The trigger is the Input shell; the panel
// (shell, 32px rows, groups, radius ladder) is shared with Dropdown below via
// shared/menuSurface.ts. Every string (placeholder, empty / loading copy, a11y
// labels) is a prop.
export * from './components/Select';
// Cascader — follow a hierarchy to one or several values
// (组件-Cascader级联选择.md). It reuses Select's trigger and menu surface, then
// adds desktop columns, phone drill-down, path values, strict selection,
// search and lazy children. Copy and data stay with the caller.
export * from './components/Cascader';
export * from './components/DatePicker';
// Dropdown — a set of related ACTIONS behind one trigger; picking runs it and
// the trigger never changes (组件-Dropdown下拉菜单.md). Danger rows, disabled
// rows, toggle rows, one submenu level and click / hover triggering are baked
// in; confirmation stays the caller's (`useConfirm` in `onSelect`).
export * from './components/Dropdown';
export * from './components/TreeNavigation';
// Pagination — cut a long list into pages for finding, comparing and coming
// back (组件-Pagination分页.md). The ellipsis rule, the brand-tinted current page,
// the always-present pager, the jumper past 10 pages and the phone's simple
// type are baked in; every string comes in through `locale`.
export * from './components/Pagination';
