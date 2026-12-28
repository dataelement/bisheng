# 中粮 1130 → 1207 升级说明

**需停服。只改前后端镜像版本，数据库随发布自动升级，无需手工执行 SQL。**

## 1. 准备镜像

确认当前环境为 `113013`。在每个部署节点进入镜像包目录，校验并导入两个 ARM64 镜像。

```bash
(
  set -eo pipefail
  sha256sum -c SHA256SUMS
  for f in bisheng-{backend,frontend}-v3.0.0-beta1-120701-arm64.tar.gz; do
    gzip -dc "$f" | sudo /usr/local/bin/ctr -n k8s.io images import -
  done
)
```

## 2. 修改镜像版本

两个包均显示 `OK` 且导入成功后，在运维机进入当前环境的 Helm Chart 目录，备份 `values.yaml`。将 `backendImage.tag` 和 `frontend.image.tag` 两处改为下行，保留原缩进。

```yaml
tag: v3.0.0-beta1-120701-arm64
```

## 3. 停服并发布

关闭入口，暂停任务投递，等在途任务完成。按现场 Helm 停服流程停止旧版业务服务并备份数据库。确认新版 `values.yaml` 保留正常运行时的副本数。

确认 Chart 已配置 `backend-migrate` 升级前钩子，再在 Chart 目录执行以下命令。迁移成功后由 Helm 启动新版服务。

```bash
helm upgrade bisheng . -n bisheng -f values.yaml --wait --timeout 10m
```

## 4. 验收

```bash
kubectl -n bisheng get pods
kubectl -n bisheng exec deploy/backend-api -- sh -c 'cd /app && PYTHONPATH=/app /app/.venv/bin/alembic current'
```

确认业务 Pod 就绪，数据库为 `cofco_stage_pdf_page_count (head)`。用测试账号上传多页 PDF，确认页数正确、解析完成且可以检索，再开放流量。

## 5. 失败回退

保持停服，保留错误日志。若已开始迁移，先保护新增数据，由 DBA 核对并恢复升级前数据库。恢复备份的 `values.yaml`，通过 Helm 发布原版 `113013`，验证登录和检索后再开放流量。
