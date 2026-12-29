[手册首页](Home.md) › 部署与网络

# 部署与网络

## 选择拓扑

| 场景 | 部署包中的模板目录 | 采集器如何到达后台 |
| --- | --- | --- |
| 两台机器，已有 HTTPS 域名 | `deploy/guide/remote-https` | 访问管理域名 443，Caddy 按路径分流 |
| 同机，可回访管理域名 | `deploy/guide/same-https` | 同上，客户端证书目录改为同机目录 |
| 两台机器，专用网可直连 | `deploy/guide/remote-mtls` | 访问管理网 IP 的 8790，双向验证证书 |
| 同机，内网无公网回流 | `deploy/guide/same-mtls` | Docker 内部别名 `collector.pem.internal:8790` |

脚本覆盖前两种方案，网页生成器覆盖四种。设置中打开采集器配置，选择部署方式、上报方式、域名、路径和挂载范围；高级项可以调整端口、服务名、容器名、网桥和镜像。若出现多个错误，点击每条提示跳到对应字段，按示例逐项修正，再复制或下载。

![配置生成器](images/deploy.png)

## Caddy 在宿主机上运行

默认管理接口为 `127.0.0.1:8007 → 8787`。签名上报使用 `127.0.0.1:8791 → 8791`。对外由 Caddy 提供 HTTPS。以下示例适用于 Caddy 直接面对客户端的场景。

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

保留上报路径前缀，使用 `handle`。若前面有 CDN 或另一层网关，先在边缘明确可信来源并恢复实际客户端 IP，再把已验证的地址传给 PEM。`{remote_host}` 表示 Caddy 的直接对端。后台从所信任代理的转发链解析地址，[访问策略](Security.md) 应与实际链路一致。

如果 Caddy 也在容器内，其 `127.0.0.1` 是 Caddy 容器自身。可让它加入专用管理网络，改用 `pem:8787` 与 `pem:8791`，只信任该代理的固定地址。若更改网桥，同时核对 `policy/access.json` 的 `trusted_proxies`。已存在的 Compose 项目请保留原项目名和网桥归属。

## 内网或 fnOS 虚拟机中的 TLS

分别检查三条链路：浏览器到 PEM、PEM 到 Poste.io、采集器到 PEM。每个发起连接的程序都要能解析目标并信任证书。可以在局域网 DNS 配置专用解析，在容器中用 `extra_hosts` 指向实际内网 IP。例如：

```yaml
services:
  PosteEmailManager:
    extra_hosts:
      - "mail.lab.example.com:192.168.50.202"
```

1. 给 `mail.lab.example.com` 签发带相同 SAN 的实例证书，例如用内网 CA。Poste.io 或它的反代必须实际提供此证书。
2. PEM 添加邮局时填写 `https://mail.lab.example.com`，使用自定义 CA，上传 PEM 编码的 CA 公共证书。也可挂载 CA 并配置 `PEM_CA`，选择使用服务器配置的模式。
3. 要固定单个服务器证书时，从可信控制台核实叶证书 `openssl x509 -in server.pem -noout -fingerprint -sha256`，再选指纹验证。证书换新后需核对并更新指纹；通用镜像证书需先换成实例独有证书。
4. 给管理域名也配置内网解析和受客户端信任的证书。签名 HTTPS 采集器如使用私有 CA，单独挂载并设置 `PEM_COLLECTOR_HTTPS_CA`。

仅在同一网络命名空间的回环测试中，服务器 `PEM_LOCAL_TEST=true` 配合网页确认才允许对 `https://127.0.0.1` 或 `https://[::1]` 跳过检查。跨容器、局域网 IP 使用上述 CA 或指纹方式。

## 从源码部署或升级原生服务

原生安装先看 [Linux 原生安装](Native-Install.md)，选择带校验的发布包或指定 Git 标签。

Docker 在仓库根目录构建：`docker build -t posteemailmanager:local .`。Dockerfile 将 `src/` 中的程序和 `static/` 放到容器工作目录。容器内照常使用 `python app.py status`。

原生 systemd 示例按独立的运行目录设计。将仓库 `src/` **里面的内容** 安装到 `/opt/PosteEmailManager/`，独立采集器则安装到 `/opt/pem-collector/`。在运行目录创建 `venv/`，使用该虚拟环境按仓库根目录的 `requirements.txt` 安装依赖。后台使用 `deploy/posteemailmanager.service`，采集器使用 `deploy/pem-collector.service`。升级前备份配置与数据，更新应用文件时保留原来的 `settings.toml`、虚拟环境和数据目录。

直接从源码目录运行时，后台入口是 `python3 -B src/app.py`。已有数据库的实例需使用 `PEM_CONFIG` 和 `PEM_DATA` 指向原配置和数据的绝对路径，避免因程序位置变化创建空白实例。

## 直连 mTLS

在管理机先完成 [证书签发](Collector.md)，再启动监听。异机把两份模板中的 `192.0.2.10` 换成管理机实际绑定的专网地址，签发时使用相同 IP；防火墙只放行邮局机到该地址的 TCP 8790。同机使用模板里的内部别名签发。`collector-tls/server/` 仅挂给管理服务，站点客户端目录仅挂给采集器。mTLS 模板的 Caddy 只代理管理站点。
