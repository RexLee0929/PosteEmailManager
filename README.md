<p align="center"><img src="static/logo.svg" width="92" alt="飞燕"></p>

# PosteEmailManager

用一个管理后台维护多台 Poste.io 邮局。管理员可以批量配置邮箱规则、查看投递和登录记录、处置隔离邮件；邮箱用户可以从 `/webmail/` 登录收发邮件。

[快速部署](wiki/Quick-Start.md) · [使用手册](wiki/Home.md) · [配置模板](deploy/guide/) · [从开发版升级](wiki/Upgrade.md) · [故障排查](wiki/Troubleshooting.md)

![管理后台：监控面板](wiki/images/overview.png)

## 可以用它做什么

| 场景 | 操作 |
| --- | --- |
| 新成员入职 | 按域名预选 Sieve 模板，生成 16 位密码，创建邮箱并应用规则。一个模板可以绑定多个域名。 |
| 管理已有邮箱 | 查询资料、配额和登录记录，配置转发、应用密码及 WebMail 登录方式。 |
| 排查漏信 | 从 SMTP 响应、认证账号、信封地址和事务编号开始，沿着队列、隔离区和协议记录排查。 |
| 保护邮局 | 管理 SMTP 名单，查看自动封禁和信誉；PEM 登录入口单独实施 IP 策略和通行密钥认证。 |
| 上线新域名 | 用 MailDoctor 检查 DNS、TLS、自动配置及授权邮箱的 IMAP/SMTP 登录。 |
| 日常收发 | 用桌面或手机浏览邮件、搜索、下载原文、导入 `.eml`、撰写和发送邮件。 |

## 选择部署方式

- **管理后台和 WebMail** 共用一个服务。已有 Poste.io 是前提。先绑定管理员账号即可开始管理邮箱。
- **PEM Collector** 可选，部署在 Poste.io 数据所在主机，按授权只读访问日志、队列和隔离目录。也可以为单个邮局配置本地目录或 SSH 数据源。
- **存储** 默认使用 SQLite，可迁移到 MySQL，按需启用 Redis。主密钥和采集索引保存在持久化目录。

三个组件使用同一个 Linux `amd64` 镜像。正式标签由 [release.py](release.py) 生成；`rexlee929/posteemailmanager:latest` 为滚动标签。建议在生产环境用生成器固定版本。部署目标为支持 Docker Compose 的 Ubuntu、Debian 和 fnOS；本次实测环境为 fnOS 虚拟机。

## 生成部署文件

在解压后的部署包或源码根目录运行。把示例域名、管理员出口 IP 和 Poste.io 数据路径换成自己的值。

```bash
python3 -B deploy/configure.py --domain manager.example.com \
  --allow 203.0.113.25 --poste-data /home/Poste.io/data --output pem-config
```

默认生成两套 Compose：管理机使用 `pem-config/pem/`，邮局机使用 `pem-config/poste/`。同机增加 `--same-host`；只读日志增加 `--logs-only`。生成目录必须是新目录。接着按 [首次启动](wiki/Quick-Start.md) 设置权限、配置 Caddy、创建管理员并配对采集器。

已有部署请先看 [升级和回退](wiki/Upgrade.md)，尤其是从环境变量迁移到网页控制的四个开关。网页里的「设置 → 功能模块」也可以生成同机、异机、签名 HTTPS 和直连 mTLS 模板。

## 如何判断一封信是否发出

![邮局日志中的 SMTP 事件分类](wiki/images/smtp.png)

上图包含三条模拟异常事件和真实测试邮件。`535` 表示认证失败，客户端声明的发件地址与认证账号分开显示。服务器接收邮件后，最终结果还要看投递记录。详见 [日志判读](wiki/Monitoring-and-Logs.md)。

## 反馈与安全

作者：[Rex Lee](https://github.com/RexLee0929) · [项目仓库](https://github.com/RexLee0929/PosteEmailManager) · [提交问题](https://github.com/RexLee0929/PosteEmailManager/issues) · [安全联系](mailto:rexlee@rexleepro.com)

公开问题请附组件版本、部署方式、复现步骤和脱敏后的错误提示。漏洞细节请通过邮件私下报告。请先移除密码、密钥、令牌、Cookie、真实邮件内容和个人地址。
