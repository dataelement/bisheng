# 微调截图 Bug 修复与验证记录

日期：2026-12-03。分支：`codex/fix-finetune-review-20261203`，基线：远端 `feat/3.1.0@7a8251c78d23947383faea9507074ba2386ca1d6`。所有改动位于 `/private/tmp/bisheng-finetune-bugfix-20261203`，主工作区已有内容保留。

用户已确认 [核查报告](finetune-bug-triage-20261203.md) 中 B01—B13 的修复，并按 C01 统一验证入口，首批提交为 `90f776ef35`。随后补充确认 D01 失败服务置灰、D03 统一“微调模型名称”且保留不支持中文的校验；D02 仅解释 FT 服务 API 地址路径的含义，与数据集路径无关，未更改路径支持。不恢复旧格式新导入、任务上传自动复用或放宽数据集权限。没有新路由、数据库迁移、FT/GPU 功能或依赖清单变化。

## 修复与回归对应

| 范围 | 最终行为 | 主要验证 |
|---|---|---|
| B01 任务响应 | 创建、列表、详情、取消、发布/撤发和改名均不返回训练/运行服务地址；内部任务和管理员配置保留地址及 v2 快照 | `test_finetune_api_boundaries.py` 使用真实普通用户路由与 SQLite，并复核管理员管理能力 |
| B02/B05 推理真实性与失败 | 完成标志严格为 true 且有有效答案才成功；失败保存脱敏原因并返回 10130，保持训练状态和阶段，页面不显示失败 JSON 为答案 | `test_task_lifecycle_failures.py`、`finetuneV2.test.tsx` |
| B03 方法和学习率 | 模型变化导致原方法不再可用时同步方法状态和默认值；保留用户自定义学习率；切回不恢复失效的旧状态 | `finetuneV2.test.tsx` 真实创建表单交互 |
| B04 inline 清单限制 | UTF-8 原文件最多 20 MiB，JSON 传输预算覆盖转义开销；直接远端读取的原有 200 MiB 策略不变 | 两个真实 HTTP 导入入口、准确字节边界、多字节超限、转义密集合法请求与脱敏拒绝 |
| B06/B07 媒体选择与预览 | 新样本视频选择与后端统一为 MP4；前三条样本中的媒体全部可预览 | `finetuneV2.test.tsx` |
| B08 创建复检 | 10128 返回脱敏原因和失败检查项，拒绝时不提交 FT 任务 | 后端 Service 回归和创建页 10128 错误呈现 |
| B09 异步错误边界 | 创建、能力发现、服务管理、推理和删除确认均消费最终拒绝；删除失败保持确认弹窗可重试 | `RTConfig.errors.test.tsx`、`finetuneV2.test.tsx`、真实共享确认弹窗 `FinetuneDetail.delete.test.tsx` |
| B10 配置真实性 | FT 配置才标为实际配置；未取得时明确提示，请求参数另标提交配置 | `FinetuneDetail.errors.test.tsx` |
| B11 查询失败与恢复 | 状态/日志/指标网络失败返回已保存状态和刷新提示；保留旧日志，持久记录未完成刷新，恢复后继续获取最终信息 | 六组连续刷新覆盖运行/完成/取消与日志/指标超时；另覆盖实际取消确认后的超时恢复 |
| B12/B13 历史和追溯 | 显示历史未知、训练服务名与冻结数据的哈希/样本数，不推断 NULL 类型，不新增版本管理 | `FinetuneDetail.errors.test.tsx` |
| C01 验证状态 | 仅 v2、训练成功且产物完整时显示新样本验证；已发布状态与后端拒绝条件保持一致 | `FinetuneDetail.errors.test.tsx` |

## 本地验证

首批提交 `90f776ef35` 的检查结果（后续前端增量见文末）：

| 检查 | 结果 |
|---|---|
| 后端微调目录 + F025 API E2E 组合 | **345 passed** |
| 前端模型/数据集页及数据集 API 回归 | **49 个文件、324 passed**；新增删除测试仅修正 mock 返回类型后，该用例再次通过 |
| Platform 完整类型检查 | **1485 个严格文件通过** |
| Platform 完整 ESLint | **0 error**；1 条既有 `BatchTagDraftDialog.tsx` 无效 suppression 警告；最后修改的详情/删除测试文件单独 ESLint 也通过 |
| i18n | **通过**；三语微调键集合一致（241 个键） |
| Platform 生产构建 | **通过**（最终 15.66 秒）；保留已有循环 chunk、大 chunk 与第三方 eval 提示 |
| Ruff check / format-check | **9 个改动 Python 文件通过** |
| 架构守卫 / 差异空白 | **无 VIOLATION，diff check 通过**；测试假凭据产生一条 RULE-7 WARNING |
| 七维独立代码复查 | **PASS**，无未解决 HIGH / MEDIUM |

