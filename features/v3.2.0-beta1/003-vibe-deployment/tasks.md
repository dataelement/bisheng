# F003 实施与验证

基线：7076b97718；分支：codex/feat-3.2.0-beta1-vibe-deployment；工作树：/private/tmp/bisheng-vibe-deployment-beta1-20261211。

用户已确认完整方案并授权实施。沿 Full SDD 记录规格、设计、任务、用例与特性审查；当前交付为开发候选，不申请合并/发行，不替代环境 QA。

- [x] T1 双端移除宿主证明消费；保留网络、权限、业务围栏及历史表/API；默认自检同步。
- [x] T2 镜像内置环境、纯读取器、迁移后自动初始化；MySQL 并发插入式种子；默认及冻结交付保持；Docker 源码构建冻结环境接线。
- [x] T3 CI 先运行镜像后 backend，记录嵌入 SHA；Compose/Helm/离线安装准备材料；双仓库选择；移除外置清单与默认宿主工具参数。
- [x] T4 定向回归、原生 ARM Docker/MySQL 验证、Ruff/架构检查及特性审查；记录基线失败与真实环境边界。

## 实际偏差

MySQL merge/refresh 并发问题、官方基础镜像 UID/Static 模板差异、流水线序号撞修订问题，均为实现接缝修正，见 design.md §3/§5；不改变已确认的产品边界。

## 交付检查点

实现与本地验证完成，结果见 [verification.md](verification.md)，审查见 [code-review-report.md](code-review-report.md)。完整部署 QA 用例仍待执行；正式镜像尚未发布，未合并或部署。

## 2026-12-15 环境变量修订
用户确认方案并授权在 feat/3.2.0-beta1 实施；沿既有 Full SDD 更新规格、设计、测试与审查。
- [x] 默认来源改为五个镜像环境变量，移除启动、构建和安装的 catalog 依赖。
- [x] Docker/Kubernetes 构建时解析并持久冻结镜像身份；保留旧交付复用。
- [x] 同步 Compose、Helm、离线打包及回归测试，保留显式高级旧格式导入。
- [x] 完成定向验证及特性审查，见 verification-env-images-20261215.md。
