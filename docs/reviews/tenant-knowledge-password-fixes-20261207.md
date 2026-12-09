# 四项租户知识与密码保护修复

用户已评审并授权修复原排查的 1—4，测试后合并到 feat/3.1.0 并推送。本修复分支从远端 0ccad219f2117b91a835d13e23c34c4c13611639 创建，按既有权限与租户合同处理四个缺陷；接口路径、请求响应、数据库结构保持原合同。

合入前远端推进到 dd265ded52619f193737eb12d373007284321010（审计补充），已同步该提交并重新执行修复与干净基线的验证；该审计提交的业务代码保留。

| 验收项 | 最终行为 | 实现位置 |
| --- | --- | --- |
| 1. 租户管理员查看他人空间文件详情 | 分段读取和列表/预览一致，同租户完整范围管理员可读；精确个人可见关系保持原语义 | knowledge_service / knowledge_file_visibility_service |
| 2. 超管密码重置 | 系统用户及部门成员入口隐藏；服务端刷新目标资格，拒绝重置自己或其他超管，拒绝前不解密、不写入 | Users / MemberTableView / user.reset_password |
| 3. 切视图读取知识空间 | 异步组装知识工具、排队续答按真实 Home 重建身份，执行上下文保留会话租户 | direct_run / run_send |
| 4. 切视图单文件问答 | 图片能力配置读取采用当前执行租户，覆盖单文件与文件夹问答共享链路 | knowledge_space_chat_service |

第 5 项多轮思考与工具调用保持原逻辑。后续独立联网搜索 405 未扩展到本次修复。

安全边界：详情分段显式选择业务 visible，检索、引用及个人订阅默认继续精确 visible。文件类型、所属空间、租户、投影状态仍经原业务适配器检查；收窄凭证不会获得管理员查看扩张。重置密码先验证管理对象归属，再按精确 user_id 读取全部存储租户中的角色编号，补齐 FGA 与合法 AdminRole 两种超管身份；禁用普通账号无需通过登录用的有效策略校验，保留原重置能力。本人改密仍验证旧密码。

回归覆盖包括普通授权用户、非创建者租户管理员、Root 超管跨管理视图、外空间/外租户文件、缺失投影、个人范围凭证、超管资格读取失败、自己/其他超管的重置请求、普通账号与禁用账号重置、本人改密、队列续答执行租户保留及单文件读图配置租户一致性。

## 验证

测试使用隔离 settings 和 SQLite / fake Redis / 外部服务替身；密码拒绝用例经过真实 FastAPI reset endpoint 和当前超管判定代码，验证拒绝前没有解密或写入。角色读取用例经过真实 SQLite 与租户过滤钩子，覆盖 Root 存储的超管绑定及禁用目标。DirectRunner 用例执行真实身份构造契约；读图配置用例执行真实执行租户一致性校验。

共享 Python 环境中的 agent 依赖较旧，初轮产生 FilesystemMiddleware.tools 接口错误；按 uv.lock 将依赖补到独立临时目录后重新测试，没有改项目依赖或共享环境。前端按冻结锁文件安装到本修复工作区。

验证结果：

- 后端定向 82 项通过，覆盖四项修复与排队续答。
- 后端扩大检查 302 项通过、13 项失败；干净的 dd265ded52 基线为 280 项通过、同样 13 项失败。失败用例集合及异常类型完全一致，无新增失败。
- 前端 7 个测试文件、23 项通过；包含普通成员原交互、两类超管识别和重置入口隐藏。
- platform 完整 typecheck 通过（1507 个 strict 文件）；完整 lint 为 0 error、1 个既有 BatchTagDraftDialog 的 unused-disable warning。
- Python 格式检查通过；本次新增测试 Ruff 通过。涉及的存量文件 Ruff 54 项告警/错误与干净基线逐条比较一致，本次未新增。
- 19 个代码文件经架构守卫，无 VIOLATION；两个密码类测试文件的 RULE-7 提示来自明确的假密码/假哈希测试数据，没有真实凭据。
- git diff --check 通过。

13 项基线失败的分布：退出后预览 2 项（旧 actor 替身缺 current_tenant_id）；citation 3 项（旧 fake_loop 缺 user_id 参数）；删除/清空 rehome 2 项（旧数据库/文件替身）；查询失败文案 1 项（现有脱敏引用与旧断言不同）；应用全量路由登记 2 项（现有响应类型装配失败）；工作流变量边界 3 项。它们没有归入本次四项修复，也没有把该扩大检查描述为全绿。

82 项定向命令（src/backend 下，使用锁文件依赖及 test extra）：

```bash
uv run --frozen --extra test pytest -q \
  test/knowledge/test_chunk_read_visibility.py \
  test/knowledge/test_knowledge_file_visibility_batch.py \
  test/knowledge/test_knowledge_space_chat_image_view.py \
  test/workstation/test_direct_run_knowledge_identity.py \
  test/user/test_admin_password_reset.py \
  test/role/test_effective_roles.py \
  test/linsight/test_planned_run_unified.py
```

## 七维合入审查

按 .claude/skills/sdd-code-review/SKILL.md 审查 diff 及调用方：

| 维度 | 结论 | 依据 |
| --- | --- | --- |
| 边界条件 | PASS | 空集合、缺失与外空间文件、无效投影保持原拒绝；可见范围先过滤再读分段 |
| 权限与认证 | PASS | 全部资源决策复用业务授权入口；普通用户和收窄凭证用例覆盖；超管保护在写密码前 |
| 并发安全 | PASS | 不新增共享状态或权限投影写入；沿现有会话租约与密码更新路径，执行上下文不改写人员 Home |
| 信息泄漏 | PASS | 不新增凭据、跨租户目录响应或堆栈返回；角色跨存储读取仅用于已经验证管理归属的精确目标 |
| 测试覆盖 | PASS | 后端定向 82、前端 23 通过；扩大检查与干净基线无新增失败，既有 13 项单列 |
| 代码风格 | PASS | Ruff 格式通过、无新增诊断；前端 lint/typecheck 通过；架构守卫无 VIOLATION |
| 文档同步 | PASS | 同步 F009 当前行为和已知坑；用户确认的四项范围与实现一致 |

本次不包含 116 部署或历史数据修复；真实 MySQL/DM8、浏览器与模型服务的部署后验收需与代码测试区分。

部署后验收顺序：以同租户非创建者管理员打开文件详情，核对预览、元数据、分段与版本；用无授权普通用户及外租户文件 ID 验证拒绝；在两处用户管理入口检查超管重置项不可见并直接请求接口确认拒绝；Root 超管切到子租户后分别执行会话知识问答、单文件/文件夹文本与含图问答，确认收到最终回答，再覆盖排队续答。本人改密需分别验证正确/错误旧密码，普通账号重置按原管理授权验证。

**审查结论：PASS。** 无新增 HIGH/MEDIUM；13 项既有扩大检查失败及实机验证范围已明确记录。
