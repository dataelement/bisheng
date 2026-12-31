# 部门审计界面验证记录

## 基线与交付边界

- 从远端 alpha3 `b7a3714ecd` 合并当时最新 main `300c54d83e`，生成 `3efb4664c3`，已推送并通过 ls-remote 核验。main 没有合并冲突；alpha3 原有会话诊断能力保留。
- UI 在上述提交上开发，采用 Small feature 流程。参考用户提供的《BISHENG平台-部门审计设置Demo.html》的布局、树形交互与样式；业务规则以先前确认的规格和现有后端为准。
- 新增代码仅涉及平台前台、三语文案、接口封装及本功能文档；没有修改模型采集策略的服务端执行、桌面协议、权限或共享组件。

## 定向自动化验证

| 范围 | 结果 | 覆盖 |
|---|---|---|
| main 合并后的客户端现有测试 | 53 项通过 | 会话诊断、账号设置及发送/统一运行链路；本机 Node 25 缺少 canvas 兼容二进制，采用 jsdom 支持的无可选 canvas 模式执行，测试后还原依赖目录 |
| 平台审计前台测试 | 58 项通过 | 企业设置原有行为、部门接口请求、初始折叠、层级懒加载、搜索路径、分页追加与重试、隐藏修改保留、恢复继承、批次上限、统一撤销、预览不封顶、根 OFF、加密准备、只读、并发冲突、范围切换及键盘提示 |
| 后端已有部门审计回归 | 20 项通过 | test_department_model_audit.py、test_department_model_audit_api.py、test_model_audit_setting.py |
| 前台 lint / typecheck / check-i18n | 通过 | lint 有一条未改动文件 BatchTagDraftDialog.tsx 的既有未使用 eslint-disable 警告；未扩大抑制基线 |
| arch-guard / diff check | 通过 | 仅检查本次新增或修改文件；无架构违规和新增空白问题 |

前台命令（src/frontend/platform）：

```sh
pnpm exec vitest run --maxWorkers=1 --minWorkers=1 \
  src/pages/SystemPage/dsh/DepartmentAuditSettings.test.tsx \
  src/pages/SystemPage/dsh/auditPolicyPreview.test.ts \
  src/controllers/API/dshAuditDepartments.test.ts \
  src/pages/SystemPage/dsh/ModelAuditMode.test.tsx \
  src/pages/SystemPage/dsh/ModelAuditMode.http.test.tsx \
  src/pages/SystemPage/dsh/ModelAuditPanel.test.tsx \
  src/controllers/API/dshModelAudit.test.ts
```

## 浏览器验证与 QA 复验

使用真实 React 组件、正式页面主题和中文文案，在本地临时预览入口配合示例 API 响应验证。示例数据仅用于本地浏览器，不进入产品代码；验证后已关闭预览服务并移除入口。

| AC | 操作及观察 | 结果 |
|---|---|---|
| AC-01 | 与 Demo 对照：直接展示审计采集设置，企业初始收起，逐级展开财务部与核算组；右侧带边框下拉框、左侧继承/独立来源 | 通过 |
| AC-02、AC-03 | 将财务部从继承改为元数据与原文，核算组即时显示同档；表头变为保存后生效、底部出现撤销与待保存项；保存后重新展开，读取到已保存模式 | 通过 |
| AC-06 | 390px 窄屏检查：文案与下拉框按容器调整，DOM 页面滚动宽度与视口宽度均为 390px；验证后恢复浏览器尺寸 | 通过 |

复验环境中的管理员应继续检查：企业 OFF 后原独立部门设置保留，重开后恢复；下级显式 CONTENT 不受普通父部门 OFF 限制；只读账号只能展开查看；切换管理范围时不带入旧范围的修改；与他人同时编辑时按冲突提示重新加载。以上边界已由本地组件和既有后端测试覆盖。

**真实环境联调未执行**：本次未连接实际认证会话、MySQL/DM8 或真实员工模型请求做端到端采集验证；不把本地预览或接口测试等同于部署验收。未修改任何实际环境审计设置。

## 代码复核

按 Ponytail Review 检查变更及调用链，未发现阻断项：沿用 canConfigure 与后台权限；部门数据仅经包装请求层并带目标 tenant_id；切换范围和修订会销毁旧树并中止请求；只提交差量，不覆盖未加载部门；INHERIT 与同值显式设置分别保存；保存失败刷新服务端快照。

搜索路径可能包含尚未加载的祖先。该情况下不臆测继承模式，提示保存后确认；已加载路径可即时预览。最终采集结果仍由服务端按主部门判定。没有引入 Demo 中已否定的普通部门封顶、解除保护、客户端版本握手或新的授权机制。
