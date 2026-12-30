# 备份、恢复和迁移 PEM 数据

先确认实际主库，再备份数据库、`PEM_DATA` 和部署配置。SQLite 默认随管理服务运行；已有 SQLite 数据可迁移到 MySQL。网页连接设置适用于 PEM 1.0.1。

## 确认数据位置

在管理机执行。下文 Docker 示例使用部署指南的服务名 `PosteEmailManager`、容器名 `pem` 和绑定目录 `./data`。仓库根 `compose.yaml` 的服务名为 `manager`，默认使用命名卷；按自己的部署替换名称和路径。

```bash
docker exec pem python app.py status
docker exec pem python app.py sites
docker inspect --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}' pem
```

| 位置 | 内容 |
| --- | --- |
| 主数据库 | 默认 `PEM_DATA/manager.sqlite`；使用 MySQL 时主库在外部。保存后台账户、通行密钥记录、站点设置、模板和绑定、管理审计、同步历史及最新邮局快照。 |
| `PEM_DATA` | `master.key` 用于解密保存的敏感信息。每站点 `collector/<站点ID>/events.sqlite` 保存采集摘要、统计缓存、隔离区、队列与 SMTP 管控记录及协议归档；切到 MySQL 仍留在本地。`system-logs/` 保存 PEM 系统日志。网页设置的 MySQL 连接及切换标记也在此目录。 |
| 部署配置与证书 | Compose、环境文件、挂载的配置、`access.json`、Caddy 配置、采集器配对材料和外部 DB 配置可能在数据目录之外。自定义 `PEM_DATABASE` 指向外部 SQLite 文件时，把数据库文件及其旁文件一并备份。 |
| Poste.io | 邮件正文、附件和实际 mailbox、Sieve、管控配置由邮局保存。预览按需读取；推送授权时协议详情后台归档，本机或 SSH 来源在查看时归档。邮件和邮局配置要另外备份。 |

## 制作备份并演练恢复

1. 记录镜像标签和 ID、实际挂载、数据库类型、站点清单和最后同步时间。安排停机窗口，先停各站点采集上报，再停所有 PEM 管理实例和其他写入者。外部 MySQL 若还有其他写入程序，先停止写入或按数据库管理流程冻结同一恢复点。
2. 在原 Compose 目录备份。下面的 Bash 示例适用于使用 `./data`、`./policy`、`docker-compose.yml` 和同目录 `Caddyfile` 的部署。用有权读取这些文件的服务运维账号，将 `/srv/secure-backups` 换成已准备的受限备份目录。另行保存实际受保护的配置、证书和 MySQL 一致性备份。命名卷用卷备份工具复制卷内全部内容。

```bash
umask 077
backup="/srv/secure-backups/pem-$(date +%Y%m%d-%H%M%S).tar.gz"
docker compose stop PosteEmailManager &&
  tar -czf "$backup" data policy docker-compose.yml Caddyfile &&
  tar -tzf "$backup"
```

3. 核对清单包含 `data/master.key`、主库文件或对应的外部数据库备份，以及站点子目录和访问策略。让备份系统加密保存套件，限制可恢复人员；部署凭据、签发材料按敏感程度分别保存。确认备份成功后可按原配置恢复运行。
4. 演练时在隔离环境恢复**同一时间点**的旧程序、配置、数据和外部数据库，保留原主密钥与属主权限。先启动后台，用 `status` 和 `sites` 核对数据库和站点；登录检查账户、模板、审计和邮局连接，再启一台采集器查看最近上报。最后用测试邮箱做一来一回的收发验证。若后台提示初始化，停服并核对挂载和恢复点。演练有误时保留原备份，另选副本重试。

## 把 SQLite 切换到 MySQL

准备独占、无表无视图的 `utf8mb4` 空库，使用可建表和索引、检查结构并读写数据的专用 MySQL 账户。目标使用 InnoDB。先检查 PEM 容器或原生进程能连接目标地址，容器内的 `localhost` 指向容器自己。跨主机使用可验证证书和主机名的 TLS。同一切换只选择下面一种流程，保留原 SQLite、整个 `PEM_DATA` 和配套主密钥。

### 从网页安排下次启动迁移

