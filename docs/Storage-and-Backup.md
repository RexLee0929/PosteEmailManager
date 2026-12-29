[手册首页](Home.md) › 存储与备份

# 存储、迁移和灾备

## 先确认数据放在哪里

```bash
docker exec pem python app.py status
docker exec pem python app.py sites
```

主数据库保存管理员、邮局配置、模板、审计和同步数据。单机默认使用 `PEM_DATA/manager.sqlite`。`PEM_DATA/master.key` 用于解密保存在主库中的敏感信息。推送事件索引位于 `PEM_DATA/collector/<站点ID>/events.sqlite`，切换主库后仍需持久化整个数据目录。

## 备份和恢复顺序

1. 记录当前镜像 ID、版本、站点 ID、各目录挂载位置、数据库类型与上次同步时间。安排维护窗口，暂停采集器，再停管理后台。
2. 使用受保护的备份工具整体备份 `data/`，包括密钥、数据库旁文件、站点目录和迁移状态。使用 MySQL 时同步制作对应时点的一致性数据库备份。
3. 分别备份 `policy/`、Compose、Caddy 配置、外部数据库配置与配对证书。签发材料和数据库分开加密保管，限制可恢复人员。Poste.io 自身另做邮件和配置备份。
4. 恢复时先用相同镜像、配置及数据快照，在隔离环境恢复原主密钥、目录权限和数据库。启动管理服务，确认管理员、站点、模板与连接正常，再恢复一台采集器验证上报。
5. 核对最近事件、缓存时间和站点数，完成一组测试邮箱收发。确认可用后再恢复其余站点。定期演练上述流程。

## 迁移到 MySQL

准备独立、空的 MySQL 数据库和可建表、读写、检查表结构的专用用户，使用 InnoDB 和 `utf8mb4`。建议在受限配置文件或主机的密钥管理系统中提供 `PEM_MYSQL_URL`，格式示例：`mysql+pymysql://pem:URL_ENCODED_PASSWORD@db.example.com:3306/pem?charset=utf8mb4`。用户名和密码中的保留字符需 URL 编码，跨主机连接配置受信任的 TLS。容器内的 `localhost` 指向容器自身。

**迁移前保持原 SQLite 数据源。** 先把 `PEM_MYSQL_URL` 提供给管理服务。可选网页排程和手动离线中的一种，两种流程分开执行。

### 网页排程

在「设置 → 数据与存储」核对连接和目标库，按页面提示完成检查与确认。排程时保留原 SQLite 配置，移除显式 `PEM_DATABASE_TYPE`，下次以相同数据卷和目标连接启动后台。程序根据 `mysql.pending` 执行迁移，成功后记录 `mysql.active`。启动后用 `status` 确认实际数据库。遇到待执行或目标不一致提示，停服核对迁移状态、连接地址和原备份。

### 手动离线

在管理 Compose 目录执行。确保服务配置已包含 `PEM_MYSQL_URL`，先检查目标为空，完成备份并停止采集上报和所有后台写入。`--check` 只检查目标，实际迁移还会核对源库结构与完整性。

```bash
docker compose run --rm --no-deps PosteEmailManager python app.py database-migrate --check
docker compose stop PosteEmailManager
docker compose run --rm --no-deps PosteEmailManager python app.py database-migrate
```

迁移成功会显示校验过的表数与行数。接着在管理服务部署配置中设置 `PEM_DATABASE_TYPE=mysql`，沿用同一 `PEM_MYSQL_URL` 和 `data/`，再执行：

```bash
docker compose up -d --no-deps --force-recreate PosteEmailManager
docker exec pem python app.py status
```

重新登录，核对站点、规则、审计和邮件管理。源 SQLite 会保留；旧会话和初始化口令需重新建立。若建表阶段失败，MySQL 可能已有部分表，重试应使用新的空库。恢复旧快照前先处理切换后新增的写入。

## Redis

先在服务器配置可达且受保护的 `PEM_REDIS_URL`，再在网页启用 Redis 及按需开启读缓存。通过 `status` 查看开关来源和实际缓存时间。排查数据延迟时，同时核对读缓存秒数、后台同步时间、上报时间和源服务返回结果。
