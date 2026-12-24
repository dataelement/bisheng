# main 合入 3.2.0-beta1 — 2026-12-15

用户要求合并最新 main 并推送。来源固定为 `66a5ca7c3efaa4fa071ba20577c9c759ad79550d`；初始目标 `34cebf3275`。首次合并保存为 `bb81e17628`；期间远端新增隐私/技能推荐提交，继续纳入 `e0652bf1ebb6ba51bc3fd8a8ee7e4bdec5ed4e97`。本记录是合并验证，不是整版验收结论。

## 冲突处理

- 保留 beta1 的 Chart、镜像标签、部署说明和原工具配置。main 的 25 个产品版本相关文件按目标线适配：展示版本 `3.2.0-beta1`，Python 项目/锁文件版本 `3.2.0b1`，CLI/SDK 独立版本不变。
- 菜单同时保留 beta1 积分入口及 main 插件/工作台授权入口；模板选择保留托管应用引导和既有自动化定位点。审批保留按申请人免审及延后投递，同时引入 main 的云端工作台与导入审批场景。
- 三语文案逐键合并；接口范围清单从最终后端重新生成，共 1103 条，包含助手、工作台及隐私接口。
- Responses 先执行隐私处理，再经 main 的网络超时封装调用供应商；流式仍经首包/空闲时限封装。新测试同时断言隐私处理先于发送、超时不重放并关闭上游。
- main 的 `v320_dev_credential_session_ref` 和并发目标的 `v320b1_skill_recommended` 构成双 head。按迁移规范新增空操作合并版本 `f006_merge_main_privacy_heads`，不改已发布的 down_revision，不迁移或修改业务数据。
- main 新用例按 beta1 现有所有者适配：聊天客户端导入迁移后模块；租户删除 SQLite fixture 补齐模型策略需要的用户组表；会话删除测试隔离助手工作区外部存储，并断言清理入口被调用；卡片权限测试核对现有延迟鉴权 hook。

## 验证结果

| 检查 | 结果 |
|---|---|
| main 批次基线 | 724 passed，107 failed，1 skipped，34 errors |
| 首次 main 合并批次 | 803 passed，107 failed，1 skipped，34 errors；失败/错误 node ID 集合与 main 完全一致，无新增失败 |
| 合并适配独立检查 | 43 passed：租户删除、已删除会话、并发标题和实际接口清单 |
| 并发隐私、网络、助手工具及迁移检查 | 212 passed |
| Platform | main 交集 201 个独立用例通过；隐私界面追加 13 passed |
| Client | 107 passed |
| 共享 API client | 45 passed：会话、登录回跳 |
| Helm 打包路径单测 | 15 passed，使用已有 Helm；未构建产品镜像或发布安装包 |
| 严格类型检查 | Platform 1592 个文件、Client 2100 个文件通过 |
| 三语/生成文件 | locales 产物同步，check-i18n 无新增漂移；实际后端生成接口清单 |
| Ruff | 首次 main 合并 175 个 Python 文件无新增诊断（71 条父分支既有诊断）；最终手工接线和合并 revision 检查/格式通过 |
| Alembic | 唯一 head `f006_merge_main_privacy_heads`，离线单 head 测试通过 |

隐私日志界面测试在本机 Node 25.6.1 上使用 `NODE_OPTIONS=--no-experimental-webstorage`，避免 Node 实验性全局 localStorage 覆盖 jsdom；没有为此修改产品代码。测试依赖来自已有锁版本，工作区包解析指向最终合并目录。

## 保留的验证限制

后端组合批次的既有失败包含请求范围注册表在跨模块重载时冲突，以及缺少外部数据库/权限运行时的 fixture 依赖；已在干净 main 上复现并按精确用例 ID 对照，未将这批结果宣称为全绿。三处既有跨 API 导入架构提示未新增或扩大。本轮未重新部署 109，也未执行真实 MySQL/DM8 升级或完整 E2E。

结构化结果见 [同名 JSON](main-into-beta1-20261215.json)。推送后以 Git 远端 SHA 与 main/并发目标的祖先关系确认交付。
