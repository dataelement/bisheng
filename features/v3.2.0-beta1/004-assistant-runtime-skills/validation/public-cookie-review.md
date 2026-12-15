# 公开助手代理路径 Cookie 修复复评

2026-12-15，范围：F004 AC-56、AC-66。

两个隔离浏览器通过 Client 的 `/workspace/api/v3/assistant` 创建上下文成功，但随后上传均返回业务码 10427。实际上传请求没有访客 Cookie：后端设置的 Path 为 `/api/v3/assistant`，与浏览器看到的代理路径不匹配。上下文仍 open，上传回执正确，故排除过期、模型和存储故障。

访客 Cookie 改为同源根路径，兼容直接 API 和 `/workspace` 代理入口，HTTP 与 WS 使用同一访客身份。保留 HttpOnly、SameSite=strict、HTTPS 的 Secure、有效期，以及签名上传回执、应用/租户/nonce 匹配和文件会话授权。Cookie 仍不授予匿名历史文件读取权。

已有 API 测试增加真实 ASGI 子路径挂载。修复前直接入口通过，`/workspace` 上传失败；修复后直接/代理两种上传、缺回执、缺 Cookie、匿名文件读取拒绝均通过。完整 runtime API 文件 16 项通过，Ruff 格式与检查通过。

复评未发现新的阻塞问题。109 部署 fa005c3322 后，两个隔离浏览器上传成功，跨访客使用有效新回执仍为 10427，匿名文件读取仍为 401；独立假模型驱动真实执行器的首轮输入和产物同区、实际字节及清理通过。真实模型过载不重试。见 [公开浏览器证据](./evidence/109-public-browser-20261215.json)。
