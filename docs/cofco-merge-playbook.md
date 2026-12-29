# 中粮分支合并手册

> **先读 [`release-trains.md`](release-trains.md)**:哪条是本期、哪条是下一批、往哪个方向合。
>
> **本文只记「每次合并都会冲突」的点**,以及合并后的检查清单。只冲突过一次的点不写进来,
> 按三方版本逐块解决即可。历史合并过程看 git log,不写进本文。
>
> **只在中粮线维护**(`feat/cofco-909-*`,经合并流向后续中粮分支),主版本分支不放这份文档。
> **每次合并结束都要更新本文**:新发现的必冲突点加进 §2,过时的点删掉,
> 结论变了就直接改掉旧结论,不要把两种说法并列。本文自身冲突时,取中粮这一侧。

---

## 1. 合并顺序

```
① 主线本期  → 主线下一批        (feat/3.0.0-beta1-batch1 → feat/3.0.0-beta1)
② 主线下一批 → 中粮下一批        (feat/3.0.0-beta1 → feat/cofco-909-3.0.0-beta1)
```

同一层先把主线合平,再合进中粮线:通用修复会以「已经适配好新底座」的样子进来,
留在中粮线上的冲突只剩真正的定制差异。**反方向合并一律禁止**:中粮代码不回流主线,
下一批的代码也不合回本期。

---

## 2. 每次必冲突的点

> 用法:合并中断后先 `git diff --name-only --diff-filter=U` 列出冲突文件,再对照本节处理。
> 除非本节写明,**不要整文件取某一侧**(`--ours` / `--theirs`),要逐块合并。

### 2.1 知识空间服务 `knowledge_space_service.py`(几乎每次都冲突)

**原因**:两条线都在持续改这个文件,中粮线在同一批方法里嵌了自己的逻辑。

**原则**:结构和通用修复取主线;以下中粮逻辑**一律保留**:

- 文件变更审批的隐藏过滤(未审批通过的文件不对其他人显示)
- 租户一致性守卫
- 文件夹统计用的分块 UNION 批量查询,不要退回「每个文件夹查一次」
- 部门空间不允许转为私密的守卫
- 空间详情里的下载开关(`download_action_enabled`)
- 权限判定统一走 `_check_action(...)`,不走已删除的旧接口

主线常见的冲突形式是**纯格式化或抽成公共函数**(例如 2026-09-18 把「可见即已加入」的判断
抽成 `_resolve_effective_subscription_status`)。这时取主线的写法,中粮这侧的注释可以留下。

### 2.2 主线新测试撞上中粮的守卫(每次合主线都会出现)

主线测试不知道中粮额外多出的几层,合过来就失败。处理原则:**给测试补上中粮的前提条件,
不要为了测试通过去放宽中粮的守卫**。

| 症状 | 原因 | 在测试里补 |
|---|---|---|
| `Context 'permission_runtime' not found` | 空间详情要查下载开关 | patch `get_f048_runtime`,返回的 `effective_actions` 里包含 `download` |
| `MagicMock can't be used in 'await' expression` | 检索路径多了文件变更审批的查询和名称投影 | 把 `project_mutation_retrieval_query` / `_names` stub 成直通的 `AsyncMock` |
| `positive tenant_id and user_id are required` | 可见性服务要求当前用户和当前租户是同一个正数租户 | 给 `login_user` 配上 `tenant_id`,并调用 `set_current_tenant_id()` |
| `knowledge_space_file_change_request` 表不存在 | 这张表只在中粮线上有 | stub `_list_file_change_excluded_ids` |

### 2.3 ⚠️ 中粮独有的配置被静默删掉(不冲突、测试也测不到)

**文件**:`docker/bisheng/config/config.yaml`,以及任何只在中粮线上有的配置段。

