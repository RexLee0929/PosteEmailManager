# 用 Docker Compose 部署 PEM 并绑定邮局

本页在 Linux `amd64` 上启动 PosteEmailManager（PEM），通过宿主机 Caddy 提供 HTTPS，再绑定一套已有的 Poste.io。PEM 管理后台负责连接邮局管理接口；WebMail 和采集器按需使用。使用 Python 虚拟环境时走 [Linux 原生安装](Native-Install.md)，已有实例走 [升级与回退](Upgrade.md)。

## 开始之前

- 管理机需要 Docker、Compose 插件、Python 3 和 Caddy。用 `docker compose version`、`python3 --version` 和 `caddy version` 检查。以下命令在 Linux Bash 中执行，Docker 命令需要 Docker 管理权限，`/opt`、属主和 Caddy 配置操作需要系统管理权限。
- 将 `manager.example.com` 换成浏览器可访问并能取得受信证书的管理域名，将 `203.0.113.25` 换成管理员的实际出口 IP。示例假定 Caddy 直接接收客户端连接；前面还有 CDN 或代理时，先配置 [真实客户端 IP](Deployment.md#让-pem-记录真实客户端-ip)。
- 准备 Poste.io 管理员账号和 PEM 可达的 HTTPS 根地址，例如 `https://mail.example.com`。若部署采集器，另确认邮局机上实际映射到 Poste.io `/data` 的宿主机目录，例中为 `/home/Poste.io/data`。
- 示例使用管理机回环端口 `8007`、`8791` 和网桥 `172.27.0.0/24`。冲突时先按 [端口和网桥](Deployment.md#调整端口和网桥) 调整。两台机器默认走签名 HTTPS；两项服务同机且无法回访管理域名时，可选 [同机 mTLS](Deployment.md#部署直连-mtls)。

## 1. 取得同一版本的模板和镜像

在 [GitHub 发布列表](https://github.com/RexLee0929/PosteEmailManager/releases) 选择一版，根据「下载哪个文件？」选择以下一种方式。

**标签源码** · 下载该版 Source code（tar.gz），解压后将包含 `deploy/` 和 `src/` 的根目录放到新的 `/opt/pem-release`。也可用下面的 Git 命令取同一份文件，完成后跳至本节的「核对镜像」。

```bash
read -r -p '已发布的完整标签（含 v）: ' TAG
git clone --depth 1 --branch "$TAG" https://github.com/RexLee0929/PosteEmailManager.git /opt/pem-release
```

**部署包** · 对于提供独立附件的版本，下载该版 `PosteEmailManager-<版本>-deploy.tar.gz` 和 `SHA256SUMS`。离线导入时另取同页的 `PosteEmailManager-<版本>-linux-amd64.tar.gz`（如有）。把文件放在独立下载目录，输入所选版本号（去掉标签开头的 `v`）。

```bash
read -r -p '所选版本号（不带 v）: ' VERSION
PACKAGE="PosteEmailManager-${VERSION}-deploy.tar.gz"
awk -v file="$PACKAGE" '$2 == file' SHA256SUMS | sha256sum -c - &&
  mkdir /opt/pem-release &&
  tar -xzf "$PACKAGE" -C /opt/pem-release
```

确认校验列出该部署包且显示 `OK`，解压后有 `deploy/configure.py` 和 `src/release.py`。校验或解压失败时重新下载同一发布页的附件，换新目录再解压。

### 核对镜像

进入模板所在目录，读取该版程序指定的标签。使用 GitHub v1.0.2 发行附件时，按下方离线导入步骤加载镜像，跳过 `docker pull`，导入后再执行 `docker image inspect`。只有在 Docker Hub 已提供所选标签时才直接拉取。

```bash
cd /opt/pem-release
IMAGE=$(python3 -B -c 'from src.release import IMAGE; print(IMAGE)')
docker pull "$IMAGE"
docker image inspect "$IMAGE" --format '{{.Os}}/{{.Architecture}} {{.Id}}'
```

若该版仅提供在线镜像，可在联网的 Linux x86-64 主机拉取后执行 `docker save -o pem-image.tar "$IMAGE"` 和 `sha256sum pem-image.tar > pem-image.sha256`。传到离线主机，核实校验值来源后执行 `sha256sum -c pem-image.sha256 && docker load -i pem-image.tar`。

离线时在下载目录用同样的 `awk` 与 `sha256sum` 组合校验镜像归档，将 `PACKAGE` 换成 `PosteEmailManager-${VERSION}-linux-amd64.tar.gz`。把已校验的镜像归档传到各运行主机，用 `docker load -i /实际路径/镜像文件.tar.gz` 导入，再用输出的镜像标签核对是否与 `$IMAGE` 一致。预期架构为 `linux/amd64`。启用异机采集器时，邮局机也要先拉取或导入同一标签。找不到镜像时回到所选发布页核对模板、标签和附件组合。

## 2. 生成配置并启动管理后台

在管理机的 `/opt/pem-release` 执行下列命令。`--allow` 可以重复填写，使用单个 IP 或起始地址对齐的受限 CIDR。只采集日志时加 `--logs-only`。同机部署加 `--same-host`，管理目录改为 `/opt/pem-config`，后续两项服务共用该目录。

```bash
python3 -B deploy/configure.py \
  --domain manager.example.com --allow 203.0.113.25 \
  --poste-data /home/Poste.io/data --output /opt/pem-config
```

异机输出中，`pem/` 留在管理机；需要采集时，把 `poste/docker-compose.yml` 复制到邮局机独立目录，例如 `/opt/pem-agent/`。生成器拒绝覆盖原目录；填错参数时改用一个未使用的 `--output`。启动前打开生成的 `policy/access.json`，核对可信代理和允许的地址。若文件含 `"allow_lan": true`，它还允许回环、私有网段和 IPv6 ULA；仅开放指定 IP 时，保留非空 `allow` 并把 `allow_lan` 设为 `false`。使用只支持三个策略键的旧版时，保留该版生成的格式。

在管理机进入管理目录，以下按异机路径执行。

```bash
cd /opt/pem-config/pem
install -d -o 10001 -g 10001 -m 0700 data
chown root:10001 policy policy/access.json
chmod 0750 policy
chmod 0640 policy/access.json
docker compose config -q && docker compose up -d --no-deps PosteEmailManager
docker compose ps
docker exec pem python app.py status
```

把生成的 `Caddyfile` 站点块合入宿主机 Caddy 配置。已有同域名时合并路由，原文件先留备份。验证通过后重载，再访问管理域名。

```bash
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
  systemctl reload caddy
```

浏览器应显示「创建 PEM 管理员」。容器未运行时查 `docker compose logs --tail 50 PosteEmailManager`，核对 `data/` 可写、策略可读、端口可用。HTTPS 失败时核对 DNS、证书和 Caddy 日志；重载异常时恢复已验证的 Caddy 配置。遇到 403 或 503 时先按 [代理与访问策略](Deployment.md#让-pem-记录真实客户端-ip) 核对当前访问来源和策略，避免反复尝试密码。

## 3. 创建管理员并验证邮局连接

```bash
docker exec pem python app.py setup-token
```

1. 在 15 分钟内输入初始化口令、PEM 管理员邮箱和独立的管理密码（8–256 字符）。口令过期可重新签发。
2. 登录后在「访问策略」核对当前访问 IP。准备好服务器恢复终端，再在「通行密钥」中注册设备，另开窗口验证登录。
3. 点击「添加邮局」，填写站点名称、Poste.io HTTPS 根地址及其管理员账号和密码。根地址只包括协议、主机和可选端口。公网证书选择系统公信 CA；内网签发或固定指纹见 [内网证书](Deployment.md#验证内网证书)。验证通过再保存。
4. 打开「邮箱管理」核对站点、域名和已有邮箱。出现空列表时先核对当前邮局；连接失败时从管理容器检查域名解析、路由、证书和邮局管理员权限。验证前保留原邮局配置。

## 4. 按需验证收发和日志

- **WebMail** · 在「设置 → 功能模块」确认已启用 WebMail，并为当前邮局配置 IMAP 和 SMTP。用自有测试邮箱 A 给 B 发送一封带唯一主题的邮件，在 B 的收件箱确认正文后回信，再由 A 查收。失败时按 [WebMail](WebMail.md) 逐项核对收发主机、加密方式和权限；重发前先看已发送、投递日志或收件箱。
- **采集器** · 按 [采集器配对](Collector.md) 启用模块、签发并绑定客户端证书。完成一次同步后，在「邮局日志 → 投递日志」查找测试邮件的事务编号、认证账号及 SMTP 响应，并核对「监控面板」的邮箱动态。日志未出现时先确认站点、最近上报和只读目录权限。SMTP `250` 表示该次 SMTP 操作被接受，是否投到收件箱以收件端为准。

[创建邮箱和规则](Mailboxes-and-Sieve.md) · [常见错误](Troubleshooting.md)

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
