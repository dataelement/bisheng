# 高敏写操作补齐审计记录

关联需求：2026-12-07 116 测试环境 admin 密码被改后的排查。排查发现约 20 个高敏写接口完全不写审计，管理员事后无法追溯「谁、什么时间、从哪个 IP、做了什么」。用户确认按「小功能」流程处理，第一类（完全不留记录）单独提交。
目标版本：`feat/3.1.0`。不增加数据库表或迁移。

前置提交 `0ccad219f2` 已完成两件事：审计记录取真实客户端 IP；写入审计时如果调用方没传 IP，由请求上下文自动补上。本需求新增的记录直接受益于这两项，不再单独传 IP。

## 验收标准

每条新记录都必须带上操作人 id 和名称、操作对象 id 和名称、请求 IP，并在备注里写明改了什么。业务操作失败时不写成功记录。审计写入失败只记日志，不影响业务操作。

| ID | 接口 | 记录的事件 | 可观察行为 |
| --- | --- | --- | --- |
| AC-01 | `POST /api/v1/settings/save` | `update_system_settings` | 保存系统配置后，审计页「系统管理」下出现一条记录。备注列出改动的顶层配置项名称，不写配置值（配置里可能有密钥）。 |
| AC-02 | `POST /api/v1/web/config` | `update_web_config` | 保存前端全局配置后出现一条记录。 |
| AC-03 | `POST /api/v1/workstation/config/daily`、`/config/linsight`、`/config/subscription`、`/config/knowledge_space` | `update_workstation_conf` | 每次保存出现一条记录，备注写明是哪一项配置。 |
| AC-04 | `PUT /api/v1/dsh/admin/credit-settings` | `update_credit_settings` | 保存积分和配额设置后出现一条记录。 |
| AC-05 | 组织同步配置 `POST`、`PUT`、`DELETE /configs` | `create_org_sync_conf`、`update_org_sync_conf`、`delete_org_sync_conf` | 每次增改删出现一条记录，对象名为配置名称。备注不写第三方凭据。 |
| AC-06 | `POST /api/v1/roles/{role_id}/menu` | `update_role`（沿用已有事件） | 修改角色菜单权限后出现一条记录，备注写「菜单权限」以及增删的菜单。 |
| AC-07 | 部门创建、修改、删除、彻底删除、恢复（`department.py` 中对应接口） | `create_department`、`update_department`、`delete_department`、`purge_department`、`restore_department` | 每次操作出现一条记录，对象名为部门名称。 |
| AC-08 | `POST /{dept_id}/members`、`DELETE /{dept_id}/members/{user_id}` | `add_dept_member`、`remove_dept_member` | 增删部门成员时出现记录，对象名为用户名，备注写明部门。 |
| AC-09 | `DELETE /{dept_id}/members/{user_id}/local-account` | `delete_local_account` | 删除本地账号时出现一条记录，对象名为被删账号。 |
| AC-10 | `POST /api/v1/user/regist` | `register_user` | 自助注册成功后出现一条记录，操作人为新注册的用户。 |
| AC-11 | `GET /api/v1/audit/export/data`、`GET /api/v1/audit/session/export/data` | `export_audit_log`、`export_session_log` | 导出审计日志或会话记录时出现一条记录，备注写明筛选条件。 |
| AC-12 | `POST /api/v1/chat/messages/export`（`conversation_export.py`） | `export_chat` | 导出会话时出现一条记录。 |
| AC-13 | 租户修改、配额修改、删除、重新启用（`tenant_crud.py`） | `tenant.update`、`tenant.quota_update`、`tenant.delete`、`tenant.enable` | 每次操作出现一条记录，单租户部署下这组事件和已有 `tenant.*` 一样不在筛选项中显示。 |
| AC-14 | 授予、撤销租户管理员（`tenant_admin.py`） | `tenant.admin_grant`、`tenant.admin_revoke` | 每次操作出现一条记录，对象为被授予或撤销的用户。 |
| AC-15 | `POST /api/v1/llm/online` | `llm.model.online` | 模型上线或下线时出现一条记录，备注写明上线还是下线。 |
| AC-16 | 审批管理：路由增改删和排序、流程增删、删除场景（`approval_admin.py`） | `approval.route.create`、`approval.route.update`、`approval.route.delete`、`approval.route.reorder`、`approval.flow.create`、`approval.flow.delete`、`approval.scenario.delete` | 每次操作出现一条记录。 |
| AC-17 | 审计页筛选 | — | 以上新增事件都能在审计页的「操作行为」筛选里选到，并按所属模块归类。中文、英文、日文文案齐全。 |

## 第二类：已有记录补全字段

116 近 60 天数据：`grant_resource`、`revoke_resource`、`update_resource_mode` 共 272 条只有操作人 id，操作人名、对象名全空；`update_user`（角色绑定变更）59 条连操作人都没有；问答库、成员调部门、个人技能等事件缺名称。第二类单独提交。

| ID | 范围 | 可观察行为 |
| --- | --- | --- |
| AC-18 | 所有审计写入 | 记录只带操作人 id、没带名字时，写入时按 id 从用户表补上用户名。系统触发（id 为 0）不补。 |
| AC-19 | 资源授权、撤权、改权限模式 | 对象名为资源的显示名称。服务账号操作时不得把服务账号 id 当成同号用户。 |
| AC-20 | 角色绑定变更（`user.role_bindings_changed`） | 由管理员操作触发时记录该管理员；系统触发时操作人统一记为 0 和 `system`，原因如实填写；对象名为被改的用户名。 |
| AC-21 | 问答库新建、修改、启停、删除、导出 | 对象名为知识库名称。 |
| AC-22 | 调整成员部门 | 对象名为被调整的用户名。 |
| AC-23 | 知识库上传 | 上传文件夹时对象名为知识空间名称；没有任何文件上传成功时不写记录。 |
| AC-24 | 应用发布流水线（`app.release.*`、`app.meta_update`、`app.publish`） | 服务账号或审批触发的记录能看出真实发起人：写在操作人上，或写在记录的元数据里。 |
| AC-25 | 开放接口调用（`open_api.call`） | 记录的 IP 和其他审计记录一样取真实客户端地址，不是代理地址。 |

## 范围边界

- 第一类（AC-01 到 AC-17）只补「完全不写审计」的接口；第二类（AC-18 到 AC-25）补全已有记录的字段，两类分开提交。
- 品牌配置（`brand.py`）敏感度低，本次不做。
- 不改审计页的展示方式，不改已有事件的写法。
- 不回填历史缺失的记录。
