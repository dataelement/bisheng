# K8s 升级操作手册

现在环境是 2.2。在工作负载页面和 ConfigMap 页面上操作，另外准备一个能连上 MySQL 的客户端。没有 `kubectl`。备份别人已经做了，这里不导出、不打快照。库名按 `bisheng` 写，实际库名不同时，把 SQL 里的 `bisheng` 换成实际库名。客户端里先执行 `USE bisheng;`。

`p2/` 目录里的 `.sh` 不执行。SQL 写在每一跳里，在 MySQL 客户端执行。镜像里的命令在专门的脚本 Pod 里执行。

每一跳按对应章节更换镜像、配置工作负载并执行 SQL 或脚本。业务入口全程保持关闭。除 2.4.0 需要临时启动一个 backend 完成建表初始化外，业务 backend、worker、frontend 的副本数从第一跳起保持 0，到 2.5 的脚本跑完再恢复。MinIO、Milvus、Elasticsearch、etcd 的镜像和环境变量全程不改。

页面上打不开 Pod 终端时，把这一跳「脚本 Pod 里执行」的命令写进 ConfigMap，挂进脚本 Pod，启动命令改成 `bash` 这个文件。结果看这个 Pod 的日志。能开终端就在终端里执行，启动命令用 `sleep infinity`。

入口从现在起不要放流量。把现网 backend、worker、frontend 的副本数改成 0，等 Pod 都停掉。

---

# 从 2.2 升到 2.3.0-beta1

## 1. 先拉取这些镜像

```text
dataelement/bisheng-backend:v2.3.0-beta1
dataelement/bisheng-frontend:v2.3.0-beta1
```

先新建 Deployment，名字 `bisheng-migrate`，和 backend 放在同一个命名空间。后面把它称作脚本 Pod。把它的镜像改成上面的 backend，副本数改成 1。Pod 变成运行中，backend 镜像就拉好了。frontend 这个 tag 同步到集群能访问的镜像仓库。

## 2. 配置 Deployment 和环境变量

脚本 Pod：

| 项 | 值 |
|---|---|
| 镜像 | `dataelement/bisheng-backend:v2.3.0-beta1` |
| 启动命令 | `sleep infinity`。命令和参数分两栏时，命令填 `sleep`，参数填 `infinity` |
| 副本数 | 1 |
| 环境变量 | 从现网 backend 原样复制，这一跳不新增、不修改 |
| 挂载 | 与现网 backend 同一份 `config.yaml` |

业务 Deployment 只改镜像，环境变量不改，副本数保持 0：

| 工作负载 | 镜像 |
|---|---|
| backend | `dataelement/bisheng-backend:v2.3.0-beta1` |
| worker | `dataelement/bisheng-backend:v2.3.0-beta1` |
| frontend | `dataelement/bisheng-frontend:v2.3.0-beta1` |

业务启动命令保持升级前的原样。

## 3. 在哪里执行 SQL 和脚本

SQL 在 MySQL 客户端整段执行。某一条加列报 `Duplicate column`，或删列时报列已经不存在，跳过这一条，继续后面的语句。

```sql
# 知识库表新增元数据列
alter table knowledge add metadata_fields json default null;

# 知识库文件表新增
alter table knowledgefile add column user_name varchar(255) null after user_id;
alter table knowledgefile add column updater_id int null;
alter table knowledgefile add column updater_name varchar(255) null after updater_id;
alter table knowledgefile add column user_metadata json default null;
alter table knowledgefile
    modify update_time datetime default CURRENT_TIMESTAMP not null on update CURRENT_TIMESTAMP;

# 删除旧的关于文件元数据的定义
update knowledgefile set user_metadata=extra_meta where user_metadata is null;
alter table knowledgefile drop column extra_meta;

# 更新用户名
update knowledgefile f join `user` u
on f.user_id = u.user_id
set f.user_name = u.user_name
where f.user_id is not null;

# 更新文件更新用户ID
update knowledgefile
set knowledgefile.updater_id=knowledgefile.user_id
where knowledgefile.updater_id is null;

# 更新文件更新用户名
update knowledgefile f join `user` u
on f.updater_id = u.user_id
set f.updater_name = u.user_name
where f.updater_id is not null;
```

