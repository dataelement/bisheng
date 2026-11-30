# Vibe 平台会话入口热修复

日期：2026-11-30（UTC+8）。分支：`hotfix/3.1.0-alpha1-fix`。
基线：最新获取的 `origin/main`，`9c1285c4234921b85a7b28f614289b51e29e9877`。

## 问题与修改

生产营销应用入口反复进入 `/admin`。统一认证已签发 `platform_access_<sid>`，而 app-proxy 仅提取旧 Cookie；平台恢复已登录身份后又返回原入口，构成循环。即使补齐凭据提取，后端原有旧 Redis 单登录校验也不能代表新平台 Session 的有效性。

- app-proxy 保持应用作用域 Desktop 凭据优先；网页按 `platform_session_hint` 精确选择 Access。无效选择或缺失目标 Cookie 不降级至旧 Cookie／其他会话；无选择标记时兼容旧 Cookie 和 Bearer。
- 已发布和预览入口的新会话统一调用 `PlatformSessionService.inspect`，执行真实撤销、期限、人员版本、待绑定状态检查；旧会话保留既有校验。
- 认证存储故障返回既有 `unavailable` 判定，不引导到登录页。正常身份仍须通过原资源可见性判断。
- HTTP／WebSocket 转发均过滤平台 Access、Refresh、选择标记及旧会话 Cookie，保留应用自有 Cookie，继续使用原 OBO 身份材料。

不新增接口、响应字段、依赖、数据库结构或部署配置。交付时未部署生产；发布修复需要同时更新 backend 与 app-proxy 镜像。

## 验证

新增 18 项参数化回归：代理 6 项，后端 12 项。代理通过真实 ASGI／HMAC／回环 WebSocket 链路验证凭据选择和 Cookie 隔离；后端使用非管理员身份及真实 SQLite 平台会话仓库、签发和撤销流程，权限动作由测试协作者控制。

- app-proxy 完整套件：**285 passed**，包括旧认证、预览、WebSocket 和新 Cookie 用例。
- 后端同一选择：热修复 **75 passed / 17 failed**；未修改 main **63 passed / 17 failed**。JUnit 用例 ID 对比：12 个新增用例全部通过，原 17 个失败集合完全一致，**无新增失败**。
- 这 17 项位于 `test_preview_entry.py`，当前基线的人员／角色查询夹具未完整指向测试 SQLite，报缺失 `user` 表；部分后续用例受该失败遗留上下文影响。本次保留原测试和断言，未把它们视为已通过。
- Ruff format/check、变更 Python 文件的 arch-guard、`git diff --check` 均通过。
- 不扩展为生产浏览器修复后验收、完整预览业务验收或 MySQL／DM8 行锁验收。

复现命令（各自工程目录，使用已安装 Python 测试环境）：

```sh
# src/app-proxy
python -m pytest tests/ -q
# src/backend；基线和热修复使用相同独立测试配置与同一组路径
PYTHONPATH=. python -m pytest \
  test/app_runtime/test_entry_authz_service.py \
  test/app_runtime/test_preview_entry.py \
  test/app_runtime/test_internal_app_proxy_api.py \
  test/platform_auth/test_platform_session.py -q
```

## Code Review Report

审查方式：按仓库 `sdd-code-review` 七维度对照原平台会话设计及热修复 diff 自审；没有新增权限协议或放宽授权。

| 维度 | 结论 |
| --- | --- |
| 边界条件 | PASS：缺失／无效选择不切换账号，旧凭据入口兼容 |
| 权限与认证 | PASS：新会话权威校验，普通用户可见性拒绝，撤销及待绑定拒绝 |
| 并发安全 | PASS：复用既有 Session 读取和锁顺序，不新增共享状态或认证缓存 |
| 信息泄漏 | PASS：平台凭据不进入应用容器，错误不暴露凭据 |
| 测试覆盖 | PASS_WITH_WARNINGS：18 项新增通过；17 项既有预览失败基线一致，真实部署验收待进行 |
| 代码风格 | PASS：Ruff 与 arch-guard 通过 |
| 文档同步 | PASS：更新原认证设计的消费端遗漏及处理位置 |

Overall: **PASS_WITH_WARNINGS**。警告限于上述已确认的测试基线和未部署验收边界。
