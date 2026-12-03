# 微调截图问题修复 Code Review

**Feature**：微调截图问题 B01—B13 与 C01。
**Review scope**：`git diff HEAD` 与本轮新增文件；对照现有 F025 spec/design/tasks、截图核查和真实调用方，复核后端生命周期、平台页面接线、错误边界及信息保护。
**Base branch**：`origin/feat/3.1.0`，基线 `7a8251c78d23947383faea9507074ba2386ca1d6`。
**Working branch**：`codex/fix-finetune-review-20261203`。
**Changed files**：审查时快照 27 个路径，不含本报告；最终验证记录及后续收尾文档另计。
**Workflow**：按 `.claude/skills/sdd-code-review/SKILL.md` 的七个维度复查现有合同下的修复，不新增需求。

## Summary

| Dimension | High | Medium | Low | Status |
|---|---:|---:|---:|---|
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 0 | 0 | PASS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

## Findings

最终代码中未保留本轮识别的未解决 HIGH / MEDIUM 问题。复查期间发现的两处遗漏已交回原 Owner 修复，并核对最终接线与回归断言：

1. **终态辅助刷新提前短路**：原候选在 FT 返回 FINISHED、日志或指标超时后保留非空旧 `log_path`，下一次刷新却直接返回成功，停止重试并清除前端提示。独立调用真实 `sync_job_status` 连续两次曾得到 `False / True`，FT 日志仅请求一次。最终实现保留旧日志引用，并把 `_refresh_pending` 写入已有 `report` JSON；完整刷新成功后清除标记。`cancel_job` 确认取消的入口也使用同一机制。回归覆盖 RUNNING / FINISHED / CANCELLED、日志 / 指标超时、任务序列化重载后恢复，以及用户主动取消后的超时与恢复。
2. **详情删除丢弃父回调 Promise**：真实父页面的 `handleDeleteTask` 是异步函数，原详情确认回调只执行 `onDelete()` 而不返回它，共享 `bsConfirm` 无法捕获删除失败。最终 `onDelete` 类型允许 Promise，确认回调等待删除成功再关闭。新增测试使用真实确认弹窗和 deferred API 拒绝，覆盖 pending、失败后保留弹窗、恢复按钮及重试成功关闭。

## 七维核查依据

### 1. 边界条件

- 推理成功同时要求 `completed is True` 和非空字符串 `answer/response`；未完成、空答案、错误类型、缺少完成字段与网络失败都进入失败结果，不把 JSON 当答案。
- 模型切换导致训练方法不再支持时，同步实际方法及该方法的默认学习率；用户修改过的学习率保持原值。前端发送参数继续由 `methodTrainingParameters` 过滤。
- inline 清单区分 UTF-8 原文件字节和 JSON 传输字节；精确 20 MiB 允许、超一字节拒绝，多字节文本和转义膨胀分别覆盖。远端读取 200 MiB 策略未改变。
- 辅助查询失败保留最后已保存信息，并通过 `refresh_failed` 通知页面；持久化待刷新标记避免仅依赖单进程内存重试。

### 2. 权限与认证

- 未放宽任务菜单、数据集菜单、管理员管理或租户边界；复用原有认证依赖和租户 DAO。
- 浏览器任务响应的创建、列表、详情、取消、发布、撤发和改名使用同一 DTO，内部训练服务调用保留完整任务。新增真实路由/SQLite 测试使用普通模型菜单用户，而非仅验证管理员。
- 服务管理接口继续使用原管理员准入，管理配置仍能获取维护所需地址。

### 3. 并发安全

- 本轮没有新建表、跨表事务、后台调度器或消息重放；任务和验证记录沿用原持久化入口。
- 最后刷新不完整的事实保存在共享 SQL 任务 JSON，重载任务后仍能重试，不会因 API 实例变化而丢失。
- 推理结果不改写训练 `status/stage`；baseline、adapter 和 last_result 沿用既有任务记录结构。没有把训练成功与推理成功合并为同一状态。

### 4. 信息泄漏

- `FinetuneResponse` 排除 `rt_endpoint/sft_endpoint`，保留业务调用所需的合同版本和能力、数据、产物快照；详情日志与配置等顶层字段未因 DTO 转换丢失。
- 新公开的失败原因只从已有错误字段提取，经过现有 `FailureContextAdapter.public_text` 及连接器敏感字段脱敏，并限长。不返回原始 FT 失败对象或请求体。
- 导入超限和 schema 错误仍走已有脱敏解析，新增边界回归断言凭据不出现在响应中。

### 5. 测试覆盖

