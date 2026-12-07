# 验证记录

日期：2026-12-07。基线：`971c72e97fe4`（`origin/feat/3.1.0`）。本地修复分支：`codex/fix-member-role-edit-20261207`。

## 自动化结果

- 后端七个文件组合：**76 passed / 8 failed**，共 84 项。
- 精确基线工作区复制同一份新增回归文件，运行同一组合：64 passed / 20 failed。修复消除 12 个新增回归场景的失败，剩余 8 个失败 ID 与基线一致，**无新增失败**。
- 新增成员角色测试文件的 14 项均通过，覆盖真实 SQLite 角色绑定删除、重复存储副本、审计记录和现有 HTTP 端点往返。
- 前端 DepartmentPage 组件及通用确认框：**13 files / 61 tests passed**。最后补充只读权限提示后，受影响的 MemberExistingRoles 六项再次通过。
- 平台 `lint`、`typecheck`、工作区 `check-i18n` 均通过。lint 有一条原有、位于 BatchTagDraftDialog 的 unused-disable warning。
- 三个 Python 文件 Ruff 格式通过，新增测试 Ruff 全通过。两个原逻辑文件的既有 lint 分别为 90/26 条，与精确基线比较规则、消息和源码行，无新增 lint。
- 对所有变更文件逐一执行架构守卫，无输出、无 VIOLATION；`git diff --check` 通过。
- QA 用例表校验通过：八个唯一 ID，均八列，现场结果保持待执行。

后端组合：

```text
test/department/test_member_existing_roles.py
test/department/test_managed_tenant_members.py
test/department/test_member_nickname_edit.py
test/department/test_management_directory_scope.py
test/role/test_effective_roles.py
test/role/test_member_role_display.py
test/user/test_v300_role_read_compatibility.py
```

## 基线失败

`test_repeated_sso_snapshot_keeps_original_grants_and_does_not_seed_defaults` 的八组参数均在测试准备时尝试 mock 已不存在的 `login_sync_service.AuthJwt`，抛出 AttributeError；修复与基线结果一致。未改动 SSO 代码或通过排除用例掩盖结果。

## 验收覆盖

| AC | 本地证据 |
| --- | --- |
| AC-01 | 完整已有角色与列表对照、兼职上下文目录投影、前端不可再分配说明与作用范围展示 |
| AC-02 | 保存前后绑定完整快照一致；前端普通保存不发送撤销字段；既有昵称测试 |
| AC-03 | 主属及同租户兼职显式撤销、全部副本删除、审计角色与操作者、HTTP GET/POST/GET、二次确认 |
| AC-04 | 普通身份管理权拒绝、跨租户兼职、兼职限定管理范围、保护身份、伪造及冲突请求、新授予仍拒绝外租户私有角色 |
| AC-05 | 取消移除、失败保留草稿和确认、切换成员关闭旧确认、不可撤销角色只读、中英日键校验 |

## 验证边界

HTTP 测试使用真实 Endpoint/Service/Repository 和隔离 SQLite，认证通过依赖覆盖，部门权限使用公开 application 端口替身；这不是已部署环境的 E2E。没有连接真实 MySQL、DM8、OpenFGA 或进行浏览器现场验收。

未部署 116、未修改其账号和授权、未改动联网搜索配置或外发搜索密钥。现场验证清单见 [e2e-checklist.md](./e2e-checklist.md)。
