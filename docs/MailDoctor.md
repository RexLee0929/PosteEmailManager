[手册首页](Home.md) › MailDoctor

# 排查域名和客户端接入

MailDoctor 从 PEM 服务器的网络环境检查已绑定或明确授权的域名。建议先检查 DNS 和证书，最后用专用测试邮箱做登录验证。

## 一次诊断

1. 进入「MailDoctor」，选择要检查的邮件域名，例如 `example.com`。若只看到部分域名，先检查当前邮局和域名同步结果。
2. 从该域的实际 DKIM 配置或签名头 `s=` 获取选择器。留空只尝试 `default`、`mail`、`dkim`、`selector1`，自定义选择器需要填写。
3. 确认邮件主机。首次可留空账号与密码运行基础诊断。查看 DNS、MX、SPF、DKIM、DMARC、邮件协议和 TLS、MTA-STS、自动配置路径等分组结果。
4. 查看详情，分辨没有 DNS 记录、解析失败、TLS 验证失败、协议握手失败等情况。根据实际业务判断是否需要 Mozilla autoconfig、Outlook Autodiscover、ActiveSync 或 Apple 配置。
5. 要验证账号时，同时填入所选域名的测试邮箱和密码，并复核目标主机。工具对通过 TLS 检查的服务尝试 IMAP 993 登录并只读打开收件箱，SMTP 优先 465、否则使用可用的 587 认证。实际投递另用 [双邮箱测试](WebMail.md) 验证。

## 多域名共用一台邮件主机

默认收发主机为 `mail.<域名>`。若 `example.net` 的 MX 指向 `mx.example.com`，可在管理服务环境中给当前邮局增加映射：

```yaml
environment:
  PEM_DOCTOR_SERVER: "https://mail.example.com"
  PEM_DOCTOR_HOSTS: "example.net=mx.example.com"
  PEM_DOCTOR_DOMAINS: "example.net"
```

`PEM_DOCTOR_SERVER` 应与已绑定的邮局根地址一致。域名已经在邮局中时可省略 `PEM_DOCTOR_DOMAINS`。映射主机还需匹配实时 MX；不符时诊断停止。额外站点按 [配置参考](Configuration.md) 加对应站点后缀。

## 解读异常

- 系统 DNS 失败或返回代理虚拟地址时，页面可能提示使用备用 DoH 解析。确认这是否符合服务器网络策略。
- 域名诊断面向公网邮件服务。私有实验域名应从本地 DNS、容器路由和内网 CA 排查。
- 连接超时时，先检查管理机的出站防火墙和云平台端口策略。SMTP 25 受限时可能只影响该环境的探测。
- 诊断每来源 IP 每分钟最多 4 次，并发繁忙时稍后重试。修正 DNS 后等待记录缓存过期再复查。评分用于定位问题，实际可达性以完整收发测试为准。
