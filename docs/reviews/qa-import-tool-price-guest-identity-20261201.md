# QA 首次导入、工具价格继承与免登录运行身份排查

日期：2026-12-01（Asia/Taipei）。代码基线：`feat/3.1.0`，`19473f5935`。部署核对：116 的 `bisheng-test-backend` / worker，`langchain-milvus==0.3.3`、`pymilvus==2.6.15`，与本地回归依赖一致。

## QA 首次批量导入

结论：字段并非 Excel 源数据遗漏，而是实例缓存的集合字段列表为空，导致上游序列化过程过滤掉元数据。

调用链为 `insert_qa_celery` → `QA_save_knowledge` → `MilvusFactory` → 项目 `Milvus.add_texts` → 上游 `add_embeddings` → `_prepare_insert_list`。`QA_save_knowledge` 明确构造包含 `file_id` 的元数据。

原有字段刷新在 `add_texts` / `aadd_texts` 入口执行，仍存在以下时序：

1. 当前实例初始化时集合不存在，`self.fields=[]`。
2. 写入入口检查时集合仍不存在，字段刷新跳过。
3. Embedding 计算期间，另一个 worker 创建集合。
4. 上游发现集合已存在，跳过 `_init` 和字段提取。
5. `_prepare_insert_list` 按空字段列表过滤掉 `file_id`，Milvus 拒绝写入；QA 调用方记录为失败。

修复将字段刷新放到 `_prepare_insert_list`，即上游建集合判断之后、序列化之前；同步、异步及预计算向量写入均经过此处。已有字段快照无需额外 RPC；真实的 schema 读取异常直接向上传递，阻止缺失元数据的插入。没有修改集合 schema、字段可空约束或历史 QA 数据。

回归在未修复代码上稳定复现 4 项失败，报 `Insert missed an field file_id`；修复后相关 25 项通过，包括同步/异步、预计算向量、8 个并发写入任务、schema 读取失败、ORM 兼容及检索参数回归。测试保留上游实际的向量写入与元数据序列化逻辑，使用内存客户端模拟远端集合的出现，不代表真实 Milvus 服务或 Excel 全链路验收。116 未执行测试导入或重试历史失败数据。

## xinzeng 工具价格

116 查询结果：

| 项目 | Root（admin） | xinzeng（租户 71） |
|---|---|---|
| 代码执行器 ID | 6 | 3358 |
| 原始工具价格 | MONEY / USD / 1 美元 / 1 次 | MONEY / USD / 1 美元 / 1 次 |
| 工具价格版本 | 1 | 1 |
| 积分设置 | 已保存，版本 14 | 无保存行，使用租户默认值 |
| 积分计价币种 | USD | CNY |
| 积分单价 | 0.001488 USD | 0.01 CNY |
| 美元兑人民币汇率 | 6.721 | 6.72 |

原价复制正确；不同的是每租户独立的积分换算设置。F001 积分扣费扩展 `spec.md` AC-08 规定工具原价只复制一次，AC-10 / AC-14 规定按调用租户自己的币种、积分单价与汇率换算。F016 规定未保存租户使用默认汇率 6.72，不自动跟随 Root。未修改金融配置或将独立换算改成动态继承。

代码依据：`dsh/domain/repositories/tool_pricing.py:acopy_for_child_tools`、`dsh/domain/repositories/credit_setting.py:effective`、`dsh/domain/services/tool_pricing.py:compute_tool_charge`。

## 工作流免登录运行身份

工作流 `57c6fbbd19d14716829c70ee5b5e3698`（1111）属于租户 69，负责人 `wangxinlei3`（841），已上线。其访客设置为 `enabled=true, user_id=null`，表示跟随全局默认账号 `admin`（3），并不自动跟随工作流负责人或当前登录管理员。

通过现有权限应用入口查询验证：

- `wangxinlei3`：本租户有效成员为 true，全局超管为 false，本租户管理员为 true，`_is_forbidden_operator` 为 true。
- `admin`：不属于租户 69；仅属于 Root。
- 搜索 `wangxinlei3` 的候选结果仅返回被固定回显的默认账号 `admin`。
- 匿名读取 `/api/v3/flows/57c6fbbd19d14716829c70ee5b5e3698`，实测 HTTP 403 / 业务码 26403。

两个原因叠加：`guest_link.py` 的候选和新增保存校验主动排除全局超管、租户管理员；但默认/历史已配置账号会被固定保留用于回显。`guest_policy.py:_load_operator_payload` 在实际运行时严格要求账号是应用租户的有效成员，因此 Root 的默认 admin 无法用于该子租户应用。

现有规则下的可用配置是选择租户 69 的普通有效成员作为运行身份。允许本租户管理员作为新运行身份属于候选准入规则调整；本补丁保留现有规则及跨租户拒绝条件。没有修改分享配置、成员关系或授权关系。

2026-12-02 补充：用户已确认允许本租户管理员作为运行身份。后续补丁允许有效的本租户管理员出现在候选列表并保存，继续保留管理员权限提示；执行时仍要求本租户有效成员，不自动替换现有默认账号或应用分享配置。实现与验证见 [本租户管理员运行身份修复](./guest-tenant-admin-operator-20261202.md)。上文为 2026-12-01 排查时的部署现状。

## 验证与审查

QA 定向回归：

```text
pytest test/core/test_milvus_fields_reload.py \
       test/core/test_milvus_orm_compat.py \
       test/core/test_milvus_ef_topk.py \
       test/knowledge/test_milvus_relevance_score.py -q
25 passed
```

额外合跑 `test/public_endpoints/test_guest_link.py` 与 `test/dsh/test_tool_pricing.py`：46 passed / 2 failed。两项失败分别是 `test_specified_user_overrides_default`（测试身份未隔离真实角色读取，触发 SQLite 连接配置错误）及 `test_use_check_rereads_switch_and_raises_26403`（仍使用已退役的 `use` 权限动作）。在未修改工作区 `e21beaf8f0` 以相同命令复测同样两项失败，40 passed / 2 failed；其 public_endpoints / permission 受测代码与发行基线相同。新增的 6 项回归全部通过，未借本次修复扩大权限范围或修改既有失败用例。

Ruff format/check、架构守卫及 `git diff --check` 均通过。

按 `sdd-code-review` 热修流程审查生产逻辑 diff：

| 维度 | High | Medium | Low | 结果 |
|---|---|---|---|---|
| 边界条件 | 0 | 0 | 0 | PASS：空字段、已存在字段及读取失败路径已覆盖 |
| 权限与认证 | 0 | 0 | 0 | PASS：不改变身份、授权或租户范围 |
| 并发安全 | 0 | 0 | 0 | PASS：刷新移至共享序列化入口，覆盖集合在 Embedding 期间出现的时序 |
| 信息泄漏 | 0 | 0 | 0 | PASS：不新增敏感配置输出或凭据 |
| 测试覆盖 | 0 | 0 | 0 | PASS：QA 定向 25 项通过；扩大范围后的既有失败已对照基线记录 |
| 代码风格 | 0 | 0 | 0 | PASS：复用现有封装，删除过早的刷新入口与错误吞并 |
| 文档同步 | 0 | 0 | 0 | PASS：更新 RAG 架构文档的并发写入说明 |

结论：QA 热修 PASS。业务部署、真实 Milvus 并发 Excel 导入验收和历史失败 QA 重试尚未执行。
