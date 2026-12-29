[手册首页](Home.md) › 升级与回退

# 从开发版或旧部署升级

原生服务请按 [Linux 原生安装与升级](Native-Install.md) 下载到新目录并保留旧环境。下文以 Docker Compose 为例。

后台、WebMail 和采集器共用同一镜像。发布版本由 `src/release.py` 的 `VERSION` 定义，`IMAGE` 根据该值生成。生产部署建议使用固定标签并记录镜像 ID。`latest` 会随发布移动。

## 1. 升级前记录现状

```bash
docker exec pem python app.py status
docker exec pem python app.py sites
docker inspect --format '{{.Config.Image}} {{.Image}}' pem
```

在邮局机同样记录 `collector` 的镜像 ID。保存数据源、预览与详情授权、上报间隔、证书指纹、有效期和上次同步时间。按 [备份流程](Storage-and-Backup.md) 制作恢复点。使用原 Compose 目录与项目名，核对 `data`、`policy`、站点证书、数据库及原网络。若原网络由 Compose 自动命名，避免因为新模板的 `name: pem` 误建重复网段。

## 2. 将设置交给网页管理

将两端 `image` 更新到同一个正式标签。已部署实例可直接在原 Compose 上删除以下键，也要检查 `env_file`、覆盖文件和 TOML。删除后需要重建对应容器。

| 从哪里移除 | 移除的键 | 到哪里设置 |
| --- | --- | --- |
| 管理服务 | `PEM_COLLECTOR_ENABLED` | 设置 → 功能模块 → 采集器，启用后保存 |
| 采集器 | `PEM_COLLECTOR_INTERVAL` | 当前邮局 → 数据源 → 主动推送 → 上报设置 |
| 采集器 | `PEM_COLLECTOR_PREVIEW` | 同上，勾选隔离区与队列邮件预览，确认内容访问授权 |
| 采集器 | `PEM_COLLECTOR_DETAILS` | 同上，勾选协议详情 |

原先使用 **10 秒、预览开启、协议详情开启** 的实例，升级后按这三个值保存。预览默认关闭。`PEM_COLLECTOR_HTTPS_HOST`、监听端口、URL、站点 ID、证书路径和只读挂载负责建立连接，继续在部署端配置。

## 3. 分阶段更新

在线安装先在各自目录对对应服务执行 `docker compose pull 服务名`；离线安装在两台机器导入同一镜像归档。先更新管理机：

```bash
docker compose config -q && docker compose up -d --no-deps --force-recreate PosteEmailManager
docker exec pem python app.py status
```

登录管理后台，启用采集器模块，核对当前站点、配对指纹和监听状态。若旧客户端仍报告服务器锁定项，先重建采集器，再回网页保存策略。邮局机执行：

```bash
docker compose config -q && docker compose up -d --no-deps --force-recreate PEM-Collector
docker compose logs --tail 20 PEM-Collector
```

从网页确认最近上报、上报间隔、目录权限及三组件版本。选择一台测试邮局，检查收发、事件筛选、管理审计、手动刷新和管控页。多站点按顺序逐个更新。若页面还显示旧脚本，先确认反代缓存策略，再强制刷新浏览器。

## 4. 回退

出现连接、站点归属或数据异常时暂停写入，记录已发生的变更。停止新版采集器和后台，恢复原 Compose、原镜像和同一时间点的数据、密钥与数据库备份。先验证后台，再启动对应版本采集器。后台回退与 Poste.io 上已经执行的邮箱或邮件操作需要分别核对。
