# 1118 频道文章切分脚本回移与环境兼容核验

日期：2026-12-02。

## 回移范围

- 目标基线：`origin/feat/cofco-1118-3.0.0-beta1`，`5562bb0401a9303ee30173b0d80a05558b9195fe`。
- 来源：1125 的 `1d4a9575445d077fe1da439e1a16b318dde1ba22`，使用 `cherry-pick -x` 无冲突回移，所得提交 `e46e814099`。
- 未合入 1125 整条分支。脚本、测试、说明及原有 1125 历史验证证据随原提交保留；本次结果单独记录，不能把旧证据当作 1118 本次验收。
- 默认仍为 clone 备份 + split、native 检查，不读正文；可选 full，批量默认 100。

## 分支依赖对照

1118 基线与来源提交在以下路径完全一致，无需补依赖、修改应用配置模型或引入数据库迁移：

| 范围 | 核验内容 |
|---|---|
| `core/config/`、`common/services/config_service.py` | `channel_article_index`、严格正整数配置、默认 3、服务配置加载方式 |
| `core/context/`、`core/search/elasticsearch/` | `instance_role="maintenance"` 初始化、关闭、默认 search ES 注册及取得连接 |
| `core/database/`、`core/cache/`、`core/storage/minio/`、`core/prompts/` | 维护进程初始化相关实现 |
| `channel/domain/es/article_index.py` | 文章 mappings/analyzer 与新建分片配置 |
| `pyproject.toml`、`uv.lock` | Python 与 ES 客户端依赖声明、锁文件 |
| `docker/docker-compose.yml`、`docker/bisheng/config/config.yaml` | 部署模板与 ES 8.12.0 镜像配置 |

## 实际环境差异与修正

### 磁盘 low watermark 会阻止 clone/split

在 109 单独启动临时 ES 8.12.0，首次实测发现宿主可用磁盘约 38 GiB、使用率约 87%，高于默认 low=85%、低于 high=90%。ES allocation explain 的 `disk_threshold` 明确拒绝 clone 恢复分片分配。原预检只看 high，可能在源停写之后才失败。

本次追加修正：split 按 **low** 水位计算节点容量，遵循百分比/比例水位的 `max_headroom`，绝对字节水位不套用该上限；不满足时在创建锁和源 write block 前停止。reindex 仍使用 high。新增用例覆盖 85%～90% 区间、百分比/比例 headroom 和绝对字节门槛。

正常路径回归仅将本次临时 ES 的 low 调为 88%，未修改任何业务 ES。另一个真实用例临时收紧 low，验证脚本拒绝执行后：无锁/备份/目标产生、源仍可写、数据保留，随后恢复测试配置。

测试清理也按本套件锁中记录的精确、可验证名称回收尚未分配且未复制 `_meta` 的 resize 目标，避免一次预期失败污染后续用例；不使用无条件通配符删除。

### 不能把脚本混放到任意版本镜像

| 109 运行环境 | 实测接口情况 |
|---|---|
| `bisheng-backend-dm`，中粮镜像 `cofco-delete-guard-8dfda5004` | Python 3.11.15、ES 客户端 8.19.2、DM 驱动 `dm+dmpython`；具备 `channel_article_index`（3）及 maintenance 初始化接口 |
| `bisheng-310-backend`，`feat_3.1.0` 镜像 | Python 3.11.18、ES 客户端 8.19.2、MySQL 驱动 `mysql+pymysql`；具备 maintenance 接口，但缺少 `channel_article_index` |

后者是应用代码/配置模型版本不同，不能归因为 MySQL 不兼容；直接复制三个脚本到此 3.1 镜像不能保证运行。应使用完整、匹配的 1118 后端环境，不能用脚本兜底值掩盖缺失配置。

数据库 URL 也须沿用服务配置格式：1118 的配置校验会解密 DSN 中的密码。测试首次手写明文 MySQL DSN 得到 `InvalidToken`，按现有 `encrypt_token` 格式生成测试密码后，MySQL 初始化和 ES dry-run 通过。该规则在 1118/1125 相同，不改配置加载逻辑；现场直接使用服务已有 `config`，不要手工改成明文连接串。

## 验证结果

- 1118 定向测试：**63 passed**，7 项既有依赖警告。
- 中粮合并守卫 `test/cofco`、`test/celery`、`test/database/test_alembic_single_head.py`：**28 passed**，7 项既有依赖警告。
- 真实 ES 用例在 109 中粮容器内执行：**12 passed，13.02s**，14 项 ES Tasks API technical-preview 警告。使用临时目录内的独立 pytest，不安装或升级服务依赖。
- 覆盖 1→3、3→6、空索引、具体索引/别名、native/full、显式 reindex、未刷新增改删、routing/alias/pipeline、备份回切、响应丢失、low watermark 前置拒绝及大正文。
- 大正文使用真实 ARTICLE_MAPPINGS 和 ngram 1..3：25 篇、正文合计 7,967,652 bytes、最大单篇 JSON 9,793,092 bytes；native 迁移约 0.91s，采样最高堆 420,748,880 bytes。测试另外逐篇 GET 比对内容；脚本自身不调用全文搜索或 reindex。时间仅代表本次合成样本。
- MySQL 配置预检已通过：在同一中粮容器加载 `mysql+pymysql` 配置（测试库地址故意不可达），完整 app context 初始化后仍能完成隔离 ES dry-run。证明脚本无需执行 MySQL SQL，不代表 MySQL 业务读写验收。
- 直接 CLI：DM 配置 dry-run → apply（complete）→ status（COMPLETE、write_block=false）→ noop 均通过；5 篇原文/routing 保持，业务别名新增、更新、删除正常。telemetry ES 故意设为另一个不可达地址，仍可完成迁移，证明使用 search ES。临时配置及脚本均放在 `/tmp`，不覆盖服务文件。
- 分支依赖对象哈希、运行环境和测试摘要见 [summary.json](evidence/cofco-1118-article-split-20261202/summary.json)，同目录保存六份 CLI JSON，不含凭据或正文。专用 ES、测试工具及临时配置在完成验证后清理。

## 执行前仍需满足

1. 使用 1118 对应的完整后端代码和服务 Python 环境，三个脚本一起更新；使用与服务一致的 `config`。
2. 配置正确的 search ES、认证/TLS/管理权限；不能误用 telemetry ES。源须为唯一实体且 green，所有副本就绪。
3. 数据节点低于 ES 的 low watermark，并留足 clone/split 临时 segment 与副本空间；失败时先释放空间或扩容，再重做 dry-run。
4. 正式执行前停并排空所有频道文章写入。旧 run、写屏障、半成品和活跃任务须先审计，不能靠换 run-id 接管。

尚未执行客户 119 GB / 198483 篇现场迁移、真实多节点/副本压力或全部平台验收。本次只操作专用测试 ES，不改业务 ES 水位、不部署业务代码、不处理客户历史失败 run。
