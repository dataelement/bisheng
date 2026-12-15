# Code Review Report — 助手 PRD 1–4 合并检查

**Feature**：F004-assistant-runtime-skills  
**Review scope**：已提交助手实现的七维度检查；重点复核最新 beta1 交集、合并冲突和实际调用链。  
**Base branch**：`feat/3.2.0-beta1`，`3586288408dd4e132fc2cf80ec83f916448c3879`  
**Source**：`codex/feat-3.2.0-beta1-assistant`，`9adc13a8f088c53833568e88457f2a66ffdec32c`

## Summary

| Dimension | High | Medium | Low | Status |
|---|---:|---:|---:|---|
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 1 | 0 | WARN |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

## 已解决的合并问题

1. 旧助手 `ToolNode` 已被共享 DeepAgent 图替代。迁移目标分支的参数解包/连续无效调用停止逻辑到 Linsight 的助手专用中间件；验证开放 schema、业务 arguments 字段、可信状态注入以及执行错误继续传播。框架默认错误会回显参数，改为先校验公开 schema，错误不带参数值。
2. 助手工具替换可能丢失 F005 的 `timeout_s` 和管理员上限。复用既有 CodeInterpreterTool 的 schema/夹取规则并保留 skill_id，三类执行器均转发时限。Local/Container 所有代码块在同一私有调用视图内共享预算，全部成功后才暂存本次文件。
3. 按调用复制执行器会丢失终止未知状态。绑定时复制配置、本轮保留执行器状态且串行调用；Container 按助手工作区接入既有 Redis 停止确认记录。另一个工具实例必须先确认原执行退出，才可申请新沙箱。
4. 版本契约逐条保留助手、审批、脚本时限的归属及历史；并行编号的两个 F004 使用完整 slug 区分，未重命名既有目录。三语错误逐键合并后由生成脚本核验，未丢失审批错误码。

## 检查依据

- 边界：上下文存在/关闭、首条 pending 附件、范围下载、只读视图、脚本上限及错误分支均有定向测试。
- 权限：复核 Context/文件入口依赖登录身份和精确目标动作；Repository 显式租户范围；使用者运行合法旧模型和新增可见模型分开检查。技能包内部物化保留凭据，模型文件工具和下载入口继续拒绝技能/凭据泄漏；保留目标分支技能权限修复。
- 并发：SQL 锁、运行 epoch、不可变对象与 Redis 读写租约、回收墓碑未因合并改变；新增终止确认覆盖两个独立工具实例。文件仍由助手工作区发布，不走旧执行器上传。
- 信息：已扫描本次文件中的长模型密钥/JWT/Bearer，未发现匹配；148 个变更 JSON 均能解析。扫描结果不等于对所有秘密格式的形式证明。
- 风格：151 个 Python 文件相对目标分支无新增 Ruff 诊断；113 条既有诊断未扩展。158 个产品文件架构检查无 VIOLATION，4 条既有 Endpoint 导入 WARNING 保留。产品代码 whitespace 检查通过；历史 Markdown 硬换行和原始日志未重写。
- 文档：design.md 同步本次中间件位置、脚本时限、跨实例退出确认和部署证据边界；原 technical-review.md/html 保留其历史日期含义。

## 验证

- 后端：371 passed，2 skipped。覆盖助手图、运行/文件/API、模型选择与兼容、工作流输出、SQL 兼容、沙箱停止确认、自检消费接口及目标分支技能权限。
- Platform：1604 个严格文件类型检查通过；7 个定向测试文件、13 项测试通过。
- Client：2103 个严格文件类型检查通过；4 个定向测试文件、20 项测试通过。停止测试使用 Python 3.11 后端生命周期帧。
- 三语生成产物已同步，check-i18n 无新增漂移。
- 原始结果及可复现命令见 [merge-checks](evidence/merge-checks-20261215.json)、[后端结果](evidence/merge-backend-20261215.log)。不重复累加前序 61 项子集结果。

## MEDIUM

- T034 的补充协作配置/完整画布页面矩阵尚未完成；T003 质量比较、既有 Calc、真实 DM8 按用户指令暂缓或免测。用户在知悉进度后明确授权合并和推送。保留 [当前进度](progress-20261215.md) 及 [页面验收清单](../e2e-checklist.md)，不把它们标成已通过。
- 本次合并新增接线只完成本地验证，109 仍是此前验收版本，未重新部署。既有 109 证据不证明本次合并树已经现场验收。

## Overall: PASS_WITH_WARNINGS

当前未发现尚未解决的 HIGH；允许按用户指令合并。上述结果是本次合并检查，不能替代完整页面/模型质量/DM8 验收结论。
