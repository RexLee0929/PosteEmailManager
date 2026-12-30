# 配置 PEM、邮局和采集器

先看设置的作用范围，再改对应位置。可由多处配置的选项按 **环境变量 → TOML → 网页 → 默认值** 取值；显示「由服务器锁定」时，查看对应服务的环境变量或配置文件。PEM 从 `PEM_CONFIG` 指定的路径读取 TOML，未指定时读取 `app.py` 同目录的 `settings.toml`。修改部署环境后重建容器；原生环境或 TOML 改动后重启服务。`access.json` 的规则按请求读取，详见 [安全与恢复](Security.md)。

![功能模块页显示 WebMail 与采集器开关、配置来源和服务状态](images/preferences.png)

*PEM 1.0.0 演示环境的「功能模块」页，这里的模块入口沿用至 1.0.1。*

## 网页入口与作用范围

| 「设置」中的入口 | 设置与作用范围 |
| --- | --- |
| 页面设置 | 「列表显示」、界面语言和时区保存在当前浏览器；时区同时应用于该浏览器里的后台和 WebMail。网页标题在登录前也可见，最多 100 个字符，留空恢复默认。 |
| 安全设置 | 「访问策略」可核对当前 IP 与代理链；「后台登录方式」和复核间隔用于所有后台账户。「后台账户」「我的登录密码」「通行密钥」见 [安全与恢复](Security.md)。 |
| 邮局与网络 | 添加、切换邮局，检查当前邮局连接、TLS 验证、监控令牌、代理和邮件主机。「邮局连接 → 测试连接」用于验证改动。 |
| 功能模块 | 全局启停 WebMail 和采集器。WebMail 默认开启，默认闲置 30 分钟退出，可选 15、30、60 分钟，邮箱单独保存的设置优先。关闭 WebMail 会结束全部站点的 WebMail 会话。采集器各站点的数据源默认停用。 |
| 同步设置 | 「定时同步」按当前邮局保存。邮局数据默认 300 秒，可设 60–86400；监控默认 60 秒，可设 15–3600；各填 `0` 可暂停相应定时任务。关闭浏览器后仍会运行，手动「立即同步」可单独执行。 |
| 数据与存储 | 全局管理数据保留、管控同步和读缓存。「管理后台数据库 → 数据库与缓存设置」打开「运行设置」「MySQL」「Redis」「检查修复」。PEM 1.0.1 支持在网页保存并测试 MySQL 和 Redis 连接；操作见 [存储与备份](Storage-and-Backup.md)。 |

例如要减少某个邮局的配置读取，在该邮局的「同步设置」把「邮局数据（秒）」改为 `900`、保留「监控（秒）」为 `60`，点击「保存同步间隔」。在「同步日志」核对后续任务。若数据更新延迟超出预期，先手动同步再按需恢复 `300`。管控同步、采集器上报和浏览器读缓存各有自己的设置。

## 管理服务部署参数

| 参数 | 用途和起始值 |
| --- | --- |
| `PEM_ORIGIN` | 浏览器使用的完整根地址，如 `https://manager.example.com`；非标准端口须写明。代码默认 `http://localhost:8787`，正式部署固定使用受信任的 HTTPS 地址。 |
| `PEM_BIND`、`PEM_PORT` | 原生模板为 `127.0.0.1:8787`，容器监听 `0.0.0.0:8787`。部署指南默认映射宿主机 `127.0.0.1:8007`，仓库根 Compose 默认宿主机 `8787`。反代上游要与实际监听一致。 |
| `PEM_DATA`、`PEM_ACCESS_FILE` | 部署模板持久目录为 `/var/lib/posteemailmanager`。访问策略未显式指定时用 `PEM_DATA/access.json`；部署指南常用 `/etc/pem/access.json`。 |
| `PEM_SETUP_SERVER`、`PEM_CA` | 首次绑定建议地址、Poste.io 连接可选的服务器 CA 路径。验证模式和私有 CA 见 [部署与网络](Deployment.md)。 |
| `PEM_PASSKEY_ONLY`、`PEM_WEBMAIL_ENABLED`、`PEM_COLLECTOR_ENABLED` | 锁定后台登录策略或模块总开关。未锁定时可由网页调整；配置了 `PEM_POSTE_DATA` 或 `PEM_POSTE_SSH`（含站点后缀）时，采集器模块可默认启用，站点仍须选数据源。 |
| `PEM_COLLECTOR_HTTPS_HOST`、`PEM_COLLECTOR_HTTPS_BIND`、`PEM_COLLECTOR_HTTPS_PORT` | 签名 HTTPS 的域名和内部监听；模板端口为 `8791`。反代应原样保留 `/pem-collector/v1/*` 路径。 |
| `PEM_COLLECTOR_BIND`、`PEM_COLLECTOR_PORT`、`PEM_COLLECTOR_CA`、`PEM_COLLECTOR_CERT`、`PEM_COLLECTOR_KEY` | 管理端 mTLS 专用监听及 CA、服务端证书和私钥；模板端口为 `8790`。 |
| `PEM_POSTE_DATA`、`PEM_POSTE_SSH` | 为本机只读目录或 SSH 数据源提供运行环境中的路径。配置后从网页选择来源。 |
| `PEM_DATABASE`、`PEM_DATABASE_TYPE`、`PEM_MYSQL_URL`、`MYSQL_DATABASE` | 默认主库为 `PEM_DATA/manager.sqlite`，源、切换目标和显式锁定的区别见 [存储与备份](Storage-and-Backup.md)。 |
| `PEM_REDIS_URL`、`PEM_REDIS_ENABLED`、`PEM_REDIS_CACHE_ENABLED`、`PEM_READ_CACHE_SECONDS` | Redis 连接、共享限流、读缓存和缓存秒数。读缓存默认 60 秒，范围 0–600，`0` 关闭缓存；Redis 读缓存开关默认关闭。 |