复跑命令如下：

```bash
# src/backend；使用已具备项目依赖的 Python 环境
python -m pytest test/finetune test/e2e/test_e2e_f025_datasets.py -q --tb=short

# src/frontend/platform
pnpm exec vitest run src/pages/ModelPage src/pages/DataSetPage src/controllers/API/finetuneDatasets.test.ts

# src/frontend；lint、typecheck分别顺序执行
pnpm --filter bisheng lint
pnpm --filter bisheng typecheck
pnpm check-i18n
pnpm --filter bisheng build
```

本次使用主工作区既有 Python 虚拟环境与缓存前端依赖，在任务目录中将 workspace 包指向本分支源码。Python 环境缺少仓库已声明的 paramiko，已将锁定的 `paramiko==3.5.1` 及其测试运行依赖安装至任务临时目录，通过 `PYTHONPATH` 使用；没有修改共享虚拟环境或项目依赖文件。

独立 HEAD 归档基线运行 `test/finetune` 为 312 passed / 7 failed；七项均由旧测试 fixture 的 `selection(_user)` 与现有 `request_target(user, expected)` 参数不一致导致。本次仅同步该共享 fixture 的签名以运行真实管理员路径，未改生产准入逻辑、删除断言或跳过测试。

另执行所有改动 Python 的 Ruff check/format-check、改动文件架构守卫、`git diff --check`。架构守卫中的一条 RULE-7 WARNING 对应新测试中的脱敏用假凭据，不含真实密钥；没有 VIOLATION。

## 独立复查与交付边界

七维审查见 [代码复查](finetune-bugfix-code-review-20261203.md)。复查发现并补齐了终态旧日志导致后续不重试、实际取消确认时丢旧日志、详情删除丢父回调 Promise 三个接缝，均增加真实消费者或连续恢复回归。API 响应与清单信任边界由主 agent 独立复核。

本地后端使用真实 ASGI 路由、Service 和 SQLite；FT、对象存储、身份外部服务等采用受控替身。前端覆盖真实组件交互和共享确认弹窗。上述检查不等同于真实登录浏览器、商业网关、MinIO、OpenFGA、MySQL/DM8 或配套 FT/GPU 验收。本轮未推送、合并或部署。

## 同日 D01 / D03 补充修复

- 创建页进入后独立检查每个服务，失败项保留并置灰，用现有 Select 的禁用与说明能力显示状态。浏览器后台请求 10 秒超时并关闭逐项 toast；健康服务可先选择，不等待其他失败项。
- 缓存仅限当前页面，选择服务不重复探测；重新进入创建页或管理员关闭服务管理后重测。失效选择清空，旧请求不覆盖新状态。可用性检查遍历全部支持模态，混合合法/畸形目录也在逐服务边界隔离，不让页面渲染崩溃。
- 创建、列表、搜索及重命名提示统一“微调模型名称”，三语同步，保留原正则与后端规则。新增中文输入被拒绝、改成合法英文标识可继续提交的回归。
- 本轮只改前端及文档，后端保持首批代码，未重复无变化的后端回归。独立复核相关 33 项通过，创建/权限组合共 35 项通过。
- 最终模型/数据集页组合 **50 个测试文件、328 项通过**；平台完整 ESLint 为 **0 error**（同一条既有无效 suppression 警告），**1486 个严格类型文件通过**，i18n 无新增漂移，生产构建通过（13.05 秒）。差异空白与架构守卫无 VIOLATION；增量独立复查通过。

## 同日名称错误提示定位

基于最新 `feat/3.1.0@7ed800477e` 修复截图反馈：将微调模型名称的格式错误从表单底部移至输入框下方，原规则说明在失败时直接切为错误提示；Input 错误态、ARIA 关联和焦点共同定位字段。无效修改保持提示，合法输入立即恢复普通说明；命名规则和翻译文案均复用原值。

增强已有空名称和中文输入回归，检查错误在同一字段容器、提示唯一、可访问错误信息、聚焦、合法修正后继续提交。创建表单相关 **3 文件 / 35 项通过**；平台完整 lint **0 error**（同一条既有 warning）、完整类型检查 **1486 文件通过**；独立只读复核 PASS，差异及架构守卫通过。本次仅修改该字段和回归、同步现有记录，未重复无变化的后端或 FT/GPU 验收。
