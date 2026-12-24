# Docker 宿主访问隔离（F054）

> 3.2.0-alpha2 的可信代码标准部署不安装本工具、不登记 descriptor、不读取隔离证明。本文仅保留为旧版本和运维可选工具的说明。曾安装的环境升级前须停止旧 timer；不要直接使用会停止应用的旧 --remove 路径。

这是宿主上的 root oneshot/timer，独立于非 root 的 runtime-manager 容器。需要宿主 Python 3.11 与已安装的 `runtime_manager` 包（含 docker SDK、httpx）、可访问的 Engine API、明确的 iptables 或 nftables 后端；不需要 Docker CLI。**不得将此单元放进 manager 容器运行。**

## 安装顺序

1. 预加载固定 digest 的 Python 运行镜像；canary 只用其标准库，不下载依赖。创建 IPv4 `--internal` bridge 应用网络和受控出口。使用独立构建网络时也列入 `network_names`，每个网络都必须能到达同一受控出口容器。未受保护的默认 bridge 构建会被拒绝。
2. 写 root-only `/etc/bisheng/runtime-host-isolation.json`（下面示例使用文档地址，需替换）：

```json
{
  "node_id": "docker-node-1",
  "network_names": ["bisheng-apps", "bisheng-build"],
  "proxy_container": "bisheng-egress-proxy",
  "ingress_containers": ["bisheng-runtime-manager", "bisheng-app-proxy"],
  "canary_image": "dataelement/bisheng-app-python@sha256:<已交付的真实镜像摘要>",
  "host_targets": [["192.0.2.10", 22]],
  "firewall_backend": "iptables",
  "platform_base_url": "http://127.0.0.1"
}
```

`ingress_containers` 仅填写受信控制服务的 Docker 容器名，不填写托管应用。工具检查容器运行中、没有托管应用标签，并把其实际网络 IP 加入签名 descriptor。只在 FORWARD 链允许这些精确源 IP 到同一应用子网的 ORIGINAL TCP；不增加 INPUT 放行。canary 还通过这些控制容器实测 HTTP 入口。控制容器与出口容器重启、重建后的 IP 由 timer 自动发现并刷新，无须把新 IP 手工写回配置；容器名仍是管理员登记的身份。manager 和宿主工具必须使用兼容版本，否则 descriptor 对账拒绝执行。

`host_targets` 由管理员指定，必须确实监听，且同端口经应用 bridge gateway 可达；例如监听 0.0.0.0 的专用探测服务。canary 对该服务执行 host 允许、应用拒绝的配对检查。服务不监听不能充当隔离证据。镜像必须包含 `python`，使用 rootfs 只读、非 root、无挂载的临时实例；此探测不接触应用 SQLite/PVC。

3. 在宿主执行 `python -m runtime_manager.host_isolation --settings /etc/bisheng/runtime-host-isolation.json --describe`。该命令只读，输出实际 Engine ID、network ID、配置摘要及 descriptor。首次将完整输出按 node_id 存入 backend 的 `app_runtime.runtime_host_isolation_nodes` 或 `BISHENG_RUNTIME_HOST_ISOLATION_NODES` JSON 映射，作为登记基线。后续仅 `proxy_ip` 和各受信入口的 `ip` 可由独立宿主签名报告更新；backend 保存并向 manager 返回当前校验通过的 descriptor。Engine、网络 ID/bridge/子网/网关、控制容器名、探测镜像或固定目标改变，仍须审核并重新登记。manager 每次创建、启动前核对实际拓扑与当前报告，旧报告不能授权 IP 已变化的执行。
4. backend 的 `runtime_service_keys` 增加单独 `roles=["host-isolation"]`、绑定该 node_id 的签名身份。manager 的身份保持 `roles=["manager"]`；两者不能共用 key。写 `/etc/bisheng/runtime-host-isolation.env`，只配置 `HOST_ISOLATION_KEY_ID`、`HOST_ISOLATION_SECRET`、`RTM_DOCKER_HOST`（如 socket proxy HTTP 地址；也可用宿主 socket）。密钥不写进 Git。Compose 已登记 `host-isolation-node-1`；其 secret 对应 `BISHENG_RUNTIME_HOST_ISOLATION_SECRET`，节点描述对应 `BISHENG_RUNTIME_HOST_ISOLATION_NODES`。宿主 `platform_base_url` 使用宿主可达的 nginx/backend 地址，不能使用仅在容器 DNS 内有效的 `backend` 主机名。
5. 配置 manager 的 `RTM_NODE_ID`、`RTM_PLATFORM_BASE_URL`、`RTM_PLATFORM_KEY_ID`、`RTM_PLATFORM_SECRET`，使其可使用已有 v2 内部签名客户端读取宿主证明。legacy 形态也需要这条证明读取配置；不改变 legacy 业务 API。注意：manager 与出站代理以宿主 systemd 进程运行的部署，只补这条配置不够——隔离规则会拦掉应用到宿主网关的出站和附件访问，只能整体升级到 v2（2026-10-27 在 114 验证，见 `docs/architecture/14-app-factory-deployment.md`「形态二」）。
6. 执行 `bash deploy/runtime-manager/install-host-isolation.sh /opt/bisheng/runtime-manager/.venv/bin/python`。脚本验证包和配置后安装并运行单元；首次失败不会启用 timer。使用 `systemctl status` 和 `journalctl -u bisheng-host-isolation` 定位错误；不得只按进程存活认定隔离成立。

