# 配置部署拓扑、网络和反向代理

本页用于调整 Docker Compose 与 Caddy，也说明原生部署的监听差异。新实例先看 [Docker 快速开始](Quick-Start.md) 或 [Linux 原生安装](Native-Install.md)。修改现有实例前保留 Compose 项目名、原网络、IP 策略和代理配置，并记录服务当前的监听与映射。

## 选择部署方式

| 管理机与邮局机 | 模板 | 采集器连接路径 |
| --- | --- | --- |
| 异机，邮局机可访问受信 HTTPS | `deploy/guide/remote-https` | 访问管理域名的 443，由 Caddy 按路径分流。 |
| 同机，采集容器能回访域名 | `deploy/guide/same-https` | 同样访问 HTTPS 域名，可用内网 DNS 避开公网回流。 |
| 异机，可走专网 | `deploy/guide/remote-mtls` | 直连管理机专网地址的 8790，双向验证证书。 |
| 同机，上报走 Docker 网桥 | `deploy/guide/same-mtls` | 使用 Compose 别名 `collector.pem.internal:8790`，无需发布上报端口。 |

`deploy/configure.py` 生成同域签名 HTTPS 的同机或异机配置。管理后台「设置 → 功能模块 → 采集器 → 配置数据源与证书配对」内的部署生成器也支持独立 HTTPS 上报域名、直连 mTLS，自定义端口、网桥、服务名和挂载范围。先选正确邮局，再生成配置；报错时按提示修正对应字段，已有部署只合并需要变更的配置。

![部署生成器中的采集传输方式、上报地址和挂载设置](images/deploy.png)

图为旧版隔离环境的配置示例。新版还可单独设置采集器网桥，请以当前邮局生成的配置为准。

## 代理签名 HTTPS

宿主机 Caddy 终止 TLS，采集器用客户端证书和私钥签名，管理端按站点指纹验签。同域时把以下路由合并到站点内。默认模板将网页映射为 `127.0.0.1:8007 → 8787`，上报映射为 `127.0.0.1:8791 → 8791`。原生后台默认网页端口是 `8787`，需要另外启用签名上报监听。

```caddyfile
manager.example.com {
    handle /pem-collector/v1/* {
        reverse_proxy 127.0.0.1:8791 {
            header_up Host manager.example.com
            header_up X-Forwarded-For {remote_host}
            header_up -Cookie
            header_up -Authorization
            header_down -Set-Cookie
        }
    }
    handle {
        reverse_proxy 127.0.0.1:8007 {
            header_up Host manager.example.com
            header_up X-Forwarded-For {remote_host}
        }
    }
}
```

