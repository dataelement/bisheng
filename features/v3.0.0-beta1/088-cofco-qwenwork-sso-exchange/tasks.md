# Tasks — F088 千问办公免登换票

**关联规格**: [spec.md](./spec.md) · 设计: [design.md](./design.md)

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md / design.md | ✅ | 2026-12-01 |
| 实现 | ✅ 9 / 9 | 后端 47 例、审计可见性 2 例、platform 前端 5 例、client 13 例全绿；codex 五轮评审已处置（design §9）。两个后端测试文件要分开跑（design §8） |
| 现场验证 | ⏳ | 需中粮测试租户：千问侧开启变量与自定义链接；员工号字段以统一认证 profile 实测为准（design §10 已确认地址与取值方式） |

- [x] **T001** 配置项 `open_api.qwenwork_sso`（`core/config/open_platform.py`）与配置模板注释（`docker/bisheng/config/config.yaml`）— AC-01
- [x] **T002** 错误码 26060–26063（`common/errcode/open_api.py`）并登记到 `test_error_codes.py` — AC-01/02/03/04
- [x] **T003** 第三个用途位 `qwenwork` 与 `issue(max_ttl=...)`（`personal_token_service.py`）— AC-05
- [x] **T004** 换票服务 `qwenwork_exchange_service.py`：userinfo 核验、点分字段、缓存、按数据库的方式比较员工号、不开户 — AC-02/03/04/07
- [x] **T005** 接口 `qwenwork_exchange.py` 与路由注册；中间件豁免 — AC-06/08/09
- [x] **T006** 后端用例 `test_qwenwork_exchange.py` — AC-01 至 AC-09
- [x] **T007** client 落地页 `pages/QwenworkSso/` 与路由、三语文案 — AC-10
- [x] **T008** client 用例 `qwenworkSignIn.test.ts` — AC-10
- [x] **T009** platform 台账用途 `qwenwork` 与三语文案 — AC-11
- [x] **T010** 换票的两个审计动作进运维审计页（后端白名单、前端动作列表与模块筛选、三语文案）与用例 — AC-08
- [x] **T011** 拒绝原因按错误的类型判（`QwenworkSsoAmbiguousAccountError`、`QwenworkSsoNoActiveTenantError`），审计原因码分三种；不是本功能的拒绝也带 `no-store`；模块筛选的前缀转义；用例钉住查询形状 — AC-03/AC-08
