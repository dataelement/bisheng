# F004 E2E 覆盖与验收清单

环境：独立本机测试 MySQL 8.0 / Redis 7.2 / Elasticsearch 8.15.3；UTC JVM，合成数据与测试 license，未访问客户环境。

| AC | 自动化覆盖 | 执行结果 |
| --- | --- | --- |
| AC-01 | Python 黄金向量 30 事件 + 4 文件/QA；实际七流水线写入原 mapping | 通过 |
| AC-02 | 三种组合契约；仅看板真实签名、真实 JAR HTTP/WS、SSO 拒绝 | 通过 |
| AC-03 | 移除/篡改/移植签名；运行中文件撤销后拒绝补跑 | 通过 |
| AC-04 | txt 预检；合成历史 RSA 密钥保留 Trial/Pro；历史 Secret 不打包 | 通过（非客户真实密文） |
| AC-05 | 真实 ES bulk 错误不推进、重试恢复；Redis 旧 owner 拒绝提交 | 通过 |
| AC-06 | 商业详情/数据集/复制前置授权及有效授权仍不能绕过 F048 | 后端服务回归通过；完整登录 API/UI 待验 |
| AC-07 | OSS 保留原权限入口，非管理员拒绝配对 | 后端回归通过；完整 UI 待验 |
| AC-08 | 独立池/主 DataSource、真实 MySQL 时间字段及状态写入、UTC JVM | MySQL 通过；DM8 Linux 实机待验 |
| AC-09 | 三模式部署脚本、Compose prepare-only、实际 JAR 启停 | 本地通过；客户接管及镜像发行待验 |

## 运行证据

- Gateway 全套：1071 用例，1046 通过、25 跳过、零失败；后续 epoch 心跳修改另跑 UTC 真实中间件及授权五例通过并重新打包。
- 运行进程 E2E：`scripts/test_dashboard_runtime.py` 通过；使用独立随机管理 token，校验 403/400/11001、七任务状态、HTTP/WS 转发、license 文件刷新撤销。
- BiSheng：93 通过、5 跳过、1 排除。排除的 `test_dashboard_startup_uses_root_tenant_and_restores_context` 在同一 main 基线也失败（期望根租户 1，实际 9）；未修改相关逻辑。
- 部署脚本五例通过；打包 license-only 预检：仅看板授权在 requireGateway=false 成功，在 true 拒绝；联合授权 true 成功。
- 未运行完整 BiSheng 登录实例；没有将服务级测试冒充完整 API E2E。

## 发行前手动验证

- [ ] 在 Linux DM8 上验证 JDBC 表名/类型、文件/QA、Clob 和 license_info 状态写入，与 MySQL 对账。
- [ ] 用管理员及普通用户登录：只买看板可见商业看板，SSO 等原能力不可用。
- [ ] 过期/无效/心跳失效时拒绝商业详情、编辑、复制和已有商业 ES 数据；OSS 仍按原权限可用。
- [ ] 不同租户之间不能读取/编辑对方看板，原 F048 行为保持。
- [ ] 回归原 Gateway + 看板联合授权、仅 Gateway 以及历史独立服务部署。
- [ ] 从客户真实旧数据建影子索引，核对人数、Token、分钟并发、文件/QA；排空旧进程后接管并演练回滚。

整体状态：PARTIAL（代码与本地验证完成，发行环境/DM8/UI/客户接管未执行）。
