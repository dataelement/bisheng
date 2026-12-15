# F091 专家套件所需的开放接口与 MCP 工具

状态：已实现，待评审。日期：2026-12-14。

来源：中粮交付项目，二期「知源 SeedMind 专家」套件。需求依据：套件仓库 `laiyinyizao007/qwen-bisheng-expert` 的《专家套件 PRD（二期）》第三章 1 至 7 节。

**这些接口和工具是为专家套件开放的，不是通用的 MCP 能力。** 其他 MCP 客户端一般用不到；写入仍然要求租户打开个人令牌写开关，且令牌带 `knowledge:write`，开关打开后，MCP 专用位和员工自签位的令牌权限一致，都带写权限。

## 背景

F090 在 1130 线交付了回收站，并把建文件夹、标签、multipart 上传做成了「只对 HTTP 开放给个人令牌」。专家套件运行在千问办公里，只能走 MCP，所以二期套件需要的这些能力在 MCP 里缺了一大块。1130 线上的缺口如下：

| 缺口 | 现状 |
|---|---|
| 文件夹、标签 | 开放接口有，没有 MCP 工具 |
| 移动文件 | 开放接口没有（内部接口 `POST /knowledge/space/{id}/files/move` 有） |
| 创建、更新、上传 | #2953 一期只读时对个人令牌关闭，二期恢复 |
| `file_list` 的 `delete_status` | 没有，套件无法告知员工「该文件在删除审批中、正在删除」 |
| 回收站列表 MCP 工具 | 返回模型不接受 `server_time`，调用必然 `-32603` |
| 重复移入 | 已在回收站的对象再次移入返回 `direct` |
| 相同内容重复上传 | 静默返回已有文件，调用方无法区分 |

## 目标

1. 新增 5 个 MCP 工具：`bisheng_knowledge_folder_create`、`bisheng_knowledge_file_move`、`bisheng_knowledge_tag_list`、`bisheng_knowledge_tag_create`、`bisheng_knowledge_file_tags_set`，MCP 工具总数由 13 个变为 18 个。
2. 新增开放接口 `POST /api/v2/filelib/file/move`，与 MCP 工具共用同一个桥接函数，走和网页一致的变更流水线（审批、锁、审计）。
3. 恢复个人令牌对 `create`、`update`、`file_upload` 的写入（HTTP 与 MCP 一致），删除类 4 个仍然不对个人令牌开放。
4. `GET /api/v2/filelib/file/list` 和 `bisheng_knowledge_file_list` 对知识空间条目返回 `delete_status`（`pending` 审批中、`deleting` 删除中、`null` 正常）。
5. 修复 3 个缺陷：`RecycleListData` 增加 `server_time`；重复移入返回 `invalid`；上传结果增加 `already_exists`。

## 验收标准

| 编号 | 条件与结果 |
|---|---|
| AC-01 | MCP 注册表恰好 18 个工具，每个都有处理函数，`SOURCE_ALLOWLIST` 与开放接口路由一一对应。 |
| AC-02 | 只读个人令牌能看到 5 个读工具（含 `tag_list`），看不到任何写工具；带写权限的个人令牌能看到 9 个写工具，看不到删除类 4 个。 |
| AC-03 | 文件夹同目录同名创建返回业务错误；`file_tags_set` 超过 10 个或含非正整数返回 `INVALID_ARGUMENT`；文件未解析完成时返回 18074。 |
| AC-04 | `file_move` 逐项返回 `direct/pending/queued/invalid`，每次最多 50 项；不存在的对象该项 `invalid`，不影响其余项。 |
| AC-05 | 空间文件列表每个条目都带 `delete_status`；知识库（非空间）不使用该字段。 |
| AC-06 | `recycle_list` 经 MCP 正常返回，含 `server_time`。 |
| AC-07 | 已在回收站或正在删除的对象再次移入，该项 `decision=invalid`、`error_code=18074`；恢复路径不受影响。 |
| AC-08 | 空间里已有同名或同内容文件时，MCP 上传返回 `already_exists=true` 和取消、替换提示。确认前保留原文件和位置，禁止直接移动到上传目录。取消不变，明确替换后按页面流程处理。新建成功时为 `false`。 |
| AC-09 | `/file/move` 登记在 `knowledge:write` 的 scope 表里，`/file/move` 路由声明在 `/file/{knowledge_id}` 之前。 |
| AC-10 | 无数据库迁移，无新增配置项。 |

## 设计要点

- 新工具只在 `open_mcp` 层加处理函数和注册，业务全部复用既有的 `KnowledgeSpaceService`（`add_folder`、`get_space_tags`、`add_space_tag`、`update_file_tags`）和文件变更服务，不新增业务规则。
- `file_move` 使用既有的 `build_file_change_commands(action="move")` 和 `request_changes`，由 `bootstrap/open_api_knowledge.py:open_move_results` 统一封装，REST 与 MCP 共用。
- `delete_status` 由 `knowledge_space_recycle_repository.delete_statuses` 按页批量查询：回收站条目处于 `deleting` 的成员记为 `deleting`，未开始执行的删除变更申请记为 `pending`。
- 重复移入在 `request_recycle_mutations` 里用既有的 `locked_ids` 判定，GUI 与开放接口行为一致。
- MCP 知识空间重复上传以服务返回的暂存结果为准，确认凭据绑定调用身份、空间和目标目录，15 分钟内一次有效。其他路径的 `already_exists` 是开放层的标记：上传前先取文件表当前最大 id，上传后返回的文件 id 不大于它，就说明没有新建、返回的是已有文件。文件 id 单调递增，所以不依赖时钟；不比较文件名和时间（数据库和后端可能在两台机器上，时钟会有差，早期版本按创建时间判断，在 105 上误报过）。

## 验证

119 独立环境（1130 线镜像 + 本分支改动）上，套件仓库的 `scripts/test_phase2.py`：36 项通过、0 项失败、1 项阻塞（回收站已有同名文件时再传同名文件不会产生独立文件，无法构造恢复同名冲突，需要确认语义）。`test/open_mcp` 下 193 项用例通过，含本特性新增的 `test_suite_tools.py`。

## 待确认

1. 回收站里已有同名文件时再上传同名文件，返回的是回收站里同一个文件的 ID，而不是新文件；是文件多版本设计的预期行为，还是应当另建？
2. `already_exists` 现在由开放层按 id 判断；若服务层能直接返回「命中已有文件」，改为由服务层给出会更直接。