1. 确认当前使用原 SQLite。若有 `PEM_DATABASE_TYPE=sqlite`，移除显式值并先重启，保持 `PEM_DATABASE` 指向原 SQLite 或沿用默认路径。不要提前把 `PEM_DATABASE` 或 `PEM_DATABASE_TYPE` 指向 MySQL。
2. 打开「设置 → 数据与存储 → 数据库与缓存设置 → MySQL」。例如填写主机 `db.example.com`、端口 `3306`、账户 `pem`、库名 `pem_next` 和专用密码，选择「TLS · 验证证书和主机名」，勾选已核对选项后点击「保存连接」。密码每次重填，验证通过后加密保存在 `PEM_DATA/mysql.connection`。若服务器已提供 `PEM_MYSQL_URL`，该连接优先且网页锁定，直接测试已有配置。
3. 在「运行设置」点「测试目标空库」。获得「连接成功，目标库为空」后，停采集上报、暂停管理写入并按前节备份。只保留一个后台实例，为安排迁移启动原 SQLite 服务，保持其他实例和采集器停止。点「切换到 MySQL」并确认，预期显示「已安排 · 等待重启」，数据库仍为 SQLite。未重启前可点「取消切换」。
4. 保持原卷、主密钥和连接配置，执行 `docker compose up -d --no-deps --force-recreate PosteEmailManager`。原生部署执行 `systemctl restart posteemailmanager`。正常启动会根据 `mysql.pending` 独占迁移并校验，成功后改为 `mysql.active`，自动启用 MySQL。

### 用命令手动离线迁移

在管理服务的环境变量或受限 `settings.toml` 中设置 `PEM_MYSQL_URL`，例如 `mysql+pymysql://pem:example%40password@db.example.com:3306/pem_next?charset=utf8mb4&ssl_ca=/etc/pem/mysql-ca.pem&ssl_check_hostname=true`。使用 Compose 时，应确认值已通过 `environment` 或 `env_file` 传给管理服务。示例密码为虚构值，用户名或密码的保留字符要做 URL 编码；CA 路径应在 PEM 运行环境中可读，`MYSQL_DATABASE` 设置后会覆盖 URL 中的库名。保持原 SQLite 配置，先检查目标；检查通过后停采集上报和所有后台写入，完成一致性备份，再执行迁移。

```bash
docker compose run --rm --no-deps PosteEmailManager python app.py database-migrate --check
docker compose stop PosteEmailManager
```

`--check` 预期显示目标库连接成功且没有表或视图。停服并备份完成后才运行下面的命令。原生安装在程序目录使用服务账号和虚拟环境运行相同的 `app.py` 子命令。

```bash
docker compose run --rm --no-deps PosteEmailManager python app.py database-migrate
```

预期输出已校验的表数、行数和原 SQLite 已保留。验证成功后才设置 `PEM_DATABASE_TYPE=mysql`，沿用同一 `PEM_MYSQL_URL`、数据目录和密钥，再用 `docker compose up -d --no-deps --force-recreate PosteEmailManager` 启动。若使用 Compose 启动 MySQL，运行离线前先确认它已就绪；示例的 `--no-deps` 不会启动依赖。

### 验证和失败恢复

- `docker exec pem python app.py status` 应显示「数据库: mysql」，`sites` 应与迁移前相符。重新登录并核对站点、账户、模板、审计与邮件管理。旧 PEM 管理会话和初始化口令不会迁移。确认可用后恢复采集器，检查新数据已入库。
- 排程启动失败时先停服务并检查日志。若仍只有 `mysql.pending`，核实目标连接、原 SQLite 和主密钥。要先恢复 SQLite，停服后将 `mysql.pending` 移到受限备份处，再按原 SQLite 配置启动。建表失败的目标可能已有部分表，重试使用新的空库并重新安排切换。
- 已成功切换时先停写，备份 MySQL 并核对切换后的新增数据，再决定恢复点。网页迁移需要在停服后移走 `mysql.active` 并恢复原 SQLite 配置；手动迁移需要撤销 MySQL 主库配置。切换后的数据不会自动回迁。需要降级程序时，另按 [升级与回退](Upgrade.md) 恢复版本匹配的整套备份。

## 启用 Redis 并检查数据库

在「数据库与缓存设置 → Redis」填写可达的专用 Redis 地址、端口（默认 `6379`）、数据库编号（默认 `0`）和适用的 ACL 凭据。保存连接、测试后，在「运行设置」勾选「启用 Redis 共享限流」，按需启用读缓存。网页凭据加密存于主库；`PEM_REDIS_URL` 存在时连接由服务器管理。仅在服务器提供 URL 且未另设开关时，Redis 默认启用；网页首次保存连接后仍需启用。读缓存只加速本地快照读取，设 `0` 即关闭。保存后看运行设置中的在线状态及命中数，并用 `status` 核对开关。

「检查修复 → 检查数据库」可验证连接、表列、主键和索引；SQLite 另有快速完整性检查。请先备份再修复。自动修复只补缺失的模型表、无约束可空列和普通索引；缺失记录从备份恢复，约束或必填列冲突请检查版本和迁移记录。

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
