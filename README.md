<p align="center"><img src="src/static/logo.svg" width="72" height="72" alt="PosteEmailManager 飞燕图标"></p>
<h1 align="center">PosteEmailManager</h1>
<p align="center">在 Linux 上通过浏览器管理多台 Poste.io 邮局，开通邮箱、应用 Sieve 过滤规则并追踪邮件投递。</p>
<p align="center">
  <a href="#安装">安装</a> · <a href="#接入第一台邮局">接入第一台邮局</a> · <a href="#给邮箱应用过滤规则">过滤规则</a> · <a href="#迁移邮箱与补全缺失邮件">邮箱迁移</a> · <a href="#常见问题">常见问题</a>
</p>
<p align="center">
  <a href="https://github.com/RexLee0929/PosteEmailManager/releases/latest"><strong>下载最新版</strong></a> · <a href="https://hub.docker.com/r/rexlee929/posteemailmanager/tags">Docker Hub</a> · <a href="CHANGELOG.md">更新日志</a> · <a href="https://github.com/RexLee0929/PosteEmailManager/issues">反馈问题</a>
</p>

![邮箱管理页面按域名和状态筛选邮箱，选中两个邮箱后可隐藏、重置密码或设置 Sieve 规则](docs/images/boxes.png)

图中为隔离环境下的 PEM 管理后台，邮箱和域名使用模拟数据。

## 安装