**原因**:三方合并分不清「主线从来没有这段」和「这段被删了」。主线没有中粮的配置段,
合并就按删除处理,**而且不出冲突**。代码里的默认值是关闭,所以丢了也不会报错,
只是功能悄悄失效。2026-09-17 合进 923 时,`knowledge_space_read_bypass` 就这样整段消失了。

**必须保留的中粮配置**(新增定制配置时同步加到这张表和守卫测试里):

| 配置 | 用途 |
|---|---|
| `knowledge_space_read_bypass` | 指定知识空间绕过读权限的白名单 |
| `sso_sync.gateway_hmac_secret` 的实际值 | 客户正在使用的部门/用户同步密钥;**主线上为空,中粮线必须保留原值** |

**防护**:守卫测试 `src/backend/test/cofco/test_cofco_config_customizations.py`,
加上 §3 第 ⓪ 步的全量比对。

新增独立Worker时也须对齐目标分支既有后端的环境变量；不要把来源分支的示例
`BS_SSO_SYNC__GATEWAY_HMAC_SECRET` 单独留在E+ Worker上，覆盖配置文件中的实际值。
`test/eplus/test_eplus_worker_lifecycle.py` 会检查独立Worker与API的环境一致性。

**前端代码同理,而且不一定发生在合并里。** 普通提交也会顺手「整文件取主线」:2026-09-18 发现
知识空间 AI dock 的引用条(勾选文件 → 输入框上方灰条、勾选即问答范围)被一个后端 fix 连带换成了
主线版本,主线从没有这段,等于直接删掉。

**别指望比对分支发现它。** 试过三种比对都不成立:拿上一条中粮分支当基准,它自己可能早已丢了
(这次 909 末端就已经和主线一致);拿「不在主线上的提交」当基准,中粮线和 3.0 主线血统不同,
命中几百个文件全是噪音。类型检查也未必兜得住:上游仍给被删的 prop 传值会报 TS2322,但调用方常带
`@ts-strict-ignore`,`pnpm typecheck` 看不见。

**后端定制同样会被静默删掉。** 2026-09-19 发现 F045 的两处部门空间逻辑在 2026-09-01 合并 3.0
时丢了:知识空间服务以主线文件为底重建,嵌在已有函数里的中粮片段没补回来。部门空间因此显示
建空间的超管为创建者,没有管理员的部门空间还能发起加入申请(没人能审批)。F045 自己的 20 个
测试只测部门空间服务,测不到「知识空间服务有没有调用它」。

**只能按功能守护。** 必须保留的中粮定制,每项配一个能直接判断「还在不在」的检查
(新增定制时同步加进这张表):

