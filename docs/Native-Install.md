[手册首页](Home.md) › Linux 原生安装

# 在 Linux 上直接运行 PosteEmailManager

适合希望用 Python 虚拟环境和 systemd 管理服务的用户。需要 Python **3.11 或更高版本**、`venv`、`pip`、Bash、curl、GNU tar 和 coreutils。以下示例适用于 Debian 12、Ubuntu 24.04 等环境。已在 fnOS 的 Python 3.11 环境验证。Ubuntu 22.04 的默认 Python 较旧，先准备带 `venv` 的兼容解释器。

[发布列表](https://github.com/RexLee0929/PosteEmailManager/releases) · [Docker 方案](Quick-Start.md) · [网络配置](Deployment.md) · [备份](Storage-and-Backup.md)

## 1. 获取程序

在自己的工作目录下载，以下方式任选一种。原生包包含 Python 源码、网页资源、依赖清单、服务模板和手册。首次安装依赖需要访问 Python 包源。下面的 `pem-release/` 是新的下载目录，运行数据另行存放。

### A. 自动下载最新正式版（推荐）

```bash
curl -fL --proto '=https' --proto-redir '=https' \
  https://github.com/RexLee0929/PosteEmailManager/releases/latest/download/fetch-native.sh \
  -o fetch-native.sh
bash fetch-native.sh latest pem-release
```

下载器先解析最新正式版标签，再从同一个标签下载 `-native.tar.gz` 和 `SHA256SUMS`。校验通过后才会解压并放入新目录。已有目录会被拒绝。下载器只获取程序；依赖安装、启动服务和切换版本分别执行。

### B. 固定版本或 Git 浅克隆

已经取得脚本时，执行下列命令之一。固定标签适合多台主机统一部署。`--git` 需要 Git，保留 `.git`，便于核对提交。

```bash
bash fetch-native.sh v1.0.0 pem-release
```

```bash
bash fetch-native.sh --git v1.0.0 pem-release
```

也可以直接通过 Git 获取标签：

```bash
git clone --depth 1 --single-branch --branch v1.0.0 \
  https://github.com/RexLee0929/PosteEmailManager.git pem-release
git -C pem-release describe --tags --exact-match
```

### C. 手动下载或离线传输

从同一个 Release 下载 `PosteEmailManager-<版本>-native.tar.gz` 和 `SHA256SUMS`，放进独立的下载目录。下面以首个正式版为例：

```bash
sha256sum -c --ignore-missing SHA256SUMS && \
  mkdir pem-release && \
  tar -xzf PosteEmailManager-1.0.0-native.tar.gz -C pem-release --strip-components=1
```

确认校验输出明确列出原生包且为 `OK`。完全离线安装时，可在系统、CPU 架构和 Python 版本一致的联网主机上运行 `python3 -m pip wheel -r pem-release/requirements.txt -w wheels`，连同 `wheels/` 一起传输，下一步安装依赖时加 `--no-index --find-links /实际路径/wheels`。

## 2. 先在本机试运行

在普通用户终端执行。`PEM_DATA` 指向独立测试目录；保留该目录即可继续本次初始化。

```bash
cd pem-release
python3 -c 'import sys; assert sys.version_info >= (3, 11), sys.version'
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
export PEM_DATA="$HOME/.local/share/posteemailmanager-test"
.venv/bin/python -B src/app.py status
.venv/bin/python -B src/app.py setup-token
.venv/bin/python -B src/app.py
```

打开 `http://localhost:8787`，用 15 分钟内有效的初始化口令创建 PEM 管理员。远程服务器可通过本地终端的 `ssh -L 8787:127.0.0.1:8787 用户@服务器` 转发后访问。按 `Ctrl+C` 停止试运行。转入正式部署请新开终端，避免继承测试环境变量。

## 3. 作为 systemd 服务运行

以下为**新安装**。运行目录采用服务模板约定的 `/opt/PosteEmailManager`，与下载目录和持久数据分开。在 `pem-release/` 根目录，使用具备系统管理权限的终端执行。已有实例请阅读文末升级步骤。

```bash
set -e
id posteemailmanager >/dev/null 2>&1 || useradd --system --user-group --home-dir /var/lib/posteemailmanager --shell /usr/sbin/nologin posteemailmanager
mkdir /opt/PosteEmailManager
install -d -m 0700 -o posteemailmanager -g posteemailmanager /var/lib/posteemailmanager
cp -R src/*.py src/static requirements.txt LICENSE /opt/PosteEmailManager/
python3 -m venv /opt/PosteEmailManager/venv
/opt/PosteEmailManager/venv/bin/python -m pip install -r /opt/PosteEmailManager/requirements.txt
/opt/PosteEmailManager/venv/bin/python -m pip check
install -o root -g posteemailmanager -m 0640 deploy/settings.example.toml /opt/PosteEmailManager/settings.toml
install -m 0644 deploy/posteemailmanager.service /etc/systemd/system/posteemailmanager.service
```

编辑 `/opt/PosteEmailManager/settings.toml`：将 `PEM_ORIGIN` 改成真实管理域名，保留回环监听 `127.0.0.1:8787` 与持久目录 `/var/lib/posteemailmanager`。首次启动前在 `/var/lib/posteemailmanager/access.json` 写入以下策略，替换管理员实际出口地址。仅信任本机 Caddy，文件应让服务用户可读。

```json
{
  "trusted_proxies": ["127.0.0.1/32", "::1/128"],
  "allow": ["203.0.113.25/32"],
  "deny": []
}
```

将 `deploy/Caddyfile` 的站点配置合并到 Caddy，替换域名后验证并重载。服务启动和初始化：

```bash
chown root:posteemailmanager /var/lib/posteemailmanager/access.json
chmod 0640 /var/lib/posteemailmanager/access.json
systemctl daemon-reload
systemctl enable --now posteemailmanager
systemctl is-active posteemailmanager
cd /opt/PosteEmailManager
runuser -u posteemailmanager -- ./venv/bin/python -B app.py status
runuser -u posteemailmanager -- ./venv/bin/python -B app.py setup-token
```

通过 HTTPS 创建管理员，绑定 Poste.io。遇到问题先看 `journalctl -u posteemailmanager -n 50 --no-pager` 和 [访问策略](Security.md)。

## 4. 可选：原生采集器

在邮局机上用同一标签下载程序。按上面的运行目录方式将 `src/` 内的文件、依赖清单和许可安装到 `/opt/pem-collector/`，建立独立的 `venv/`。服务账户和同名组使用 `pem-collector`。配置文件模板为 `deploy/collector.example.toml`，目标为 `/etc/pem-collector/collector.toml`，服务单元为 `deploy/pem-collector.service`。

在后台「设置 → 功能模块 → 采集器」使用部署向导的 systemd 部分，核对传输方式、站点 ID、上报地址、证书、数据目录和只读权限。签名 HTTPS 需在管理端启用 `PEM_COLLECTOR_HTTPS_*` 监听，并将专用路径转给该监听。按 [配对流程](Collector.md) 绑定客户端指纹，再用 `--once` 验证并启动服务。

```bash
cd /opt/pem-collector
runuser -u pem-collector -- ./venv/bin/python -B pem_collector.py --config /etc/pem-collector/collector.toml --fingerprint
```

```bash
runuser -u pem-collector -- ./venv/bin/python -B pem_collector.py --config /etc/pem-collector/collector.toml --once
```

## 5. 更新和回退

用 `bash fetch-native.sh latest pem-next` 将新版本下载到另一个目录，并对照 [升级指南](Upgrade.md) 检查配置和版本。先备份数据、主密钥、配置和外部数据库，再停服务。将旧程序目录整体保留为回退副本，在原安装路径重新建立程序文件与虚拟环境，恢复原配置并沿用原数据目录。重启后核对 `status`、站点和采集器。虚拟环境脚本可能含绝对路径，请在最终安装路径创建虚拟环境。
