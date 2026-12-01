# Code Review Report

**Feature**: 旧 JWT 默认拒绝与网页退出修复  
**Review scope**: 后端默认策略、两 SPA 身份恢复、共享认证 SDK 退出清理、回归与设计同步  
**Base branch**: 当前修复分支的前一提交 `5ebcdd9fbc`，发行线为 `feat/3.1.0`  
**Branch**: `codex/fix-tenant-model-availability-20261201`  
**Changed files**: 12（含本报告）

## 现场证据与原因

116 后端日志中，同一来源在 20:19:46 调用 `/api/v1/auth/session` 返回 401，随后 `/api/v1/user/info` 返回 200；退出时 `/api/v1/auth/csrf` 也返回 401。用户给出的业务码为 10656，原因 `legacy_web_token_rejected`。

只读查询确认运行配置 `platform_auth.enabled=true`，`reject_legacy_web_tokens=false`，`mobile_cutover_ready=false`。YAML 未显式设置后两个字段，运行值与旧代码默认值一致。旧固定名 Cookie 为 HttpOnly、Path `/`。

新会话接口按已确认设计只接受平台会话及定向旧 DSH 桥接。普通旧 JWT 没有平台 Session/Refresh/CSRF，但在旧默认策略下仍被普通业务身份接口接受。Client 初始化完成后不检查是否取得有效 Session 就启用用户查询；退出清空缓存后仍会重查用户信息，使 200 响应恢复旧身份。Platform 也存在同样的初始化判定遗漏。

共享 SDK 未取得 Session 时仍索取新平台 CSRF，因而不能到达旧 Cookie 的清理适配器。Client 远程退出失败分支又依赖可能尚未加载的 `bsConfig.host`，造成警告后继续停留账户页。

## 变更

1. 用户确认改为默认拒绝普通旧 JWT。`reject_legacy_web_tokens`、`mobile_cutover_ready` 默认均为 `true`，保留原部分切换校验、最低手机版本与旧 DSH 定向例外。明确同时显式设置两个字段为 `false` 仍可保留切换前协议。
2. 两 SPA 仅在会话恢复成功后查询身份；Client 会话被清除后禁用查询和缓存身份回填，匿名状态不会永久显示加载。
3. 无平台 metadata、无选中 sid 的普通退出使用既有 `/user/logout` 清理旧 HttpOnly Cookie；有效平台会话继续原 CSRF 保护的撤销路径，全部退出不走这一普通旧 Cookie 分支。
4. Client 退出失败使用与成功分支相同的管理端入口，保留现有第三方退出跳转。

## Summary

| Dimension | High | Medium | Low | Status |
|-----------|------|--------|-----|--------|
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 0 | 0 | PASS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync (design.md) | 0 | 0 | 0 | PASS |

核对了普通浏览器、旧 DSH 桥接、手机 host 续票、跨标签退出、迟到身份请求和远程退出失败。未新增认证豁免、JWT 自动升级、Cookie 扫描或平台 CSRF 绕过；未修改签名秘密、第三方 OAuth 协议和资源权限。

## 验证

- 后端 `test/platform_auth/`：149 项通过。新增默认拒绝、显式兼容配置、旧 DSH codec 例外和真实 HTTP 退出后旧 Cookie 被删除的验证。
- 共享 `api-client`：5 个测试文件、87 项通过。新增拒绝旧 JWT 后不请求平台 CSRF、直接清理旧 Cookie 的回归。
- Client `authStartup.test.tsx`：10 项通过。新增会话拒绝后即使用户信息可成功也不恢复身份、退出后不重新查询、配置未加载时退出失败仍跳转；保留跨标签和手机冷启动覆盖。
- Platform `userContextAuthSession.test.tsx`：2 项通过，覆盖失效会话不查询身份及有效会话正常查询。
- 新增回归先在修改前重现：Client 三项失败，SDK 旧 Cookie 清理失败；修复后通过。
- 全前端 `pnpm lint`、`pnpm typecheck` 通过；lint 仅保留未修改文件 `BatchTagDraftDialog.tsx` 的既有 unused-disable 警告。后端修改文件通过 Ruff 格式/lint，全部修改源码通过架构守卫，`git diff --check` 通过。

本机复用现有依赖，并将工作区包链接指向当前 checkout；没有安装依赖或修改锁文件。Jest/Vitest 的 DOM 测试进程将未构建的可选原生 canvas 视为不可用，未替换认证业务逻辑。

## 部署与验收

116 仅进行了日志和配置只读检查，未部署或修改用户 Cookie/会话。更新后的默认值需部署新后端才能生效；已有 YAML/env 显式覆盖时仍需核对。两 SPA 与后端应协调更新。

普通旧网页用户需要重新登录；仍使用旧 JWT/旧手机协议的客户端需升级或重新登录，旧 DSH 定向桥接仍按原校验链处理。真实用户刷新、退出及手机发布验收尚待部署后执行。

## Overall: PASS