| 定制 | 检查(合并后在仓库根目录跑,输出 0 即丢了) |
|---|---|
| 知识空间 AI dock 引用条 | `grep -c selectedContent src/frontend/client/src/pages/knowledge/SpaceDetail/AiChat/KnowledgeAiBottomDock.tsx` |
| F045 部门空间显示管理员而非创建者 | `grep -c "never surfaces on a" src/backend/bisheng/knowledge/domain/services/knowledge_space_service.py` |
| F045 无管理员时拦住申请加入 | `grep -c "ensure_space_not_pending_admin(space.id)" src/backend/bisheng/knowledge/domain/services/knowledge_space_service.py` |
| F045 指定负责人实际授权 | 运行 `test/knowledge/test_department_space_admin.py`；主线 F048 会更新通用部门管理员路径，中粮指定负责人也必须通过 `sync_direct_space_user_permissions` 同步授权，不能保留旧 `PermissionService.authorize` 调用；更换时同步撤权或恢复原成员权限 |
| 技能说明气泡限高(字号-大 的 110% 缩放) | `grep -c "maxHeight: tooltipBounds.maxHeight" src/frontend/client/src/components/Linsight/Input/SkillSelector.tsx`，`useScaledMenuBounds` 按页面缩放换算可见高度，企业微信菜单和技能说明共用该视口计算 |
| F074 知识空间问答开放入口 | `grep -c "include_router(knowledge_answer_router_rpc)" src/backend/bisheng/api/router.py`；并运行 `test/open_api/test_knowledge_answer_auth.py` 的生产路由/scope登记守卫，避免同时丢掉路由和权限登记时旧矩阵静默通过 |
| F075 机器人调试入口与独立进程 | `rg -c 'robot-debug' src/frontend/platform/src/routes/index.tsx`；保留 `bisheng/eplus/debug_app.py` 和前后端显式启用开关；运行 `test/eplus/test_eplus_debug_app.py` 验证默认关闭、独立进程仅挂载调试路由、权限发现禁止 bootstrap，不能为了合并方便注册进正式 API |
| F086 部门 MOVE 的 MIXED 门禁与同步恢复 | 运行 `test/department/test_f086_move_mixed_recovery.py` 和 `test/permission/test_f086_move_mixed_gate.py`（2026-11-30 共25项通过）；保留先持久化失败门禁、再完整Owner校验恢复的顺序，不能用忽略FGA冲突代替校验；健康移动仍不增加恢复查询或限速 |
| QwenWork SSO 探针与 MCP 专用令牌 | 核对 `qwenwork_probe_router` 仍挂在 v1 用户侧路由、`personal_token_mcp_router` 仍挂在管理路由；运行 `test/sso/test_qwenwork_probe.py`、`test/open_api/test_personal_token_endpoints.py` 和 `test/open_api/test_personal_token_service.py`，确认探针的客户端限制、绑定时的登录校验和两类令牌独立吊销。 |

守卫测试:`src/backend/test/cofco/test_cofco_department_space_admin.py`(这两处调用)、
`src/backend/test/cofco/test_cofco_config_customizations.py`(配置)。

### 2.4 Alembic 迁移分叉(每次合主线都要检查)

**症状**:合并本身可能零冲突,但 `alembic heads` 输出两行。后端启动时发现多个 head 会
**直接拒绝启动**。

**原因**:中粮线上的 merge revision 只合并了当时的两个 head,主线之后新增的迁移会再次分叉。

**处理**:新建一个空的 merge revision,`down_revision` 填当前两个 head 组成的元组;
不要修改已有的 merge revision。909 当前 head 是 `f061_merge_cofco_909_f066_heads`；923
已用 `f062_merge_cofco_923_f068_heads` 合入 F068，并接续 `cofco_923_information_cursor`；
909 合进923后须保留该后续链，不能退回909的迁移头。

### 2.5 授权模型版本号与 checksum(主线改了模型就会冲突)

**文件**:`core/openfga/authorization_model_f048.py` 的 `MODEL_VERSION`,
以及 `test/permission/fixtures/f048_bench_contract.synthetic.json`、
`test/permission/test_f048_performance_contract.py` 里的 checksum。

**原则**:checksum **重新计算,不要挑选任何一侧**;如果两侧都改了模型,版本号另起一个新的。

```bash
cd src/backend && uv run python -c "
from bisheng.core.openfga.authorization_model_f048 import build_authorization_model_f048, authorization_model_checksum
print(authorization_model_checksum(build_authorization_model_f048()))"
```

计算结果写进 bench fixture 的 `authorization_model_checksum`,然后重新计算
`contract_checksum`(`scripts/benchmark_f048_permission_paths.contract_checksum`),
最后同步到性能合同测试的断言里。

**模型变了,部署就必须跑发布脚本**,见 §4。

### 2.6 前端信创视口修复

**文件**:溯源抽屉 `CitationReferencesDrawer.tsx`、`Markdown.tsx` 等涉及视口宽高的组件。

**原则**:高度用 `var(--bs-dvh,100dvh)`,宽度用 `var(--bs-vw,100vw)`,这是信创 webview 的修复,
**不能退回** `100dvh` / `100vw`;文案和 i18n key 取主线的。

