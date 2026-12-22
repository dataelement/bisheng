# F010 托管应用分享：存量权限目录升级

**新装无需执行。存量环境要在同一维护窗口内升级所有后端进程、发布权限目录、替换并刷新客户端，再开放访问。** 旧客户端的「最近使用」会信任 `can_share=true`，却仍按对话链接格式复制地址。发布新目录后，旧后端也无法加载扩展后的动作范围。

本次只把 `app` 加到已有 `share` 的适用范围。脚本按平台现有配置跨租户发布一次，不逐个租户运行。脚本保留动作等级、启停、标准及自定义模型选择、同级授权策略和历史仅可见来源，不改应用、授权对象或 OpenFGA 模型。新代码可以读取旧目录；升级前普通用户无法分享托管应用，原有访问不受影响。

## 1. 暂停变更，核对基线

1. 确认环境已完成 F048 迁移，存在完整、唯一的 CURRENT 权限目录。先处理未完成的权限发布或投影。若当前授权模型与代码不符，先完成对应模型升级，不能用本命令重建模型。
2. 进入维护窗口，暂停外部访问、权限配置发布、授权变更和相关后台写入。对业务数据库、OpenFGA 与配置做同一时点的可恢复备份，记录旧版本和备份标识。
3. 替换所有 API 实例、各类 worker（含深度研究）及 Beat，确认无旧进程。保持入口关闭，仅由一名运维人员执行下列命令。使用服务相同的 Python 环境、`config`、环境变量、数据库、Redis 和 OpenFGA。

## 2. 先预览，再按摘要确认

以下命令均在后端根目录执行。将示例路径和大写占位符替换为现场值。无参数等同只读 `plan`。

```bash
cd /path/to/src/backend
export config=/path/to/live-config.yaml
python scripts/upgrade_hosted_app_share.py plan
```

- `event=noop`：范围已存在。跳过 `apply`，直接执行 `verify`。
- `event=plan`：确认 `upgrade=hosted-app-share-v1:`、`missing_scopes` 仅为 `[["share", "app"]]`，核对 `base_release_id`、`store_id`、`model_id`、`model_checksum`、`share_active` 和 `share_level`。停用或未分级时不应产生扩权。
- 核对 `impact` 中受影响的资源数、授权数、授权来源数和扩权数。`assignee_count` 按授权来源计数，不等于去重人数。`revocation_count` 应为 0。若影响超出预期或出现阻断，停止操作。仅在确认后使用本次 `plan_digest`。

为本次操作指定唯一的 `KEY`（1 至 128 个字符，不能全为空白）。`USER_ID` 是实际操作者的正整数用户 ID，用于审计，不代替身份认证。保存预览结果、操作者、幂等键和执行日志中的 `draft_id`。

```bash
python scripts/upgrade_hosted_app_share.py apply --plan-digest PLAN_DIGEST --operator-id USER_ID --idempotency-key KEY
python scripts/upgrade_hosted_app_share.py verify
```

## 3. 验证并更新代理与客户端

更新全部 `app-proxy` 实例，确保 Platform 已支持 `return_to`。默认登录落地页为 `/`。如 Platform 使用路径前缀，将 `APP_PROXY_LOGIN_PATH` 设为对应的同源登录根路径，例如 `/custom/`。旧同源 `/admin` 后缀会自动转为登录根路径。建议由平台发起 SSO，避免直连外部身份服务时因浏览器禁用存储而丢失回跳地址。用未登录浏览器打开应用链接，确认登录后自动返回相同地址。

只读 `verify` 校验 SQL 目录内容、授权模型绑定及校验和、OpenFGA 活跃指针和目录投影。仅在退出码为 0、`event=verified`、`share_scopes` 包含 `app`，且 `share_active`、`share_level` 与预览一致时继续。停用或未分级仍可验证通过。记录 `catalog_release_id` 与 `catalog_checksum`。

在同一维护窗口替换客户端静态资源，刷新缓存并让已打开的工作台重新加载。用普通账号核验应用广场和最近使用复制出的正式入口是当前站点的 `/apps/<slug>/`，而非对话链接。验证只有访问权的账号不能分享，无访问权的接收人不能进入，只有分享和访问权的账号无法进入构建管理。若原配置停用分享，不要为了验证临时启用。全部通过后再恢复访问和后台写入。

## 4. 中断时先原操作恢复，不能只回滚程序

命令非零退出时保持停写。参数或业务阻断返回 2，其他执行异常返回 1。先确认实际发布状态，不要并行发起另一条升级。

| 状态 | 处理 |
|---|---|
| 预约后还没有完整草稿 | 用原 `plan_digest`、操作者和幂等键重跑原 `apply`。如果预览已失效，先确认没有未处理的发布，再重新预览、人工确认并使用新键。 |
| 已冻结草稿，暂存或确认中断 | 用原命令、原 `draft_id`、原操作者和原幂等键执行下方 `resume`。前驱仍活跃时，未到期草稿重新暂存并完整复核；新目录已切换时，脚本补齐同一发布的 SQL 确认。完成后再执行 `verify`。文件/文件夹编辑权升级命令不能恢复此操作。 |
| 未切换且影响变化、基线变化或草稿过期 | 不得强行复用旧计划。先排查并处理未完成的发布和写入限制，确认状态一致后，再用新键重新预览和确认。 |
| 指针异常、无法判断提交结果、`FAILED_CLOSED` 或持续验证失败 | 保持维护状态，按权限目录故障流程处理。不要手工解除写入限制、修改 CURRENT、删除草稿或补写授权关系。 |

```bash
python scripts/upgrade_hosted_app_share.py resume --draft-id DRAFT_ID --operator-id USER_ID --idempotency-key KEY
python scripts/upgrade_hosted_app_share.py verify
```

若必须恢复旧版，先确认备份后是否产生新数据。有新数据时先确定保留与重放方案。保持停写，将业务库、OpenFGA、配置和前后端版本一致恢复至升级前的同一时点。核验旧目录、授权模型和普通用户访问后再开放入口。

## 5. 维护窗口估算

脚本按 200 行分页读取候选授权和受影响的授权来源，不枚举用户与应用的组合。常规路径共五轮：外部预览、执行前重算、草稿冻结、暂存前复核、切换前复核。若某个标准模型在应用上仅因新增分享而不再属于「仅可见」，每轮还需分页核对该模型的全部授权引用。`verify` 和无变化路径不扫描授权或成员表。请在隔离副本按实际数据规模评估窗口；本地 SQLite 和模拟 OpenFGA 的耗时不代表生产环境。
