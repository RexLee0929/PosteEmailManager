# 使用随包模板部署 PosteEmailManager

本页可在部署包内离线阅读。需要已有的 Poste.io、Linux `amd64`、Docker 和 Compose 插件。使用脚本还需要 Python 3；示例由宿主机 Caddy 提供 HTTPS。Docker、`/opt` 目录及服务配置操作需要相应权限。已有实例先记录原 Compose 项目名、网络、数据目录、证书和镜像标签，并备份数据与配置。

## 1. 选镜像和拓扑

在 [GitHub 发布列表](https://github.com/RexLee0929/PosteEmailManager/releases) 选择一版。取该版的 Source code 归档，解压后进入含 `deploy/` 和 `src/` 的目录。提供独立部署包时也可下载 `-deploy.tar.gz`，并用同版 `SHA256SUMS` 校验后解压。离线安装用同版的 `-linux-amd64.tar.gz`（若有）或在联网机执行 `docker save` 导出对应镜像，传输后校验文件。离线主机用 `docker load -i /实际路径/镜像归档.tar.gz` 导入；有采集器时它所在主机也要取得同一镜像。

在解压后的包根目录执行以下命令。生成器为输出固定该镜像；手工模板通过 `PEM_IMAGE` 固定镜像，未设置时会使用 `latest`。跨主机或新终端执行手工模板时也要提供相同值。

```bash
PEM_IMAGE=$(python3 -B -c 'from src.release import IMAGE; print(IMAGE)') && export PEM_IMAGE
docker pull "$PEM_IMAGE"
docker image inspect "$PEM_IMAGE" --format '{{.Os}}/{{.Architecture}} {{.Id}}'
```

离线时跳过 `docker pull`，核对已导入标签以及 `linux/amd64` 架构。找不到该标签时核对镜像归档与部署包是否出自同一发布页。

| 随包模板目录 | 适用场景 | 上报入口 |
| --- | --- | --- |
| `remote-https` | 管理机和邮局机分开；`pem/` 和 `poste/` 分别放两台主机 | 管理域名的 443，Caddy 分流。 |
| `same-https` | 两项服务同机，采集容器可访问管理域名 | 管理域名的 443，Caddy 分流。 |
| `remote-mtls` | 管理机和邮局机分开；`pem/` 和 `poste/` 分别放两台主机 | 管理机专网 IP 的 TCP 8790，仅允许邮局机来源。 |
| `same-mtls` | 两项服务同机，不依赖公网回流 | Docker 网络别名 `collector.pem.internal:8790`，不发布宿主机端口。 |

## 2. 准备 Compose 和访问策略

**签名 HTTPS 可直接生成。** 在包根执行 `python3 -B deploy/configure.py --help` 查看随包[生成脚本](../configure.py)的参数。以下将管理域名、管理员实际出口和 Poste.io 数据目录换为自己的值。管理员出口有多个时重复填写 `--allow`。同机时加 `--same-host`；仅采集日志时加 `--logs-only`。

```bash
python3 -B deploy/configure.py \
  --domain manager.example.com --allow 203.0.113.25 \
  --poste-data /home/Poste.io/data --output /opt/pem-config
```

异机的 `pem/` 留在管理机，`poste/docker-compose.yml` 复制到邮局机独立工作目录，例如 `/opt/pem-agent/`。同机在输出根目录运行两项服务。输出目录已存在或输入校验报错时，核对地址和数据路径，改用新的 `--output`。

**手工模板** · 把选定模板复制到新工作目录，替换管理域名、数据源路径和站点 ID。首次可以等绑定邮局后再通过 `docker exec pem python app.py sites` 确定 ID、调整采集端配置并启动采集器。异机 mTLS 还要在管理端替换 `192.0.2.10` 为实际专网绑定 IP，采集端 URL 使用可达的专网地址或域名。默认管理网桥为 `172.27.0.0/24`，网关 `172.27.0.1`；若改网段，核对上报地址和已有网络不会重叠，同时更新真实回源地址对应的可信代理。

在管理 Compose 目录创建 `policy/`，将随包 `deploy/guide/policy/access.json` 作为起点并编辑。以下三键格式也适用于只接受旧策略格式的版本。

```json
{
  "trusted_proxies": ["172.27.0.1/32"],
  "allow": ["203.0.113.25/32"],
  "deny": []
}
```

`trusted_proxies` 填 PEM 实际看到的最后一跳代理。默认 Docker 网桥场景通常是模板网关；容器化 Caddy 改用其容器的实际地址和容器上游端口。保留非空 `allow`；生成策略含 `allow_lan` 时，根据管理范围决定是否允许私有网段和回环，仅保留指定出口时改为 `false`。`deny` 优先。留一份当前策略，后续误锁时可从服务器还原。

## 3. 启动后台并验证入口

使用 mTLS 时先完成下一节的证书签发，把服务器证书目录挂给后台，再执行启动命令。下面在管理 Compose 目录执行。

```bash
install -d -o 10001 -g 10001 -m 0700 data
chown root:10001 policy policy/access.json
chmod 0750 policy
chmod 0640 policy/access.json
docker compose config -q && docker compose up -d --no-deps PosteEmailManager
docker compose ps
docker exec pem python app.py status
```

备份现有 Caddy 配置，合入模板站点块。模板网页回源 `127.0.0.1:8007`，签名 HTTPS 的 `/pem-collector/v1/*` 回源 `127.0.0.1:8791`，保留路径和上报域名 `Host`，不要让登录跳转或缓存拦截采集请求。mTLS 模板只代理网页。若前面还有 CDN 或网关，验证上一跳来源后再恢复真实 IP，由可信的 Caddy 覆盖转发头。代理验证通过后重载。

```bash
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
  systemctl reload caddy
docker exec pem python app.py setup-token
```

用浏览器打开管理域名，15 分钟内创建 PEM 管理员。登录后检查「管理审计」中的真实来源 IP，再用「添加邮局」绑定 Poste.io HTTPS 根地址及其管理员凭据，在「邮箱管理」核对实际站点。403 时核对客户端地址、策略和代理信任；503 时核对策略格式及读取权限。后台未启动时查 `docker compose logs --tail 50 PosteEmailManager`；代理变更失败时恢复原配置、验证后重载。

## 4. 签发、配对和验证采集器

需要投递日志和登录记录时才启动采集器。启用「设置 → 功能模块 → 采集器」，使用目前站点的 ID。以下在管理 Compose 目录做首次签发，须先准备专用空输出目录。签名 HTTPS 使用上报域名；mTLS 使用采集 URL 中的 DNS 名或 IPv4，例为异机专网 IP 或同机 `collector.pem.internal`。mTLS 首次启动前可按预定的首站 ID `default` 签发，绑定邮局后再核对实际 ID。

```bash
HOST=manager.example.com
SITE=default
install -d -m 0700 -o 10001 -g 10001 collector-tls
docker run --rm --network none -v "$PWD/collector-tls:/out:rw" \
  "$PEM_IMAGE" python collector_certs.py "$HOST" "$SITE"
```

1. 记录指纹和期限，将 `ca.key` 离线妥善保存。mTLS 管理端只读挂载 `collector-tls/server/`，目录内有 `server.pem`、`server.key`、`ca.pem`。同机采集端挂 `./collector-tls/<站点ID>`；异机安全传输本站的 `client.pem`、`client.key` 到客户端挂载目录，mTLS 再传本站的 `ca.pem`。部署目录与 `PEM_COLLECTOR_SITE` 必须匹配，已有站点不要覆盖签发。
2. 准备 UID `10001` 可读的客户端目录和文件，可用目录 `0700`、证书和私钥 `0600`，属主 `10001:10001`。检查宿主机源路径真实存在；最少只读挂载 `log/auth` 和 `log/delivery`。启用邮件预览才需要另三项 `queue/smtp`、`queue/submission`、`quarantine`。原有邮局属主不变，通过权限或 ACL 让采集身份能够遍历授权目录并读取后续新文件。
3. 在采集 Compose 目录执行下列第一条命令。将输出与签发记录对照，在正确邮局的「配置数据源与证书配对」中绑定该指纹，然后执行 `--once` 并启动。

```bash
docker compose config -q &&
  docker compose run --rm --no-deps PEM-Collector collector --fingerprint
```

```bash
docker compose run --rm --no-deps PEM-Collector collector --once &&
  docker compose up -d --no-deps PEM-Collector
docker compose logs --tail 20 PEM-Collector
```

在网页核对监听、站点在线、上报时间和目录。失败时按顺序检查 DNS 或专网路由、监听及映射、两端证书和时间、站点 ID 与只读目录权限；修正后重新执行 `--once`。回退已有实例时先停新版服务，用原 Compose 项目和镜像及同一恢复点的配置、数据、密钥和配对证书恢复，逐项复验后台和采集器。

[项目主页](https://github.com/RexLee0929/PosteEmailManager) · [发布列表](https://github.com/RexLee0929/PosteEmailManager/releases)
