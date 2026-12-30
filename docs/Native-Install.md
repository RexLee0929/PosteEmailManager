# 在 Linux 上用 Python 和 systemd 运行 PEM

适用于 Python 3.11 或更高版本的 Linux 主机。需要 `venv`、`pip`、Bash 和可用的包源；使用下载器时还需要 curl、GNU tar 和 coreutils。后台与采集器可以各自运行在独立服务账户下。使用容器请看 [Docker 快速开始](Quick-Start.md)。

## 1. 下载并核对所选版本

打开 [GitHub 发布列表](https://github.com/RexLee0929/PosteEmailManager/releases)，按实际附件选择以下一种方式。目标目录 `pem-release` 需尚未创建。

**标签源码** · 将对应的 Source code（tar.gz）解压，把含 `src/` 的顶层文件夹改名为 `pem-release`。也可以执行下面的命令，随后直接检查目录内容。

```bash
read -r -p '已发布的完整标签（含 v）: ' TAG
git clone --depth 1 --branch "$TAG" https://github.com/RexLee0929/PosteEmailManager.git pem-release
```

**发布附件** · 对于同时提供下载脚本、原生包和 `SHA256SUMS` 的版本，下载 `fetch-native.sh`，输入该发布标签并解压到新目录。最新正式版也有这些附件时，可用 `latest`。

```bash
read -r -p '发布标签（含 v，或 latest）: ' TAG
bash fetch-native.sh "$TAG" pem-release
```

下载器从同一标签获取 `SHA256SUMS` 和原生包，校验后才写入目标目录。需要 Git 源码时用 `bash fetch-native.sh --git "$TAG" pem-release`，它按标签浅克隆并保留 `.git`，会跳过附件校验流程。

也可从同一发布页手动下载 `PosteEmailManager-<版本>-native.tar.gz` 与 `SHA256SUMS`，放到独立下载目录。此时 `TAG` 填具体所选标签，以下命令在该目录执行。

```bash
PACKAGE="PosteEmailManager-${TAG#v}-native.tar.gz"
awk -v file="$PACKAGE" '$2 == file' SHA256SUMS | sha256sum -c - &&
  mkdir pem-release &&
  tar -xzf "$PACKAGE" -C pem-release --strip-components=1
```

成功后检查 `pem-release/src/app.py`、`pem-release/src/static/index.html` 和 `pem-release/requirements.txt`。校验失败时重新取得同一发布页的附件；目标已存在时另选目录，保留旧环境。离线安装需另备依赖，可在系统、架构和 Python 版本一致的联网机运行 `python3 -m pip wheel -r pem-release/requirements.txt -w wheels`，传输依赖目录后为安装命令加 `--no-index --find-links /实际路径/wheels`。

## 2. 可选 · 在回环地址试运行

在普通用户终端执行，使用独立测试目录。选用其他 `PEM_DATA` 前，先确认其中没有正式数据。

```bash
cd pem-release
python3 -c 'import sys; assert sys.version_info >= (3, 11), sys.version'
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
export PEM_DATA="$HOME/.local/share/posteemailmanager-test"
export PEM_BIND=127.0.0.1 PEM_PORT=8787 PEM_ORIGIN=http://localhost:8787
.venv/bin/python -B src/app.py status
.venv/bin/python -B src/app.py setup-token
.venv/bin/python -B src/app.py
```

访问 `http://localhost:8787`，用 15 分钟内有效的口令创建测试管理员。远程试运行可在客户端执行 `ssh -L 8787:127.0.0.1:8787 用户@服务器` 后访问相同地址。若 `pip check` 失败，补齐依赖后再启动；端口占用时先停止冲突的测试服务，或同时更改监听端口、访问地址和 SSH 转发。按 `Ctrl+C` 停止。下一节使用新终端，避免继承测试环境变量。

## 3. 安装管理后台并提供 HTTPS

使用具备系统管理权限的终端，在解压目录根部执行。示例使用 systemd 模板的路径，程序在 `/opt/PosteEmailManager`，持久数据在 `/var/lib/posteemailmanager`。已安装时走本页的 [更新与回退](#5-更新与回退)。

```bash
set -e
id posteemailmanager >/dev/null 2>&1 || useradd --system --user-group \
  --home-dir /var/lib/posteemailmanager --shell /usr/sbin/nologin posteemailmanager
mkdir -m 0755 /opt/PosteEmailManager
install -d -m 0700 -o posteemailmanager -g posteemailmanager /var/lib/posteemailmanager
cp -R src/*.py src/static requirements.txt LICENSE /opt/PosteEmailManager/
python3 -m venv /opt/PosteEmailManager/venv
/opt/PosteEmailManager/venv/bin/python -m pip install -r /opt/PosteEmailManager/requirements.txt
/opt/PosteEmailManager/venv/bin/python -m pip check
install -o root -g posteemailmanager -m 0640 deploy/settings.example.toml /opt/PosteEmailManager/settings.toml
install -m 0644 deploy/posteemailmanager.service /etc/systemd/system/posteemailmanager.service
```

1. 编辑 `/opt/PosteEmailManager/settings.toml`，把 `PEM_ORIGIN` 改为实际 HTTPS 管理地址，保留回环监听 `127.0.0.1:8787` 和持久目录。环境变量优先于 TOML；显式 `PEM_CONFIG` 指向其他文件时以该路径为准。
2. 在 `/var/lib/posteemailmanager/access.json` 写入下列策略，用管理员真实出口替换示例 IP。宿主机 Caddy 直连回环时使用以下可信代理；多层代理先看 [真实客户端 IP](Deployment.md#让-pem-记录真实客户端-ip)。

```json
{
  "trusted_proxies": ["127.0.0.1/32", "::1/128"],
  "allow": ["203.0.113.25/32"],
  "deny": []
}
```

```bash
chown root:posteemailmanager /var/lib/posteemailmanager/access.json
chmod 0640 /var/lib/posteemailmanager/access.json
systemctl daemon-reload
systemctl enable --now posteemailmanager
systemctl is-active posteemailmanager
cd /opt/PosteEmailManager
runuser -u posteemailmanager -- ./venv/bin/python -B app.py status
```

备份现有 Caddy 配置，将解压目录 `deploy/Caddyfile` 的站点配置合入，替换域名并保持上游端口与 `PEM_PORT` 一致。

```bash
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
  systemctl reload caddy
cd /opt/PosteEmailManager
runuser -u posteemailmanager -- ./venv/bin/python -B app.py setup-token
```

浏览器访问 HTTPS 管理地址，按 [创建管理员并验证邮局连接](Quick-Start.md#3-创建管理员并验证邮局连接) 完成网页操作，核对邮箱列表和管理审计来源。`systemctl is-active` 应显示 `active`。启动失败先查 `journalctl -u posteemailmanager -n 50 --no-pager`，核对程序路径、配置和服务用户的目录权限。网页 403 或 503 时从服务器修正策略，再用第二个浏览器窗口复验；Caddy 重载后站点异常时恢复原代理配置。

## 4. 可选 · 在邮局机安装原生采集器

取同一发布标签。在邮局机解压目录中，以系统管理员执行。已有配置时保留原文件和证书，按升级步骤处理。

```bash
set -e
id pem-collector >/dev/null 2>&1 || useradd --system --user-group \
  --home-dir /nonexistent --shell /usr/sbin/nologin pem-collector
mkdir -m 0755 /opt/pem-collector
cp -R src/*.py src/static requirements.txt LICENSE /opt/pem-collector/
python3 -m venv /opt/pem-collector/venv
/opt/pem-collector/venv/bin/python -m pip install -r /opt/pem-collector/requirements.txt
/opt/pem-collector/venv/bin/python -m pip check
install -d -o root -g pem-collector -m 0750 /etc/pem-collector
install -o root -g pem-collector -m 0640 deploy/collector.example.toml /etc/pem-collector/collector.toml
install -m 0644 deploy/pem-collector.service /etc/systemd/system/pem-collector.service
```

1. 在管理端选择 [签名 HTTPS 或 mTLS](Deployment.md#选择部署方式)，配好监听后重启 PEM。签名 HTTPS 在后台启用 `PEM_COLLECTOR_HTTPS_HOST`、回环监听和独立上报端口，再将 Caddy 的 `/pem-collector/v1/*` 转到上报监听，网页上游仍为 `8787`。mTLS 则配置 `PEM_COLLECTOR_BIND`、`PEM_COLLECTOR_PORT`、`PEM_COLLECTOR_CA`、`PEM_COLLECTOR_CERT` 和 `PEM_COLLECTOR_KEY`，证书路径填写 PEM 服务用户可读的绝对路径。同机原生部署可监听回环，异机只在专网监听并限制来源。
2. 按 [签发和配对](Collector.md#2-签发证书并按角色分发) 取得站点文件。放入 `/etc/pem-collector/`，`client.pem`、`client.key` 和启用 mTLS 时的 `ca.pem` 使用 `root:pem-collector` 与 `0640`。编辑 `collector.toml`，核对 `PEM_COLLECTOR_TRANSPORT`、`PEM_COLLECTOR_URL`、站点 ID 和证书路径；签名 HTTPS 使用私有 CA 时另设 `PEM_COLLECTOR_HTTPS_CA`。
3. 让 `PEM_POSTE_DATA` 指向真实 Poste.io 数据的受限只读路径。采集器服务使用 `ProtectHome=true`；数据位于 `/home` 时，将所需子目录只读绑定到 `/srv/poste/data` 等服务可见路径，持久化挂载并确保服务启动前已挂载。用 `findmnt -T /srv/poste/data/log/auth` 检查实际挂载，按 [采集范围与权限](Collector.md#3-准备只读数据目录) 授予 `pem-collector` 遍历及读取权限。

```bash
cd /opt/pem-collector
runuser -u pem-collector -- ./venv/bin/python -B pem_collector.py \
  --config /etc/pem-collector/collector.toml --fingerprint
```

在当前邮局绑定一致的指纹，再执行一次同步。成功后启动服务。

```bash
cd /opt/pem-collector
runuser -u pem-collector -- ./venv/bin/python -B pem_collector.py \
  --config /etc/pem-collector/collector.toml --once &&
  systemctl daemon-reload && systemctl enable --now pem-collector
systemctl is-active pem-collector
journalctl -u pem-collector -n 30 --no-pager
```

网页应显示该站点在线且最近上报时间更新。`--once` 失败时先核对传输、指纹和数据权限；命令成功而服务失败时，重点检查 systemd 中的配置路径、服务账户、挂载时序和 `ProtectHome`。修复后复跑 `--once`，再检查服务日志。

## 5. 更新与回退

1. 下载到新目录，记录当前版本、服务单元、配置来源、各站点 ID 和证书指纹。按 [备份](Storage-and-Backup.md) 准备恢复点。维护窗口中先暂停采集器，再停后台，保留旧程序、配置、主密钥和对应时点的数据库、数据目录及证书。
2. 在原安装路径部署新文件，并在该最终路径重建虚拟环境。复制旧配置，保留同一数据目录、服务账户和连接地址。若把模块或上报策略交给网页管理，按 [升级指南](Upgrade.md) 清理原环境变量、systemd 覆盖项与 TOML 中的显式锁定；保留监听、站点、证书和挂载设置。
3. 先启动后台，用 `systemctl is-active`、`app.py status` 和网页邮箱列表确认连到原实例。再逐站运行 `--once` 并启动采集器，检查最近上报和测试收发。组件版本按各自显示核对，三者可以不同。
4. 验证失败时暂停写入，停新版服务。将旧程序和虚拟环境恢复到原路径，配套恢复旧策略、配置、主密钥及同一恢复点的数据和数据库。先复验后台再恢复采集器；切换后已写入的数据和在 Poste.io 已执行的操作需单独核对。

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
