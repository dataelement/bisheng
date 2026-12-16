# 助手模型默认引用兼容与回退

对应 design 决策 2、AC-49/53/68、T005。脚本已在本地 SQLite 和真实异步连接池生命周期测试中验证；未连接、修改任何部署数据库。

本次仅退休 `assistant_llm.llm_list` 的候选/运行/反向引用语义。原始 JSON 不清空，`auto_llm.model_id` 继续有效，另外四类模型默认源保持原状。实际模型、应用/工作流引用和共享授权仍是业务事实，辅助反向投影不替代准入检查，也不应成为使用旧助手的额外前置账本。

脚本位于 `src/backend/scripts/refresh_assistant_model_references.py`，必须使用目标构建和该环境原有的数据库配置。先完成项目正常 schema upgrade；三张全新助手表按模型发现/create_all 约定建立，不在 Alembic 中回填业务数据。

在 `src/backend` 执行，`<tenant-id>` 换成经核对的正整数：

```bash
uv run --frozen python scripts/refresh_assistant_model_references.py --tenant-id <tenant-id>
uv run --frozen python scripts/refresh_assistant_model_references.py --tenant-id <tenant-id> --apply
```

第一条默认只读，输出租户、源标识、原配置 SHA256、退休列表条数和剩余有效 slot，不输出原配置或凭据。第二条仅经 Owner 的 `source_sync.refresh_root` 重算该租户的 `model_default/assistant_llm` 投影；没有全租户默认值、原生 SQL 删除或 API 启动副作用。CLI 在同一个 event loop 初始化/关闭自己的数据库池，失败或取消也关闭池。

操作前保存原配置和该源投影的受控备份，记录环境/构建 SHA、tenant_id、dry-run 报告。逐租户执行并保存退出码和脱敏结果；异常时停止该次操作并保留现场，不以改原配置或清空其他源兜底。重复 apply 应保持相同语义集合，不要求自增记录 ID 不变。

升级验收需核对：

1. 不重存旧助手，仍以原模型/温度运行；协作者候选减少或使用者无模型可见权不触发换模。
2. 自动优化 slot 原值可读写、生效；保存其他模型设置不清空它。
3. 原始五类模型默认配置字节及其他四源投影未变化；此源仅保留 auto_llm 引用。
4. 只被退休列表提到的测试模型不再形成假引用；仍被应用、工作流或 auto_llm 真正使用的模型继续受现有删除保护。

本地证据为 `test/assistant/test_reference_upgrade.py`：默认只读、限定单源、两次 apply、原始五类配置不变，以及成功/异常/取消时原生异步池释放。真实 MySQL/DM8 验收留在 T034。

对于旧版依赖默认模型、业务表没有保存模型 ID 的助手，辅助引用刷新不能恢复其模型。已升级环境缺少新旧空配置的版本标记，不应根据当前工作台候选随意补齐；先从升级前证据确认历史助手 ID 及升级时间，再使用同一 CLI 的 `--restore-assistant-id`、`--created-before` 模式，步骤与失败/回退边界见 `src/backend/scripts/README.md` 的“助手 3.2 模型引用兼容刷新”。apply 必须提交预览返回的 `--expected-default-sha`，只绑定原始退休列表中的默认模型。该恢复不修改其他默认源、知识库、技能或现有非空模型，也不解除既有租户共享及在线校验。无对应历史证据时保留现状，不自动恢复；本次未执行部署数据修复。

回退时先停止新助手运行和清理任务，记录所有活动工作区，使用兼容此三表的当前清理流程排空一次性/调试数据；正式会话文件保留并做好快照。回退代码时保留三张新表、对象与原配置，不自动 DROP、不删除会话或技能绑定。旧版本不认识新文件入口，旧卡片的可用性不能作为回退后已满足本特性验收。

投影提取器的版本标识仍为既有 `model-default-v1`，语义已变。若回退到仍把 llm_list 当作有效引用的旧构建，需在隔离环境先验证恢复投影备份，或由旧构建的 Owner 按旧提取语义重新投影；不能用本脚本恢复退休 slot。基线没有通用的一键回退命令，本次不声称已验证此运维恢复。原配置未丢失不等于旧投影已自动恢复。
