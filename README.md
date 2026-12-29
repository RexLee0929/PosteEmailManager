<p align="center">
  <img src="src/static/logo.svg" width="100" alt="PosteEmailManager 飞燕标志">
</p>
<h1 align="center">PosteEmailManager</h1>
<p align="center"><strong>为 Poste.io 自托管邮局提供多站点管理、投递追踪和 WebMail。</strong></p>
<p align="center">
  <a href="https://hub.docker.com/r/rexlee929/posteemailmanager/tags"><img src="https://img.shields.io/docker/v/rexlee929/posteemailmanager?sort=semver&amp;label=Docker" alt="Docker 镜像版本"></a>
  <a href="https://hub.docker.com/r/rexlee929/posteemailmanager"><img src="https://img.shields.io/docker/pulls/rexlee929/posteemailmanager" alt="Docker Hub 拉取次数"></a>
  <a href="docs/Deployment.md"><img src="https://img.shields.io/badge/platform-linux%2Famd64-334155" alt="Linux amd64"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-00796B" alt="MIT License"></a>
</p>
<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="https://github.com/RexLee0929/PosteEmailManager/releases/latest">下载正式版</a> ·
  <a href="https://github.com/RexLee0929/PosteEmailManager/wiki">Wiki</a> ·
  <a href="docs/Home.md">离线手册</a> ·
  <a href="deploy/guide/">部署模板</a> ·
  <a href="docs/Upgrade.md">升级指南</a> ·
  <a href="https://github.com/RexLee0929/PosteEmailManager/issues">报告问题</a>
</p>

![监控面板：邮局服务状态与邮箱收发动态](docs/images/overview.png)

