# 部署模板

从项目或部署包根目录运行 `python3 -B deploy/configure.py --help`。脚本按 [版本源](../../src/release.py) 固定镜像标签，生成签名 HTTPS 的 Compose、Caddyfile 和管理入口 IP 策略。完整流程见 [首次部署](../../docs/Quick-Start.md)。

| 模板 | 适用场景 | 文件放置 |
| --- | --- | --- |
| `remote-https` | 管理机与邮局机分开，共用管理域名的 443 | `pem/` 放管理机，`poste/` 放邮局机 |
| `same-https` | 同机，共用域名 | 在一个工作目录执行 Compose |
| `remote-mtls` | 两台主机走专用网络 | 两边替换 `192.0.2.10`，限制 8790 来源 |
| `same-mtls` | 同机，容器网络直连 | 后台挂服务器证书，采集器挂本站客户端证书 |

手工使用模板时替换 `manager.example.com`、Poste.io 数据路径，准备 `policy/access.json`、可写 `data/` 和相应证书。模板默认使用 `latest`，可在执行 Compose 前导出 `PEM_IMAGE` 固定版本。已安装的实例优先通过「设置 → 功能模块 → 采集器」生成与当前站点 ID 对应的配置。

[反向代理与网络](../../docs/Deployment.md) · [证书配对](../../docs/Collector.md) · [访问控制](../../docs/Security.md) · [升级已有实例](../../docs/Upgrade.md)
