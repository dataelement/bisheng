# 109 真实环境部署与验收

用户于 2026-12-11 授权在 192.168.106.109 的 /opt/server/bisheng-zgq 部署最新代码并真实验收。SSH 凭据不写入仓库。

## 部署前核对

- 实际 Compose 项目 bisheng-zgq-f025，配置 docker-compose.f025.yml/.env.f025；页面端口 3002，后端宿主仅本机 7861。
- 原后端/Worker 镜像 ID 11913d5d94dae4c86a686ce07176db286aa486171aff25ce42b8dd85f5bd7673，前端 f4d3c6074bf443bc94d1524b7563a2ff793fa461f0ed85c9d62c7f1801eaa689。
- MySQL 当前迁移 v310_f025_dataset_catalog，1 租户/1 用户，业务库约 10.6 MB。已有在线配置：LLM gpt-6-astra（ID 1），embedding text-embedding-v3（ID 2）；此处只证明配置存在，尚未证明模型真实调用。
- 原数据库/Compose/env 备份保存在 /opt/server/bisheng-zgq/deploy-records/assistant-320beta1-20261211-202202，权限 0700/0600。mysql-before.sql.gz 已 gzip -t 通过，1103192 字节，SHA256 5c7c24a056e95891e2b5c9a75d41f24377185ece46f1ba53d145abf1ceb8975c。
- 同机其它项目不更新，存储及服务凭据继续沿用当前部署。历史迁移文件挂载将在与新镜像内正式迁移核对后处理，不以临时改迁移代码绕过升级。

## 最新代码集成

本地助手实现提交 b92a061f93。本次 git fetch 确认 feat/3.2.0-beta1 最新为 41f352c098f418a6905fbdfcde4589b4667da8e4，已合并双方改动并逐项处理冲突。

版本目录已有 F001 自检、F002 知识检索和 F003 Vibe，助手目录顺延为 F004 / 004-assistant-runtime-skills；规格 68 条 AC 与业务范围不变。同步保留两类 Beat 任务、新版非助手上传默认值和页面自检标识；三语 JSON 按共同祖先逐键合并。

新自检对退休助手名单的引用改为用户可选模型目录/已验证工作流模型，自动填充不再写退休名单，系统模型页面自检改读工作台其他设置中的自动优化入口。相关集成测试与最终构建记录随后补充。

## 执行状态

当前已完成只读盘点、备份和本地代码集成，尚未切换线上服务。构建 SHA、镜像 ID、升级及真实验收结果按后续实际执行追加，不提前标记通过。
