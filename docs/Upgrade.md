# 升级或回退 PEM

本文适用于从 1.0.0、1.0.1 或 1.0.2 开发版升级到 PEM 1.0.2。PEM 管理后台、WebMail 和采集器共用镜像分发，组件显示版本分别为 `1.0.2`、`1.0.0`、`1.0.0`。以同一正式发行镜像更新仍在用的组件，并记录实际镜像 ID，采集器显示 `1.0.0` 时也能核对来源。原生部署按 [Linux 原生安装与升级](Native-Install.md) 将新版本准备在独立目录，切换时沿用原服务配置和数据。

## 升级前检查版本和恢复点

在原管理 Compose 目录执行 Bash 命令。下面使用部署指南的服务名 `PosteEmailManager`、`PEM-Collector` 和容器名 `pem`、`collector`。仓库根 Compose 的管理服务名是 `manager`，按实际替换。

```bash
docker exec pem python app.py status
docker exec pem python app.py sites
docker inspect --format '{{.Config.Image}} {{.Image}}' pem
docker compose config --services
```

在采集器主机也记录 `collector` 的镜像标签和 ID。记录站点数据源、间隔、预览和协议详情权限、证书指纹、有效期、最近上报、登录方式与当前访问 IP。保留原镜像及配置，按 [备份与恢复](Storage-and-Backup.md) 制作同一时点的恢复点。沿用原 Compose 目录和项目名，核对数据与策略挂载、数据库、证书和网桥归属；自动命名的旧网桥应继续沿用原定义，避免因复制新模板的 `name: pem` 创建重复网络。

## 按兼容边界处理配置

| 现有部署 | 升级时怎么做 |
| --- | --- |
| 通行密钥与登录策略 | 先保留原入口与备用设备；原「仅通行密钥」设置延续。需要使用四种网页模式时才移除 `PEM_PASSKEY_ONLY` 的服务器覆盖，重建或重启后在「设置 → 安全设置 → 访问策略」改「后台登录方式」。 |
| `access.json` 与 Caddy | 旧三键策略可继续用。1.0.1 支持 `allow_lan` 和 `use_proxy_ip_header`。启用显式头前先让可信代理正确覆盖 `X-PEM-Client-IP`；完成后核对真实地址与诊断。旧版回退须恢复原三键策略和 `X-Forwarded-For` 路由，见 [安全与恢复](Security.md)。 |
| SQLite、MySQL 和 Redis | 保留 `PEM_DATA` 及原外部连接配置。已有 MySQL 时，核对 PEM 账户可创建新增表并为已有表添加列。先完成升级并核对数据库，再独立安排 [MySQL 迁移](Storage-and-Backup.md)。已有 `mysql.pending` 时应先在原版本完成或取消排程。网页连接参数与新迁移标记需要 1.0.1；旧版依赖服务器配置。 |
| 旧模板锁定采集设置 | 先记录有效值。要交给网页时，从管理端移除 `PEM_COLLECTOR_ENABLED`，从采集端移除 `PEM_COLLECTOR_INTERVAL`、`PEM_COLLECTOR_PREVIEW`、`PEM_COLLECTOR_DETAILS`，同时检查 `env_file`、覆盖文件和 TOML。保留监听、URL、站点 ID、证书路径、挂载和明确需要的锁定值。 |

## 从开发版接续迁移

升级前停止正在执行的邮箱迁移，导出失败清单，备份原数据目录中的密钥和 `migration-*.checkpoint`。升级后用原后台账户进入同一邮局，核对任务中的源地址、目标地址和已复制数量。检查点可用时选择「恢复全部未完成邮件」。如果只有 JSON 清单或目标目录已发生变化，请重新做[智能补全](Mailboxes-and-Sieve.md#按文件夹迁移邮箱)。确认新任务会替换原检查点。回退程序后，已写入 Poste.io 的邮件仍在目标邮箱中。

## 分阶段更新管理后台与采集器

1. 在对应 Compose 配置中固定镜像 `rexlee929/posteemailmanager:1.0.2`。在有环境替换的模板中确认 `PEM_IMAGE` 指向该标签。从 [v1.0.2 发行页](https://github.com/RexLee0929/PosteEmailManager/releases/tag/v1.0.2) 下载并校验镜像归档，在各运行主机执行 `docker load -i PosteEmailManager-1.0.2-linux-amd64.tar.gz`。确认 `docker image inspect rexlee929/posteemailmanager:1.0.2` 成功后再进入停机窗口。
2. 暂停采集上报、确认备份完成，从原管理目录更新后台。重建后应能登录，且 `status` 中数据库、站点数和模块状态符合预期。若出现初始化页或错误的数据库类型，先停服并核对实际挂载或连接。

```bash
docker compose config -q &&
  docker compose up -d --no-deps --force-recreate PosteEmailManager
docker exec pem python app.py status
```

3. 若采集开关已交给网页，进入「设置 → 功能模块」，保存采集器为启用，核对上报接口和站点配对。随后在各邮局机更新采集器。多站点先做一台，确认成功再继续。

```bash
docker compose config -q &&
  docker compose up -d --no-deps --force-recreate PEM-Collector
docker compose logs --tail 20 PEM-Collector
```

4. 打开「配置数据源与证书配对 → 主动推送 · 上报设置」，按此前记录恢复间隔和授权。例如原来用 10 秒且开启预览、详情的实例，应显式保存这三个值，默认预览关闭。等下一次上报再核对。字段仍锁定时检查采集器环境与 TOML，并确认重建了预期服务。
5. 在「监控面板」检查组件版本、最近上报和同步状态。Collector 若显示「随附版本」，需等站点的真实上报，再核对采集器主机的镜像 ID。分别用原管理员和测试员（如配置）登录，检查站点和角色；用测试邮箱收发，检查日志、管理审计和当前邮局的「立即同步」。页面脚本像旧版时，核对反代是否缓存静态资源，再强制刷新浏览器。

## 回退程序与数据

PEM 1.0.1 会新增 `pem_users`，并为 `pem_logins` 和 `pem_passkeys` 加入账户归属字段。1.0.0 未实现多账户归属与权限隔离，不能将 1.0.1 的多账户库直接交给旧程序。旧程序只识别原先的通行密钥开关，不能完整执行新版登录方式，也不支持网页连接凭据和新版待迁移标记。

1. 若升级后出现登录、站点归属或数据库异常，先暂停采集器和所有后台写入，保存故障日志及新版数据。核对升级后新增的账户、模板、配置与远端邮件操作，确定要保留或重新应用的写入。
2. 在隔离环境恢复旧镜像或旧程序、旧 Compose/TOML、原 Caddy 和策略，以及升级前同一时点的 `PEM_DATA`、`master.key` 与外部数据库备份。使用原镜像和恢复点启动后台，检查数据库、管理员、站点、真实客户端 IP，确认后再恢复采集器和访问流量。若仍无法登录，保留恢复副本，按 [登录排查](Troubleshooting.md) 检查来源和认证配置。
3. 分别核对 Poste.io 中已经执行的邮箱、Sieve 或邮件操作；回退 PEM 的数据库不会回退邮局写入。如果仅需将主库从 MySQL 恢复到 SQLite，按 [数据库切换恢复](Storage-and-Backup.md) 操作，先处理 MySQL 中的新增写入。

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
