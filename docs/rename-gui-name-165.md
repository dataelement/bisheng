# 新入口重命名长度对齐 GUI（Issue 165，本地候选）

基线 `e7e3c7c06b`，分支 `fix/165-rename-gui-name`。仅调整 [共享输入模型](../src/backend/bisheng/knowledge/domain/schemas/knowledge_space_rename_schema.py) 的 `name`。MCP 的 `KnowledgeFileRenameInput` 是此模型的别名；原生助手工厂使用同一个 `args_schema`，adapter 也重新验证它。历史 HTTP DTO、GUI、mutation、权限和审批均未修改。

## 名称规则与兼容边界

GUI `SpaceDetail.validateFileName` 对完整名称调用 JavaScript `trim()` 后，要求 `getFullWidthLength(name) <= 50`。包含完整后缀；不截断、不拆分正文、不更改字符白名单或 Unicode 规范形式。

本次用显式 JS trim 字符集代替 Python 默认 `strip()`：U+0009–000D、0020、00A0、1680、2000–200A、2028、2029、202F、205F、3000、FEFF。仅裁剪首尾，内部字符保留。U+001C–001F、0085、180E、200B 不裁剪。尤其 FEFF 在 JS 中裁剪，Python 默认 strip 不裁剪；U+0085、001C–001F 则相反。

采用两倍整数权重，限值 100：ASCII 每 UTF-16 unit 权重 1，其他 unit 权重 2，非 BMP 码点含两个 unit、权重 4。因此 100/101 ASCII、50/51 汉字、25/26 普通非 BMP emoji 分别接受/拒绝。emoji 序列按 unit 计算，不按视觉字形或 grapheme 计算。

`name` 原有 Pydantic min/max length 保留，GUI 权重是额外运行时约束，JSON Schema 的 maxLength=500 不能表达加权上限，故字段 description 显式说明。`expected_name` 原来没有 max_length，本次仍不设上限、不 trim，保留确认快照逐字比较，支持长旧名改短。

二轮复核发现 Python 进程内的 bytes/bytearray 可绕过 before validator：非 str 原样返回后被 Pydantic 隐式解码，短值、空白值和 101 ASCII 均可能接受。先新增两种类型各三项 RED（6 failed / 69 deselected / 0.50s，均 DID NOT RAISE），再仅对 `name` 字段设置 `strict=True`，明确必须输入 str；不修改其他字段类型策略，尤其 `expected_name` 完全不变。JSON 不存在二进制值，另外五项真实 `model_validate_json` 测试固定字符串的裁剪、空值、ASCII 和 emoji 边界。修复后模型测试 **80 passed / 0.25s**；本轮 delta 仍待主线程独立双轮复核，不沿用此前评分宣称修后已通过。

纯长度函数可计算孤立 surrogate 与显式 surrogate pair 的 UTF-16 权重；但既有 Pydantic 字符串校验拒绝 Python 中含 surrogate 的字符串，本次保留该行为。相关测试仅在本机内存操作，不做 JSON 网络传输、数据库写入或真实文件创建。

## TDD 与复跑

新测试：[边界测试](../src/backend/test/knowledge/test_rename_name_contract.py)、[MCP/原生助手接线测试](../src/backend/test/api/test_rename_name_adapter_contract.py)。先写测试、在原源码观察真实断言失败，再修改 schema。最初测试发现 Pydantic 原本拒绝 surrogate，已纠正测试预期，未放宽生产类型校验。

以下从 `src/backend` 执行；复用既有 Python 3.11 解释器，不安装依赖。配置文件内容为 `{}`，只读复用。

```powershell
$py = 'C:/Dev/projects/dataelem/cofco/bisheng-upload-token-1130/src/backend/.venv/Scripts/python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:PYTHONPATH = $PWD.Path
$env:config = 'C:/Dev/projects/dataelem/cofco/bisheng-suite-rename/src/backend/.scratch-backup/test-config.yaml'
```

可复跑 RED：在独立 Python 进程内读取 HEAD 基线 schema 并执行，仅替换该进程的模型定义，不回写源码。三个用例均因 `DID NOT RAISE ValidationError` 失败，结果 **3 failed / 0.40s**，不是 ImportError。

