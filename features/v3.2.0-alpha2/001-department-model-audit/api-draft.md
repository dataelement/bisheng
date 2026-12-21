# 部门模型审计接口说明

日期：2026-12-15。目标：`feat/3.2.0-alpha2`，基线 `944a640b65f279e1813a707d45e4f8c09c0b630e`。

**状态：本工作区后端接口已实现并完成本地验证，尚未部署。** 本期仅后端。规则说明见 [需求发现与复评](discovery.md)。用户已确认部门之间不封顶、最近显式设置生效，以及企业根节点关闭时全员关闭。正式业务要求见 [spec.md](spec.md)。

## 通用约定

- 保留 OFF / METADATA / CONTENT 三档；部门配置增加 INHERIT。effective_mode 不会是 INHERIT。
- tenant_id 是租户内部 ID，department_id 是 department.id，不是外部组织编号。
- 管理端沿用现有登录、管理范围及策略修改权限，不新增保护或解除保护能力。
- 桌面沿用现有 desktop_principal 认证，服务端只按本人当前主部门计算；兼属不参与，缺少当前租户内有效主部门时用企业默认。
- 企业根节点 OFF 表示“关闭全企业审计”，所有部门 OFF、覆盖项保留。企业开启后，部门按最近显式设置生效，无覆盖则继承。
- 模型请求无需新增字段或请求头，无需传策略版本、部门或模式，旧客户端不因本功能被拒绝。
- 管理端继续使用 version / expected_version 防止配置互相覆盖，operation_id 保证保存重试幂等。这些字段不进入桌面模型请求。
- 管理端返回沿用现有封装，后文示例展示 data：

```json
{"status_code":200,"status_message":"SUCCESS","data":{}}
```

## 接口一览

| 方法 | 路径（前缀 `/api/v1`） | 用途 |
|---|---|---|
| GET | `/dsh/admin/model-audit/settings` | 已有，读取企业设置 |
| GET | `/dsh/admin/model-audit/settings/departments` | 新增，读取部门树、搜索和配置 |
| PUT | `/dsh/admin/model-audit/settings/{tenant_id}` | 已有，扩展为企业及部门增量保存 |
| GET | `/dsh/model-audit/policy` | 新增，只读本人有效模式，供桌面提示 |

两个现有模型入口 `/dsh/chat/completions`、`/dsh/responses` 保持原请求协议，仅内部采集逻辑改用主部门策略。无需独立预览 API、版本校验 API 或解除保护 API。

## 1. 读取企业设置

`GET /api/v1/dsh/admin/model-audit/settings?tenant_id=1`

tenant_id 省略及管理范围规则沿用现有行为。返回保持已有结构：

```json
{"mode":"CONTENT","version":12,"content_available":true}
```

mode 为企业默认。content_available 是现有正文加密准备情况；保留现有启用 CONTENT 时的校验。不新增 can_release_protection 等字段。

## 2. 部门树与搜索

`GET /api/v1/dsh/admin/model-audit/settings/departments`

| 参数 | 约定 |
|---|---|
| tenant_id | 同设置读取 |
| parent_id | 可选，省略读取企业下顶层部门，指定读取直接下级 |
| keyword | 可选，非空时按部门名称搜索并返回祖先路径，与 parent_id 互斥；最长 128 字符 |
| cursor | 可选，稳定排序的不透明分页游标 |
| limit | 默认 50，范围 1—100 |

```json
{
  "version": 12,
  "items": [
    {
      "department_id": 42,
      "parent_id": null,
      "name": "财务部",
      "has_children": true,
      "configured_mode": "METADATA",
      "effective_mode": "METADATA",
      "inherited_from": null,
      "path": [{"department_id":42,"name":"财务部"}]
    }
  ],
  "next_cursor": null
}
```

configured_mode 表示本部门原始选择，无覆盖时为 INHERIT。继承时 inherited_from 返回实际提供模式的来源：`{"type":"TENANT","id":1}` 或 `{"type":"DEPARTMENT","id":42}`，显式配置时为 null。

企业 OFF 时 effective_mode 统一 OFF，原 configured_mode 仍保留；inherited_from 只描述配置继承来源，不用它表示企业整体关闭。

path 为企业以下至当前部门的祖先链，支持搜索显示匹配路径。只返回同租户、有效且可配置的部门；搜索结果不是完整子树。version 仍是保存配置的修订，不引入组织版本或强制刷新协议。

“同租户”指组织模块判定的业务所属租户，兼容挂载租户，不直接等同于 Department.tenant_id 存储值。企业根部门由企业配置行代表，不重复作为可单独覆盖的部门返回；其直接业务下级的 parent_id 归一为 null。分页按 department_id 升序，搜索通配符按字面量处理。

平台编辑预览为本地草稿展示：从已获取节点配置推算当前可见节点，撤销不调用写接口；如祖先数据未加载，先获取必要节点再展示预览，不假装已知隐藏全树的结果。

## 3. 增量保存

`PUT /api/v1/dsh/admin/model-audit/settings/1`

