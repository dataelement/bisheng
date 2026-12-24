# F014 目录树可见性 · v3.2.0-beta2

| 步骤 | 状态 |
|---|---|
| [spec.md](spec.md) | ✅ 已评审 |
| [design.md](design.md) | ✅ 已评审 |
| tasks.md | ✅ 已拆解 |
| 实现 | ✅ 3 / 3 |

## 自检影响

只增加 Web 响应字段，不改变部署流程、配置和数据结构。新增检查见 [TC-KS-001 至 TC-KS-006](test-cases.md)。

## 任务

以下路径相对 `src/backend/`。

- [x] T001 后端测试。依赖无，配对 T002、T003。在 `test/knowledge/test_visible_child_folders.py` 使用真实 SQL、分批权限目标和六个 HTTP 入口验证空目录、文件、授权、批次、隔离、分页及变更重读。在 `test/e2e/test_e2e_visible_child_folders.py` 对照真实展开结果，适配 `test/knowledge_unification/test_space_abnormal_listing_api.py` 的分页替身。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06
- [x] T002 后端 Domain。依赖及配对 T001。在 `bisheng/knowledge/domain/repositories/knowledge_space_listing_repository.py` 按空间或直接父路径续查目录。在 `bisheng/knowledge/domain/services/knowledge_permission_service.py` 支持跨空间同批验证，保留原单空间检查。在同目录 `knowledge_space_service.py` 批量判定可见性并回填 Web 节点。运行 T001 和权限回归。
- [x] T003 后端 API。依赖 T002，配对 T001。在 `bisheng/knowledge/api/endpoints/knowledge_space.py` 对 mine、joined、department、list、admin/list、children 应用 T002 的节点装饰，保留原响应外层。验证六个入口和既有游标、管理端测试。

## 实际偏差记录

本地分支沿用版本前缀加连字符，避免 Git 与已存在的版本分支产生路径冲突。

## 验证与代码审查

基线 `origin/feat/3.2.0-beta2@d98380c5c3`。新增测试中七个用例先在基线上复现字段缺失。完成后合并执行相关 pytest，338 通过，4 失败，2 跳过。新增的十个本地用例全部通过。

| 验收标准 | 测试方法 | 本地结果 |
|---|---|---|
| AC-01、AC-02、AC-03 | `test_root_nodes` 五个列表、`test_continue_after_hidden_batch`、`test_children_match_expansion` | 通过 |
| AC-04 | 管理员和非管理员、受限身份、跨租户行、仅孙级可见、快照服务异常 | 通过 |
| AC-05、AC-06 | `test_mutations_and_nested_paths` 在 SQLite 创建、移动、删除并变更授权后通过 HTTP 重读，检查分页和混排 | 通过 |

四个失败均与改动前同名、同错误，涉及权限运行时上下文、普通用户共享资源列表、创建配额测试和创建人退出测试。架构守卫、Ruff 格式和 F821 通过。Ruff 全量检查存在基线已有的上传逻辑 B905。

`test/e2e/test_e2e_visible_child_folders.py` 的两个只读场景需要独立测试部署。配置 E2E_API_BASE、F014_TENANT_ID、F014_SPACE_ID 和 F014_MEMBER_TOKEN、F014_ADMIN_TOKEN。测试空间名称以 `e2e-f014-` 开头，根下唯一文件夹对两人可见，其子目录仅管理员可见。当前未配置该环境，故跳过。未验证真实 MySQL、DM8、OpenFGA。

### 代码审查

| 维度 | 结论 | 核查依据 |
|---|---|---|
| 边界条件 | 通过 | 根路径 NULL 和空串、深层精确路径、空集合与隐藏首批 |
| 权限与认证 | 通过 | 同一可见动作、权限快照、受限身份和租户范围 |
| 并发安全 | 通过 | 只读，判定结果局限于请求，未引入共享缓存 |
| 信息泄露 | 通过 | 隐藏目录不计入，授权异常向上传播 |
| 测试覆盖 | 本地通过 | 六项标准均有自动化验证，真实部署待验证 |
| 代码风格 | 通过 | 分层、格式与静态检查无新增问题 |
| 文档同步 | 通过 | 规格、接口、测试和变更记录对应 |

本次代码审查未发现新增阻断问题。
