# F002 开发验证与交付边界

日期：2026-12-03。规格 S2 / 已确认设计 D1，独立分支 `codex/alpha2-client-submission-details` 与 `codex/v140-client-submission-details`。当前记录本地开发验证，不代表已推送、部署、CI 或生产验收。

## 1. 实现范围

- 原 `dsh_user_submission` 同时携带 `submission_id/query_text/has_attachment`。只取本次接受输入的文本，file/image 只判断存在；空字符串是已知无文本，null 是未完整取得。事件未发布，两端直接采用同一严格契约，无旧端降级、正文能力协商或新字段历史补齐。
- 原始埋点及原 T+1 活动表追加两字段，不增加表、任务、Worker 配置、投影、审计关联或持久采集队列；正文只保存在 `_source`，不建全文索引。
- 新增授权 `POST /api/v1/dsh/usage-analytics/submissions/query`，可信租户/读取人、每页重新授权、同毫秒稳定游标、字段白名单和完整响应预算。历史缺/null tenant 仅归租户 1，显式其他/0 不回退。不用当前目录过滤历史提交。
- 原指标及旧组件继续原计算，聚合 ES 请求排除正文。原请求范围生成器共登记三条路由：补齐 F001 接收/聚合两条，以及本次明细一条；未手改生成产物或新增正文指标枚举。

## 2. 实际结果

| 检查 | 结果 | 证据及限制 |
| --- | --- | --- |
| 后端组合回归 | **387 通过、5 跳过** | telemetry、telemetry_search、DSH 接收/管理/明细、线程身份、请求范围注册/接入及两组 API E2E 同进程运行；5 项为现有真实 ES 用例，未设置隔离 ES 地址 |
| 跨仓 API E2E | **21 通过**（包含于 387） | 新 F002 5 项和原 F001 16 项；两项 public-owner 测试使用本轮真实公开插件生成的新版事件，未跳过 |
| 客户端专项 | **67 通过** | harness、queue、Desktop broker；真实公开 Agent/Web apply 和本机 loopback bearer 传输；3 个测试文件全部通过 |
| 后端 Ruff | **通过** | 27 个改动/新增 Python 文件 format、check、F821；审查修正后两文件再检查通过 |
| 架构守卫 | **通过** | 逐一传入 11 个生产 Python 文件执行 arch-guard，不把无参数运行当作通过 |
| 请求范围产物 | **通过** | 原 exporter 生成 1041 个路由声明；注册表测试与真实应用相符 |
| 客户端 typecheck | **通过** | 仅仓库声明的 TS 覆盖；JS 插件依靠专项行为测试，未声称 JS 经过 tsc |
| Desktop build | **通过** | `npm run build` 完整 Office/PPT 准备和 electron-vite 编译；不是安装包签名/安装或 GUI 验收 |
| Headless Web pack | **通过** | 完整锁定依赖生产闭包、独立 Node 及 launcher --version 预检成功；Darwin arm64 分发，源码与分发的四个文件逐字节一致 |
| 客户端完整测试 | **5269 通过、11 跳过、2 失败** | 使用 Node 24.15.0 / Python 3.11.13；两项原生 UI 失败见下文，不记作全量通过 |
| 客户端全仓边界 | **失败：基线已有漂移** | `.tmp-work/create_holiday_notice.py` 在 V1.4.0 和当前分支均不存在，在 upstream/V0.14.1 存在；本轮未更改该路径 |
| 本次客户端增量边界 | **通过** | 使用同一官方 `checkPaths` 核验相对 origin/V1.4.0 的 7 个变化路径，illegal=[]；未替换全仓门禁结论或放宽规则 |

## 3. 回归失败的归因

首次完整客户端执行误用 PATH 的 Python 3.10.11，`signed-test-build` 因 `contextlib.chdir` 不存在而失败。调整本次命令 PATH 使用既有项目 Python 3.11 后完整复跑，该项通过；没有修改代码或放宽断言。

剩余两项为 `enterprise-desktop-ui-runtime`（没有取得 UI 成功 marker）和 `enterprise-native-overlay-runtime`（`overlay:capture` 的 UnknownVizError / Native screenshot backing missing）。在独立、未改动的 `origin/V1.4.0=e2141da3` 工作树中，以相同 Node/Python、依赖版本和已准备资源串行执行，**两项均以同样断言失败**；当前树串行复跑也同样失败。基线本地包指向基线源码，未用本次修改的企业包代替基线。未发现这两项由本次改动引入的回归，但这不证明真实 Electron GUI 已通过。保留问题，未修改无关 UI 或测试。