**⚠️ 主线把尺寸抽成公共常量/函数时会静默退回。** 冲突只出现在原来那行 class 上;主线新建的
helper(2026-09-22 是 `citationUtils.ts` 里的 `resolveCitationOverlayLayout`)整段是新增,
三方合并直接采纳,里面的 `100vw` 不报冲突就进来了。**只扫本次合并动过的文件**(全仓扫会命中
几十处本来就没做过信创修复的组件,没有参考价值),有输出就对照 diff 判断是不是被换掉的:

```bash
git diff --name-only <合并前的中粮tip> -- 'src/frontend/**' \
  | xargs grep -n "100dvh\|100vw" 2>/dev/null | grep -v "bs-dvh\|bs-vw"
```

### 2.7 前端 i18n 文件 `client/src/locales/*/translation.json`

**常规处理**:两侧都在同一位置新增 key,双方都保留(注意补逗号)。

**⚠️ 必查同名命名空间**:两条线可能各自新建了同名的顶层块,合并后 JSON 只保留后一块,
**另一块的 key 会静默变成空**。这时 JSON 仍然合法,`pnpm check-i18n` 也照样通过。检查方法见 §3 第 ④ 步。

### 2.8 部门空间设置页与表单 hook

923 的部门管理员展示与909的部门空间禁选私有会改同一段详情加载逻辑。
必须同时保留 `departmentCreator`（`adminUserId/adminUserName`）与 `isDepartmentSpace`
（`departmentId/spaceKind`）的赋值、切换空间时重置和返回值；不能整段取一侧。
页面沿用 `KnowledgeSpaceAccessMode` 封装，保留923的权限行装饰及返回路径，
移除已迁入封装组件的旧确认调用，并复核600行上限。

### 2.9 知识空间问答服务 `knowledge_space_chat_service.py`(主线一动这条链路就冲突)

**原因**:中粮线为模型限流恢复重写了整条问答链路。主线的 `space_rag` 把检索、prompt、流式、
落库、结束事件全部内联在一个方法里;中粮线把渲染抽到 `_render_rag_response`,`space_rag` 只做
检索再委托,并在旁边多了一个 `recover_attempt`。三方合并对不齐,主线在这条链路上的任何改动都会
冲突,而且冲突块的位置会错位(主线 `space_rag` 的开头会去撞中粮的 `recover_attempt`)。

**原则**:结构取中粮,主线的行为改动**逐行搬进 `_render_rag_response`**,不要整文件取某一侧。
主线给 `space_rag` 新加的参数要同时加到 `_render_rag_response` 的签名和两个调用点
(`space_rag` 与 `chat_folder`)。

**⚠️ 结束事件的 message_id 会静默合错**:主线一次插入两条消息、用 `messages[1].id`;中粮线单独
插入回答、用 `answer_message.id`。主线改这个 payload 时这几行常常自动合并、不报冲突,合过来就成了
`messages[1].id`,而中粮线这个作用域里根本没有 `messages`。合并后必查:

```bash
grep -n "messages\[1\]\.id" src/backend/bisheng/knowledge/domain/services/knowledge_space_chat_service.py
```

输出非空就是合错了,改成 `answer_message.id`。

### 2.10 个人令牌和千问接入

合并旧批次和新批次时，对照 HTTP 的个人令牌标记、MCP 工具清单、签发范围及租户开关。保留旧批次的显式准入检查，按目标批次逐个登记已批准的新接口。持有 `knowledge:write` 的令牌仍须通过租户和目标对象权限检查，旧通用写入口继续按原权限合同处理。

保留 `/mcp-authorized` 的前端路由、回跳校验和三语文案。MCP 门面通过共享会话显式注入文件仓储，避免空间目录查询因缺少仓储失败。两侧都引入 `f279_pat_write_switch` 时核对迁移动作一致，沿用同一 revision，并保留下一批后续迁移。

### 2.11 知识空间上传和 PDF 解析

