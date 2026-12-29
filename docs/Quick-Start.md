[手册首页](Home.md) › 快速开始

# 第一次部署

本页使用 Docker。直接运行 Python 请看 [Linux 原生安装](Native-Install.md)。在 [GitHub Releases](https://github.com/RexLee0929/PosteEmailManager/releases/latest) 下载对应版本的 `-deploy.tar.gz` 和 `SHA256SUMS`，如需离线导入 Docker 镜像，再下载 `-linux-amd64.tar.gz`。在单独的下载目录执行 `sha256sum -c --ignore-missing SHA256SUMS`，确认每个下载的包均显示 `OK`。将部署包解压到新的 `/opt/pem-release` 目录，包内直接包含 `deploy/` 与 `src/release.py`。

以下步骤以**两台 Linux 主机、宿主机 Caddy、签名 HTTPS** 为例。管理机运行 PEM 和 WebMail；邮局机已有 Poste.io，之后再启动采集器。命令在有 Docker 管理权限的终端执行，目录授权步骤使用 root。已有实例请走 [升级流程](Upgrade.md)。

## 1. 备齐四个值

| 示例 | 替换成 |
| --- | --- |
| `manager.example.com` | 指向管理机、浏览器和邮局机都能访问的域名 |
| `203.0.113.25` | 管理员访问 Caddy 时的出口 IP，或受限的管理网段 |
| `https://mail.example.com` | 从管理容器能够访问的 Poste.io HTTPS 根地址 |
| `/home/Poste.io/data` | 邮局机上实际映射到 Poste.io `/data` 的宿主机目录 |

检查 `docker compose version`、`python3 --version`，管理机需能使用 Caddy。以下假定项目或部署包解压在 `/opt/pem-release`。示例网桥 `172.27.0.0/24`、回环端口 `8007` 和 `8791` 必须可用。若已被占用，先阅读 [网络配置](Deployment.md)。

## 2. 获取镜像并生成配置

```bash
cd /opt/pem-release
IMAGE=$(python3 -B -c 'from src.release import IMAGE; print(IMAGE)')
docker pull "$IMAGE"
python3 -B deploy/configure.py \
  --domain manager.example.com --allow 203.0.113.25 \
  --poste-data /home/Poste.io/data --output /opt/pem-config
```

离线安装用 `docker load -i /实际路径/镜像文件.tar.gz` 代替拉取，在两台主机各执行一次。用 `docker image inspect "$IMAGE" --format '{{.Os}}/{{.Architecture}} {{.Id}}'` 核对镜像。

- **异机**：管理机保留 `/opt/pem-config/pem/`，把 `/opt/pem-config/poste/` 里的 Compose 文件安全传到邮局机独立目录，例如 `/opt/pem-agent/`。
- **同机**：生成时加 `--same-host`，下面用 `/opt/pem-config` 代替 `/opt/pem-config/pem`，两项服务在同一文件中。若邮局解析管理域名会绕到公网，先验证回流，或选同机 mTLS。
- **多个出口**：每个地址各写一次 `--allow`。脚本拒绝全网段及覆盖既有输出目录。
- **最小读取范围**：加 `--logs-only`，可查询日志；若需要邮件预览，再增加队列和隔离区只读挂载。

## 3. 启动管理后台

```bash
cd /opt/pem-config/pem
install -d -o 10001 -g 10001 -m 0700 data
chown root:10001 policy policy/access.json
chmod 0750 policy
chmod 0640 policy/access.json
docker compose config -q
docker compose up -d --no-deps PosteEmailManager
docker compose ps
docker exec pem python app.py status
```

将这里的 `Caddyfile` 站点块合入宿主机的 `/etc/caddy/Caddyfile`。若已有同名站点，将路由放进现有块并去除重复匹配。确认 DNS 和证书签发条件，验证后再重载：

```bash
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl reload caddy
```

在浏览器打开 `https://manager.example.com`，应显示「创建 PEM 管理员」。若遇到 403，先查 [IP 与代理](Security.md)，再继续。

## 4. 初始化并绑定邮局

```bash
docker exec pem python app.py setup-token
```

1. 在 15 分钟内填入初始化口令，输入 PEM 管理员邮箱和单独的管理密码（8–256 字符）。口令过期可重新签发。
2. 点击「添加邮局」，输入易辨认的名称、Poste.io 根地址、该邮局的管理员邮箱与密码。地址只填协议、主机、可选端口，例如 `https://mail.example.com`。
3. 选择适用的 TLS 验证方式。公网证书选系统公信 CA；内网测试见 [私有 CA 和指纹](Deployment.md)。验证成功后保存。
4. 在「邮箱管理」核对域名和已有账号。在「设置」注册通行密钥，另开浏览器窗口测试登录。
5. 如需投递日志，按 [采集器配对](Collector.md) 启用模块、签发证书并启动邮局端。WebMail 也可在「设置 → 功能模块」单独启用。

## 5. 做一次端到端验收

用两个自有测试邮箱 A、B。登录 A 的 WebMail，给 B 发一封主题带唯一时间的邮件；登录 B 核对主题和正文。查「邮局日志 → 投递日志」，记录事务编号、认证账号和 SMTP 响应。最后看「监控面板」中的邮箱动态。若只看到 `250`，继续确认 B 的收件箱、过滤规则和队列。

下一步：[创建邮箱和规则](Mailboxes-and-Sieve.md) · [常见错误](Troubleshooting.md)
