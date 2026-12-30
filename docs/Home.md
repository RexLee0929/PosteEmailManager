# PosteEmailManager 使用手册

PosteEmailManager（PEM）让管理员在一个后台切换多台 Poste.io 邮局。第一次使用时，先在一台邮局上查到已知邮箱，再按需要配置邮件收发、日志采集和其他站点。

[项目主页](https://github.com/RexLee0929/PosteEmailManager) · [下载正式版](https://github.com/RexLee0929/PosteEmailManager/releases/latest) · [历史版本](https://github.com/RexLee0929/PosteEmailManager/releases) · [提交问题](https://github.com/RexLee0929/PosteEmailManager/issues)

## 从安装到第一次登录

| 现在要做什么 | 阅读顺序 | 完成后能看到什么 |
| --- | --- | --- |
| 在 Ubuntu、Debian 或 fnOS 上试用 | [本机启动](../README.md#安装) 或 [Linux 原生安装](Native-Install.md) | 打开创建管理员页面，初始化后能添加邮局 |
| 用自己的域名开放管理入口 | [Docker Compose](Quick-Start.md) → [部署与网络](Deployment.md) → [保护管理入口](Security.md) | 证书受信，登录后显示实际客户端 IP |
| 需要每个邮箱的收发统计 | [采集器配对](Collector.md) → [监控与日志](Monitoring-and-Logs.md) | 采集器有最近上报时间，测试邮件可查到事务记录 |
| 已有实例要更新 | [备份与恢复](Storage-and-Backup.md) → [升级与回退](Upgrade.md) | 原管理员可登录，站点、模板和数据源与升级前相符 |

## 日常操作

![隔离演示环境中已选中两个模拟邮箱，工具栏可直接应用 Sieve 规则](images/boxes.png)

- **给新成员开通邮箱** · 在[邮箱与 Sieve](Mailboxes-and-Sieve.md)中练习创建模板、绑定多个域名和验证投递。已有邮箱可先查看脚本并备份，再批量应用。
- **用邮箱账户收发邮件** · 按 [WebMail](WebMail.md) 核对 IMAP、SMTP 连接，使用两个测试邮箱验证往返和文件夹归档。
- **追查延迟或误拦** · 先从[监控与日志](Monitoring-and-Logs.md)取得事务编号和最后一次响应，再到[邮件管控](Mail-Controls.md)核对队列、隔离和 SMTP 信誉。重试前确认对方是否已收到邮件。
- **接入新域名** · 用 [MailDoctor](MailDoctor.md) 检查 DNS、证书和客户端登录条件，按实际故障选择下一项检查。

## 先确认用的是哪个账户

| 凭据 | 使用位置 | 作用范围 |
| --- | --- | --- |
| PEM 后台账户及通行密钥 | 管理入口 | 系统管理员可维护所有绑定邮局。测试员可跨站点读取获准展示的信息，分配前应核对可见数据 |
| Poste.io 管理员凭据 | 添加邮局、变更连接 | PEM 代表管理员调用所选邮局的管理接口。保存账号、重置密码和覆盖脚本都会影响该邮局 |
| 邮箱密码或有相应权限的应用密码 | WebMail 和邮件客户端 | 访问该邮箱的邮件服务，收发权限由邮局决定 |
| 采集器客户端证书 | 站点配对与上报 | 将只读目录中获准采集的记录送到指定站点 |

## 日常维护

- 修改刷新周期、数据库连接或模块开关前，先查[配置参考](Configuration.md)中的作用范围、来源和生效时机。
- 遇到登录失败，保留服务器终端，按[访问策略与恢复](Security.md)核实封禁、代理地址和登录方式。
- 遇到连接错误、采集离线、日志为空或投递异常，按[故障排查](Troubleshooting.md)定位到对应服务，记录时间、时区和脱敏错误。

[项目主页](https://github.com/RexLee0929/PosteEmailManager) · [历史版本](https://github.com/RexLee0929/PosteEmailManager/releases)