## 行为与恢复

- iptables 使用自有 INPUT/FORWARD 链，parent jump 放在前部；应用源只允许精确 egress IP:3128 的 ORIGINAL TCP 和 ESTABLISHED REPLY；受信控制入口另按上述精确源 IP / 目标子网开放 FORWARD TCP，其他应用主动连接丢弃，不放开 backend 附件服务端口。
- nftables 使用自有 `inet bisheng_egress` 的 input/forward hooks。每次先检查完整事务、应用、读取结构，并做真实 allow/deny canary。不同工具版本的 read-back 不匹配会拒绝证明，不降级为只看链存在。
- timer 每 30 秒重新应用自有规则、修复漂移并探测；backend 报告有效期 60 秒，使用接收时刻、递增 revision 和一次性签名 nonce。不由 manager 心跳续期。
- manager、app-proxy 或出口容器正常重启、暂未就绪时，timer 移除缺席容器的旧 IP 放行，重新应用并读回限制规则，继续验证应用不能直连宿主，上报 `failed` 并等待下一轮；不停止已有应用。报告恢复前拒绝新执行，服务恢复后重新发现 IP、验证完整 allow/deny canary，自动恢复有效报告。探测期间 IP 再次变化也只等待下一轮，不能发布旧绑定为有效报告。
- 规则无法应用或读回、应用可达本应拒绝的宿主端口、控制身份/网络校验失败等隔离故障，仍只停止实际 Engine 上、指定网络内的本模块托管实例；v2 还要求 node 标签匹配。停止后再次读取同一容器 ID 确认。未知停止状态继续按失败处理；不删除容器、卷、SQLite 或其他网络资源。入口/出口未就绪不能掩盖宿主拒绝探测失败。
- 旧 canary 意外残留、宿主同时重启、nft 不同版本规范化和隔离漂移的实际恢复延迟仍需专用 Docker 环境验收；本轮只做规则/报告的定向本地验证，不宣称宿主实测通过。
- 报告失效拒绝新的 prepare/probe/preview/deploy/restore/迁移、执行领取及 ready/route 提交；停止/销毁/清理不因报告过期受阻。K8s 保持 F059 的 CNI 能力证明，不读取 Docker 宿主报告。

## 卸载与升级

启用自动 IP 刷新时，先升级 backend 并执行 Alembic 到 `v310_host_isolation_descriptor`（现有报告表新增 nullable `descriptor`，无数据回填），再安装匹配的宿主工具和 manager 包。不要把新增 descriptor 的报告发给不接受该字段的旧 backend。旧宿主报告没有 descriptor 时继续按旧摘要精确核对；新宿主下一轮报告通过后自动使用当前绑定。已有登记配置无须因 IP 变化重新生成。缺少有效报告时 Docker 的创建、启动仍明确失败。应用需要的代码包/依赖/离线镜像按原运行方案保留。

卸载先 `systemctl disable --now bisheng-host-isolation.timer`，确认 oneshot 已结束，再显式执行 `python -m runtime_manager.host_isolation --settings /etc/bisheng/runtime-host-isolation.json --remove`；该操作先通过签名报告作废 backend 准入，再确认本模块实例已停止，最后只移除自有 jumps/chains/table；无法作废报告时保留规则并退出失败。最后删除这两个 systemd 单元并 daemon-reload。保留配置与证据供排障；不清应用数据、不清其他服务的防火墙规则。

每个 Docker Engine 只安装一个本单元，使用一个 node_id，并在 network_names 汇总该节点的应用与构建网络。独立 installer 不能共享自有链名。