- 保留 `/pem-collector/v1/*` 前缀和请求体，用 `handle` 分流。代理应保留采集签名头，不缓存、重定向或向采集路由插入登录挑战。`PEM_COLLECTOR_URL` 填实际 HTTPS 根地址，可带外部端口；`PEM_COLLECTOR_HTTPS_HOST` 和上报回源 `Host` 仅填域名，均不带端口。
- 独立上报域名时，把采集路由放进另一个站点块，后台 `PEM_ORIGIN` 仍用管理域名。按实际端口设置 `PEM_COLLECTOR_HTTPS_PORT`；宿主机代理场景将上报宿主机端口映射到回环。Caddy 在容器内时，将它接入专用管理网络，用管理容器名和**容器端口**回源，并只信任 Caddy 的实际地址，优先为它分配固定 IP。
- 在 Caddy 主机运行 `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile`，成功后 `systemctl reload caddy`。浏览器应进入管理页；真正的上报验收用 [采集器 `--once`](Collector.md#4-绑定站点并完成一次同步)。404 先核对路由、回源 `Host` 和路径；502 核对监听及映射；403 核对配对、客户端证书有效期和两机时钟。代理配置失败时恢复原站点文件并重新验证、重载。

## 让 PEM 记录真实客户端 IP

1. **Caddy 直接面对客户端** · 用 `{remote_host}` 覆盖 `X-Forwarded-For`。在 PEM 的 `trusted_proxies` 中填 Caddy 到 PEM 的实际直连对端，宿主机经默认 Docker 网桥回源通常为 `172.27.0.1/32`，原生回环为 `127.0.0.1/32` 或 `::1/128`。`allow` 填实际管理出口，`deny` 优先。
2. **Caddy 前还有 Cloudflare 或网关** · `{remote_host}` 此时是上一跳代理。先在 Caddy 或受控边缘按可信来源验证并恢复客户端地址，再覆盖转发头。若所选版本含 `deploy/Caddyfile.cloudflare`，可参考其中按 Cloudflare 官方网段匹配 `CF-Connecting-IP` 的方式；模板回源端口为 `8025`、`8026`，按自己的部署修改。更新 Cloudflare 网段时同步核对源站访问规则。访问应经过受控代理链，限制可直连的回源入口。
3. **有专用转发头时** · 支持 `use_proxy_ip_header` 的版本可在策略显式开启它，让可信最后一跳覆盖 `X-PEM-Client-IP` 为核实后的单个客户端 IP。默认模式读取可信对端发送的 `X-Forwarded-For`，从右到左越过可信代理。普通客户端传入的头不能作为地址依据。

用一个允许的出口登录，在「管理审计」核对记录；有「转发诊断」时，用它确认直连对端、可信匹配和地址来源。再从策略应拒绝的出口验证 403。若地址变成网桥或 CDN IP，先修正最后一跳信任和头部，再继续测试。保留服务器终端和旧策略；策略不可读或键不兼容会导致 503，恢复旧策略并检查属主后即可复验。默认目录挂载下，PEM 在请求时重读 `access.json`，可在同目录原子替换文件。

旧版（包括发布标签 `v1.0.0`）的访问策略只接受 `trusted_proxies`、`allow`、`deny` 三个键。支持新开关的版本中，`allow_lan: true` 附加允许回环、私有网段和 IPv6 ULA；只允许指定地址时保留非空 `allow`，关闭或省略该开关。清空 `allow` 且未启用 `allow_lan` 会允许所有未被 `deny` 拒绝的地址。仅在使用这些开关且要回退旧版时恢复旧格式。

## 调整端口和网桥

| 调整项 | 一起核对 |
| --- | --- |
| 外部管理域名或端口 | Caddy 站点、浏览器地址和后台 `PEM_ORIGIN` 一致，默认 HTTPS 端口为 443。管理回源保留外部请求的 `Host`，用非默认端口时须包含端口；签名上报回源的 `Host` 仍只填域名。更换域名前准备备用登录手段，新域名重新验证通行密钥。 |
| 网页或上报容器端口 | `PEM_PORT`、`PEM_COLLECTOR_HTTPS_PORT` 和启用时的 `PEM_COLLECTOR_PORT` 互异；同步修改 Compose 映射的容器一侧。 |
| 宿主机端口 | 同步改 Caddy 上游或 mTLS 上报 URL。网页和签名 HTTPS 使用回环映射；mTLS 异机映射绑定管理机专网 IP。 |
| 子网、网关和网络名 | 选择不与局域网、VPN、已有 Docker 网段或上报目的 IP 重叠的子网。网页生成器要求起始地址对齐的 IPv4 `/8`–`/30`，网关是子网内可用地址；同机 mTLS 使用能容纳两项服务的采集网桥（生成器要求 `/29` 或更大的网段）。更新网桥后确认实际回源 IP，并调整 `trusted_proxies`。 |

修改前用 `ss -lnt`、`ip route`、`docker network ls` 与 `docker network inspect 网络名` 核对占用和路由。使用 `docker compose config -q` 检查配置；涉及环境、挂载、映射时重建对应容器。现有外部网络沿用原归属，变更子网须安排停机，新网桥用不冲突的名字，避免移除其他项目使用的网络。完成后核对 `docker compose ps`、真实 IP 和一次上报；任一失败时恢复原 Compose、项目名、网络与 Caddy 配置，再次验证。

## 验证内网证书

分别核对浏览器到 PEM、PEM 到 Poste.io、采集器到上报地址三条链路。实际发起连接的一侧应解析到目标，证书覆盖 URL 主机名。内网或 fnOS 虚拟机可用内网 DNS；确需容器静态解析时按服务设置 `extra_hosts`。例如，在管理服务下加 `extra_hosts: ["mail.lab.example.com:10.20.30.40"]` 后使用 `https://mail.lab.example.com` 绑定邮局。

- **浏览器到 PEM** · 将内网 CA 的公共证书加入访问设备的信任库，或使用该域名的公信证书。打开管理页验证证书链和域名。
- **PEM 到 Poste.io** · 在邮局连接中选择自定义 CA 并上传 PEM 编码的 CA 公共证书，或将可读 CA 文件配置为 `PEM_CA` 并在连接中选择使用服务器配置。若固定实例叶证书，从可信控制台运行 `openssl x509 -in server.pem -noout -fingerprint -sha256` 核对指纹后填写；轮换证书时先核验新证书并更新指纹。通用镜像证书应先换成该邮局独有的证书。
- **采集器到 PEM** · 签名 HTTPS 默认用系统信任库，私有 CA 将其挂到采集器并用 `PEM_COLLECTOR_HTTPS_CA` 指定文件。mTLS 使用采集器专用 `PEM_COLLECTOR_CA` 验证监听证书。分别用网页连接验证和采集器 `--once` 复验；失败时先修 DNS、证书链和 SAN。

仅本机回环试验可启用 `PEM_LOCAL_TEST=true` 并在网页确认，通过 `https://127.0.0.1` 或 `https://[::1]` 测试。容器的回环地址属于该容器，局域网和跨容器连接使用受信 CA 或已核实的指纹。

## 部署直连 mTLS

1. **异机** · 在 `remote-mtls` 的两边配置里将 `192.0.2.10` 分别改为管理机真实专网绑定地址和采集器可达的目标地址。默认两者是同一个 IPv4；如 URL 用 DNS 名，按 URL 的主机名签发服务器证书。防火墙只允许各邮局机到实际映射地址和端口，默认 TCP 8790。
2. **同机** · `same-mtls` 模板通过容器网络别名 `collector.pem.internal` 连接。签发时使用同一别名，后台与采集器需同在提供该别名的网络；无需公网回流、Caddy 上报路由或宿主机上报端口。网页登录继续使用 Caddy 提供的 HTTPS。
3. 在第一次启用监听前按 [签发和分发证书](Collector.md#2-签发证书并按角色分发) 准备 `collector-tls/server/` 和各站点客户端文件。后台挂服务器目录，采集器只挂本站客户端目录；即使 TLS 握手成功，也需要在网页绑定指纹。

用管理端日志和模块状态核对监听，再用 `--once` 核对连接、配对和目录权限。握手异常时检查地址、服务器证书 SAN、签发 CA、双方证书有效期和私钥访问权限。切换传输失败时先恢复旧监听、URL、证书和配对，再按原方式复验。

[访问策略与封禁恢复](Security.md) · [升级与回退](Upgrade.md)

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
