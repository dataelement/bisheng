# Issue 166：原生空间工具的 ToolNode 绑定兼容修复

状态：本地未提交候选，等待主线程双轮独立审查。未推送、未远程调用、未部署。

## 根因与最小修复

真实105日志定位到 ToolNode 的 `_get_all_injected_args`；本地真实 StructuredTool + ToolNode 在 `tool_node.py:1984` 的 `get_type_hints(functools.partial(...), include_extras=True)` 复现 TypeError。直接调用工具的测试没有覆盖框架构建阶段。

[组合模块](../src/backend/bisheng/bootstrap/assistant_knowledge.py)以闭包工厂返回普通 `async invoke(**arguments)`，外层分别绑定 adapter、tool_name、schema。没有可被模型覆盖的默认参数，没有身份参数。原工具名、schema、Service、权限、租户上下文和空间范围检查不变；不新增上传入口，不改依赖或模型配置。

## RED / GREEN 与覆盖

[真实框架回归](../src/backend/test/api/test_assistant_toolnode_integration.py)先在未修复实现上取得真实 TypeError RED。修复后新增26项通过；同时回归既有adapter的范围、身份和缺省作用域检查，合计32项通过、9项未选。真实工具框架、契约、adapter.invoke均未模拟；仅隔离身份查询和业务 `_execute`，不访问数据库。

用例检查三个工具分别绑定正确且同一ToolNode中不串线；真实 `ainvoke` 进入adapter；user_id/tenant_id及adapter/tool_name/schema额外字段被拒绝；业务异常保留同一异常对象；越界空间不能触发业务。真实ToolNode把校验失败包装为 ToolInvocationError，用例核对其原始 ValidationError 中的 extra_forbidden。

闭包新增4条可执行语句均已覆盖，无新增分支。上述局部回归对整个assistant_knowledge模块的行/分支合并覆盖为55%（46条语句、18条未覆盖；14分支），未覆盖主要是原 `_execute` 的真实业务服务路径。不能把改动覆盖或本地模拟业务测试称为整个模块85%、完整组合回归或105验收。Ruff format/check与git diff检查通过。

## 准确runner

工作目录：`C:/Dev/projects/dataelem/cofco/bisheng-native-166/src/backend`。

既有Python3.11.14环境：pytest9.0.3、langchain-core1.4.8、langgraph1.2.10、langgraph-prebuilt1.1.0、pydantic2.12.4。没有安装或修改依赖。

```powershell
$runner166 = 'C:/Dev/projects/dataelem/cofco/bisheng-upload-token-1130/src/backend/.venv/Scripts/python.exe'
& $runner166 -X utf8 -c "import sys,types; sys.modules['bisheng.worker']=types.ModuleType('bisheng.worker'); import pytest; raise SystemExit(pytest.main(['test/api/test_assistant_toolnode_integration.py','test/api/test_assistant_knowledge_adapter.py','-k','toolnode or selected_space_does_not_expand or model_cannot_supply or bound_identity or factory_fails_closed','-q']))"
```

普通pytest在本地缺少运行config.yaml时，会被无关worker预加载阻断；runner仅跳过该包初始化，保留仓库原conftest，未修改应用或测试基础设施。`--noconftest`不能直接替代：契约导入还依赖既有配置隔离。

覆盖使用现有coverage7.12.0纯Python tracer，不安装插件、不写coverage数据文件：

```powershell
& $runner166 -X utf8 -c "import sys,types; sys.modules['bisheng.worker']=types.ModuleType('bisheng.worker'); sys.path.append('C:/Users/laiyi/AppData/Roaming/Python/Python313/site-packages'); import coverage; c=coverage.Coverage(timid=True,branch=True,data_file=None,source=['bisheng.bootstrap.assistant_knowledge']); c.start(); import pytest; code=pytest.main(['test/api/test_assistant_toolnode_integration.py','test/api/test_assistant_knowledge_adapter.py','-k','toolnode or selected_space_does_not_expand or model_cannot_supply or bound_identity or factory_fails_closed','-q']); c.stop(); c.report(show_missing=True); raise SystemExit(code)"
```

## 尚未完成与回滚

主线程双轮审查、完整组合回归、合并及与Issue165一起的105第二次部署尚未完成。本次不提交或推送。回滚仅需还原本次组合层绑定改动，由主线程统一处理。

模型HTTP401沿模型生成/OpenAI异步HTTP链路发生，是独立故障；本修复没有证明或解决模型配置/凭据问题。后续由主线程从已有daily模型选择合法可用测试模型，不改共享配置；N16/U15及其余现场验收仍不能记通过。PROJECTWIKI、CHANGELOG与错误知识库同步记录该限制。
