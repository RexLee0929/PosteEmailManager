# 为 Poste.io 配置 PEM 采集器

采集器提供投递和邮箱登录日志、收发动态、协议详情，以及获准的队列和隔离邮件预览。只管理邮箱时可跳过。先绑定邮局，在「设置 → 功能模块」启用采集器并保存，再为当前邮局选择一种数据源。模块开关影响所有邮局，数据源和上报策略各站点独立。

| 数据源 | 适用场景 | 管理端需要的权限 |
| --- | --- | --- |
| 主动推送 | 邮局机可以向 PEM 发起签名 HTTPS 或 mTLS | 邮局机运行只读采集器，PEM 接收入站上报。 |
| 本机只读目录 | PEM 所在主机可直接读取 Poste.io 数据 | PEM 的服务用户需能读取选定目录。 |
| SSH | PEM 可连接邮局机上的专用只读账号 | 准备固定主机密钥和仅能执行采集命令的专用账号与密钥。 |

以下先做主动推送，另两种见 [本机目录或 SSH](#改用本机目录或-ssh)。Docker 首次安装见 [快速开始](Quick-Start.md)，原生服务见 [Linux 原生安装](Native-Install.md)。

## 1. 核对站点和上报地址

在管理机执行 `docker exec pem python app.py sites`；原生部署用服务用户在运行目录执行 `./venv/bin/python -B app.py sites`。使用列表中的站点 ID，通常是 `default` 或 16 位小写十六进制字符串。每个站点使用独立证书、数据路径和容器名，`PEM_COLLECTOR_SITE` 必须是实际 ID。网页的部署生成器会代入当前邮局，复制配置前核对域名、站点和证书目录。

- **签名 HTTPS** · `PEM_COLLECTOR_TRANSPORT=https`，`PEM_COLLECTOR_URL` 填 `https://manager.example.com` 等 HTTPS 根地址，程序自行添加上报路径。先配置 [Caddy 和独立上报监听](Deployment.md#代理签名-https)。同机时也需从采集器所在网络验证管理域名可达。客户端证书用于签名，HTTPS 服务器证书由 Caddy 提供。
- **mTLS** · `PEM_COLLECTOR_TRANSPORT=mtls`，URL 包括实际入口端口，例为 `https://collector.pem.internal:8790` 或 `https://192.0.2.10:8790`。按 [直连 mTLS](Deployment.md#部署直连-mtls) 核对网络路径，签发服务器证书后再启动监听。

## 2. 签发证书并按角色分发

准备一个受控的空目录作为首次签发输出。以下在管理机执行，镜像已拉取或导入且与所选发布包一致。示例用签名 HTTPS 与 `default`；mTLS 的 `HOST` 用 URL 中的 DNS 名或 IPv4，不带端口。异机示例的工作目录是 `/opt/pem-config/pem`；同机进入两项服务共用的 Compose 目录。

```bash
cd /opt/pem-release
IMAGE=$(python3 -B -c 'from src.release import IMAGE; print(IMAGE)')
cd /opt/pem-config/pem
HOST=manager.example.com
SITE=default
install -d -m 0700 -o 10001 -g 10001 collector-tls
docker run --rm --network none -v "$PWD/collector-tls:/out:rw" \
  "$IMAGE" python collector_certs.py "$HOST" "$SITE"
```

原生环境可在管理端用其虚拟环境执行 `/opt/PosteEmailManager/venv/bin/python -B /opt/PosteEmailManager/collector_certs.py "$HOST" "$SITE" --output /实际路径/签发目录`，运行前创建只允许签发用户读写的空目录。记录输出的客户端 SHA-256 指纹和到期日。工具生成约 10 年有效的 CA，端点证书最长 365 天。新增站点可在受控签发环境沿用原 CA、服务器文件和 `HOST`，另填新 `SITE`；已有站点目录会被拒绝覆盖。

| 使用位置 | 放入的文件 |
| --- | --- |
| 签名 HTTPS 采集端 | 本站 `client.pem`、`client.key`。私有 HTTPS CA 另行提供，由 `PEM_COLLECTOR_HTTPS_CA` 指定。 |
| mTLS 采集端 | 本站 `client.pem`、`client.key`、`ca.pem`，分别对应 `PEM_COLLECTOR_CERT`、`PEM_COLLECTOR_KEY`、`PEM_COLLECTOR_CA`。 |
| mTLS 管理端 | `server/` 中的 `server.pem`、`server.key` 和 `ca.pem`。 |

同机模板把 `./collector-tls/本站ID` 只读挂给采集器；示例配置预填 `default`。异机用已验证的安全通道，将本站文件传至邮局机 `/opt/pem-agent/collector-default/` 或 Compose 中配置的目录。应用运行时只挂各自所需的目录。签发材料中的 `ca.key` 由签发端离线保管。若签发失败，核对站点 ID、服务器 SAN、证书期限和输出权限；首次签发中断可另选新空目录，已启用的站点沿用其现有材料直到完成轮换。

## 3. 准备只读数据目录

| Poste.io 数据目录下的子路径 | 用途 |
| --- | --- |
| `log/auth`、`log/delivery` | 邮箱成功登录来源、SMTP 事件、收发统计和可用的协议详情。 |
| `queue/smtp`、`queue/submission`、`quarantine` | 启用邮件预览后读取队列、隔离区所需的目录。 |

确认所选宿主机路径确实对应 Poste.io 的 `/data`。最小部署只将两处日志目录挂到采集器对应的 `/data/log/…`，挂载设为 `:ro`。需要预览再添加三个邮件目录。保留 Poste.io 的原属主和写入权限，按实际情况用权限或 ACL 让 UID `10001`（原生为 `pem-collector`）遍历授权目录、读取已有文件和后续轮转文件。启动前用 `test -d` 或 `ls -ld` 检查真实目录；Compose 短语法可能把拼错的宿主机路径创建成空目录。

异机示例在邮局机执行。mTLS 时将 `ca.pem` 一并按以下文件权限处理；同机时替换工作目录及客户端路径。

```bash
cd /opt/pem-agent
chown 10001:10001 collector-default collector-default/client.pem collector-default/client.key
chmod 0700 collector-default
chmod 0600 collector-default/client.pem collector-default/client.key
POSTE_DATA=/home/Poste.io/data
test -f collector-default/client.pem && test -f collector-default/client.key &&
  test -d "$POSTE_DATA/log/auth" && test -d "$POSTE_DATA/log/delivery" &&
  docker compose config -q &&
  docker compose run --rm --no-deps PEM-Collector collector --fingerprint
```

输出应与签发记录中的 64 位指纹一致。若读不到文件，检查实际容器身份、挂载路径及目录遍历权限；若指纹不同，核对是否传错站点文件，先修正文件再配对。`--fingerprint` 只读取客户端证书，连通性和数据目录要用下一节的 `--once` 检查。

## 4. 绑定站点并完成一次同步

在后台切到正确邮局，打开「设置 → 功能模块 → 采集器 → 配置数据源与证书配对」。到「主动推送 · 证书配对」输入核对一致的指纹，点击「绑定指纹」，按提示确认站点和身份。绑定成功后当前数据源才切换到主动推送。

```bash
docker compose run --rm --no-deps PEM-Collector collector --once &&
  docker compose up -d --no-deps PEM-Collector
docker compose logs --tail 20 PEM-Collector
```

预期输出 `Collector paired. Synchronization cycle complete.`。随后刷新数据源页，核对监听、在线状态、采集器版本、授权目录和最近上报时间。仅开启日志时，队列与隔离区可显示未授权。用一封发往自有测试邮箱的邮件验证投递记录，避免用生产邮件测试预览权限。

| 现象 | 处理及复验 |
| --- | --- |
| 超时、连接被拒绝或代理 502 | 核对 DNS、网络、端口绑定和上报监听。分别从正确网络检查目标可达，再运行 `--once`。 |
| TLS 失败或签名 HTTPS 返回 403 | 核对目标证书、CA、两机时钟、客户端证书和站点指纹。已确认 TLS 且仍被拒绝时，检查模块开关和实际 `PEM_COLLECTOR_SITE`。 |
| `Unreadable directories` 或查不到新日志 | 核对授权目录、真实挂载、轮转文件权限以及是否选中正确邮局。修正后再执行 `--once` 并产生一条新事件。 |

## 5. 管理上报、换证和停用

在「主动推送 · 上报设置」按站点保存。默认间隔 **10 秒**，协议详情开启、邮件预览关闭。开启协议详情或预览任一项时，间隔为 **1–10 秒**；两项都关闭时可设 **1–86400 秒**。启用预览需确认内容授权并准备只读挂载。策略在下次上报时生效，可以重启该站点采集器提前应用。核对网页显示的策略和目录，仅在授权范围内验证详情或预览。

有灰色锁定项时，采集器本机的 `PEM_COLLECTOR_INTERVAL`、`PEM_COLLECTOR_DETAILS`、`PEM_COLLECTOR_PREVIEW` 优先。按 [升级流程](Upgrade.md) 移除环境变量或 TOML 中需要交给网页的键，重建容器或重启原生采集器后再保存。URL、传输方式和证书仍在部署配置管理。变更失败时恢复原策略和挂载，在下一轮上报后核对。

更换指纹和解绑都会清空当前站点的采集缓存。操作前做 [备份](Storage-and-Backup.md)，保留可恢复的原客户端材料及配置。换证时把旧站点签发目录移至受控离线位置，再签发，停旧进程后替换文件并在网页「更换指纹」。mTLS 的服务器证书或 CA 同步到期时另用空目录签发新组合，安排监听与客户端的切换窗口。换证后用 `--once` 复验；失败时可在旧证书仍有效的前提下恢复旧文件、监听和指纹，缓存按备份恢复。停用单站时先停该采集器，再解绑并确认来源变为「停用」。

## 改用本机目录或 SSH

- **本机只读目录** · 在管理服务部署配置设置绝对路径 `PEM_POSTE_DATA`。使用容器时将授权子目录只读挂到该路径下。非 `default` 站点用 `PEM_POSTE_DATA_<站点ID>`。重启后台后，选择「本机只读目录」并点击「应用数据源」，确认目录属于当前邮局。
- **SSH** · 以 `deploy/poste.example.conf` 为基础，配置可读的 SSH 客户端文件、专用私钥及核实过的 `known_hosts`。在邮局端限制专用账号只能运行模板中的 `collector.py` 固定命令，授予它对指定数据的只读权限。将 `PEM_POSTE_SSH`（其他站点加 `_<站点ID>`）设为客户端配置的绝对路径，重启后台后选择「SSH」并应用。

原来使用主动推送时，换数据源前先备份再解绑。保存后在当前邮局核对目录状态和测试日志。选项不可用时先修部署路径、挂载或 SSH 主机密钥；数据归属异常时立即停用来源，恢复原配置并核对站点后重新应用。

[投递与登录日志](Monitoring-and-Logs.md) · [故障排查](Troubleshooting.md)

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