合并上传回调时，核对上传凭证到原文件名的映射和解析进度都保留。批量上传中目标目录失效时，应提示对应文件并刷新列表，其他文件仍能显示解析进度。回归用例见 `stageUploadFeedback.test.ts` 和 `test_recycle_upload_destination.py`。

合并上传、审批和重试逻辑时，保留接口上传来源和解析页数。上传类型校验通过后，网页和个人令牌上传都要把页数传给暂存服务，图片按一页计算。接口上传经审批后仍须跳过平台自动打标签，网页上传沿用空间配置。同目录和跨目录替换 PDF 都要重新统计页数。回收站恢复原文件时复用原页数。核对 `test_file_change_upload_executor.py`、`test_space_replace_parent.py` 和 `test_space_recycle.py`。

回收站与文件审批共用变更接口。合并时核对恢复申请仍支持同意和拒绝，只有当前审核人且非申请人能看到待审核入口。清理无剩余版本的文档时保留 `synchronize_session=False`，避免达梦批量删除触发多行 `RETURNING INTO`。

---

## 3. 合并后检查清单

按顺序执行；前端本地验证按第③步的用户约定交给镜像构建阶段，其余项不能省。
同一中粮发布线从旧批次合入新批次时，即使可以 fast-forward、没有冲突，也须执行本清单；
以快进前的目标分支 tip 为检查基准，不因没有合并提交而跳过定制与迁移检查。

**⓪ 查被静默删掉的中粮定制(§2.3)**:这一步要放在跑测试之前,因为测试发现不了。

```bash
diff <(git show <合并前的中粮tip>:docker/bisheng/config/config.yaml) \
     docker/bisheng/config/config.yaml | grep "^<" | grep -vE "^< *#|^< *$"
diff <(git ls-tree -r --name-only <合并前的中粮tip>) <(git ls-tree -r --name-only HEAD) | grep "^<"
```

有输出就逐条确认:是主线有意删除的,还是中粮定制被当成删除抹掉了。

**① 检查冲突块周围**:冲突块解完之后,看一眼块前后 10 行对方那一侧的 diff,
确认没有漏掉相邻的新增行(比如主线在紧挨着的调用里新加的参数)。自动合并掉的行不会提示。
双方独立新增的同名 hook、ref 或局部变量也要查重；即使声明未落在冲突块内，
也可能被自动合并成重复声明。保留两侧功能，但同一作用域的绑定只保留一份。

**② 后端:比较失败集合,不要只看失败数量**

并行增加 MCP 能力时，必须同时核对 contracts 输入映射、registry、实际 handlers、
HTTP source allowlist、核验脚本 profiles 与发现/执行测试；工具总数不能取任一父分支的旧值。
分别检查只读 PAT、读写 PAT 和服务账号集合，保留 service-only 工具与 HTTP 路由范围的区别，
不能为了凑齐计数扩大 HTTP 授权。参考已审查组合树解决共用文件时，逐项列出有意排除的功能，
并验证其余代码/测试/前端差异为空，避免把独立助手入口等相邻功能顺带带入。

涉及 F078 频道文章分片维护脚本时，须连同 helper、测试与配置依赖一起核对：
`Settings.channel_article_index`、维护角色初始化和 search ES 注册不能丢失。
运行 `test/channel/test_article_reshard_*.py`、`test/channel/test_repartition_channel_articles.py`
及隔离 ES 的 `test/e2e/test_e2e_cofco_article_shards.py`；真实容器还须验证 CLI。
clone/split 预检必须遵循 ES **low watermark** 及其百分比 `max_headroom`，只检查
high watermark 会在源停写后才遇到恢复分片无法分配（2026-12-02 在 109 实际复现）。

仓库里有大量依赖环境的既有失败,所以只能比较集合。基线在合并前于原仓库运行并保存结果,
**合并中途不要用 `git stash`**:有未解决的冲突时会失败,还可能留下半截 stash。