非默认站点可给 CA、Poste 数据源、邮件主机和 IMAP/SMTP 主机、端口与加密方式、MailDoctor 授权参数加站点后缀。例如将 `PEM_CA_0123456789abcdef` 指向该站点的 CA 文件。用 `docker exec pem python app.py sites` 查实际 ID。设置 CA 后选中对应验证方式，再测试连接。模块总开关由所有站点共用。

## 配置采集器数据源和上报

先切换到目标邮局，再打开「设置 → 功能模块 → 采集器 → 配置数据源与证书配对」。选择「本机只读目录」「SSH」之一，或在「主动推送 · 证书配对」中绑定客户端指纹。已绑定推送的站点须解绑才能选其他来源；更换指纹或来源前先确认原缓存和归档的保留需求。安装和配对见 [采集器](Collector.md)。

| 采集器主机参数 | 用途 |
| --- | --- |
| `PEM_COLLECTOR_TRANSPORT`、`PEM_COLLECTOR_URL` | `https` 签名上报或 `mtls` 直连（程序默认 `mtls`）。URL 只填 HTTPS 根地址和可选端口，程序补接口路径。 |
| `PEM_COLLECTOR_SITE`、`PEM_POSTE_DATA` | 站点 ID 与证书配对一致；采集器容器的数据读取根目录默认为 `/data`。 |
| `PEM_COLLECTOR_HTTPS_CA` | 签名 HTTPS 使用私有 CA 时的只读证书路径。 |
| `PEM_COLLECTOR_CERT`、`PEM_COLLECTOR_KEY`、`PEM_COLLECTOR_CA` | 客户端证书、私钥及 mTLS CA；默认文件为 `/etc/pem-collector/` 下的 `client.pem`、`client.key`、`ca.pem`。 |

「主动推送 · 上报设置」默认 10 秒、预览关闭、协议详情允许。开启预览或详情任一项时只能设 1–10 秒；两项都关时可设 1–86400 秒。预览还需要只读挂载隔离区和队列。显式设置 `PEM_COLLECTOR_INTERVAL`、`PEM_COLLECTOR_PREVIEW` 或 `PEM_COLLECTOR_DETAILS` 会锁定对应字段。要交给网页管理，移除采集器主机的这些覆盖键并重建或重启，再点「保存上报设置」。等下一次上报确认间隔和权限，失败时先检查采集器是否显示在线和本机锁定项。

## 配置保留期限

「设置 → 数据与存储 → 数据保留策略」里的规则对全部邮局生效，路径和用量显示当前站点。缩短期限或关闭归档后，后续查询、写入或同步可能清理超期内容。先备份再改。

| 项目 | 初始值 | 可设范围 |
| --- | ---: | --- |
| 投递与登录日志 | 32 天 | 1–32 天 |
| 协议日志 | 7 天 | 0–32 天，0 关闭 |
| 每邮局协议归档 | 96 MiB | 8–192 MiB |
| 失效管控记录 | 30 天 | 1–365 天 |
| 管控同步间隔 | 300 秒 | 60–86400 秒 |
| 邮箱每日统计缓存 | 300 秒 | 0–3600 秒，0 关闭 |
| 每类同步日志 | 500 条 | 10–5000 条 |
| 管理审计 | 新初始化为 180 天；无既存设置时为 0 | 0–3650 天，0 长期保留；`PEM_AUDIT_DAYS` 可锁定 |

「系统日志 → 日志保留设置」独立管理 PEM 运行日志。默认单文件 4 MiB，可设 1–8 MiB；默认保留 7 个 UTC 日（含当日），可设 1–31 天。所有来源共用 32 MiB，超出时最早的文件先清理。容器标准日志由 Compose 的 `logging` 轮转；邮局原始日志由 Poste.io 管理。

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
