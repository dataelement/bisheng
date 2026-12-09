# 全新部署验收清单与自检检查项

本目录按版本存放两份清单，两份清单使用同一套编号：QA 的全新部署验收用例（`E2E-xxx`）和产品内系统自检的检查项（`INF-/IAM-/MDL-/KB-/APP-/WS-/OPN-xxx`）。QA 维护「验什么」，研发维护「产品内怎么查」。后端用 `checks.json` 注册自检项，并用单元测试与它双向校验（F001 design 决策 2）。

| 文件 | 内容 | 主要维护者 |
|---|---|---|
| `<版本>/e2e.json` | 验收用例 `cases`、技术检查项 `tech`、运维自检项 `ops`、用户旅程 `journeys`、可选用例分组 `opt_groups` | QA |
| `<版本>/checks.json` | 可选检查组 `groups`（12 个）和自检检查项 `items`（每个 `tech` 条目一项） | 研发，部分字段跟随 QA |
| `validate.py` | 校验一个版本的两份文件是否一致 | — |

## checks.json 字段归属

`items` 中的每一项与 `e2e.json` 的 `tech` 条目一一对应。`level`、`feature`、`cases` 三个字段从 `e2e.json` 抄过来，以 `e2e.json` 为准：QA 改了 `tech`，研发要同步这三个字段，`validate.py` 会报出不一致。

| 字段 | 含义 | 谁改 |
|---|---|---|
| `id` | 检查项编号，与 `e2e.json` 的 `tech[].id` 相同 | QA 新增编号，研发同步 |
| `title` | 给管理员看的名称，自检的选择、进度和报告界面都显示它。用管理员能看懂的中文写，最好不超过 20 个字，不写代码标识符，不写「探针」「冒烟」「层」等检查方式的说法（AC-46）。`validate.py` 和后端测试 `test/selfcheck/test_checklist_titles.py` 会检查 | 研发，产品确认 |
| `feature` | 技术描述，给 QA 和研发看，不给管理员看 | QA |
| `domain` | 所属领域，报告按它分节 | QA |
| `level` | `必备` 或 `可选` | QA |
| `cases` | 这一项失败时受影响的验收用例编号，至少一个；与 `tech[].covered_by` 相同，且对应用例的 `covers` 里要列出这一项 | QA |
| `group` | 可选项所属的可选检查组 `key`；必备项写 `null` | 研发，产品确认 |
| `tier` | 检查方式，只在研发内部使用，界面不展示（AC-46）。`probe`：只读的配置探针；`smoke`：调接口走一遍写操作；`ui`：在产品内运行 QA 的界面脚本；`browser`：管理员打开自检进度页时由浏览器执行并回传（design 决策 6，INF-028、INF-042、INF-043、WS-002、WS-005）；`ops`：产品内做不到，只能由运维自查（design 中称 external） | 研发 |
| `needs` | 依赖的其他检查项编号，执行器按它排拓扑；依赖失败时本项跳过 | 研发 |
| `preconditions` | 不是检查项编号的前置条件，写给人看，例如「已配置默认对话模型」 | 研发 |
| `est_seconds` | 预计耗时（秒），用于界面合计预计时间；`ops` 项在产品内不运行，写 0 | 研发 |
| `ops_key` | 运维才能改的配置键；本项失败时报告标「需要运维处理」并列出这个键（AC-34）。管理员能在界面改的配置写 `null` | 研发 |
| `fix_hint` | 给管理员看的修复建议 | 研发，QA 审 |
| `check` / `writes` / `reason` / `code_refs` | 实现说明：产品内怎么判定、冒烟会写哪些临时数据及如何清理、`ops` 项为什么做不到、可复用的代码位置 | 研发 |

`groups` 的每一项含 `key`、`name`（界面显示的组名）、`intro`（管理员能看懂的说明）、`detection`（系统检测开启状态的依据，由 `selfcheck/domain/groups.py` 实现，见 design 决策 13）。不设「其他」这类兜底组：新增的可选项必须放进已有组，放不进时新建一个有明确含义的组，并在 `groups.py` 里加检测函数。

`e2e.json` 的 `opt_groups` 是验收用例层面的可选分组，组名与 `checks.json` 的 `groups` 一致，并带同一个 `key`。用例层面没有「部署方式」「积分与额度」两组，这两组的检查项关联的是必备用例。

## 每个版本怎么维护

1. 复制上一版本目录为新目录，例如 `cp -r v3.2.0 v3.3.0`。
2. QA 在 `e2e.json` 中增删改用例和 `tech` 条目，保持 `tech[].covered_by` 与 `cases[].covers` 两边一致。
3. 研发在 `checks.json` 中同步新增或删除的条目，填写 `title`、`tier`、`group`、`needs`、`est_seconds`、`ops_key`、`fix_hint` 和实现说明。
4. 运行 `python3 docs/deploy-checklist/validate.py v3.3.0`，直到输出 `OK`。
5. 如果后端检查项注册有变化，运行后端的清单双向校验测试 `test/selfcheck/test_registry_matches_checklist.py`（F001 T008）。它要求每个必备、非 `ops` 的条目都已注册。
6. 把当前版本的 `checks.json` 复制到 `src/backend/bisheng/selfcheck/checks.json`。后端镜像只打包 `src/backend/`，运行时读这份副本；`test/selfcheck/test_runs_api.py` 在两份内容不一致时失败。

## v3.2.0 的来源

v3.2.0 由 `reports/deploy-checklist/e2e.json` 和 `reports/deploy-checklist/selfcheck/merged.json`（2026-12-09）迁入，迁入时做了三处改动。第一，原清单中有 13 个技术检查项没有关联任何用例，迁入时按「失败时影响哪个用例」补了关联，并同步写进 `e2e.json` 两侧：INF-012、INF-015、INF-016、INF-022、INF-027、INF-035、IAM-011、IAM-032、MDL-017、MDL-023、MDL-031、KB-002、OPN-003。第二，用例分组改名，与检查组一致：「客户网络入口」改为「网络入口」，「特定类型的模型」改为「可选模型」，「默认关闭的功能」改为「默认关闭的开关」。第三，`merged.json` 的 `external` 改名为 `ops`。

v3.2.0 共 232 项。必备 148 项，其中 138 项在产品内运行，10 项是 `ops`。可选 84 项，分在 12 个组。
