# DSH 登录返回地址与标签页隔离修复审查

**Feature**: DSH 浏览器登录及其他标签页会话变化
**Review scope**: URL 返回地址、SSO fallback、两套 SPA 的认证通知与请求拦截
**Base branch**: feat/3.2.0-alpha1 @ f765af282d31b748b65aaca4587b29ed6a4032c0
**Work branch**: codex/dsh-tab-login-return-20261211
**Changed files**: 34（含本记录）
**Track**: 认证热修；按现有认证设计及本次确认方案审查，无新增后端协议或数据库迁移。

## 问题与修复

原返回地址保存在同源共享 localStorage，其他标签页收到登录广播后刷新身份，可能先消费返回地址并跳到授权页，发起登录的标签页则进入默认工作台。

返回地址改由登录页 URL 的 return_to 携带，仅在当前登录落地页读取。URL 参数必须唯一、同源且不含用户名密码。外部 SSO 可能丢弃 query，使用本标签页 sessionStorage 的十分钟 fallback；显式无效参数不会使用 fallback。登录表单与启动落地读取同一目标，不再竞争消费。

其他标签页保留身份、页面与草稿，提示主动刷新并暂停交互；请求前检查共享会话选择，变化后拒绝业务请求、刷新与退出，迟到响应不能清除新账号凭据。Axios、流请求头及 EventSource URL 入口均检查。当前标签页主动登录／退出沿用原身份与缓存更新流程。

## Summary

| Dimension | High | Medium | Low | Status |
|-----------|------|--------|-----|--------|
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 0 | 0 | PASS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

## 验证

- 共享 api-client 全量：119 项通过，涵盖 URL 重复读取、跨标签存储隔离、SSO 过期、非法目标、漏收广播、远端退出及在途刷新竞态。
- Platform 定向回归：9 个文件、83 项通过，涵盖普通用户授权、管理页面权限、SSO、自定义路径、旧页面保留、迟到 401 及流请求。
- Client 定向回归：2 个文件、19 项通过，涵盖登录跳转、旧页提交及 SSE／EventSource 入口。
- api-client、Platform、Client 类型检查及 lint 通过。Platform 有一条既有无关警告：KnowledgePage/components/BatchTagDraftDialog.tsx:58 的 unused eslint-disable；未改动该文件。
- i18n 检查通过；中、英、日提示完整。两套前端生产构建通过。
- 每个变更文件执行 arch-guard，无发现；git diff --check 通过。
- Chrome 两个同源隔离标签加载本次真实认证模块，使用本地模拟 transport：旧 /label 标签无法读取另一个标签的返回地址；另一页登录 B 后，旧页仍为 A、路径与草稿不变，检查和退出均返回 session_changed，transport 调用数保持 1，B 的选择 Cookie 保留。原登录页重复读取的授权返回地址保持一致。

Client Jest 的现有本机可选 canvas 原生绑定缺失，验证时仅在临时启动脚本中使用 jsdom 支持的无 canvas 路径；未修改依赖或锁文件。浏览器临时页与服务已关闭。

## 验证边界

未部署 109，未使用真实账号提交客户端授权，未对接真实第三方 IdP。现有已发送请求及已建立长连接仍遵循服务端会话与权限校验；本次前端门禁不承诺撤回已经发送的写操作。未改变主分支或其他环境。

## Overall: PASS