准备一台可访问 [Poste.io](https://poste.io/) 的 Linux 主机，以及一组有权管理该邮局的凭据。PEM 通过 HTTPS 连接现有邮局。仅管理邮箱和规则时，先运行 PEM 即可。

| 使用场景 | 获取方式 | 从哪里开始 |
| --- | --- | --- |
| Ubuntu、Debian 或 fnOS，已安装 Docker，主机为 x86-64 | 下载发行页的 `linux/amd64` 镜像归档和 `SHA256SUMS` | 按下方命令在本机启动 |
| 有管理域名，需要 HTTPS 和反向代理 | 取同一发行版的部署模板包 `-deploy.tar.gz` 或源码中的 `deploy/` 和 `src/release.py` | [Docker Compose 部署](docs/Quick-Start.md) · [反向代理](docs/Deployment.md) |
| Docker 主机离线 | 导入对应版本的 `-linux-amd64.tar.gz` 或自行用 `docker save` 导出的镜像，另备部署配置 | [镜像导入与校验](docs/Quick-Start.md) |
| Linux 原生运行 | 选择附带的 `-native.tar.gz`、`fetch-native.sh` 或对应标签的源码，需要 Python 3.11+、venv 和依赖包 | [原生安装与 systemd](docs/Native-Install.md) |

各版提供的文件以[发行页](https://github.com/RexLee0929/PosteEmailManager/releases)为准。也可以从源码根目录执行 `docker build -t posteemailmanager:local .`，将下方 `docker run` 的镜像名改为 `posteemailmanager:local`。[部署模板说明](deploy/guide/README.md) · [MIT 许可证](LICENSE)

### 先在本机启动

从 [v1.0.2 发行页](https://github.com/RexLee0929/PosteEmailManager/releases/tag/v1.0.2) 下载 `PosteEmailManager-1.0.2-linux-amd64.tar.gz` 和 `SHA256SUMS`，在下载目录执行 `sha256sum --check --ignore-missing SHA256SUMS`，确认镜像文件显示 `OK`。以下 Bash 命令适用于新的 Linux Docker 实例。使用主机网络，PEM 只监听主机回环地址 `127.0.0.1:8787`。确认端口、容器名和卷名可用。首次启动会在 `pem-data` 卷中建立数据库和密钥。

```bash
docker load -i PosteEmailManager-1.0.2-linux-amd64.tar.gz
docker run -d --name pem --restart unless-stopped --network host \
  -e PEM_BIND=127.0.0.1 -e PEM_ORIGIN=http://localhost:8787 \
  -v pem-data:/var/lib/posteemailmanager \
  rexlee929/posteemailmanager:1.0.2
docker exec pem python app.py status
curl -fsS http://localhost:8787/release.js
```

`status` 会列出数据库和管理员状态，`release.js` 会列出三个组件的版本。若容器仍在启动，稍候再查询。若容器反复退出，先看 `docker logs --tail 80 pem`。

在服务器本机打开 `http://localhost:8787`。如果浏览器在另一台电脑上，先在那台电脑执行下方命令，替换 SSH 用户和主机名，保持终端连接，再打开同一地址。

```bash
ssh -N -L 8787:127.0.0.1:8787 user@server.example.org
```

此入口适合单人试用，隧道连接会共用回环地址。多人使用前按[部署与网络](docs/Deployment.md)设置 HTTPS 域名、`PEM_ORIGIN` 和可信代理，在正式域名下注册通行密钥。

## 接入第一台邮局

1. 在服务器执行 `docker exec pem python app.py setup-token`。将口令填入「创建 PEM 管理员」，在 15 分钟内设置后台登录邮箱和独立密码。初始化只在 PEM 建立账户。
2. 点击「添加邮局」。填写可公开的别名和 HTTPS 根地址，例如 `https://mail.example.org`。换成自己的地址后点「测试 API 连接」，确认主机名和证书通过校验。
3. 填写该站点的 Poste.io 管理员邮箱和密码，点「添加并切换」。进入「监控面板」，在「接入域名」中核对一个已启用的域名。若列表尚空，点「立即同步」并查看「同步日志」。
4. 点该域名右侧的「查看邮箱」，搜索一个已知邮箱的前缀，例如 `support`。确认邮箱地址、启用状态与 Poste.io 一致。到这里已完成首次读取。

需要实际开通账号时，在「邮箱管理」点「新建邮箱」。选测试域名，输入未使用的前缀 `demo`，密码留空会生成含大小写字母、数字和特殊符号的 16 位密码。检查默认模板，取消全部规则后点「仅创建邮箱」。**这一步会写入 Poste.io**。立即妥善保存密码，随后搜索完整地址核对结果。

## 给邮箱应用过滤规则

例如要把主题含 `[Order]` 的新邮件移到 `Orders` 文件夹，先在测试邮箱创建该文件夹，再到「Sieve 模板」新建「订单通知归档」，绑定测试域名，填入以下脚本并保存。

```sieve
require ["fileinto"];
if header :contains "Subject" "[Order]" {
    fileinto "Orders";
}
```

保存模板后，可以在新建邮箱时选用它。处理已有邮箱时，**先保存每个目标邮箱的原脚本，覆盖会替换整份规则**。在「邮箱管理」选中测试邮箱，点「Sieve 规则」并勾选模板。核对只读预览，确认替换后点「覆盖 Sieve 规则」。按邮箱检查执行结果，再用主题为 `[Order] 1001` 的测试邮件验证归档。

<details>
<summary>查看两个邮箱共用模板的预览</summary>

![同时选择两个模拟邮箱后预览订单归档脚本，尚未确认覆盖](docs/images/batch-sieve.png)

「全选」只选当前页，已选数量包括其他页。勾选多个模板时按模板库顺序合并，变量在应用时按邮箱替换。取消全部模板可继续手写脚本。详见[邮箱与 Sieve](docs/Mailboxes-and-Sieve.md)。

</details>

## 迁移邮箱与补全缺失邮件

管理员在「设置 → 功能模块」启用 WebMail 并配置 IMAP 后，从「邮箱管理 → 邮箱迁移」选择网易 163 或当前 Poste.io 邮箱作为来源。目标是当前邮局的另一个收信邮箱。迁移期间暂停其他投递，保留源邮件，待核对完成再切换收信地址。

| 目标邮箱情况 | 建议操作 |
| --- | --- |
| 所有目录都为空 | 选「全新迁移」，先查询源邮箱并验证目标登录，再开始迁移。 |
| 上次任务中断，有检查点 | 打开原任务，填写凭据，点「恢复全部未完成邮件」。 |
| 已有部分邮件，需要补齐 | 选「智能补全 → 预览补全」，核对已有、待补全、冲突和无法核实的数量，再确认写入。 |

例如，源邮箱有 10 封，目标已有其中 5 封。预览应显示已存在 5 封、待补全 5 封。完成后再预览一次，待补全应为 0。若有失败，先看[逐封诊断与兼容重试](docs/Mailboxes-and-Sieve.md#诊断和恢复失败邮件)。

## 查询投递与处理误拦

| 要解决的问题 | 先看哪里 | 下一步 |
| --- | --- | --- |
| 一封信有没有提交成功 | 「邮局日志」按时间和地址查找 | 用事务编号关联认证账号、收件人和 SMTP 响应，参见[日志判读](docs/Monitoring-and-Logs.md) |
| 邮件还在队列或被隔离 | 「邮件管控」检查目标和原因 | 先核对邮件再释放或重试，参见[隔离区、队列与信誉记录](docs/Mail-Controls.md) |
| 新域名收不到邮件 | MailDoctor 检查 MX 和邮件服务 | 按[域名诊断](docs/MailDoctor.md)复查解析、证书和客户端设置 |
| 用户要在浏览器中收发邮件 | [WebMail](docs/WebMail.md) 使用邮箱凭据 | 核对 IMAP、SMTP 主机和 TLS，按需开放 `/webmail/` |

管理 API、投递日志和邮件正文需要不同的权限。要查看邮箱活动，可在邮局机部署[只读采集器](docs/Collector.md)并挂载日志目录。队列和隔离区正文预览还需相应目录和单独授权。

## 保护入口与备份数据

- 在「设置 → 安全设置 → 访问策略」核对当前访问 IP。连续两次后台密码错误会封禁该 IP。白名单、黑名单和可信代理在服务器的 `access.json` 维护。切换为「仅通行密钥」前，先让所有需要登录的账户绑定并试用密钥，参见[登录与恢复](docs/Security.md)。
- 默认使用 SQLite。后台连接信息、Sieve 模板和审计记录由 PEM 保存。备份前停写，成套保存 `/var/lib/posteemailmanager`、原 `master.key`、外部策略、证书和部署配置。使用 MySQL 时另做一致性数据库备份。邮件和邮局原始配置由 Poste.io 单独备份。
- 使用明确的版本标签核对升级目标。升级前记录当前镜像摘要并备份，按[升级与回退](docs/Upgrade.md)重建容器。删除容器后，命名卷 `pem-data` 仍保留。恢复时先在隔离环境核对管理员、站点和模板，详见[存储与备份](docs/Storage-and-Backup.md)。

## 常见问题

| 现象 | 处理办法 |
| --- | --- |
| 初始化口令过期 | 在同一个容器重新执行 `python app.py setup-token`，使用新口令。已有管理员时直接登录。 |
| 提示 Poste.io TLS 验证失败 | 检查容器内解析、证书有效期和主机名。内网可让证书域名解析到私网地址，配置私有 CA 或核实证书指纹，再测试 API。 |
| 当前访问 IP 显示 Docker 网关 | 打开「转发诊断」，核对策略文件、直连对端和收到的请求头。按[代理配置](docs/Deployment.md)匹配实际 Caddy 来源，再换客户端检查。 |
| 管理员被自动封禁 | 在服务器执行 `docker exec pem python app.py blocked`，核实后执行 `docker exec pem python app.py unblock 203.0.113.25`，将示例 IP 换成实际地址。 |
| 邮箱创建成功但过滤失败 | 搜索确认邮箱已存在，打开邮箱详情修正规则，单独保存并复核投递。 |

[在线 Wiki](https://github.com/RexLee0929/PosteEmailManager/wiki) · [离线手册](docs/Home.md) · [配置参考](docs/Configuration.md) · [故障排查](docs/Troubleshooting.md)

## 反馈问题

安全问题请私下联系维护者 [Rex Lee](mailto:rexlee@rexleepro.com)。其他问题请在 [GitHub Issues](https://github.com/RexLee0929/PosteEmailManager/issues) 提交，并附上以下信息。

- **运行环境** · PEM、WebMail、Collector 和 Poste.io 的版本，系统、架构、部署方式与代理层次。
- **复现步骤** · 使用的入口、操作顺序、预期结果和实际结果，必要时注明时间与时区。
- **相关材料** · 最小示例、脱敏截图或日志片段，隐去真实地址、密码、令牌、私钥、会话标识和邮件内容。

---

<p align="center">
  <a href="https://github.com/RexLee0929/PosteEmailManager/releases/latest">下载最新版</a> · <a href="https://github.com/RexLee0929/PosteEmailManager/releases">历史版本</a> · <a href="CHANGELOG.md">更新日志</a>
</p>
