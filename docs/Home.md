# PosteEmailManager 使用手册

这套手册按实际操作顺序编排。新部署先完成 ① 和 ②；只想管理邮箱时可以直接进入 ④。遇到登录或同步问题，从最后一节的症状表开始。

| 步骤 | 页面 | 解决的问题 |
| --- | --- | --- |
| ① | [Docker 快速开始](Quick-Start.md) · [Linux 原生安装](Native-Install.md) | 从 Releases 获取程序、校验、启动后台、创建管理员、绑定第一台 Poste.io |
| ② | [部署与网络](Deployment.md) · [安全与恢复](Security.md) | 同机或异机、Caddy、真实 IP、私有证书、通行密钥 |
| ③ | [采集器](Collector.md) | 签发证书、配对、只读挂载、从网页调整上报 |
| ④ | [邮箱与 Sieve](Mailboxes-and-Sieve.md) · [WebMail](WebMail.md) | 创建邮箱、应用模板、管理配额、收发邮件 |
| ⑤ | [监控与日志](Monitoring-and-Logs.md) · [邮件管控](Mail-Controls.md) | 确认谁提交了邮件、处理隔离和队列、辨认各类名单 |
| ⑥ | [MailDoctor](MailDoctor.md) | 检查邮件域名、自动配置和登录 |
| ⑦ | [配置参考](Configuration.md) · [存储与备份](Storage-and-Backup.md) | 设置优先级、数据保留、Redis、MySQL、灾备 |
| ⑧ | [升级与回退](Upgrade.md) · [故障排查](Troubleshooting.md) | 从开发版切换、检查数据、按症状定位 |

## 组件和数据流

```text
管理员 ── HTTPS ── Caddy ── 管理后台 ── HTTPS ── Poste.io 管理接口
邮箱用户 ─ HTTPS ── Caddy ── WebMail  ── IMAP / SMTP ── 邮件服务
                              ↑
              签名 HTTPS 或直连 mTLS
                              │
                     PEM Collector ── 只读目录
```

管理后台从 Poste.io 读取域名、邮箱和管控状态，变更由邮局执行。采集器补充邮局数据目录里的记录和按需预览。管理审计记录后台操作，投递日志记录 SMTP 事件，同步日志记录数据更新过程。排查同一件事时可以按时间交叉核实。

## 三种身份

- **PEM 管理员**：初始化时创建，用来登录管理后台和管理多台邮局。
- **Poste.io 管理员**：每台邮局单独绑定，授权后台管理该邮局。
- **邮箱用户**：使用完整邮箱地址和邮箱密码或有相应权限的应用密码，登录 WebMail。

截图均来自隔离测试环境。`demo.invalid` 和示例地址用于演示。项目：[RexLee0929/PosteEmailManager](https://github.com/RexLee0929/PosteEmailManager)。
