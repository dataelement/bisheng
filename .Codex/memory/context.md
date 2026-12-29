# 当前工作

Issue165 复核 delta：before validator 对非 str 直接返回时，Pydantic 可随后解码 bytes/bytearray 绕过校验。仅 name Field(strict=True) 收口，6 RED 后模型80 GREEN；JSON字符串与expected_name保持原策略，不扩其他类型。修后delta待主线程独立两轮复核，未提交。

Issue165 本地候选：仅共享重命名 schema 新名称对齐 GUI JS trim/UTF-16 weighted50；expected_name 原样、不收紧历史 HTTP/mutation。Pydantic 既有 surrogate 拒绝必须保留，纯权重测试仅在本机内存运行。69 项模型边界与 schema 行/分支100%；受影响旧新名500断言经用户授权同步更新为100/101 ASCII与长expected_name保真，未改worker夹具。未提交/推送/部署，独立双轮 Codex 由主线程完成，见 [专项说明](../../docs/rename-gui-name-165.md)。

## Issue163 上一任务记录

Issue 163：105 的 152 KB 脚本文件解析失败，根因调查可复现聚合 embedding 输入超限。候选顺序分批保留全部分片；须两轮独立 Codex、PR 合并后才可部署 105，并正常重试原资源。正式环境、共享模型与租户配置不变。现场 67 项仍未全部完成；审批及多用户需合法账号，不能以单人私有空间替代。详见 [专项说明](../../docs/105-embedding-input-limit.md)。

## 前期记录（不代表当前状态）

本轮仅知识空间文件及文件夹重命名、不支持类型跳过上传。对应 PR 153、154、155，套件 PR 22；均保持草稿，不变更正式环境。

已保存隔离工作树开发和真实取名/命令构建回归。后端组合 575 项通过，客户端生产构建通过；原始基线的 10 项严格类型诊断仍存在。新增 OpenAPI 源文件本地校验通过，尚未导入或发布。

当前独立补充审查发现的内部 client 缺失、套件文件消失导致批次中断均已修正，Codex 局部复核关闭两项，45/50；主线程复跑套件 57 项通过。指定 Claude 首轮因 RESOURCE_EXHAUSTED 未完成，不得用其他模型替代为已通过；PR 合并、105 验证和整体目标仍未完成。

实施与限制见[助手接入说明](../../docs/suite-assistant-integration.md)，错误预防见[错误知识库](error-knowledge.md)。实际现场清单由文档仓维护，不把局部单元测试替代现场验收。

## Issue 166 本地候选

原生ToolNode在partial的get_type_hints处失败；真实框架RED后以无默认参数的异步闭包绑定修复，26项新增/32项局部组合通过。仅本地未提交，主线程独立审查、完整回归和105部署待完成；401独立。复现与边界见[专项说明](../../docs/native-toolnode-166.md)。
