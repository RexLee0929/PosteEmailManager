# 用 MailDoctor 检查域名和客户端接入

MailDoctor 从 PEM 服务器的网络环境检查公网邮件域名、收发服务与客户端发现。只能选择当前 Poste.io 已启用的域名或服务器明确授权的额外域名。以下以 `example.org`、`mail.example.org` 和 `lin@example.org` 示范；请换成有实际公网 DNS、有效证书且你有权检查的测试域名、主机和邮箱。

## 先检查 DNS、端口和证书

1. 切到目标邮局，打开「MailDoctor」。在「授权域名」选 `example.org`，将「收发与认证主机」选为 `mail.example.org`。域名不在列表时，先在 Poste.io 确认它已启用，再核对站点与域名同步。
2. 在「DKIM 选择器（可选）」填实际配置中的选择器，例如 `s20240419303`。可在 Poste.io 域名设置的 DKIM key 或已签名邮件的 `DKIM-Signature` 头 `s=` 中找到。留空只检查 `default`、`mail`、`dkim` 和 `selector1`。
3. 保持「附加账号实测」未勾选，点「开始检查」。在结果中核对顶部的域名和收发主机。「收信与投递」应列出预期的 MX，「发信认证与策略」应能找到所填选择器的 DKIM 记录；再看 SPF、DMARC 及「端口与证书」中业务实际使用的端口。基础检查的「账号实测」应显示未提供账号、已跳过。
4. 展开「自动配置端点」的 HTTPS 请求列表，核对路径和响应。按实际客户端使用的 Mozilla autoconfig、Outlook Autodiscover、SRV 或 Apple 配置逐项验证；客户端自动配置列表按探测到的可用方式估算。报告得分反映本次配置和连接情况，真实客户端接入和签名还要分别验证。

## 用专用测试账号验证认证

勾选「附加账号实测」，填 `lin@example.org` 和该测试邮箱的实际密码，核对「收发与认证主机」后点「开始检查」。必须同时填写所选域名下的邮箱和密码。测试员可运行基础诊断，附加账号实测需管理员。

账号与密码只用于本次探测，密码提交后会从表单清空。程序在严格验证目标的公信 TLS 证书后才认证；IMAP 在 `993` 登录并只读打开收件箱，SMTP 优先用通过预检的 `465`，否则试符合条件的 `587`。SMTP 测试只认证，不发送邮件。查看「账号实测」的两行结果；缺少验证通过的服务时会跳过对应认证。如果 `465` 已通过连接预检但认证失败，结果会报告该端口失败。确认真实收发要再做一次[双邮箱往返](WebMail.md)。

## 授权共用的收发主机

当 `example.net` 的 MX 指向 `mx.example.org`，而 PEM 中当前邮局根地址是 `https://mail.example.org` 时，可在 PEM 服务端配置下列 Compose 环境变量。先保留原配置；已在当前邮局启用的 `example.net` 可省略 `PEM_DOCTOR_DOMAINS`。

```yaml
environment:
  PEM_DOCTOR_SERVER: "https://mail.example.org"
  PEM_DOCTOR_HOSTS: "example.net=mx.example.org"
  PEM_DOCTOR_DOMAINS: "example.net"
```

按部署方式让服务加载新配置。`PEM_DOCTOR_SERVER` 必须与当前绑定邮局的完整根地址一致，包含非标准端口。其他站点的环境变量后缀见[配置参考](Configuration.md)。回到 MailDoctor，选择 `example.net` 和 `mx.example.org`，先运行无凭据检查。仅当实时 MX 包含该授权主机时才继续连接；不匹配时停止。需要回退时恢复原环境配置并重新加载；刷新页面，确认额外域名或主机已从选项中移除。

## 处理报告里的异常

| 现象 | 检查与验证 |
| --- | --- |
| 提示使用「DNS 备选解析」 | 检查 PEM 服务器的系统 DNS、代理及 DoH 出站策略。私有地址不属于此工具的公网探测范围，内网服务应从内部 DNS、路由与 CA 排查。 |
| 端口超时或证书失败 | 从 PEM 所在网络检查出站防火墙、云平台端口策略、目标证书域名和信任链。例如 SMTP `25` 可能只在 PEM 的网络出口受限。修复后复查同一主机与端口。 |
| 发现配置路径未通过 | 展开路径详情，检查实际使用的 HTTPS 路由及响应内容，并用对应邮件客户端验证。 |
| 拟补 DNS 或启用 MTA-STS | 「复制记录」只复制建议的 Zone 片段。改 DNS 前导出当前记录，逐项核对收发来源、报告地址、主机、证书及已有 CNAME；先部署 MTA-STS 策略文件。出错时恢复原值，再等待 DNS 缓存和已发布策略的有效期。 |
| 诊断频繁或任务繁忙 | 每来源 IP 每分钟最多 4 次，服务同时运行最多 2 项诊断。等当前任务结束或限流窗口过去再查。 |

[返回手册首页](Home.md) · [项目主页](https://github.com/RexLee0929/PosteEmailManager)
