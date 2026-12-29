'use strict';

async function doctorPage(view,force=false) {
  view.innerHTML = `<div class="doctor">${empty(tr('正在读取授权域名…', 'Loading authorized domains…'))}</div>`;
  const root = view.firstElementChild;
  const {domains: names, hosts = {}, warning} = await api('doctor',undefined,undefined,force);
  if (!root.isConnected) return;
  if (!names.length) {
    root.innerHTML = empty(tr('请先在 Poste.io 启用邮件域名。额外授权需将 PEM_DOCTOR_SERVER 设为当前邮局完整地址，并设置 PEM_DOCTOR_DOMAINS。', 'Enable a domain in Poste.io. For extra domains set PEM_DOCTOR_SERVER to the current server URL and configure PEM_DOCTOR_DOMAINS.'));
    return;
  }
  root.innerHTML = `<section class="panel">
    <div class="eyebrow">MAILDOCTOR</div><h2>${tr('邮件域名体检', 'Mail domain health check')}</h2>
    ${hint(tr('从管理后台服务器检查收发信配置、客户端发现、邮件端口和证书。', 'Check incoming and outgoing mail settings, client discovery, mail ports and certificates from the management server.'))}
    ${warning ? `<p class="feedback">${esc(warning)}</p>` : ''}
    <form method="post" autocomplete="off">
      <fieldset>
        <div class="doctor-inputs">
          <label>${tr('授权域名', 'Authorized domain')}<select name="doctorDomain" required>${names.map(n=>`<option value="${esc(n)}">${esc(n)}</option>`).join('')}</select></label>
          <label>${tr('收发与认证主机', 'Mail and authentication host')}<select name="doctorTarget" required></select></label>
          ${input(tr('DKIM 选择器（可选）', 'DKIM selector (optional)'),'doctorSelector','text',tr('留空检查常用名称', 'Leave blank to check common selectors'),'maxlength="63" autocapitalize="off" spellcheck="false"')}
          <button type="submit" class="primary">${icon('pulse')}${tr('开始检查', 'Run checks')}</button>
        </div>
        ${hint(tr('选择器可在 Poste.io 域名设置的 DKIM key 中查看，例如 s20240419303。', 'Find the selector under DKIM key in the Poste.io domain settings, for example s20240419303.'))}
        <p class="doctor-target" aria-live="polite"></p>
        <label class="check"><input type="checkbox" name="doctorAuth">${tr('附加账号实测', 'Include account test')}</label>
        <fieldset class="doctor-auth" disabled hidden>
          <div class="fields">${input(tr('本域测试邮箱', 'Test email address on this domain'),'doctorEmail','email','','required maxlength="254" autocapitalize="off" spellcheck="false" autocomplete="off"')}
            ${input(tr('测试邮箱密码', 'Test mailbox password'),'doctorPassword','password',tr('仅供本次认证', 'Used only for this test'),'required maxlength="512" autocomplete="new-password"')}</div>
          <p class="hint"></p>
        </fieldset>
      </fieldset>
    </form>
    <div class="feedback" role="alert"></div>
    <div class="doctor-progress" role="status"></div>
  </section><div class="doctor-output"></div>`;
  const form = root.querySelector('form'), fields = form.elements;
  const domain = fields.doctorDomain, email = fields.doctorEmail, password = fields.doctorPassword;
  const options = form.querySelector('.doctor-auth'), button = form.querySelector('button');
  const progress = root.querySelector('.doctor-progress'), feedback = root.querySelector('.feedback[role=alert]');
  const output = root.querySelector('.doctor-output');
  const target = fields.doctorTarget;
  function selectTarget() {
    email.value = password.value = '';
    fields.doctorAuth.checked = false;
    options.hidden = options.disabled = true;
    const mapped = target.value !== 'mail.' + domain.value;
    root.querySelector('.doctor-target').textContent = tr(`收发与认证目标：${target.value}。`, `Mail and authentication host: ${target.value}. `) + (mapped
      ? tr('服务器将在连接前核对实时 MX，匹配后才继续。', 'The server will connect only if the current MX records match this host.')
      : tr('使用原域名的邮件主机。', 'Using the default mail host.'));
    options.querySelector('p').textContent = tr(`只在严格验证 ${target.value} 的公信 TLS 证书后认证。IMAP 只读打开收件箱，SMTP 只验证登录，不发送邮件、不保存密码。`, `Authentication starts only after the publicly trusted TLS certificate for ${target.value} passes verification. IMAP opens the inbox in read-only mode. SMTP only checks login. No mail is sent and the password is not saved.`);
    output.replaceChildren();
    feedback.textContent = progress.textContent = '';
  }
  function selectDomain() {
    fields.doctorSelector.value = '';
    email.placeholder = 'user@' + domain.value;
    const names = new Set([hosts[domain.value], 'mail.' + domain.value].filter(Boolean));
    target.replaceChildren(...Array.from(names, host => new Option(host, host)));
    if(target.hidden)labelChoice(target);
    selectTarget();
  }
  selectDomain();
  target.addEventListener('change', selectTarget);
  domain.addEventListener('change', selectDomain);
  fields.doctorAuth.addEventListener('change', () => {
    options.hidden = options.disabled = !fields.doctorAuth.checked;
    password.value = '';
    if (!options.hidden) email.focus();
  });
  async function run(event) {
    event.preventDefault();
    event.stopPropagation();
    if (button.disabled || !form.reportValidity()) return;
    const data = {domain:domain.value, target:target.value, selector:fields.doctorSelector.value.trim()};
    if (fields.doctorAuth.checked) {
      data.email = email.value.trim();
      if (!data.email.toLowerCase().endsWith('@' + domain.value)) {
        feedback.textContent = tr('请填写所选域名的测试邮箱。', 'Enter a test email address on the selected domain.');
        email.focus();
        return;
      }
      data.password = password.value;
    }
    password.value = '';
    form.querySelector('fieldset').disabled = true;
    button.disabled = true;
    feedback.textContent = '';
    progress.textContent = tr(`正在检查 ${domain.value} 的 DNS、服务端点与 TLS…`, `Checking DNS, service endpoints and TLS for ${domain.value}…`);
    output.replaceChildren();
    try {
      const request = api('doctor', data);
      delete data.password;
      const report = await request;
      if (!root.isConnected) return;
      output.innerHTML = reportHTML(report);
      const copy = output.querySelector('.doctor-copy');
      if (copy) copy.addEventListener('click', async event => {
        event.preventDefault();
        event.stopPropagation();
        const zone = output.querySelector('textarea');
        try {
          await navigator.clipboard.writeText(zone.value);
          copy.textContent = tr('已复制', 'Copied');
        } catch {
          zone.focus(); zone.select(); notify(tr('已选中记录，请使用系统菜单复制', 'Records selected. Use the system menu to copy them.'));
        }
      });
      progress.textContent = tr(`已完成 ${report.domain} 的检查，配置得分 ${report.score} 分。`, `Checks complete for ${report.domain}. Configuration score: ${report.score}/100.`);
    } catch (e) {
      progress.textContent = '';
      feedback.textContent = e.message;
    } finally {
      form.querySelector('fieldset').disabled = false;
      button.disabled = false;
    }
  }
  button.addEventListener('click', run);
  form.addEventListener('submit', run);

  function reportHTML(report) {
    const rows = report.groups.flatMap(g=>g.rows);
    const count = status => rows.filter(r=>r.status===status).length;
    const bad = count('critical'), cautions = count('warning');
    const text = {ok:tr('通过', 'Passed'),warning:tr('待核对', 'Warning'),critical:tr('异常', 'Critical'),info:tr('提示', 'Info')};
    const badge = status => stamp(text[status],status==='info'?'neutral':status);
    const routeDetails = `<details class="doctor-routes"><summary>${tr(`查看 ${report.routes.length} 个 HTTPS 请求的路径与响应`, `View paths and responses for ${report.routes.length} HTTPS requests`)}</summary>
      ${report.routes.map(r=>`<div class="doctor-row"><strong>${esc(r.kind)}</strong><div><code>${esc(r.method)} ${esc(r.url)}</code><p>${esc(r.detail)}</p></div>${stamp(r.ok?tr('有效', 'Valid'):tr('未通过', 'Failed'),r.ok?'ok':'neutral')}</div>`).join('')}</details>`;
    const groups = report.groups.map((group,i)=>`<section class="panel"><h2>${esc(group.title)}</h2>
      ${group.rows.map(r=>`<div class="doctor-row"><strong>${esc(r.title)}</strong><p>${esc(r.detail)}</p>${badge(r.status)}</div>`).join('')}
      ${i===3?routeDetails:''}</section>`).join('');
    const suggested = rows.filter(r=>r.record);
    return `<section class="panel doctor-summary"><div class="doctor-score">${esc(report.score)}<small> / 100</small></div>
      <div><h2>${esc(report.domain)}</h2><p>${tr('收发主机：', 'Mail host: ')}${esc(report.target)}</p><p>${bad?tr('优先处理异常项', 'Resolve critical issues first'):cautions?tr('建议核对警告项', 'Review the warnings'):tr('已检查的主要配置通过', 'All core checks passed')}</p>
      <div class="row">${stamp(count('ok')+tr(' 通过', ' passed'))}${stamp(cautions+tr(' 待核对', cautions===1?' warning':' warnings'),'warning')}${stamp(bad+tr(' 异常', ' critical'),'critical')}</div></div>
      ${hint(tr('核心项目权重更高；警告计半分，提示不计分。结果仅反映当前网络下的配置和连接情况，实际投递与签名需另行核实。', 'Core checks carry more weight. Warnings earn half credit. Informational items do not affect the score. Results reflect settings and connectivity on the current network. Verify actual delivery and signing separately.'))}</section>
      ${groups}
      <section class="panel"><h2>${tr('客户端自动配置', 'Client autoconfiguration')}</h2>${hint(tr('按可用通道顺序估算。SRV 需要同时提供 IMAP 和邮件提交服务，惯例配置依赖 mail 主机的收发端口与 TLS。', 'Estimated from the first available method in the listed order. SRV requires both IMAP and mail submission. Standard settings rely on incoming and outgoing ports and TLS on the mail host.'))}
        ${report.clients.map(c=>`<div class="doctor-row"><strong>${esc(c.title)}</strong><p>${esc(c.paths.join(' → '))}</p>${stamp(c.via||tr('未发现', 'Not detected'),c.via?'ok':'warning')}</div>`).join('')}
      </section>
      <section class="panel"><h2>${tr('建议补充的 DNS 记录', 'Suggested DNS records')}</h2>
        ${report.zone?`${hint(tr('以下为候选值。先确认主机、证书、发信来源和报告邮箱；启用 MTA-STS 前请先部署策略文件。请逐条核对现有记录，避免 CNAME 等冲突。', 'These are suggested values. Verify hosts, certificates, authorized senders and the reporting mailbox first. Deploy the policy file before enabling MTA-STS. Check each existing record to avoid conflicts, including CNAME conflicts.'))}
          ${suggested.map(r=>`<div class="item"><strong>${esc(r.title)}</strong><code>${esc(r.record)}</code></div>`).join('')}
          <div class="between"><h3>${tr('Zone 片段', 'Zone file snippet')}</h3><button class="doctor-copy" type="button">${icon('copy')}${tr('复制记录', 'Copy records')}</button></div>
          <textarea aria-label="${tr('Zone 片段', 'Zone file snippet')}" readonly rows="${Math.min(suggested.length+2,12)}" spellcheck="false">${esc(report.zone)}</textarea>`:hint(tr('暂无可直接生成的补充记录，请结合各项诊断详情核对现有值。', 'No additional records could be generated. Review the diagnostic details and verify the existing values.'))}
      </section>`;
  }
}