- 新增 API 边界测试穿过真实路由、响应序列化、菜单准入与 SQLite 持久化；FT 和对象存储使用既有替身。覆盖所有任务对象响应、v2 快照保留、管理地址保留及两个导入路由的字节限制。
- 生命周期回归运行真实 Service，替换 DAO/FT 传输，不把被修复的完成判定或恢复机制替换成 mock。复查者独立复现初始短路问题，并复跑修复后的相关场景；主动取消后的连续恢复也纳入最终回归。
- 前端覆盖完整第三媒体、模型方法切换与提交参数、失败后重试、MP4 选择器、真实配置与请求参数区分、历史未知、服务与数据摘要、发布状态入口和刷新失败保留任务。删除接缝的新增回归使用真实 `bsConfirm`。
- 页面服务发现与推理错误测试不再用“吞掉所有拒绝”的包装 mock 来掩盖未处理 Promise。另核对真实 `showApiError`、`EditLabel`、`bsConfirm` 的终端消费行为。
- 完整组合结果和质量门禁见 [修复验证记录](finetune-bugfix-validation-20261203.md)；未把测试文件存在或局部通过替代最终组合执行结果。

### 6. 代码风格

- API 输入输出转换保留在 API/schema；FT 错误摘要与生命周期编排保留在本领域服务；未新增持久化 DAO 或跨模块权限策略。
- 复用 Pydantic 字段排除、既有错误码、公共脱敏方法与请求错误处理，不引入依赖或通用调度框架。
- 相关 Ruff、架构守卫和前端 ESLint 的执行记录由实现 Owner / 协调者提供，最终统一列入验证记录。新增三语文案保持键一致。

### 7. 文档同步

- `design.md` 已同步验证完成判据、公共任务 DTO、配置真实性、历史未知、数据身份摘要、inline 字节与 JSON 预算、刷新失败提示及持久化重试标记。
- 对外合同已补 10128 的 `data.reason/checks`、10130 的 `data.reason` 和详情 `refresh_failed`；已知坑说明 HTTP 成功不等于推理完成、三种长度指标不同、错误包装继续抛出拒绝及终态刷新短路。
- `tasks.md` 追加 T056—T059，区分已实现修复、本地验证与真实环境验收，未把部署标为完成。
- 本轮沿用已确认 spec。D01—D03 仍属需求待定，N01—N03 保持原格式/临时数据/菜单权限规则；未恢复新增 Alpaca 导入、未新增版本管理 UI、未放宽中文模型标识或扩展 FT 视频格式。

## 范围与验证限制

本报告的独立重点为 lifecycle 与前端。B01/B04 的实现与本报告由同一 Owner 完成；协调者已另外独立阅读 API/DTO/schema 及真实 ASGI 测试，确认全部任务响应屏蔽地址、保留内部对象/管理员地址及 v2 快照，两导入路由共用字节校验与有界脱敏解析。API 结论同时依据该独立复核，不仅采用作者自评。

最终集成检查：后端微调与 F025 API E2E **345 项通过**；前端 **49 文件、324 项通过**；新增删除测试的类型夹具修正后，该测试及 ESLint 再通过；平台 **1485 个严格类型文件通过**，生产构建通过（15.66 秒）。完整 lint 为 0 错误、1 个既有 `BatchTagDraftDialog` 无效 suppression 警告；i18n 通过；Ruff 检查 9 文件通过；架构守卫检查 29 文件无 VIOLATION，仅假凭据测试触发 RULE-7 WARNING。

未执行真实浏览器、配套 FT/GPU、MySQL/DM8、网关全链路或部署验收；当前结论是本地代码审查通过。真实 FT 是否会产生截图的未完成响应形态仍须配套环境核对，不从替身测试推导真实训练或业务效果。

## Overall: PASS

在上述修复范围和验证边界内，代码审查无未解决 HIGH / MEDIUM，本地质量门禁通过。

## 同日 D01 / D03 增量复查

What this change does: Keeps failed training services visible but disabled. Uses one page-local capability check per service, and calls the model identifier “Fine-tuned model name” without changing its naming rules.

Looks good. Ship. 独立复核了实际 Select 禁用语义、现有请求包装、逐服务异常与超时、过期响应隔离、重测恢复、跨模态能力及方法/学习率接线；没有后端或地址权限边界变更。复核期间发现“先遇到合法文本模型导致短路、漏查畸形图文能力”的具体边界，已改为先检查全部模态并补混合目录回归。

独立相关测试 33 项通过；最终组合 50 文件/328 项通过，1486 个严格类型文件、完整 lint（0 error）、i18n 与生产构建通过。没有新增健康状态表、调度器或通用配置层。

Not checked: Real FT/GPU, live browser and network timeout behavior, MySQL/DM8, or deployment. Rechecks use the existing create-page entry or service-management refresh; this change adds no periodic health polling.

## 同日本地上传 UI 增量复查

独立只读复核 PASS，复跑上传与既有微调回归共 40 项通过。UI 沿用平台现有拖放区和文件卡片样式、共享按钮与已有进度条；保留任务上传 API、单文件手动校验、准确大小边界、错误详情和失败重试。没有复用固定 50 MiB 且自动上传的旧包装器，没有改动公共 UI 或引入依赖。

复查发现并通过先红后绿回归修复两处实际异步问题：提取新文件期间不能提交旧候选，迟到的旧提取结果不能覆盖或清空新选择。最终实现仅跟踪当前选择事件；取消保留原候选，移除使旧结果失效，卸载后不接收进度或完成回调。进度 100% 后仍等待上传校验 API 结果，未把文件选择等同于校验成功。无未解决阻断。