SQL 做完，再进脚本 Pod 执行。这一步必须用 `v2.3.0-beta1` 里的代码。

```sh
cd /app || exit 1
sh bisheng/script/knowledge.sh convert_all
```

这一步把旧知识库写成新的 Milvus 集合和 ES 索引，名字带 `_new`，并改 `knowledge` 里的集合名、索引名。写成功后删除旧集合和旧索引。问答库、`partition_` 开头的库、已经是新格式的库会跳过。写到一半停了，不要重跑。先看库名和新旧索引是否还对得上。对不上就停。

回到 MySQL 客户端检查：

```sql
SELECT COUNT(*) FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA='bisheng' AND TABLE_NAME='knowledge' AND COLUMN_NAME='metadata_fields';

SELECT COUNT(*) FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA='bisheng' AND TABLE_NAME='knowledgefile' AND COLUMN_NAME='extra_meta';
```

第一行是 `1`，第二行是 `0`，这一跳才算过。把脚本 Pod 的副本数改成 0。业务副本数继续保持 0。

---

# 从 2.3.0-beta1 升到 2.3.0

2.3 的 beta2、beta3、beta4 没有要执行的 SQL，跳过。

## 1. 先拉取这些镜像

```text
dataelement/bisheng-backend:v2.3.0
dataelement/bisheng-frontend:v2.3.0
```

脚本 Pod 的副本数先改成 0，镜像改成上面的 backend，再把副本数改成 1。Pod 变成运行中，backend 镜像就拉好了。frontend 这个 tag 同步到集群能访问的镜像仓库。

## 2. 配置 Deployment 和环境变量

脚本 Pod：

| 项 | 值 |
|---|---|
| 镜像 | `dataelement/bisheng-backend:v2.3.0` |
| 启动命令 | `sleep infinity` |
| 副本数 | 1 |
| 环境变量 | 仍是现网 backend 的那一份，不改 |
| 挂载 | 保留现网 backend 的 `config.yaml`，不需要额外挂载脚本。 |

业务 Deployment 更新镜像，环境变量不改，副本数保持 0：

| 工作负载 | 镜像 |
|---|---|
| backend | `dataelement/bisheng-backend:v2.3.0` |
| worker | `dataelement/bisheng-backend:v2.3.0` |
| frontend | `dataelement/bisheng-frontend:v2.3.0` |