```bash
# 在原仓库串行执行合并前、合并后的检查，使用相同环境和配置。
# 两边各跑一次相同范围的 pytest,然后:
grep -E "^(FAILED|ERROR) test/" out.txt | sed 's/ - .*//' | sort -u > x.set
comm -13 base.set new.set     # 合并新引入的失败,必须为空
cd src/backend && uv run alembic heads                            # 只能有一行
uv run pytest -q test/cofco test/celery test/database/test_alembic_single_head.py
```

**③ 前端:默认交给镜像构建阶段验证（用户于2026-10-09明确）**。本地开发与合并不重复跑前端测试和构建；只有用户明确要求才执行下面的本地命令。CI质量门禁不变，未执行不能记为通过。带 `@ts-strict-ignore` 的文件会被 tsc 跳过,
所以 lint 和 typecheck 都抓不到重复声明,镜像构建阶段仍须验证 vite build。

```bash
cd src/frontend && pnpm lint
cd client && npx vite build && cd ../platform && npx vite build
```

**④ i18n 重复 key 检查**

```bash
cd src/frontend/client && python3 -c "
import json, collections
for lang in ('en','ja','zh-Hans'):
    dupes=[]
    json.loads(open(f'src/locales/{lang}/translation.json',encoding='utf-8').read(), object_pairs_hook=lambda ps:(
        dupes.extend(k for k,c in collections.Counter(k for k,_ in ps).items() if c>1), dict(ps))[1])
    print(lang, dupes or '无重复')
"
```

**定向提取主线修复时，按实际行为排重并核对依赖。** 同一修复可能已由中粮提交以不同哈希落地，
且中粮实现可能包含更多保护；先比较目标文件与调用链，不要为了套用主线补丁退掉已有保护。
依赖主线新功能的优化不能连同新功能一起带入，只提取能在当前底座独立生效的修复。

任务模式按 `call_id` 合并流式片段时，必须同时保留前端的首帧时间字段，并将时间线的
更新判据改成不可变的历史数组引用；只比较长度、状态和 `call_id` 会漏掉同一步骤的文字增量。
与中粮任务模式合并时，保留移动端轻量分支、完成清单收口及续问后的过期同步保护。

**⑤ 推送前先 `git fetch`**:主线可能已经有人合过同一批内容。如果远程的合并提交和
本地的内容完全一致,直接用远程的,不要再做一个重复的合并提交。

涉及列表内新建文件夹或重命名时，保留菜单关闭后的延迟聚焦与名称选择，避免同步聚焦
被菜单恢复焦点触发失焦提交。回归场景位于 `client/src/pages/knowledge/hooks/useInlineRename.test.tsx`；
按第③步约定交由镜像构建阶段验证，不把本地未执行的用例记为通过。

涉及日常问答的消息 ID、历史加载或重试时，保留问题从临时 ID 更新为正式 ID 后的回复关联，
以及线性历史加载时的问题/回复关联恢复；重试回复自身更新为正式 ID 后也须继续接收流式内容。
这三类行为由 `client/src/hooks/useAiChat.test.ts` 和 `client/src/api/chatFailureMetadata.test.ts`
覆盖（2026-11-11 修复时两组共13项通过）；后续本地验证仍按第③步约定。

---

## 4. 合并后的部署提醒

- 合并前后对比一次 `MODEL_VERSION`。**模型变了,升级时必须执行**
  `scripts/publish_authorization_model_change.py`(先 dry-run,再 apply),
  否则后端会报 `authorization_model_migration_required`,所有走权限的接口都返回 500。
  用法见 `src/backend/scripts/README.md`。
- **不要用 `openfga.force_write_model` 走捷径**:它只写 OpenFGA,不写数据库里的登记表,
  会导致 OpenFGA 和数据库的登记对不上。
- 模型发布是单向的,发布后回不到旧模型。先在和客户起点一致的测试环境演练。