```powershell
& $py -c "import subprocess; import bisheng.knowledge.domain.schemas.knowledge_space_rename_schema as schema; original=subprocess.check_output(['git','show','HEAD:src/backend/bisheng/knowledge/domain/schemas/knowledge_space_rename_schema.py']); exec(compile(original,'baseline-schema','exec'),schema.__dict__); import pytest; raise SystemExit(pytest.main(['test/knowledge/test_rename_name_contract.py::test_new_name_above_gui_weight_limit_is_rejected[ascii101]','test/knowledge/test_rename_name_contract.py::test_new_name_above_gui_weight_limit_is_rejected[cjk51]','test/knowledge/test_rename_name_contract.py::test_new_name_above_gui_weight_limit_is_rejected[emoji26]','--confcutdir=test/knowledge','-q','-p','pytest_asyncio.plugin','-p','no:cacheprovider','--tb=short','--capture=sys']))"
```

GREEN：纯模型 **69 passed**。覆盖完整后缀、混合字符、所有 JS trim 字符、内部空白、非 JS trim 字符、500/501 字符旧名、文件/目录、空值与类型、surrogate 权重及既有拒绝行为。覆盖率在内存统计、不写 coverage 数据文件：schema **38 statements / 6 branches，全部覆盖，100%**。

```powershell
& $py -m pytest test/knowledge/test_rename_name_contract.py --confcutdir=test/knowledge -q -p pytest_asyncio.plugin -p no:cacheprovider --tb=short --capture=sys
```

二进制值 RED 使用同一命令追加 `-k in_process_binary`，须在增加 `strict=True` 前运行；修后同命令为 GREEN，完整文件现为 80 项。

strict string delta 最终局部组合沿用下文 runner 并加入已更新旧边界测试：**97 passed / 2 warnings / 32.46s**。重新测量 schema 为 **38 statements / 6 branches，100%**（模型80项、带覆盖率0.96s）；Ruff 与 diff 检查通过。未运行原 575 大组合，由主线程保持原顺序复核。

真实助手/MCP 接线及既有助手局部回归 **85 passed / 2 warnings / 21.52s**。使用已有测试预加载适配，仅在进程内跳过 worker 的额外真实预加载，不改 conftest：

```powershell
& $py -c "from test.fixtures import mock_services; mock_services._REAL_SUBMODULES=[]; import bisheng.common.services.config_service; import pytest; raise SystemExit(pytest.main(['test/knowledge/test_rename_name_contract.py','test/api/test_rename_name_adapter_contract.py','test/api/test_assistant_knowledge_adapter.py','-q','-p','pytest_asyncio.plugin','-p','no:cacheprovider','--tb=short','--capture=sys','--disable-warnings','-o','asyncio_mode=auto']))"
```

## 受影响旧测试与未验证项

额外合跑 `test/open_mcp/test_file_rename.py` 曾得到 142 passed / 4 failed：

- `test_name_is_trimmed_before_the_shared_500_character_limit` 原来断言新名 500 个 ASCII 可接受，与 Issue165 新契约冲突。用户随后授权同步更新，现更名为 `test_name_is_trimmed_before_the_gui_weighted_limit_without_restricting_expected_name`：保留先 trim 再校验的意图，断言 100 ASCII 接受、101 拒绝，并保留超过 500 字符且含首尾空白的 `expected_name` 原样快照。生产代码没有随本轮测试修订继续修改。
- 三项 GUI direct 文件测试因上述简化预加载缺少 `bisheng.worker.knowledge.rebuild_knowledge_worker` 而失败，不能当作产品回归，也不能宣称整组通过；主线程沿用原 575 项组合顺序复核。未修改 conftest、worker 或依赖规避。

旧断言更新后，使用上文相同局部 runner，在 pytest 参数中额外加入 `test/open_mcp/test_file_rename.py::test_name_is_trimmed_before_the_gui_weighted_limit_without_restricting_expected_name`：**86 passed / 2 warnings / 20.21s**。Ruff 与 diff 检查通过。这是局部稳定结果，不替代主线程原顺序组合回归。

本地测试不等于 105 验收。独立双轮 Codex、所有组合回归、PR/合并和部署均由主线程后续处理；当前未提交、未推送，未访问 105 或正式环境。回滚仅需撤回本次 schema 校验与对应契约说明，无数据库/配置迁移。索引见 [PROJECTWIKI](../PROJECTWIKI.md) 和 [CHANGELOG](../CHANGELOG.md)。