**业务启动入口（不是升级脚本）：** [官方 v2.3.0 Compose](https://github.com/dataelement/bisheng/blob/v2.3.0/docker/docker-compose.yml) 将 `entrypoint.sh` 挂到 `/app/entrypoint.sh`，分别以 `sh entrypoint.sh api`、`sh entrypoint.sh worker` 启动业务。若在 2.3.0 启动服务，且 K8s 用 ConfigMap 等覆盖了这个文件，应先将外部脚本对齐[对应版本的入口](https://github.com/dataelement/bisheng/blob/v2.3.0/docker/bisheng/entrypoint.sh)；只换镜像不会更新挂载文件。若已使用对应镜像内的入口，无需另挂脚本。若按队列拆分 Deployment，应保证默认 `celery` 队列有消费者、全套部署只有一个 Beat；v2.3.0 的 `worker` 模式已包含两者。

本手册连续升级到 2.5.0-SG，在 2.3.0 这一跳业务副本保持 0，**不要在脚本 Pod 里运行 `entrypoint.sh`**，也不必为未启动的中间版本临时替换挂载。最终恢复业务前，按目标 SG 交付版本核对实际启动命令与挂载，不要沿用旧版入口。

## 3. 在哪里执行 SQL 和脚本

SQL 在 MySQL 客户端执行：

```sql
INSERT INTO `roleaccess` (`role_id`, `type`, `third_id`)
SELECT r.id, 99, 'frontend'
FROM role r
WHERE NOT EXISTS (
  SELECT 1 FROM roleaccess a
  WHERE a.role_id = r.id AND a.type = 99 AND a.third_id = 'frontend'
);

INSERT INTO `roleaccess` (`role_id`, `type`, `third_id`)
SELECT r.id, 99, 'backend'
FROM role r
WHERE NOT EXISTS (
  SELECT 1 FROM roleaccess a
  WHERE a.role_id = r.id AND a.type = 99 AND a.third_id = 'backend'
);
```

SQL 成功后，在 `v2.3.0` 脚本 Pod 中执行镜像自带的两个脚本：先重建统计 ES 索引，成功后再重算统计中间表。每条开始和结束各打一行时间。日志里没有对应的「完成」就停，不要跑下一条。

```sh
set -e
cd /app
echo "$(date '+%F %T') 开始 telemetry_events_reindex.sh"
sh -e bisheng/script/telemetry_events_reindex.sh
echo "$(date '+%F %T') 完成 telemetry_events_reindex.sh"
echo "$(date '+%F %T') 开始 mid_table.sh"
sh -e bisheng/script/mid_table.sh
echo "$(date '+%F %T') 完成 mid_table.sh"
```

以上是首次从旧实体索引升级的命令。若已确认 `base_telemetry_events` 已是指向 `base_telemetry_events_v1` 的别名，且数据已核对，不要重复重建，只执行尚未完成的中间表脚本。索引缺失、上次执行中断或脚本报错时，停在这一跳，不要盲目重跑。

过了就把脚本 Pod 的副本数改成 0。业务副本数继续保持 0。

---

# 从 2.3.0 升到 2.4.0-beta1

这一跳没有要在容器里跑的脚本。脚本 Pod 保持副本数 0。

## 1. 先拉取这些镜像

```text
dataelement/bisheng-backend:v2.4.0-beta1
dataelement/bisheng-frontend:v2.4.0-beta1
```

本跳只执行 SQL，不用为了拉镜像启动脚本 Pod。

## 2. 配置 Deployment 和环境变量

脚本 Pod 这一跳不启动。环境变量和挂载不用改。

业务 Deployment 只改镜像，环境变量不改，副本数保持 0：

| 工作负载 | 镜像 |
|---|---|
| backend | `dataelement/bisheng-backend:v2.4.0-beta1` |
| worker | `dataelement/bisheng-backend:v2.4.0-beta1` |
| frontend | `dataelement/bisheng-frontend:v2.4.0-beta1` |

## 3. 在哪里执行 SQL 和脚本

只在 MySQL 客户端执行。加列报 `Duplicate column` 就跳过这一条。

```sql
ALTER TABLE message_session ADD COLUMN group_ids json NULL COMMENT '会话所属用户组';
```

然后在同一个查询窗口执行：

```sql
UPDATE message_session m
LEFT JOIN (
  SELECT ms.chat_id, JSON_ARRAYAGG(ug.group_id) AS group_ids
  FROM message_session AS ms
  JOIN usergroup AS ug ON ms.user_id = ug.user_id
  GROUP BY ms.chat_id
) mg ON m.chat_id = mg.chat_id
SET m.group_ids = mg.group_ids
WHERE m.group_ids IS NULL;
```

再看：

```sql
SELECT COUNT(*) FROM message_session WHERE group_ids IS NULL;
```

没有用户组的会话可以仍是 `NULL`。业务副本数继续保持 0。

---

# 从 2.4.0-beta1 升到 2.4.0

这一跳没有要在容器里跑的脚本。脚本 Pod 保持副本数 0。

## 1. 先拉取这些镜像

```text
dataelement/bisheng-backend:v2.4.0
dataelement/bisheng-frontend:v2.4.0
```

## 2. 在 MySQL 客户端执行基础 SQL

此时业务副本仍为 0。`knowledge.auth_type` 默认值 `PUBLIC` 不等于已经发布；`is_released` 默认是 0。旧个人库在第 4 步统一转为私有知识空间。

```sql
# 将灵思的配置从日常里拆分出来
insert config (`key`, `value`)
    select 'workstation_linsight',
           json_unquote(json_extract(cast(value as JSON), '$.linsightConfig')) from config where `key`='workstation';

# 配置表value字段长度改为longtext
alter table config modify value longtext null;

# 用户表增加头像配置
alter table user add avatar varchar(255) null;
    
# 升级兼容，将日常模式里的第一个模型设置为 知识空间 和 会话标题的llm配置
set @knowldge_space_llm = (select json_object('id', json_extract(cast(value as json), '$.models[0].id')) as model_id from config where `key`='workstation');
update config set value = JSON_SET(cast(value as json), '$.knowledge_space_llm', cast(@knowldge_space_llm as json)) where `key` = 'linsight_llm';
update config set value = JSON_SET(cast(value as json), '$.chat_title_llm', cast(@knowldge_space_llm as json)) where `key` = 'linsight_llm';

# 角色表新增知识空间文件大小限制
alter table role add column `knowledge_space_file_limit` int default 40 null;

# 新增知识空间所需的字段
alter table knowledge add column auth_type ENUM('PUBLIC', 'PRIVATE', 'APPROVAL') default 'PUBLIC';
alter table knowledge add column is_released tinyint default 0;

# 新增知识空间所需的字段
alter table knowledgefile add column preview_file_object_name varchar(255) default null;
alter table knowledgefile add column abstract text default null;
alter table knowledgefile add column thumbnails varchar(255) default null;
alter table knowledgefile add column file_type tinyint default 1;
alter table knowledgefile add column file_source varchar(32) default 'upload';
alter table knowledgefile add column level int default 0;
alter table knowledgefile add column file_level_path varchar(255) default '';

# 标签表支持不同业务关联
alter table tag add column business_type enum('KNOWLEDGE_SPACE', 'APPLICATION') not null default 'APPLICATION';
alter table tag add column business_id char(32) not null default 'application';

# 会话表新增会话名称
alter table message_session add column name varchar(255) default null;
update message_session set name = flow_name where name is null;

# 删除标签表的名称唯一索引
drop index ix_tag_name on tag;

# 历史角色新增知识空间的权限
insert into `roleaccess` (`role_id`, `type`, `third_id`)
select id as role_id, 99, 'knowledge_space' from role;

# 工具表字段长度改为longtext
alter table t_gpts_tools modify `desc` longtext null;
```

## 3. 更新 Deployment，启动一个 2.4.0 backend 完成初始化

backend 和 worker 使用 `dataelement/bisheng-backend:v2.4.0`，frontend 使用 `dataelement/bisheng-frontend:v2.4.0`。**仅已部署商业看板服务时**，在 backend 环境变量中确认 `BISHENG_DASHBOARD_PRO` 为字符串 `true`；未部署则不用添加。

官方先重启服务，再执行兼容 SQL。K8s 连续升级期间不放流量：只把业务 backend 调到 1 个副本，使用正常 API 启动命令；worker、frontend 和脚本 Pod 保持 0。确认 backend 启动成功后，在目标 MySQL 库执行 `SHOW CREATE TABLE space_channel_member;`。表不存在或结构与 2.4.0 成员模型不符时，停在这里查初始化日志，不要手写替代表继续升级。

## 4. 在 MySQL 客户端执行数据兼容 SQL

下面第一条更新会将所有旧个人库统一改名为「个人知识空间」。第二条按官方范围处理**所有还没有任何 SPACE 成员记录的 `type=3` 空间**，包括原来就是 `type=3` 的空间。因此没有 `type=2` 也不能直接跳过第二条。若待补成员的空间没有有效所有者，先核实归属，不要猜测 `user_id`。

```sql
START TRANSACTION;
UPDATE knowledge
SET type = 3, auth_type = 'PRIVATE', name = '个人知识空间'
WHERE type = 2;

INSERT INTO space_channel_member (business_id, business_type, user_id, user_role, status)
SELECT k.id, 'SPACE', k.user_id, 'CREATOR', 'ACTIVE'
FROM knowledge k
WHERE k.type = 3
  AND NOT EXISTS (
    SELECT 1 FROM space_channel_member m
    WHERE m.business_type = 'SPACE' AND m.business_id = k.id
  );
```

在同一连接中，两条语句都成功才执行 `COMMIT;`；任一报错则执行 `ROLLBACK;` 并停止。这里用显式状态 `'ACTIVE'` 表示官方 SQL 中枚举序号 `1` 对应的有效成员。完成后，将临时启动的 backend 缩回 0，等 Pod 停止，再进入 2.5.0-SG 升级。

---

# 从 2.4.0 升到 2.5.0-sg

业务 backend、worker、frontend 的副本数保持 0，到本节最后一步再恢复。`alembic`、权限脚本、工作台脚本只在脚本 Pod 里跑。`openfga-migrate` 只跑 OpenFGA 自己的 `migrate`，不跑这些命令。

## 1. 先拉取这些镜像

```text
cr.dataelem.com/dataelement/bisheng-backend:2.5.0-sg
cr.dataelem.com/dataelement/bisheng-frontend:2.5.0-sg
```

OpenFGA 的镜像用你们 2.5 交付物里的那一个。本仓库 `docker/docker-compose.yml` 写的是 `openfga/openfga:latest`，这个 tag 不固定。交付物里有 digest 就用 digest。

把脚本 Pod 的镜像改成上面的 backend，副本数先保持 0。frontend 和 OpenFGA 的镜像同步到集群能访问的仓库。`cr.dataelem.com` 上的镜像，Deployment 上要带对应的拉取密钥。

## 2. 配置

先改 backend 使用的那份 ConfigMap。不要用仓库里的 `docker/bisheng/config/config.yaml` 整份覆盖。数据库、Redis、MinIO、Milvus、ES 的地址保持现网的。

`openfga` 只留这两项。已经有 `store_id` 或 `model_id` 就删掉。留下旧的模型号，权限脚本会报 `authorization_model_not_found`。

```yaml
openfga:
  enabled: true
  api_url: "http://<Service 名>.<命名空间>.svc:8080"
```

Service 名看 `run` 那个 Deployment 挂上的 Service，不要用 `openfga-migrate` 的名字。页面上的 Service 列表能看到名称和命名空间。集群里没有同名 Service 时，不要写成 `http://openfga:8080`。脚本 Pod 解析不到这个名字时，权限脚本报 `Name or service not known`。这时改 `api_url`，不要重建 `openfga` 库。

然后配两个新的 Deployment，副本数先都写 0。环境变量两个都填，不要加到 backend 或 worker 上：

```text
OPENFGA_DATASTORE_ENGINE=mysql
OPENFGA_DATASTORE_URI=<用户>:<密码>@tcp(<MySQL 的集群内地址>:3306)/openfga?parseTime=true
```

用能访问 `openfga` 库的现网账号。密码里的 `@`、`#`、`:` 要做 URL 编码。不要抄仓库 compose 里的 `root:1234`。

| 工作负载 | 镜像 | 启动命令 | 副本数 |
|---|---|---|---|
| openfga-migrate | 交付物里的 OpenFGA 镜像 | `migrate` | 0 |
| openfga | 同一份镜像 | `run` | 0 |

`run` 的 Service 端口是 8080。不要改 Milvus，也不要占 Milvus 的端口。

脚本 Pod：

| 项 | 值 |
|---|---|
| 镜像 | `cr.dataelem.com/dataelement/bisheng-backend:2.5.0-sg` |
| 启动命令 | `sleep infinity` |
| 副本数 | 先 0，本节第 3 步再改成 1 |
| 环境变量 | 现网 backend 的那一份 |
| 挂载 | 改过的那份 `config.yaml` |

业务 Deployment 只换镜像，副本数保持 0。启动命令保持原来的 `sh entrypoint.sh api` 和 `sh entrypoint.sh worker`。worker 副本数恢复时保持 1，多副本会起多个 Beat。

ConfigMap 如果把旧文件挂在 `/app/entrypoint.sh` 上，换镜像不会换这个文件。恢复业务前，把挂载换成 2.5.0-sg 交付的 `entrypoint.sh`。没有这项挂载就不用改。不要在脚本 Pod 里跑 `entrypoint.sh`。业务 backend 一启动就会自己执行 `alembic upgrade head`，失败只打 `WARNING: alembic migration failed`，所以脚本没跑完之前不要把业务副本改成 1。

| 工作负载 | 镜像 |
|---|---|
| backend | `cr.dataelem.com/dataelement/bisheng-backend:2.5.0-sg` |
| worker | `cr.dataelem.com/dataelement/bisheng-backend:2.5.0-sg` |
| frontend | `cr.dataelem.com/dataelement/bisheng-frontend:2.5.0-sg` |

## 3. OpenFGA 和库结构

MySQL 客户端：

```sql
CREATE DATABASE IF NOT EXISTS openfga DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

把 `openfga-migrate` 副本数改成 1。日志没有报错后改回 0。不改回 0 的话，Deployment 重启会再跑一次 `migrate`。然后把 `openfga` 副本数改成 1，脚本 Pod 副本数改成 1。

脚本 Pod 里按这个顺序执行。下面的 Python 会按模型建表，其中 `knowledge_space_tag_library.ai_tags` 是 NOT NULL 又没有数据库默认值。不先改成允许空，后面的 `alembic upgrade head` 会在内置标签库插入时报 `Field 'ai_tags' doesn't have a default value`。

```bash
cd /app
export PYTHONPATH=./
alembic upgrade f011_backfill_create_knowledge_web_menu
```

```bash
cd /app
export PYTHONPATH=./
python - <<'PY'
import asyncio
from bisheng.core.database.tenant_filter import register_tenant_filter_events
from bisheng.core.database import get_database_connection

register_tenant_filter_events()

async def main():
    db = await get_database_connection()
    await db.create_db_and_tables()
    print("create_all ok")

asyncio.run(main())
PY
```

MySQL 客户端：

```sql
ALTER TABLE tag MODIFY business_type VARCHAR(64) NOT NULL DEFAULT 'APPLICATION';
ALTER TABLE knowledge_space_tag_library MODIFY ai_tags JSON NULL;
```

脚本 Pod：

```bash
cd /app
export PYTHONPATH=./
alembic upgrade head
```

`upgrade head` 报 1364 且字段是 `ai_tags`：上面的 `ALTER` 没生效。执行那句之后再跑一次 `alembic upgrade head`。不要删 `knowledge_space_tag_library`。报 `Multiple head revisions`：停住，执行 `alembic heads` 把输出留下，不要 `stamp`。

权限脚本必须在 `openfga` 的 `run` 已经起来、并且脚本 Pod 能解析 `api_url` 之后再跑：

```bash
cd /app
export PYTHONPATH=./
bash scripts/permission_migration.sh execute
bash scripts/permission_migration.sh verify
```

`Name or service not known`：`api_url` 的主机名在脚本 Pod 里不存在，改第 2 步的地址后再进 Pod 重跑。`authorization_model_not_found`：ConfigMap 里还有旧的 `store_id` 或 `model_id`。删掉这两项，重新进入脚本 Pod 再跑。若提示已经完成、没有实际重跑，改用 `bash scripts/permission_migration.sh replay`。

不要执行官方那条用 `assistant_llm` 重写 `config.workstation` 的 `$.models` 的 `UPDATE`。现网 `models` 已经是非空数组时，那条语句会把它盖掉。工作台模型只跑下面这一条，它只把已有的 `workstation.models` 抄到根租户：

```bash
cd /app
export PYTHONPATH=./
bash scripts/migrate_workstation_models_to_workbench.sh apply
```

MySQL 客户端。2.4 可能把 `workstation` 里缺失的 `linsightConfig` 抄成 JSON 的 `null`。不改的话，恢复业务后 `/api/v1/workstation/config` 会报 `LinsightConfig() argument after ** must be a mapping, not NoneType`。

```sql
UPDATE config
SET value = '{"linsight_entry": false, "input_placeholder": "", "tools": []}'
WHERE `key` = 'workstation_linsight'
  AND (value IS NULL OR value = 'null');

SELECT COUNT(*) FROM failed_tuple WHERE status NOT IN ('succeeded','success');
```

`failed_tuple` 未成功行必须是 0。`workstation` 里原来的 `linsightConfig` 如果是一段完整 JSON，用那段代替上面这个空对象。

## 4. 知识空间共享存储

2.5 的知识空间不再读每个空间自己的集合。`/api/v1/knowledge/space/options` 会先补「我的收藏」和个人库，路由表没有完整的一行就返回 500，文案是 `shared SPACE storage is not initialized`。不要插入四个目标字段是空的行。

先看路由：

```sql
SELECT tenant_id, collection_name, index_name, embedding_model_id,
       schema_fingerprint, write_frozen, migration_state
FROM knowledge_space_shared_storage_routing;
```

四个字段都有值，并且 `write_frozen` 是 0：这一步结束，不要再跑迁移脚本。

否则在脚本 Pod 的 `/app` 下看 Milvus 里是不是已经有共享集合。下面按租户 1 写。上面查出的 `tenant_id` 不是 1 时，把名字里的 `_1` 和 SQL 里的 `1` 换成那个租户。

```bash
cd /app
export PYTHONPATH=./
python - <<'PY'
from pymilvus import Collection, utility
from elasticsearch import Elasticsearch
from bisheng.common.services.config_service import settings
from bisheng.knowledge.rag.shared_space_storage import _ensure_shared_milvus_connection

alias = _ensure_shared_milvus_connection()
name = "col_space_shared_1"
print("exists", utility.has_collection(name, using=alias))
if utility.has_collection(name, using=alias):
    col = Collection(name, using=alias)
    print("entities", col.num_entities)
    print("description", col.description)
    col.load()
    print("sample", col.query(expr="pk >= 0", output_fields=["embedding_model_id"], limit=5))

es_conf = settings.get_vectors_conf().elasticsearch
es = Elasticsearch(hosts=es_conf.elasticsearch_url, **es_conf.ssl_verify)
print("es_exists", es.indices.exists(index="idx_space_shared_1"))
if es.indices.exists(index="idx_space_shared_1"):
    print("es_count", es.count(index="idx_space_shared_1")["count"])
PY
```

`exists` 是 true 且 `entities` 大于 0：集合里已有数据。不要删集合，也不要再执行 `migrate_shared_storage.sh`。那条脚本会先冻住写入，再按当前模型重算指纹；和集合描述里的指纹不一致就停在 `schema_fingerprint_mismatch`，冻结也不会自己解开。`es_exists` 是 true 时，把路由指到现有集合。指纹用 `description` 里的 `fingerprint`，模型编号用 `sample` 里的 `embedding_model_id`：

```sql
UPDATE knowledge_space_shared_storage_routing
SET shared_enabled = 1,
    write_frozen = 0,
    routing_version = routing_version + 1,
    collection_name = 'col_space_shared_1',
    index_name = 'idx_space_shared_1',
    embedding_model_id = 脚本打出的模型编号,
    schema_fingerprint = 'description 里的 fingerprint',
    migration_state = 'TENANT_WRITE_RESUMED'
WHERE tenant_id = 1;
```

更新行数是 0，说明还没有这一行。先插入再更新，不要手写指纹：

```sql
INSERT INTO knowledge_space_shared_storage_routing (tenant_id)
SELECT 1 FROM DUAL
WHERE NOT EXISTS (
  SELECT 1 FROM knowledge_space_shared_storage_routing WHERE tenant_id = 1
);
```

插完再执行上面的 `UPDATE`。`es_exists` 是 false，或 `es_count` 和 `entities` 差得很远：停住，不要填这行路由。下拉接口可以靠路由表打开，检索仍会空。

`exists` 是 false：先确认知识空间只有一个向量模型，再迁移。多于一个，或者有空的，不要跑。

```sql
SELECT tenant_id, model, COUNT(*) AS cnt
FROM knowledge
WHERE type = 3
GROUP BY tenant_id, model;
```

只有一行且 `model` 不是空：

```bash
cd /app
export PYTHONPATH=./
bash scripts/migrate_shared_storage.sh migrate --tenant-id 1
```

成功的标志是日志 `failed=0`，并且路由表四个字段都有值、`write_frozen` 是 0。脚本报错就先解开冻结，不要立刻重跑：

```sql
UPDATE knowledge_space_shared_storage_routing
SET write_frozen = 0
WHERE tenant_id = 1;
```

报 `schema_fingerprint_mismatch` 时回到上面的 Python，看 `entities`。大于 0 就按已有集合填路由。等于 0 才是空集合，可以删掉再跑一次迁移：

```bash
cd /app
export PYTHONPATH=./
python - <<'PY'
from pymilvus import utility
from bisheng.knowledge.rag.shared_space_storage import _ensure_shared_milvus_connection
utility.drop_collection("col_space_shared_1", using=_ensure_shared_milvus_connection())
print("dropped")
PY
bash scripts/migrate_shared_storage.sh migrate --tenant-id 1
```

历史空间文件若还没有文档和有效入口，迁移即使 `failed=0`，旧分块也不会进共享库。这一步只保证新的知识空间接口不再因为没有路由而 500。

## 5. 恢复业务

脚本 Pod 副本数改成 0。backend 副本数改成 1。日志里没有 `WARNING: alembic migration failed` 之后，再把 worker 改成 1、frontend 恢复。

工作流若提示 `{server_name}under{model_name}The model is offline`，花括号不会被填上，意思仍是节点选中的模型在模型管理里是下线状态。把该模型上线后再跑，不要改库里所有模型的 `online`。查下线模型：

```sql
SELECT m.id, s.name AS server_name, m.model_name, m.model_type, m.online
FROM llm_model m
LEFT JOIN llm_server s ON s.id = m.server_id
WHERE m.online = 0 OR m.online IS NULL;
```

---

# 验收

在 MySQL 客户端：

```sql
SELECT version_num FROM alembic_version;
SELECT COUNT(*) FROM knowledge WHERE type=2;
SELECT COUNT(*) FROM failed_tuple WHERE status NOT IN ('succeeded','success');
```

在正在运行的 backend Pod 里：

```bash
cd /app
export PYTHONPATH=./
alembic heads
```

`version_num` 等于 `alembic heads`。`type=2` 是 0。`failed_tuple` 未成功行是 0。这三条只说明库结构和权限补偿队列过了。

还要看 2.5 这一跳已经碰到过的三处。`workstation_linsight` 不是 `null`。`knowledge_space_shared_storage_routing` 四个目标字段都有值，且 `write_frozen` 是 0。页面上打开 `/api/v1/workstation/config`、`/api/v1/knowledge/space/options`，再跑一条原来的工作流。工作流报模型下线时，先在模型管理里上线，不要当成升级失败。

再对一下升级前的数量，只作对照：

```sql
SELECT COUNT(*) FROM `user`;
SELECT COUNT(*) FROM flow;
SELECT COUNT(*) FROM knowledge;
SELECT COUNT(*) FROM knowledgefile;
SELECT COUNT(*) FROM message_session;
```

然后在页面上登录，打开一条原来的工作流，打开一个原来的传统知识库。页面打不开就不要当成升级完成。

---

# 停在半路

哪一跳的检查没有过，就停在那一跳。不要改下一跳的镜像。数据还原不在这里做。

还没在脚本 Pod 里跑过 `knowledge.sh convert_all`，也没跑过 2.5 的 `alembic`：把 backend、worker、frontend 的镜像改回升级前，副本数改回原来的数量。前提是还没删 `extra_meta`、还没改 `knowledge.type`，或者这些变更还没开始。脚本 Pod 的副本数改成 0。

已经跑过 `convert_all`，或者已经跑过 2.5 的 `alembic`：停住。页面上把业务镜像改回升级前。只改镜像，知识库检索对不上，库也回不到升级前。OpenFGA 和脚本 Pod 的副本数改成 0。
