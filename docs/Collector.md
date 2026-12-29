[手册首页](Home.md) › 采集器

# 配对 PEM Collector

如果只需要管理邮箱，可跳过此页。若要查询收发动态、协议详情和登录记录，或查看隔离与队列中的邮件内容，先在「设置 → 功能模块」启用采集器并保存，再为当前邮局选择数据源。

| 数据源 | 使用条件 |
| --- | --- |
| 主动推送 | 邮局机可向管理机发起 HTTPS 或 mTLS 连接。推荐异机部署。 |
| 本地只读目录 | 管理服务与邮件数据同机，已经配置 `PEM_POSTE_DATA` 和只读挂载。 |
| SSH | 管理机已配置到邮局机的受限 SSH 读取环境和 `PEM_POSTE_SSH`。 |

以下按「主动推送」操作。新部署可先看 [快速开始](Quick-Start.md)。已配对的实例升级时沿用现有证书和站点 ID。

## 1. 确认站点与上报地址

```bash
docker exec pem python app.py sites
```

第一台邮局通常是 `default`，其他站点用各自的 16 位 ID。每台邮局使用自己的证书、`PEM_COLLECTOR_SITE`、数据目录和容器名。网页「配置数据源与证书配对」中的部署生成器会填入当前站点信息。

## 2. 管理机离线签发

下面使用同域签名 HTTPS 和 `default`。mTLS 改用 [直连地址](Deployment.md)，启动后台前就要准备服务器证书。镜像须已拉取或导入。使用独立空目录进行首次签发。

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

记录输出的客户端 SHA-256 指纹和到期日。输出包括 `ca.pem`、`ca.key`、`server/` 和站点子目录。签发 CA 有效期约 10 年，端点证书最长 365 天。新增邮局可在受控签发环境沿用原 CA、服务器目录和主机名，更换 `SITE`。工具会拒绝覆盖现有站点目录。

- **异机**：经已验证的安全通道，把站点目录中的 `client.pem`、`client.key` 交给邮局机 `/opt/pem-agent/collector-default/`；mTLS 同时需要该目录内的 `ca.pem`。保管好签发端 CA 私钥。
- **同机**：在 Compose 所在目录签发，模板使用 `./collector-tls/default`。后续命令中的工作目录与证书目录按此修改。

## 3. 邮局机检查权限

```bash
cd /opt/pem-agent
chown 10001:10001 collector-default collector-default/client.pem collector-default/client.key
chmod 0700 collector-default
chmod 0600 collector-default/client.pem collector-default/client.key
ROOT=/home/Poste.io/data
ls -ld "$ROOT"/log/auth "$ROOT"/log/delivery "$ROOT"/queue/smtp "$ROOT"/queue/submission "$ROOT"/quarantine
docker compose config -q
docker compose run --rm --no-deps PEM-Collector collector --fingerprint
```

mTLS 时同样确保 UID 10001 可读 `ca.pem`。核对以下目录：

| 挂载到容器 | 用途 |
| --- | --- |
| `/data/log/auth` | 邮箱成功登录和登录来源 |
| `/data/log/delivery` | SMTP 事件、收发统计、可用的协议记录 |
| `/data/queue/smtp`、`/data/queue/submission` | 队列内容预览 |
| `/data/quarantine` | 隔离邮件预览 |

只读日志模式只需前两项。保留 Poste.io 的原属主，通过本机权限或 ACL 允许 UID 10001 遍历选定目录、读取已有和新建文件。先确认每个宿主机路径指向真实数据，再启动容器，防止短语法挂载错误路径后出现空目录。

## 4. 网页绑定和启动

在管理后台切到正确邮局，选择「设置 → 功能模块 → 采集器 → 配置数据源与证书配对 → 数据源 → 主动推送」。核对两次显示的 64 位指纹完全一致后绑定，按提示完成身份验证。然后在邮局机运行：

```bash
docker compose run --rm --no-deps PEM-Collector collector --once && \
  docker compose up -d --no-deps PEM-Collector
docker compose logs --tail 20 PEM-Collector
```

在数据源页面刷新，查看在线状态、版本、目录和最近上报时间。若只读日志，另外三个目录可处于未授权状态。

## 5. 网页调整上报策略

在「主动推送 → 上报设置」中保存。默认间隔 **10 秒**，协议详情开启，隔离区和队列邮件预览关闭。需要查看邮件内容时启用预览并确认授权。开启任意一项要求 1–10 秒；两项都关闭允许 1–86400 秒。策略按邮局保存，在采集器下一次联系后台时下发。若原间隔很长，可在邮局机重启该采集器以提前联系后台。

如提示由服务器控制，按 [升级步骤](Upgrade.md) 移除显式覆盖。常规轮询只是联系后台和增量同步；预览需要额外的内容授权与可读目录。

## 6. 换证与停用

到期前保留旧客户端目录的受控离线副本，签发新证书，停止该站点旧采集器，替换客户端文件，复核指纹并在网页更新配对，再执行一次同步。mTLS 同时核查服务器证书期限。若服务器证书也已到期，使用新的独立签发目录规划整套轮换，逐站更新。解绑会清空该站点采集缓存，操作前先核对 [备份](Storage-and-Backup.md)。