**PosteEmailManager（PEM）** 连接你已有的 [Poste.io](https://poste.io/) 服务。你可以在同一个后台切换邮局、创建邮箱、复用过滤规则，也可以从一条 SMTP 记录追到投递队列或隔离区。邮箱用户有独立的 WebMail 入口，支持中文、英文和手机浏览器。

## 你可以用它做什么

| 日常任务 | 在 PEM 中如何完成 |
| --- | --- |
| [给新成员开通邮箱](docs/Mailboxes-and-Sieve.md) | 选择域名，生成含四类字符的 16 位密码，预览并应用默认 Sieve 模板。同一模板可以绑定多个域名。 |
| [维护已有账号](docs/Mailboxes-and-Sieve.md) | 查看用量和登录记录，调整配额、转发、启用状态和应用密码。 |
| [追踪一封没收到的邮件](docs/Monitoring-and-Logs.md) | 按地址、来源 IP、时间或事务编号查找，核对认证账号、信封地址和 SMTP 响应。 |
| [处理积压和误拦](docs/Mail-Controls.md) | 查看队列重试时间，核对隔离邮件的正文、邮件头和附件信息，决定是否释放、重试或移除。 |
| [检查新域名](docs/MailDoctor.md) | 用 MailDoctor 核对 MX、SPF、DKIM、DMARC、TLS 和客户端自动配置，再用测试邮箱验证收发服务。 |
| [保护管理入口](docs/Security.md) | 注册 Passkey，可切换为仅通行密钥登录。服务器端维护 IP 策略；同一 IP 连续两次管理员密码错误会被封禁。 |

## 界面预览

点击图片查看原图。截图来自隔离测试环境，投递日志中含模拟的失败事件。

<table>
  <tr>
    <td width="50%"><strong>邮箱管理</strong><br>按域名、状态和账号类型查找邮箱。<br><a href="docs/images/boxes.png"><img src="docs/images/boxes.png" alt="邮箱管理与筛选"></a></td>
    <td width="50%"><strong>Sieve 模板</strong><br>绑定多个域名，预览变量替换结果。<br><a href="docs/images/rules.png"><img src="docs/images/rules.png" alt="Sieve 模板编辑器"></a></td>
  </tr>
  <tr>
    <td><strong>投递日志</strong><br>区分已提交邮件、仅连接和认证失败。<br><a href="docs/images/smtp.png"><img src="docs/images/smtp.png" alt="按事件类型查看 SMTP 日志"></a></td>
    <td><strong>WebMail</strong><br>在文件夹、邮件列表和正文之间切换。<br><a href="docs/images/webmail.png"><img src="docs/images/webmail.png" alt="WebMail 阅读视图"></a></td>
  </tr>
</table>

<details>
<summary>查看更多：手机收件箱、功能模块与配置生成器</summary>

<p align="center"><img src="docs/images/mobile.png" width="300" alt="手机端收件箱"></p>

![设置与功能模块](docs/images/preferences.png)
![采集器部署配置生成器](docs/images/deploy.png)

</details>

## 快速开始

在 [Releases](https://github.com/RexLee0929/PosteEmailManager/releases/latest) 选择安装方式：

| 环境 | 下载文件 | 下一步 |
| --- | --- | --- |
| 已有 Docker Compose | `-deploy.tar.gz` | [生成配置并启动](docs/Quick-Start.md) |
| 离线 Docker 主机 | `-linux-amd64.tar.gz` 和部署包 | 校验后用 `docker load -i` 导入 |
| Linux 原生安装 | `-native.tar.gz` 或 `fetch-native.sh` | [Python 虚拟环境与 systemd](docs/Native-Install.md) |

### Linux 原生安装

需要 Python 3.11+ 和 `venv`。在新目录下载最新版，脚本会核对发布包的 SHA-256。首次安装依赖需要访问 Python 包源。

```bash
curl -fL --proto '=https' --proto-redir '=https' \
  https://github.com/RexLee0929/PosteEmailManager/releases/latest/download/fetch-native.sh \
  -o fetch-native.sh
bash fetch-native.sh latest pem-release
cd pem-release
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PEM_DATA="$HOME/.local/share/posteemailmanager-test"
.venv/bin/python -B src/app.py setup-token
.venv/bin/python -B src/app.py
```

在本机打开 `http://localhost:8787`。也可用 `bash fetch-native.sh v1.0.0 pem-release` 固定版本，或加 `--git` 按标签浅克隆。远程访问、独立采集器和升级见[原生安装指南](docs/Native-Install.md)。

### Docker Compose

**准备工作：** 一台已运行的 Poste.io 及其管理员账号，一台 Linux `amd64` 主机，Docker Compose、Python 3、Git，以及一个由宿主机 Caddy 提供 HTTPS 的管理域名。部署目标包括 Ubuntu、Debian 和 fnOS；已在 fnOS 虚拟机验证。内网测试可以使用[局域网 DNS 和私有 CA](docs/Deployment.md)。

下面先启动管理后台。示例中管理机和邮局机分开，管理员通过固定出口 IP 访问。请用具备 Docker 和目录管理权限的终端执行。

### 1. 获取部署模板

```bash
git clone --depth 1 --branch main https://github.com/RexLee0929/PosteEmailManager.git
cd PosteEmailManager
```

把 `manager.example.com` 换成管理域名，`203.0.113.25` 换成 **Caddy 实际看到的管理员出口 IP**，数据路径换成邮局机上映射到 Poste.io `/data` 的宿主机目录。

```bash
python3 -B deploy/configure.py --domain manager.example.com \
  --allow 203.0.113.25 --poste-data /home/Poste.io/data --output pem-config
```

生成器根据 [版本定义](src/release.py) 固定 [Docker Hub](https://hub.docker.com/r/rexlee929/posteemailmanager) 镜像标签。`pem-config/pem/` 用于管理机，`pem-config/poste/` 用于邮局机。同机部署加 `--same-host`，下一步改为进入 `pem-config/`。只读取日志可加 `--logs-only`。

### 2. 启动管理后台

```bash
cd pem-config/pem
install -d -o 10001 -g 10001 -m 0700 data
chown root:10001 policy policy/access.json
chmod 0750 policy
chmod 0640 policy/access.json
docker compose config -q && docker compose up -d --no-deps PosteEmailManager
docker exec pem python app.py status
```

把生成的 `Caddyfile` 站点块合入宿主机配置，验证并重载 Caddy。默认管理接口映射到 `127.0.0.1:8007`，签名上报接口映射到 `127.0.0.1:8791`。使用容器化 Caddy、多层代理或自定义网桥时，按[反代指南](docs/Deployment.md)调整回源和可信代理。

### 3. 创建管理员并绑定邮局

```bash
docker exec pem python app.py setup-token
```

1. 在 15 分钟内打开管理域名，使用初始化口令创建 **PEM 管理员**。
2. 点击「添加邮局」，填写 **Poste.io** 的 HTTPS 根地址、管理员账号和密码，验证证书后保存。
3. 打开「邮箱管理」核对已有域名和邮箱。可以先创建测试邮箱，再从 `/webmail/` 登录收发。
4. 需要日志和预览时，按[采集器配对指南](docs/Collector.md)签发证书、绑定站点指纹并启动邮局端。

> **首次部署建议**：先在「管理审计」核对客户端 IP，再注册通行密钥并用另一个窗口验证登录。误封时请使用[服务器恢复命令](docs/Security.md)。

## 组件与数据访问

| 组件 | 运行位置 | 所需访问 |
| --- | --- | --- |
| 管理后台 | 管理机 | 通过 HTTPS 访问所绑定的 Poste.io 管理服务。 |
| [WebMail](docs/WebMail.md) | 与后台共用服务，可关闭 | 通过 IMAP 读取邮件，通过 SMTP 提交邮件。 |
| [PEM Collector](docs/Collector.md) | 可选，通常在邮局机 | 只读访问获准目录，通过签名 HTTPS 或双向 TLS 上报。 |

仅管理邮箱时可以先部署后台。需要登录和投递统计时，给采集器挂载 `log/auth` 与 `log/delivery`。查看隔离区和队列正文还需要额外的目录权限和网页授权。后台也支持本地只读目录与受限 SSH 数据源。

默认主数据库为 SQLite，可选 MySQL 和 Redis。备份时请同时保存数据库、`data/` 和原始 `master.key`，详见[迁移与恢复](docs/Storage-and-Backup.md)。

## 更新与排障

- **升级已有实例**：先[备份](docs/Storage-and-Backup.md)，再按[升级指南](docs/Upgrade.md)更新两端镜像。生产环境推荐固定标签；`latest` 为滚动标签。
- **证书验证失败、403 或采集器离线**：先查[故障排查表](docs/Troubleshooting.md)，再对照[配置参数与优先级](docs/Configuration.md)。
- **看到陌生发件地址**：客户端声明的地址和认证账号是两个字段。结合收件人、事务编号和响应阶段判断是否真的提交，详见[日志判读示例](docs/Monitoring-and-Logs.md)。

## 开发与贡献

[`main`](https://github.com/RexLee0929/PosteEmailManager/tree/main) 用于正式发布，[`dev`](https://github.com/RexLee0929/PosteEmailManager/tree/dev) 用于日常开发。欢迎提交修复、适配不同 Poste.io 版本、改进翻译或补充部署经验。

| 路径 | 内容 |
| --- | --- |
| [src/](src/) | 管理后台、WebMail、采集器和[前端资源](src/static/) |
| [deploy/](deploy/) | 配置生成器、Compose、Caddy、systemd 与配置示例 |
| [docs/](docs/Home.md) | 可离线阅读的使用手册和截图 |

在源码根目录构建本地镜像：

```bash
docker build -t posteemailmanager:local .
docker run --rm --network none posteemailmanager:local python app.py status
```

1. 在 [Issues](https://github.com/RexLee0929/PosteEmailManager/issues) 搜索已有讨论。报告问题时附上组件版本、部署方式、复现步骤、预期和实际结果。
2. 从 `dev` 创建分支，一次集中处理一个问题。使用隔离测试邮局验证；涉及界面时请附桌面或手机截图。
3. 向 `dev` 提交 [Pull Request](https://github.com/RexLee0929/PosteEmailManager/pulls)，说明改动、验证方法及是否需要迁移配置。

## 安全与许可

安全问题请私下联系维护者 [Rex Lee](https://github.com/RexLee0929)：[rexlee@rexleepro.com](mailto:rexlee@rexleepro.com)。公开反馈前，请移除密码、令牌、私钥、会话信息和邮件正文。

Copyright © 2026 Rex Lee · [MIT License](LICENSE)
