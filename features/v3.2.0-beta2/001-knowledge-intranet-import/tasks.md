# 3.2.0-beta2 知识库导入

需求与设计已确认，按用户修订使用 YAML 统一保存。用例见 test-cases.md。

- [x] T1 基础配置。为 test/api/test_f027_settings_audit.py 增加校验用例，修改 initdb_config.yaml、api/v1/endpoints.py 和 common/services/config_service.py。覆盖 AC: AC-01
- [x] T2 后端。先扩展 test/core/test_safe_download.py 与 test/open_api/test_filelib_param_errors.py，再为 core/external/safe_download.py 两种传输和 core/cache/utils.py 添加可选策略。依赖 T1。覆盖 AC: AC-02, AC-03, AC-04, AC-06
- [x] T3 两入口及提示。接入知识空间导入和 filelib 上传。更新 packages/locales 的 api_errors，生成 Platform、Client 译文并验证。依赖 T2。覆盖 AC: AC-05, AC-06
- [x] T4 升级说明及回归。更新 docs/upgrades/v3.2.0-beta2.md，核验开关和原行为。依赖 T3。覆盖 AC: AC-01, AC-07

## 自检影响
网页抓取自检直接调用 fetch，不经过导入入口。保留现有网络策略，核对自检说明。无 Worker 变更。

## 验证记录
- 后端定向回归 1392 通过，14 跳过。使用本机缓存的 uv.lock 对应版本补齐测试环境，未更新共享虚拟环境。覆盖系统设置、升级补齐、开关往返、导入、签名引用、文件列表、附件、图片、MCP、自检和部署引导。13 项缺自检站点地址，1 项缺 Playwright Chromium，均未执行。
- 管理端配置与网页导入 8 通过，客户端错误提示 17 通过。客户端测试关闭全量覆盖率且按可选 canvas 未安装运行。三语译文生成校验通过。
- 部署清单 245 项校验通过，Ruff 导入和静态错误检查、git diff --check 通过。架构检查无违规，两项基线警告见 review.md。现场验收仍待执行。
