# F002 网页资料库

规格和技术方案于 2026-12-23 确认。平台代码直接基于 #3001 的 01b632eb1。路径相对 src/backend 或 src/frontend。保留桌面 #282 现有契约，不合入两份草稿的未提交改动。

- [x] T01 基础设施。在 bisheng/workstation/domain/models/library.py 建立索引、隐藏和后台进度模型。按主体及原文件唯一。
- [x] T02 后端测试。在 test/workstation/ 造两个租户的对话、研究及工作版本，验证收录、隐藏、补录、翻页和不可访问的旧记录。覆盖 AC: AC-02, AC-03, AC-04, AC-05, AC-06, AC-09, AC-10, AC-11, AC-12。
- [x] T03 后端 Domain。依赖 T01、T02。workstation/domain/services/library_history.py 与仓储按交付清单重建，复核源记录并过滤不可访问项。
- [x] T04 Worker。依赖 T03。通过后台任务按租户扫描和增量处理，tenant_id 自任务头进入 ContextVar，带断点与重试。
- [x] T05 后端操作测试。在 test/workstation/ 验证下载、重复请求、目标目录写入、版本变化和换号拒绝。覆盖 AC: AC-06, AC-07, AC-08, AC-09。
- [x] T06 后端 Domain。依赖 T03、T05。workstation/domain/services/library.py 与 library_copy.py 合并两类候选，按版本锁定操作，复用 F001。
- [x] T07 后端 API。依赖 T06。在 workstation/api/endpoints/library.py 注册列表、下载、删除、复制和任务，更新请求范围，验证无登录和错误分支。覆盖 AC: AC-04, AC-06, AC-07, AC-08, AC-09, AC-10。
- [x] T08 前端 Client。client/src/layouts/WorkbenchSidebar 与页面接入更多、来源、搜索、时间排序、文件动作与异常。保留聊天交付卡，无收录提示。Platform 管理后台不在本次范围。
- [x] T09 联合验证。依赖 T04、T07、T08。运行真实页面隔离用例、后端专项、桌面契约与路由清单检查。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12。

本轮完成本地开发与隔离验证，范围见 design.md 第 8 节。企业环境全链路验收另行记录。

- [x] T10 控制列表检查成本，覆盖长失效前缀、跨账号续扫拒绝、空页手动加载和历史整理期间无自动轮询。
- [x] T11 初次按页补录、增量通知、分段对账与暂停。覆盖清单未变、来源更新、原件失效及队列漏发恢复。既有自检未依赖该列表的页长或调度间隔。
- [x] T12 统一标题及空状态提示，验证网页切回后列表与个人用量同步刷新。覆盖 AC-04、AC-07。

本地组件测试和无头 Chromium 均覆盖空状态与重新聚焦。浏览器使用模拟列表和配额响应，确认用量从 0 GB 到 1 GB 再回到 0 GB。目标环境的真实跨端测试另行执行。

- TC-LIB-018 对照 F001 D6 验证工作文件操作列表与网页菜单。

## 自检影响

网页仅调整配额查询时机，默认角色、租户容量检查及配额接口均不变。