完整测试/边界仍有上述既有阻断，不能据此声称所有合入门禁通过。真实中间件、登录/FGA、Celery 调度、Windows、正式安装包和页面人工验收未执行。开发链路通过，真实环境见 [E2E 清单](./e2e-checklist.md)；24 条 QA 参考均保持待执行。

## 4. 可复跑命令

后端在 `src/backend`，使用既有 Python 3.11 环境，`PYTHONPATH=.`；测试 conftest 自动产生临时密钥与 SQLite/Redis 测试设置，无生产凭据。当前公开插件样本只含合成内容。

```bash
E2E_CLIENT_USAGE_OWNER_EVENTS=/private/tmp/bisheng-f002-public-owner-events.json \
config=/private/tmp/bisheng-f002-test-settings.yaml PYTHONPATH=. \
/Users/zhangguoqing/works/bisheng/src/backend/.venv/bin/python -m pytest \
  test/telemetry test/telemetry_search \
  test/dsh/test_submission_details.py test/dsh/test_usage_analytics.py test/dsh/test_usage_telemetry.py \
  test/common/test_telemetry_thread_context.py \
  test/admin/test_request_scope_registry.py test/admin/test_request_scope_admission.py \
  test/e2e/test_e2e_client_usage.py test/e2e/test_e2e_client_submission_details.py -q -rs
```

客户端在本仓根目录，Node 必须为普通 Node 24.15.0，Python 使用 3.11+。`NODE24_BIN`、`PYTHON311_BIN` 指向实际工具目录；不修改系统默认解释器。

```bash
export PATH="$NODE24_BIN:$PYTHON311_BIN:$PATH"
DSH_USAGE_TEST_EVENTS_OUTPUT=/private/tmp/bisheng-f002-public-owner-events.json \
  node node_modules/vitest/vitest.mjs run \
  test/enterprise-usage-harness.test.mjs test/enterprise-usage-telemetry.test.mjs \
  test/enterprise-usage-transport.test.ts --reporter=dot
npm run typecheck
npm run verify:boundary
npm test
npm run build
npm run web:pack
```

本地日志：`/private/tmp/bisheng-f002-backend-final.log`、`bisheng-f002-client-targeted-final.log`、`bisheng-f002-client-full-final.log`、`bisheng-f002-client-build.log`、`bisheng-f002-client-web-pack.log`、`bisheng-f002-static-checks.log`、`bisheng-f002-native-{baseline,current}.log`；后面几个文件同位于 `/private/tmp/`。临时文件不是仓库交付依赖，需重新验证时重生成样本并复跑命令。

Web 产物：客户端隔离工作树 `dist/bisheng-web-runtime-darwin-arm64-1796284286274.tar.gz`，SHA256 `9f8cb5f7e445ca5ec93e52c5647ea84026f1e8ad14ec483eeba8f24d9d513734`。分发中的 usage-harness.js、usage-telemetry.js、usage-telemetry.d.ts、contract.js 与当前源码字节一致；实际导入分发 contract 和 Desktop bundle 解析到的外置 contract，验证新字段原样且缺正文拒绝。Desktop main 使用动态外置 contract，不在 main 内联字段校验；最初仅搜索 main 字段名的探针预期已据真实调用方式纠正。记录见 `/private/tmp/bisheng-f002-distribution-check.log`。没有签名、发布安装包或验证正式 GUI。

## 5. 审查修正与交付

先写 DTO、采集、字节组批、映射/T+1、schema、repo、service、API 测试，各自观察缺字段/缺实现的失败后实施。阶段绿色分别为 DTO 37、存储同步及线程 29、明细 schema/repo 37、service 13、API/旧查询组件 33；最终组合 387，不能将各阶段数量简单相加。

复核发现首屏只拒绝空 hits，未拒绝部分短页。补 T032：合成 total=7、仅返回 1 条且 limit=2 的回归先失败，再收紧为 `min(total,limit+1)` 完整检查；仓储/服务 25 项通过，最终组合也通过。E2E 编写时修正了测试常量别名及“首次尚无索引应是 503”的预期，未改变生产同步语义。

SDD 三个确认点均由用户确认完成。源码本地提交：BiSheng `bb43f906db6de0e4979cd59500ca06a567d77cac`，客户端 `35d32366f721864d5d817e359752d73cd17f4bc1`。后续文档提交不改变经过验证的源码；七维结论见 [code-review.md](./code-review.md)。本轮没有自动推送、合入目标分支、部署或生产数据回填。