```json
{
  "operation_id": "f714a36b-0254-41fa-ae5e-c69a776a1b6a",
  "expected_version": 12,
  "mode": "CONTENT",
  "department_changes": [
    {"department_id":42,"mode":"CONTENT"},
    {"department_id":43,"mode":"INHERIT"}
  ]
}
```

- operation_id / expected_version 沿用已有约束，幂等比较扩展到完整请求载荷。
- mode 可省略，表示不修改企业默认；department_changes 可省略，表示不修改部门。至少提交一项变更，单次最多 100 个部门，重复 ID 拒绝。
- 部门提交 OFF / METADATA / CONTENT 表示保存显式覆盖，INHERIT 表示删除该部门覆盖；显式与上级相同也保留。
- 企业及全部部门变更原子保存，任一项越权、跨租户、不存在、无效或违反 CONTENT 加密要求，整批拒绝。
- 仅变更提交的部门，隐藏/折叠/未修改部门保持原值。企业 OFF 不清空任何覆盖。
- expected_version 过期返回已有配置冲突错误；同操作键同载荷重试返回原结果，同键不同载荷拒绝。
- 成功保存修订加一，幂等重试不再增加。返回企业 mode/version/content_available，与第 1 节一致；部门行可重新读取。
- 旧调用仅提交 operation_id / expected_version / mode 继续有效，更新企业默认但不清空部门覆盖。
- 企业与部门写入均沿用 alpha2 当前 change_admin 的配置权限，不自行给部门管理员或租户管理员增加权限。
- department_changes 不接受企业根部门 ID；根节点只能通过企业 mode 更新，避免与全企业关闭语义冲突。

## 4. 读取本人有效模式

`GET /api/v1/dsh/model-audit/policy`

沿用桌面认证，不接受目标 tenant_id/user_id/department_id，原生 JSON：

```json
{"effective_mode":"METADATA"}
```

不返回完整组织配置，不提供 policy_version。桌面可按 OFF/METADATA/CONTENT 显示对应提示，账号切换或页面恢复时重新获取；无需把返回值回传给模型请求。查询失败不能展示为确定的 OFF，应沿用 DSH 读取失败错误。

本接口仅服务提示。实际采集始终在服务端重新读取策略，不依赖桌面缓存。提示在刷新前可能滞后，这是去掉提示一致性版本握手后的明确边界；不因此阻断模型调用。

## 5. 服务端实际执行

1. 现有模型请求认证后，使用认证租户、账号及有效主部门，在采集开始时解析本轮模式。
2. 企业 OFF 全员 OFF；否则主部门显式设置优先，继承时逐层向上找，最后回退企业默认。部门之间不封顶。企业根节点指企业配置行，不是任意顶层业务部门。
3. 固定本轮采集模式，企业或部门修改只影响保存生效后进行采集模式判定的新请求；不会在一次流式输出中途切换采集范围。保存前已确定模式的请求可继续完成采集并异步写入原有记录。
4. 本轮 OFF 不新增该请求的模型审计元数据和正文；本轮 METADATA 只采集原有元数据；本轮 CONTENT 复用现有原文采集与加密存储。
5. 策略或所需组织关系读取异常时，本次模型调用继续、本轮按 OFF 降级，不采集模型审计元数据及输入回复正文，不回退企业模式或旧策略；尽力记录无正文的读取失败证据，证据记录失败不阻断调用。不修改已保存配置，敏感词检查仍按独立规则处理；本人模式查询失败则返回错误。没有客户端版本错误、强制升级或新增模型请求拒绝机制。
6. 标题、点赞反馈等入口同样核对并采用主部门有效策略；敏感词检查及 OFF 下已有检查记录的规则保持原逻辑。
7. 历史正文不因配置变化而删除，历史查阅权限及留痕沿用现有机制。

## 错误与验证

沿用现有平台认证/权限拒绝、保存冲突、参数错误和加密不可用（26135）语义；新增部门无效等错误如有需要在设计阶段按现有规范分配，本文不预占数字码。桌面本人策略读取使用 DSH 原生 HTTP 错误封装。

验收覆盖主部门与兼属分离、继承和独立设置、企业 OFF 恢复、增量保存和并发幂等、跨租户拒绝、部门调动/移动、模型两个入口与流式输出、标题/反馈和敏感词路径。本地验证结果见 [验证与代码审查报告](code-review.md)；不等同于真实 MySQL/DM8 或部署环境验收。


## 实施与联调说明

- 分支：`codex/alpha2-department-audit`，基于 `feat/3.2.0-alpha2@944a640b65f279e1813a707d45e4f8c09c0b630e`。
- 新表由现有 schema 升级发现并创建，无旧数据回填。部署前按标准 schema 升级流程创建新表，并同步升级 API/worker 后启用部门覆盖。
- 本人模式查询不接受任何 query 参数；传目标账号或部门参数返回 DSH invalid_request（HTTP 400），不接受通过参数查询别人。
- 保存无效/跨租户/根部门、无效父节点或游标时复用 26131；配置冲突和权限拒绝沿用现有错误；结构校验失败沿用管理端原有参数验证行为。
- 当前提供纯后端实现与接口契约；平台和桌面界面由其他开发者接入。
