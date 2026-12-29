[手册首页](Home.md) › 配置参考

# 哪些设置放在哪里？

同一设置有多个来源时，优先级通常为 **环境变量 → TOML 文件 → 网页设置 → 默认值**。网页显示设置来源。若想由网页控制某项，删除服务器端该项的显式值，然后重建对应容器。后台可用 `PEM_CONFIG` 指定配置文件，原生部署默认读取程序旁的 `settings.toml`。

![设置页](images/preferences.png)

## 网页设置

| 入口 | 可调整项目 |
| --- | --- |
| 页面设置 | 浏览器标签页标题、界面语言、显示和统计时区。时区按当前浏览器保存。 |
| 安全设置 | PEM 密码、通行密钥。强制通行密钥和 IP 策略见 [安全与恢复](Security.md)。 |
| 邮局与网络 | 添加和切换邮局，调整连接、TLS、代理与收发主机。 |
| 功能模块 | WebMail 默认开启，闲置退出可选 15、30、60 分钟；采集器开关、数据源、证书配对和部署生成。 |
| 同步设置 | 按当前邮局设置后台任务；邮局数据默认 300 秒，范围 60–86400；监控默认 60 秒，范围 15–3600。各自填 0 暂停对应定时任务。 |
| 数据与存储 | 管控同步、保留策略、数据库和 Redis 缓存。 |

关闭浏览器后，后台任务仍按计划执行。希望减少对邮局的读取时，先区分邮局数据同步、监控、管控同步与采集器上报，再调对应值。

## 管理服务部署参数

| 参数 | 作用 |
| --- | --- |
| `PEM_ORIGIN` | 对外根地址，如 `https://manager.example.com`，非标准端口需包含端口。 |
| `PEM_BIND`、`PEM_PORT` | 容器内监听地址和端口。模板为 `0.0.0.0:8787`，宿主机只映射回环端口。 |
| `PEM_DATA` | 持久化目录，模板为 `/var/lib/posteemailmanager`。 |
| `PEM_ACCESS_FILE` | 服务器端 JSON 访问策略，模板为 `/etc/pem/access.json`。 |
| `PEM_SETUP_SERVER`、`PEM_CA` | 首次绑定建议地址、服务器指定的 CA 路径。 |
| `PEM_PASSKEY_ONLY` | 服务器强制指定通行密钥模式。先初始化并注册通行密钥，验证登录后再启用。 |
| `PEM_COLLECTOR_HTTPS_HOST`、`PEM_COLLECTOR_HTTPS_BIND`、`PEM_COLLECTOR_HTTPS_PORT` | 签名 HTTPS 的域名、监听地址和内部端口，模板使用 8791。 |
| `PEM_COLLECTOR_BIND`、`PEM_COLLECTOR_PORT`、`PEM_COLLECTOR_CA`、`PEM_COLLECTOR_CERT`、`PEM_COLLECTOR_KEY` | mTLS 监听与服务端证书路径。 |
| `PEM_POSTE_DATA`、`PEM_POSTE_SSH` | 为本地目录或 SSH 数据源提供服务器配置。 |
| `PEM_DATABASE_TYPE`、`PEM_DATABASE`、`PEM_MYSQL_URL` | 主数据库类型和连接地址，见 [存储与备份](Storage-and-Backup.md)。 |
| `PEM_REDIS_URL`、`PEM_REDIS_ENABLED`、`PEM_REDIS_CACHE_ENABLED`、`PEM_READ_CACHE_SECONDS` | Redis 连接、功能及读缓存开关、管理读缓存秒数（0–600）。 |

非默认站点可使用带后缀的站点参数，例如 `PEM_CA_0123456789abcdef`。站点 ID 用 `docker exec pem python app.py sites` 获取。支持站点区分的配置包括 CA、Poste 数据源、收发主机与端口、MailDoctor 授权。模块总开关由全部站点共用。

## 采集器容器参数

| 参数 | 模板值与用途 |
| --- | --- |
| `PEM_COLLECTOR_TRANSPORT` | `https` 签名上报或 `mtls` 直连。 |
| `PEM_COLLECTOR_URL` | 上报根地址，含协议和可选端口，程序自动添加接口路径。 |
| `PEM_COLLECTOR_SITE` | 与配对证书一致的邮局 ID。 |
| `PEM_POSTE_DATA` | 采集器容器内的读取根目录，模板为 `/data`。 |
| `PEM_COLLECTOR_HTTPS_CA` | 签名 HTTPS 私有 CA 在容器内的只读路径。 |
| `PEM_COLLECTOR_CERT`、`PEM_COLLECTOR_KEY`、`PEM_COLLECTOR_CA` | 客户端证书、私钥及 mTLS CA，默认取自 `/etc/pem-collector/`。 |

网页管理模板省略了 `PEM_COLLECTOR_ENABLED`、`PEM_COLLECTOR_INTERVAL`、`PEM_COLLECTOR_PREVIEW`、`PEM_COLLECTOR_DETAILS`。如需按站点启用预览，见 [采集器](Collector.md)。

## 数据保留与刷新

| 项目 | 初始值 | 可设范围 |
| --- | ---: | --- |
| 投递与登录日志 | 32 天 | 1–32 天 |
| 协议日志归档 | 7 天 | 0–32 天，0 关闭 |
| 每邮局协议归档上限 | 96 MiB | 8–192 MiB |
| 失效管控记录 | 30 天 | 1–365 天 |
| 管控同步 | 300 秒 | 60–86400 秒 |
| 邮箱每日统计缓存 | 300 秒 | 0–3600 秒，0 关闭 |
| 每类同步日志 | 500 条 | 10–5000 条 |
| 新建管理员时的管理审计保留 | 180 天 | 0–3650 天，0 长期保留；`PEM_AUDIT_DAYS` 可覆盖 |

缩短期限后，后续读写或同步可能清理旧数据。Docker 容器日志轮转由 Compose 的 `logging` 控制。邮局原始日志的轮转由 Poste.io 管理。
