# Tasks: 云端工作台 —— 员工导入插件 / 工作台走审批（F008）

## 状态

- 分支：`feat/3.1.0-008-market-import-approval`，叠在 F007 之后。
- 2026-11-27 01:55：立项。
- 2026-11-27 03:55：A–D 代码完成；本机 `verify_f008.py` 18 / 18；顺带修了 F003 的所有者登记在 worker 进程上取不到 facade 的问题。

## Tasks

- [x] A1 `review_reason` 列（两张表）+ 迁移；视图带 `review_reason`。覆盖 AC-04
- [x] B1 审批场景：预设、播种、`dsh_market/domain/import_approval.py`（处理器 + `submit_import_request`）、工厂分支。覆盖 AC-01 / AC-03 / AC-04 / AC-07
- [x] C1 导入接口：员工 → pending + 审批；管理员照旧；员工端排除；持有者管理表含自己的；审批中拒绝授权；再次导入复用。覆盖 AC-01 / AC-02 / AC-05 / AC-06
- [x] D1 管理后台导入对话框文案；网页通知映射与三语。覆盖 AC-08
- [x] E1（2026-11-27 03:55）后端新测试 `test_import_approval.py` 8 条 + F003 测试改写 + 权限 API / 播种契约更新，dsh_market 等选集通过；迁移本机 MySQL 升降级通过；平台 tsc-strict / eslint / check-i18n 过，dsh 相关 vitest 85 条过（preview 6 条基线既有失败）。本机 `tools/f002-local/verify_f008.py` 18 / 18：持有者导入 → 审批中（管理表可见、员工端不可见、不能授权）→ 管理员待办出现「插件导入审批」→ 通过后 approved、导入人可见且能管理权限、他人不可见 → 新版本再导入重新审批 → 驳回附理由 → 管理员导入照旧全员可见。**两个发现**：① Celery 不跟 tmux 一起死，旧 worker 抢任务（启停脚本已加 pkill）；② `ensure_owned_registered` 在 worker 上取 `.components.facade` 报错（F003 遗留，F005 的 `register_release` 在生产上同样会踩到）——已修。**未验到**：工作台包的员工导入（接口同路径，单测覆盖）、网页「我的审批」页面展示（通知文案映射已加）、达梦。基线对比（app_publish / dsh_market / approval / permission / app_runtime / open_api）：新增失败 3 条，经二分全部是 `test/permission/test_middleware_token_version.py` 把 `config_service.settings` 换成 mock 且不还原造成的顺序污染（入口测试打桩打在了 mock 上），两个入口测试模块改为通过服务模块的 `settings` 引用打桩后，污染组合 26 / 26 通过（提交见 git log）；基线有本分支无 95。
