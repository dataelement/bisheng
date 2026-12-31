# 企业客户端更新设计

版本 D3，2026-12-29。基于 D2（2026-12-24）更新交付格式。配套 [桌面 #287](https://github.com/dataelement/bisheng-desktop/pull/287) 与 [平台 #3008](https://github.com/dataelement/bisheng/pull/3008)。

## 1. 目标与非目标

管理员在「客户端 → 接入设置」决定更新源。已安装的客户端按当前登录企业重新取策略。平台承担分发与授权，构建流水线完成 Windows 代码签名、macOS 代码签名和公证后封装企业 ZIP。范围见 [规格](spec.md)。

## 2. 关键约束

管理端要求全局管理员、有效的目标租户及匹配的请求主体。分享凭据不能管理。浏览器下载按登录用户确定租户。桌面四条 GET 由 desktop_principal 独立验证桌面凭据，混有其他租户浏览器 Cookie 时也只认桌面身份。缺失、重复、无效或仅浏览器令牌返回 401。未放宽管理端和浏览器的凭据冲突检查。

## 3. 方案对比与选定

- 固定编译地址无法让存量客户端跟随企业切源。客户端从企业登录地址保留部署子路径，再拼接服务端返回的相对路径。内网请求限同源、同目录、HTTPS，禁止跳转和浏览器 Cookie。公网标准包可以沿 HTTPS 跳转，不携带企业令牌。
- 单独上传 EXE 无法提供可验证的升级清单。定制客户端 CI/CD 为每种目标生成完整 ZIP，交付人员转交原包。上传时管理员确认 1 至 500 字非空说明，用作员工看到的 releaseNotes。确认发布前不改变当前下载目标。
- 先把整个对象复制到临时盘会耗尽桌面 60 秒空闲预算。下载先读一个分块，失败可在响应前报错。随后按 256 KiB 流式计算 SHA-512，声明 Content-Length，禁止缓存和代理缓冲。长度和摘要均正确才交付最后一块。中途失败截断连接，客户端不得把部分文件当成成功。退出时关闭响应并归还连接。对象存储阻塞中的一次同步读仍受其读超时约束。

## 4. 系统现状

平台从 bisheng/dsh/api/endpoints/updates.py 进入。domain/services/updates.py 维护来源、提醒、修订号和发布目录，复用配置表 dsh_updates_{tenant}_{edition}，无需新增表。infrastructure/update_storage.py 在独立私有桶下使用 tenant/edition/release_id/，不对外暴露对象 URL。上传先检查版本、写对象，再持锁复查并入库。发布先逐个读回验摘要，再持锁复核 revision、previous_id 和目标版本，原发布版转 history，草稿转 published。

## 5. 失败恢复

- 目录提交结果不明时使用新事务加锁复查完整目录。仍引用该 release_id 的文件必须保留。确认未入库才删除，删除单个对象失败重试一次。无法复查或持续清理失败时按照日志前缀核对租户、发行版及草稿、已发布、历史三种状态，确认无引用再由运维回收。管理员先刷新再重试。
- 只有此前从未确认支持策略接口的标准版，遇到真正路由缺失的 404/405 才走旧逻辑。业务 404、网络失败、权限失败均不回退。定制版误选公网暂停更新，切回内网恢复。切源后旧归档链接不可继续获取内网包。已在传输中的字节不保证远程撤回，安装交接前必须再验。
- 失败下载重新检查并完整拉取，不保证断点续传。桌面切换账号取消在途请求，响应提前关闭时释放监听。安装前和停止运行时后再次核对会话、版本、清单和本地文件。安装失败按桌面恢复流程处理，安装器启动不代表新版已成功启动。

## 6. 对外契约与部署

以下路径相对 /api/v1/dsh。管理和策略接口沿用平台业务响应，清单、版本目录和文件直接返回对应内容。

| 调用方 | 方法与路径 | 契约 |
| --- | --- | --- |
| 管理 | GET、PUT /admin/updates | 读取目录，按 revision 提交 source（local 或 official）及 auto_check |
| 管理 | POST /admin/updates/releases | multipart 的 file 和 note。原 ZIP 和解压后总量均不超过 4 GiB |
| 管理 | POST /admin/updates/releases/{id}/publish、DELETE /admin/updates/releases/{id} | 发布携带 revision 和 previous_id，首次为 null。只允许删除草稿 |
| 浏览器 | GET /updates/latest/{platform}/{arch}/download | 只取登录租户当前已发布的安装文件，入口复用 browser-config |
| 桌面 | GET /update-settings | platform、arch、version、edition 换取 source、auto_check、edition、revision、feed_path |
| 桌面 | GET /updates/feed/{platform}/{arch}/latest/{filename} | 最新 YAML 含 version、edition、releaseNotes、文件相对地址、大小及 SHA-512 |
| 桌面 | 同一 feed 下 GET versions.json 及 archive/{version}/{filename} | 可用版本和各自归档路径，历史版本可用于显式回退。草稿不可取 |

Windows x64 包含 bisheng-windows-x64-setup.exe 与 latest.yml。macOS 每架构分别提供 bisheng-mac-{arch}.dmg、同名 .zip 及 latest-mac.yml。平台允许附带升级文件的 .blockmap，桌面流水线生成交付包时要求该文件齐全。所有包需 release.json，记录发行版、目标、三段版本及其余文件的 SHA-512。打包和部署无需配置交付密钥。桌面 V1.7.0 使用 delivery_zip 生成 standard 包，V1.8.0 使用 edition 指定发行版。管理页预览目录和清单，上传时平台逐一校验文件摘要和更新清单。

管理员须从可信构建渠道获取原包。平台仅检查包内一致性，若文件与摘要同时被替换，校验仍可能通过。含 release.sig 的旧包须用原签名安装文件重新封装。已入库的草稿、已发布版本和历史版本可继续使用。

1. 升级前备份配置表及其对应私有桶。在平台各副本设置 BISHENG_UPDATE_EDITION（默认 standard）、BISHENG_UPDATE_BUCKET（默认 bisheng-desktop-updates）。不得复用公开桶、临时桶或带访问策略的桶。为上传暂存和解压预留空间，按并发量核算。
2. 暂停上传，先更新平台所有副本和管理页，再切换打包流程。刷新管理页，验证新包上传和发布后恢复上传。回滚至旧平台时须同时恢复旧打包流程和配对密钥。首次部署先升级平台和网关，再发客户端。Compose 使用 docker/nginx/conf.d/default.conf。有 Java Gateway 时须按新版模板重新生成并挂载凭据包中的 gateway-application.yml，重启对应网关。Helm 使用 frontend.proxy.desktopUpdateMaxBodySize=4100m，普通接口 maxBodySize 保持 1024m。托管配置变更应触发滚动。使用 existingConfigMap 时自行同步并滚动。
3. 仅发布包上传路由和其 /workspace 前缀入口放行 4100 MiB 请求体，预留 4 MiB multipart 开销。关闭请求缓冲，上传空闲超时 1800 秒。Java Gateway 的专用 POST 路由跳过通用字符串缓存。外置 Ingress 和反代须同步大小、超时与流式转发。确认 HTTPS、上传、清单首字节、完整下载后再扩大部署。
4. 员工降级走客户端历史版本选择和原有回退日志，不通过上传低版本覆盖当前版。服务回滚前停止发布，保留目录和对象，恢复兼容的平台与网关配置。已识别新策略的客户端遇旧平台会停更，需恢复兼容接口。应急交付使用已核实的同发行版签名安装包，禁止替换为公网包。

## 7. 测试与可观测

见 [验收](test-cases.md) 与 [验证记录](validation.md)。观察网关 413、首字节耗时、下载字节数、客户端摘要错误、存储释放及孤立前缀。日志不记录凭据。私有桶和交付包校验由交付验证，未改变既有部署自检项目。

## 8. 后续范围

国产系统、增量下载和跨架构包转换未纳入。本次不新增数据库迁移、后台定时清理或新的安装授权流程。
