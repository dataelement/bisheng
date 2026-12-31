# F030 设计

需求见 [spec.md](spec.md)。

## 1. 工具组开关单独保存一条记录

在 `config` 表保存工具组记录，不改表结构：

| key | value | 含义 |
|---|---|---|
| `user-tool-availability:{tenant}:{user}:{tool_id}` | `"true"` / `"false"` | 已有：单个工具的设置。不再新增，继续读取 |
| `user-tool-availability:{tenant}:{user}:group-{group_id}` | `"true"` / `"false"` | 新增：工具组的设置 |

两种记录前缀相同，一次查询即可读出。现有代码只处理纯数字后缀，因此升级迁移（`adelete_true_where`、`ainsert_missing`）不会误读或删除工具组记录。

**没有采用「为组内每个工具各写一条记录」**：管理员以后新增的工具没有记录，会一直关闭，不满足 AC-12。

## 2. 判定顺序

```mermaid
flowchart TD
  A[工具所在组的使用方式] -->|自动启用| ON[已开启]
  A -->|用户自选 / 默认勾选| C{有工具组记录?}
  C -->|有| D[按工具组记录]
  C -->|没有| E[沿用 F006：单个工具记录，再到使用方式默认值]
```

迁移是否完成只影响最后一步（沿用现有 `is_opened` 的 `migrated` 参数）；工具组记录是用户升级后的操作，始终优先。

实现方式：`explicit_states()` 的返回值同时包含两种记录，工具组记录的键为 `group-{group_id}`。新增 `switch_of(explicit, tool_id, group_id)`，返回该工具生效的记录。`is_opened(mode, explicit, migrated)` 不变，调用方把 `explicit.get(tool.id)` 改为 `switch_of(...)`。

读取点共五处，全部改用 `switch_of()`：

| 位置 | 用途 |
|---|---|
| `tool/domain/services/user_availability.py` | `opened_ids`、`ensure_opened`、`is_opened_sync`，执行器、图像生成和 MCP 调用均经过这里 |
| `dsh/domain/services/capability_catalog.py` | 本页列表和输入框菜单 |
| `dsh/domain/services/work_capabilities.py` | 桌面端「工作」模式 |
| `linsight/domain/services/tool_assembly.py` | 日常模式和深度研究的工具装配 |
| `selfcheck/domain/checks/ws/chat.py` | 自检 WS-025 |

技能的记录使用另一前缀，不会出现工具组记录，规则不变。

## 3. 接口

`GET /api/v1/dsh/capabilities`：工具条目由单个工具改为工具组，新增 `tools`。技能条目不变。

```json
{
  "id": "tool-group:7", "resource_id": 7, "kind": "builtin",
  "name": "天眼查", "description": "企业信息查询",
  "availability_enabled": true, "availability_explicit": true, "usage_mode": "optional",
  "tools": [{"id": 71, "name": "搜索企业", "tool_key": "tianyancha_search_company",
             "description": "…", "opened": true, "trial": null}]
}
```

`PUT /api/v1/dsh/capabilities/{group_id}/availability`，请求体 `{"enabled": true, "scope": "group"}`。

- **路径不变**：已安装的桌面端监听 `/capabilities/<数字>/availability` 的成功响应来刷新工具（`bisheng-desktop/src/main/enterprise/chat-view.ts:596`）。
- **`scope` 必填**：工具 id 和工具组 id 都是数字，可能重复。旧页面的请求没有 `scope`，返回 422，不会被当成工具组 id 保存。

`POST /api/v1/dsh/capabilities/{tool_id}/trial` 不变，仍使用工具 id。

审计沿用动作 `availability`，对象类型由 `tool` 改为 `tool_group`。

## 4. 多节点滚动升级

旧节点不读取工具组记录。滚动升级期间，同一用户的请求可能落到不同版本的节点，开关结果可能暂时不一致；全部节点升级后恢复一致。回滚到旧版本后，工具组记录不起作用，用户恢复为以前的单个工具设置。

## 5. 界面

原型：[prototype/index.html](prototype/index.html)。布局沿用现有行样式和 `@bisheng/ui` 的 Switch、Tag、Tabs、Button。

图标为单色。内置工具组按第一个工具的 `tool_key` 对应用途图标，优先使用 `bisheng-icons`，缺少时使用 `lucide-react`；API 和 MCP 各用一个通用图标。未对应到的内置工具组使用现有的扳手图标。
