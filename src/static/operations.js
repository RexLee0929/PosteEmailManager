'use strict';
const opButton=(text,action,variant='')=>`<button type="button" data-op="${action}" class="${variant}">${esc(text)}</button>`;
const opCheck=(label,name,checked=false)=>`<label class="check"><input type="checkbox" name="${name}" ${checked?'checked':''}>${esc(label)}</label>`;
const opField=(label,name,value,attrs='',type='text')=>input(label,name,type,'',`value="${esc(value)}" ${attrs}`);
function handleForm(form,fn){
  form.onsubmit=async event=>{
    event.preventDefault();event.stopPropagation();
    const submitter=form.querySelector('[type=submit]');if(submitter.disabled)return;
    const unlock=lockButton(submitter);
    try{await fn(Object.fromEntries(new FormData(form)),form);}catch(e){
      const root=form.closest('.settings-body');
      if(root)settingsMessage(root,errorText(e),true);else if(form.isConnected)failure(e);
    }finally{unlock();}
  };
}
async function syncOverview(){
  const area=$('#domains'),summary=$('#activitySummary');if(!area)return;
  if(!state.collectorEnabled||!summary)return syncDomains(area);
  await Promise.all([syncDomains(area),summary.reload?summary.reload():activitySummary(summary)]);
}
function scheduleOverview(){
  if(state.collectorEnabled)activitySummary($('#activitySummary')).catch(failure);
}
const serviceCommand='runuser -u posteemailmanager -- ./venv/bin/python -B app.py';
const setupCommand=serviceCommand+' setup-token';
function sitePicker(){
  return `<label>${tr('邮局','Mail server')}<select id="siteSelect" autocomplete="off"></select></label>`;
}
function mailTrust(){
  return {system:tr('系统公信 CA','System trust store'),inherit:tr('沿用 API 验证','Use API verification'),pin:tr('独立 SHA-256 指纹','Separate SHA-256 fingerprint')};
}
function sitePanel(){
  const site=state.sites.find(item=>item.id===state.site);
  return `<section class="panel site-panel"><h2>${icon('server')}${tr('邮局管理','Mail servers')}</h2>
    <div class="item"><strong>${esc(site?.label)}</strong><code>${esc(state.site)}</code></div>
    ${sitePicker()}${hint(tr(`当前邮局管理员为 ${state.admin}。切换邮局共用 PEM 登录，各邮局凭据和数据独立。`,`Poste.io administrator: ${state.admin}. One PEM session manages servers with separate credentials and data.`))}
    <div class="row">${button(tr('添加邮局','Add server'),'siteAdd','plus')}${button(tr('解除当前绑定','Unlink current server'),'siteRemove','','danger')}</div></section>`;
}
const mailPorts={imap:{tls:993,starttls:143},smtp:{tls:465,starttls:587}};
function directMailFields(current={}){
  if(!state.webmailEnabled)return '';
  const methods=[['tls',tr('TLS 直连','Implicit TLS')],['starttls','STARTTLS']];
  return `<h3>WebMail</h3>${hint(tr('仅用于 WebMail。管理后台服务器需直连收发端口，可填写内网地址。STARTTLS 升级失败时会中止连接。','WebMail only. PEM Admin needs direct access to both ports. Private addresses work. Failed STARTTLS upgrades stop the connection.'))}
    ${Object.keys(mailPorts).map(p=>`<h3>${p.toUpperCase()}</h3>
      ${input(tr('主机（域名或 IP）','Host (domain or IP)'),p+'Host','text',p+'.example.com',`value="${esc(current[p+'Host'])}" ${current.site?'required':''} maxlength="255" autocapitalize="off" spellcheck="false"`)}
      <div class="fields">${choose(tr('连接方式','Connection'),p+'Security',methods,current[p+'Security']||'tls')}
      ${opField(tr('端口','Port'),p+'Port',current[p+'Port']||mailPorts[p].tls,'required min="1" max="65535"','number')}</div>
      ${choose(tr('证书验证','Certificate verification'),p+'TLS',Object.entries(mailTrust()),current[p+'TLS']||'system')}
      <div hidden>${opField('SHA-256 '+tr('证书指纹','certificate fingerprint'),p+'Pin',current[p+'Pin']||'','disabled maxlength="128" spellcheck="false"')}</div>`).join('')}`;
}
function bindMailTLS(els){
  if(!els.imapHost)return;
  for(const p of Object.keys(mailPorts)){
    const trust=els[p+'TLS'],pin=els[p+'Pin'],mode=els[p+'Security'],port=els[p+'Port'];
    trust.onchange=()=>{
      pin.closest('label').parentElement.hidden=pin.disabled=trust.value!=='pin';
      pin.required=!pin.disabled;
    };
    trust.onchange();
    port.oninput=()=>{port.dataset.edited='1';};
    mode.onchange=()=>{
      port.dataset.edited='1';
      if(!port.value||Object.values(mailPorts[p]).includes(Number(port.value)))port.value=mailPorts[p][mode.value];
    };
  }
  if(!els.server)return;
  const update=()=>{
    let host='';
    try{
      const url=new URL(els.server.value.trim());
      if(url.protocol==='https:')host=url.hostname.replace(/^\[|\]$|\.$/g,'');
    }catch{}
    const local=host==='localhost'||host.includes(':')||/^\d+(\.\d+){3}$/.test(host);
    const domain=host.replace(/^(?:mail|poste|posteio|webmail|smtp|imap|mx|www)\.(?=[^.]+\.)/,'');
    for(const p of Object.keys(mailPorts)){
      const field=els[p+'Host'];
      const automatic=state.newMailDefaults?.[p+'Host']||(!host||local?host:`${p}.${domain}`);
      if(!field.dataset.edited)field.value=automatic;
      field.placeholder=automatic||`${p}.example.com`;
    }
  };
  for(const p of Object.keys(mailPorts)){
    const field=els[p+'Host'];
    field.oninput=()=>{field.dataset.edited=field.value.trim()?'1':'';};
    field.onblur=()=>{if(!field.value.trim())update();};
  }
  els.server.addEventListener('input',update);els.server.addEventListener('change',update);update();
}
function directMailData(data,setupForm){
  const result={};
  if(!state.webmailEnabled)return result;
  for(const p of Object.keys(mailPorts)){
    result[p+'Host']=data[p+'Host'].trim();
    if(!setupForm||setupForm.elements[p+'Port'].dataset.edited){
      result[p+'Port']=Number(data[p+'Port']);
      result[p+'Security']=data[p+'Security'];
    }
    result[p+'TLS']=data[p+'TLS'];
    result[p+'Pin']=data[p+'Pin']?.trim();
  }
  return result;
}
function addSite(){
  modal(tr('添加邮局','Add mail server'),`<form id="siteAdd" method="post" autocomplete="off">
    ${input(tr('邮局别名（登录前可见）','Server label (public before sign-in)'),'label','text','', 'required maxlength="40"')}
    ${input(tr('Poste.io 地址','Poste.io URL'),'server','url','https://mail.example.com',`value="${esc(state.suggestedServer)}" required pattern="https://.+" autocapitalize="off" spellcheck="false"`)}
    ${tlsFields(state.newServerCA)}${probeButton(tr('测试 API 连接','Test API connection'))}
    ${input(tr('新邮局管理员邮箱','New server admin email'),'admin','email','admin@example.com','required autocomplete="off" autocapitalize="off"')}
    ${input(tr('新邮局管理员密码','New server admin password'),'password','password','','required autocomplete="off"')}
    ${input(tr('监控令牌（可选）','Monitoring token (optional)'),'monitorToken','password','','autocomplete="off"')}
    ${directMailFields(state.newMailDefaults)}
    ${state.collectorEnabled?`<h3>${tr('采集器','Collector')}</h3>${input(tr('客户端证书 SHA-256 指纹（可选）','Client certificate SHA-256 fingerprint (optional)'),'collectorFingerprint','text',tr('也可以在绑定邮局后配置','You can also pair after connecting'),'maxlength="192" autocapitalize="off" spellcheck="false"')}${hint(tr('邮局验证成功后绑定此指纹。采集器需要填写绑定后显示的站点 ID。','The certificate is paired after server verification. Use the resulting site ID on the collector.'))}`:''}
    ${submit(tr('添加并切换','Add and switch'))}</form>`);
  const form=$('#siteAdd'),els=form.elements;
  bindMailTLS(els);
  handleForm(form,async data=>{
    const label=data.label.trim();
    if(!label)throw new Error(tr('请输入邮局别名。','Enter a server label.'));
    els.password.value=els.monitorToken.value='';
    let policy;
    try{policy=await connectionFields(form);}
    catch(e){probeError(form.querySelector('.probe'),e);return;}
    if(!form.isConnected||!dialog.open)return;
    const result=await api('sites/add',{...policy,label,admin:data.admin.trim(),password:data.password,monitorToken:data.monitorToken.trim(),
      collectorFingerprint:data.collectorFingerprint?.trim(),...directMailData(data,state.site?null:form)});
    location.replace(pemSite.url('/',result.site));
  });
}
function removeSite(){
  modal(tr('解除当前绑定','Unlink current server'),`<form id="siteRemove" method="post" autocomplete="off">
    <strong>${esc(state.server)}</strong>
    ${hint(tr('将清除此邮局在 PEM 保存的连接凭据、WebMail 会话与邮箱偏好。模板和审计记录归档，远端邮箱和应用密码保留。解绑后可直接添加其他邮局。','PEM removes local connection credentials, WebMail sessions and preferences. Templates and audit records are archived. Remote accounts and app passwords are retained. You can add another server immediately.'))}
    ${input(tr('请输入上方完整地址确认','Enter the full URL above to confirm'),'server','text','','required autocomplete="off" autocapitalize="off" spellcheck="false"')}
    <button class="danger" type="submit">${tr('确认解绑','Confirm unlink')}</button></form>`);
  handleForm($('#siteRemove'),async({server})=>{
    if(server.trim()!==state.server)throw new Error(tr('地址与当前邮局不一致。','The URL must match the current server.'));
    const result=await api('sites/remove',{server:server.trim()});
    sessionStorage.removeItem(pemSite.key('pem-mail-tab'));
    sessionStorage.removeItem(pemSite.key('pem-view'));
    location.replace(pemSite.url('/',result.site));
  });
}
function settingsDialog(title,content,tabs={}){
  const entries=Object.entries(tabs);
  const nav=entries.length?`<div class="segments settings-tabs" role="group" aria-label="${esc(title)}">${entries.map(([id,label])=>opButton(label,id)).join('')}</div>`:'';
  modal(title,`${nav}<div class="settings-body">${content}</div>`);
  const root=dialog.querySelector('.settings-body');
  if(entries.length){
    const buttons=dialog.querySelectorAll('.settings-tabs button');
    buttons.forEach(btn=>btn.onclick=()=>{
      closeChoices();
      buttons.forEach(b=>b.setAttribute('aria-pressed',b===btn));
      root.querySelectorAll('[data-pane]').forEach(el=>el.hidden=el.dataset.pane!==btn.dataset.op);
      root.closest('.dialog-scroll').scrollTop=0;
      settingsMessage(root,'');
    });
    buttons[0].onclick();
  }
  return root;
}
function settingsMessage(root,text,bad=false){
  if(!root.isConnected||!dialog.open)return;
  const output=dialog.querySelector('.feedback');
  output.classList.toggle('success',!bad);output.textContent=text;
  if(text&&bad)output.scrollIntoView({block:'nearest'});
}
function mailDialog(){
  const root=settingsDialog(tr('WebMail 收发连接','WebMail connections'),`<strong>${esc(state.server)}</strong>
    <form id="siteMail" autocomplete="off">${directMailFields(state)}
    <p class="hint danger">${tr('仅填写可信服务器。目标服务器会收到邮箱密码或应用密码。变更将退出本邮局所有 WebMail 会话，清除本地保存的邮箱和应用密码，并关闭自动登录。','Use trusted servers only. They receive mailbox or app passwords. Changes end all WebMail sessions for this server, clear locally saved mailbox and app passwords, and disable automatic sign-in.')}</p>
    <label class="check"><input name="confirm" type="checkbox" required>${tr('我已核对连接目标及证书验证方式','I verified the destinations and certificate settings')}</label>
    ${submit(tr('保存 WebMail 连接','Save WebMail connections'))}</form>`);
  const form=root.querySelector('#siteMail');bindMailTLS(form.elements);
  handleForm(form,async data=>{
    settingsMessage(root,tr('正在保存…','Saving…'));
    const options=directMailData(data);
    const result=await api('sites/mail',{...options,confirm:data.confirm==='on'});
    if(!root.isConnected||!dialog.open)return;
    if(result.changed){
      Object.assign(state,options);
      sessionStorage.removeItem(pemSite.key('pem-mail-tab'));
      dialog.close();notify(tr('已更新 WebMail 连接，请重新登录邮箱。','WebMail connections updated. Sign in to WebMail again.'));
    }else settingsMessage(root,tr('连接设置未变更。','Connection settings unchanged.'));
  });
}
function modulesPanel(){
  const sources={env:tr('环境变量','Environment'),config:'settings.toml',web:tr('网页','Web'),default:tr('默认','Default')};
  function control(key,label,description){
    const name=key+'Enabled',source=state[key+'Source'],locked=source==='env'||source==='config';
    const mail=key==='webmail';
    const settings=mail?`${choose(tr('默认闲置退出时间','Default idle timeout'),'webmailIdle',[15,30,60].map(n=>[String(n),tr(`${n} 分钟`,`${n} min`)]),String(state.webmailIdle))}
      ${hint(tr('邮箱单独保存的闲置时间优先。','Individual mailbox preferences take priority.'))}`:
      `${opField(tr('推送日志保留天数（1–32）','Push log retention (1–32 days)'),'cacheDays',state.cacheDays,'required min="1" max="32"','number')}
       ${hint(tr('按 UTC 日期计算，缩短后下次同步或查询时清理超期记录。','Counted in UTC days. Older records are removed on the next sync or query.'))}
       <div class="between">${tr('管理后台上报接口','Collector listener')}${stamp(state.collectorListener?tr('运行中','Running'):tr('未运行','Stopped'),state.collectorListener?'ok':'neutral')}</div>`;
    return `<section class="panel"><form data-module="${key}"><div class="between"><label class="check"><input type="checkbox" role="switch" name="${name}" ${state[name]?'checked':''} ${locked?'disabled':''}>${label}</label>
      ${stamp((locked?tr('由服务器锁定：','Locked by server: '):tr('来源：','Source: '))+sources[source],'neutral')}</div>
      ${hint(description)}${locked?hint(tr('启用开关由服务器配置管理。','The server manages this switch.')):''}
      <div class="module-options" ${state[name]?'':'hidden'}>${settings}
      ${!state[name]?hint(tr('保存启用后即可配置邮局。','Save to enable server configuration.')):
        state.site?opButton(mail?tr('配置 IMAP 和 SMTP','Configure IMAP and SMTP'):tr('配置数据源与证书配对','Configure source and pairing'),'configure'):
        button(mail?tr('添加邮局并配置 IMAP / SMTP','Add server and configure IMAP / SMTP'):tr('添加邮局并绑定采集器','Add server and pair collector'),'siteAdd','plus')}</div>
      ${locked&&!state[name]?'':submit(tr(`保存${label}设置`,`Save ${label} settings`))}</form></section>`;
  }
  return `<section class="modules"><h2>${tr('可选模块 · 所有邮局','Optional modules · All servers')}</h2>
    ${hint(tr('优先级：环境变量 > settings.toml > 网页 > 默认。','Priority: environment > settings.toml > web > default.'))}
    ${control('webmail','WebMail',tr('默认开启，提供网页收发邮件。关闭后会结束所有邮局的 WebMail 会话。','On by default for reading and sending mail. Turning it off ends all WebMail sessions across all servers.'))}
    ${control('collector',tr('采集器','Collector'),tr('各邮局的数据源默认停用。启用模块后，为当前邮局选择只读目录、SSH 或绑定推送，读取统计、投递和登录日志、隔离区及队列预览。','Each server starts with its source off. Enable the module, then choose a read-only directory, SSH or paired push for statistics, delivery and login logs, quarantine and queue previews.'))}
    ${hint(tr('服务器可用 PEM_WEBMAIL_ENABLED 和 PEM_COLLECTOR_ENABLED 设置开关。通过 PEM_CONFIG 可指定配置文件。修改环境变量或配置文件后请重启服务。','Set PEM_WEBMAIL_ENABLED and PEM_COLLECTOR_ENABLED on the server. PEM_CONFIG selects the configuration file. Restart the service after changing environment variables or the file.'))}</section>`;
}
function databasePanel(){
  return `<section class="panel database"><h2>${tr('管理后台数据库','PEM Admin database')}</h2>
    <div id="storageSummary">${databaseInfo()}</div>${opButton(tr('数据库与缓存设置','Database and cache settings'),'storage','wide')}</section>`;
}
function bindModules(view){
  bindNetwork(view);
  view.querySelector('[data-op=storage]').onclick=storageDialog;
  handleForm(view.querySelector('#reauthWindow'),async data=>{
    const reauthMinutes=Number(data.reauthMinutes);
    await api('modules',{reauthMinutes});
    state.reauthMinutes=reauthMinutes;
    notify(tr('已更新再次验证间隔。','Verification window updated.'));
  });
  view.querySelectorAll('.modules form').forEach(form=>{
    const toggle=form.querySelector('[role=switch]'),options=form.querySelector('.module-options');
    const setting=options.querySelector('select,input');
    toggle.onchange=()=>{options.hidden=setting.disabled=!toggle.checked;};
    toggle.onchange();
    const configure=options.querySelector('[data-op=configure]');
    if(configure)configure.onclick=()=>{
      if(form.dataset.module==='webmail')mailDialog();else bindCollector();
    };
    if(!form.querySelector('[type=submit]'))return;
    handleForm(form,async()=>{
      const update={};
      if(!toggle.disabled&&toggle.checked!==state[toggle.name])update[toggle.name]=toggle.checked;
      if(toggle.checked&&Number(setting.value)!==state[setting.name])update[setting.name]=Number(setting.value);
      if(!Object.keys(update).length)return notify(tr('设置未变更。','No changes to save.'));
      if(update.cacheDays<state.cacheDays&&!await ask(tr('缩短保留期将清理所有邮局超期的推送日志，继续吗？','Shorter retention removes older pushed logs for all servers. Continue?')))return;
      await api('modules',update);
      if(toggle.name in update){
        const next=await api('state');
        if(!form.isConnected)return;
        if(!next.authenticated||next.site!==state.site)return start();
        state=next;
        if(state.site){shell();await show('preferences');}else managerHome();
      }else Object.assign(state,update);
      notify(tr('已更新所有邮局的模块设置。','Module settings updated for all servers.'));
    });
  });
}
function databaseInfo(){
  return `<div class="item"><strong>${state.database==='mysql'?'MySQL':'SQLite'}</strong>${stamp(state.redisEnabled?tr('Redis 已开启','Redis on'):tr('Redis 已关闭','Redis off'),state.redisEnabled?'ok':'neutral')}</div>
    ${hint(tr(`所有邮局共用 · 管理后台读取缓存 ${state.readCacheSeconds} 秒`,`All servers · PEM Admin read cache: ${state.readCacheSeconds}s`))}`;
}
function configBlock(title,key){
  return `<div class="config-block"><div class="row"><strong>${esc(title)}</strong>${opButton(tr('复制','Copy'),'copyConfig')}</div><pre data-config="${key}"></pre></div>`;
}
function bindGenerator(form,generate){
  const blocks=form.querySelectorAll('[data-config]');
  const update=()=>{
    const data=Object.fromEntries(new FormData(form));
    const result=!form.matches(':invalid')&&generate(data);
    blocks.forEach(block=>{
      block.textContent=result?result[block.dataset.config]:tr('请核对上方参数。','Check the fields above.');
      block.parentElement.querySelector('button').disabled=!result;
    });
  };
  form.onsubmit=e=>{e.preventDefault();e.stopPropagation();update();};
  form.oninput=form.onchange=update;update();
  blocks.forEach(block=>{
    block.parentElement.querySelector('button').onclick=async()=>{
      try{await navigator.clipboard.writeText(block.textContent);settingsMessage(form,tr('已复制示例。','Example copied.'));}
      catch{settingsMessage(form,tr('请选中示例文本手动复制。','Select the example and copy it manually.'),true);}
    };
  });
}
function storageSetup(backend){
  const mysql=backend==='mysql';
  return `<section data-pane="${backend}"><h3>${mysql?'MySQL':'Redis'} · ${tr('连接设置','Connection settings')}</h3>
    ${mysql?hint(tr('准备管理后台独占的 utf8mb4 空库，并授予账户建表、索引及读写权限。保存并验证连接后，在运行设置安排重启迁移。','Prepare an exclusive, empty utf8mb4 database and grant schema, index and read/write permissions. Save and verify the connection, then schedule the migration under Settings.')):
      hint(tr('为管理后台准备专用的 Redis 实例或数据库。保存后可在运行设置中启用共享限流和读缓存。','Use a dedicated Redis instance or database. After saving, enable shared rate limiting and read caching under Settings.'))}
    <p data-connection-status class="hint"></p>
    <form autocomplete="off" method="post" hidden><fieldset><div class="fields">
    ${opField(tr('主机名或 IP 地址','Hostname or IP address'),'host','','required maxlength="253" spellcheck="false" autocapitalize="off"')}
    ${opField(tr('端口','Port'),'port',mysql?3306:6379,'required min="1" max="65535"','number')}
    ${opField(mysql?tr('账户','User'):tr('ACL 用户名（可空）','ACL username (optional)'),'account','','maxlength="128" '+(mysql?'required':''))}
    ${input(mysql?tr('密码','Password'):tr('密码（无认证时留空）','Password (blank for no authentication)'),'password','password','','autocomplete="new-password" maxlength="512" '+(mysql?'required':''))}
    ${mysql?opField(tr('目标空库名','Empty target database'),'db','','required maxlength="64"'):opField(tr('数据库编号','Database number'),'db',0,'required min="0" max="2147483647"','number')}
    </div>${choose(tr('加密方式','Transport security'),'tls',[['tls',tr('TLS · 验证证书和主机名','TLS · verify certificate and hostname')],['lan',tr('明文 · 仅限可信内网','Plaintext · trusted networks only')]],'tls')}
    ${hint(tr('TLS 使用服务器系统信任的证书。每次保存需重新填写密码；连接通过验证后会加密保存。','TLS uses the PEM server’s trusted certificates. Re-enter the password each time you save. The connection is encrypted at rest after verification.'))}
    <label class="check"><input type="checkbox" name="confirm" required>${tr('我已核对连接目标与加密方式','I verified the destination and transport security')}</label>
    ${submit(tr('保存连接','Save connection'))}</fieldset></form>
    <div class="row">${opButton(tr('测试已保存连接','Test saved connection'),'test')}<small role="status"></small></div>
    ${mysql?`<details><summary>${tr('备选：手动离线迁移','Alternative: manual offline migration')}</summary>
      ${hint(tr('沿用原 SQLite 和 PEM_DATA，在服务器设置 PEM_MYSQL_URL；停止所有实例与写入，备份原数据，在程序目录以服务账号执行。','Keep the original SQLite and PEM_DATA and set PEM_MYSQL_URL on the server. Stop all instances and writers, take a backup, and run these commands in the app directory as the service user.'))}
      <pre>${serviceCommand} database-migrate --check\n${serviceCommand} database-migrate</pre>
      ${hint(tr('迁移验证成功后，设置 PEM_DATABASE_TYPE = "mysql"，沿用 PEM_DATA 和 master.key，启动后重新登录。','After migration succeeds, set PEM_DATABASE_TYPE = "mysql", keep PEM_DATA and master.key, restart, and sign in again.'))}</details>`:''}</section>`;
}
function mysqlSwitch({database,mysqlPending,mysqlConfigured,databaseManaged}){
  if(database==='mysql')return hint(tr('已启用 MySQL。原 SQLite 仅保留迁移前数据。','MySQL is active. The original SQLite only contains pre-migration data.'));
  const status=mysqlPending?tr('已安排 · 等待重启','Scheduled · Restart required'):mysqlConfigured?tr('已预置目标','Target configured'):tr('未配置','Not configured');
  return `<div class="item"><strong>SQLite → MySQL</strong>${stamp(status,mysqlPending?'ok':'neutral')}</div>
    ${databaseManaged?hint(tr('PEM_DATABASE_TYPE 已锁定 SQLite。先移除该设置，保持 PEM_DATABASE 指向 SQLite，再重启。','PEM_DATABASE_TYPE pins SQLite. Unset it, keep PEM_DATABASE on SQLite, then restart.')):''}
    ${!mysqlConfigured?hint(tr('先在 MySQL 页保存独占空库的连接参数，或由服务器通过 PEM_MYSQL_URL 提供。','First save a dedicated empty database connection in the MySQL tab, or set PEM_MYSQL_URL on the server.')):''}
    <div class="row">${opButton(mysqlPending?tr('取消切换','Cancel switch'):tr('切换到 MySQL','Switch to MySQL'),'switchMySQL','primary')}
    ${opButton(tr('测试目标空库','Test empty target'),'testMySQL')}${opButton(tr('连接设置','Connection settings'),'mysqlSetup')}</div>
    <small role="status" id="mysqlResult"></small>
    ${hint(tr('先备份 SQLite 和整个 PEM_DATA（含 master.key）。确认后仍使用 SQLite，下一次启动 app.py 时独占迁移并校验，成功后自动启用 MySQL。重新登录并检查数据库。','Back up SQLite and all PEM_DATA including master.key. SQLite stays active until the next app.py start migrates and verifies the data under lock. Sign in again and check the database.'))}
    <details ${mysqlPending?'open':''}><summary>${tr('服务器重启与恢复','Server restart and recovery')}</summary>
      ${hint(tr('仅保留一个实例。按部署方式执行一条命令，沿用原数据卷和环境。','Keep one instance. Run one command for your deployment with the original volume and environment.'))}
      <pre>docker compose up -d --force-recreate manager</pre><pre>systemctl restart posteemailmanager</pre>
      ${hint(tr('若启动失败，先停服并检查日志。迁移未完成时，移走 PEM_DATA/mysql.pending 后启动原 SQLite，重试用新空库。成功后保留整个 PEM_DATA 和服务器连接配置（如有）。如需回退，先备份并核对 MySQL 新写入，再停服移走 mysql.active，恢复原 SQLite 配置。新写入不会自动回迁。','If startup fails, stop and inspect logs. Before completion, move PEM_DATA/mysql.pending aside to resume SQLite and use a fresh empty target for retries. After success keep all of PEM_DATA and any server connection settings. To roll back, back up and reconcile MySQL writes, stop, move mysql.active aside and restore SQLite settings. New writes do not migrate back.'))}
    </details>`;
}
function storageDialog(){
  const root=settingsDialog(tr('管理后台数据库与缓存','PEM Admin database and cache'),`
    <section data-pane="settings"><div id="storageOptions"></div>${opButton(tr('刷新状态','Refresh status'),'reloadStorage')}</section>
    ${storageSetup('mysql')}${storageSetup('redis')}
    <section data-pane="maintenance">${opButton(tr('检查数据库','Check database'),'check','primary')}
    ${hint(tr('检查数据库连接、表和列、主键和模型索引。SQLite 另执行快速完整性检查。','Check connectivity, tables, columns, primary keys and indexes. SQLite also runs a quick integrity check.'))}
    ${hint(tr('修复仅创建缺失的模型表、无约束的可空列及普通索引。无法找回丢失的记录。约束冲突和必填列需人工迁移。','Repair only creates missing model tables, unconstrained nullable columns and ordinary indexes. Lost records cannot be recovered. Constraint conflicts and required columns need manual migration.'))}
    <div id="dbReport" aria-live="polite"></div></section>`,{settings:tr('运行设置','Settings'),mysql:'MySQL',redis:'Redis',maintenance:tr('检查修复','Maintenance')});
  bindDatabase(root);
  const options=root.querySelector('#storageOptions'),reload=root.querySelector('[data-op=reloadStorage]');
  const panes={},sources={env:tr('环境变量','Environment'),config:'settings.toml',web:tr('网页','Web'),default:tr('默认','Default')};
  for(const backend of ['mysql','redis']){
    const pane=root.querySelector(`[data-pane=${backend}]`),test=pane.querySelector('[data-op=test]'),info=pane.querySelector('small');
    const form=pane.querySelector('form'),fields=form.querySelector('fieldset');
    panes[backend]={pane,form,test};test.disabled=true;
    handleForm(form,async(data)=>{
      if(form.hidden)return;
      const {host,port,account,password,tls,db}=data;
      form.elements.password.value='';
      reload.disabled=fields.disabled=test.disabled=true;
      settingsMessage(root,tr('正在验证连接并保存…','Verifying and saving the connection…'));
      try{
        const result=await api('storage',{action:'configure',backend,confirm:data.confirm==='on',
          connection:{host:host.trim(),port:Number(port),account:account.trim(),password,tls,db:backend==='redis'?Number(db):db.trim()}});
        await refresh(result);
        settingsMessage(root,tr('连接已验证并保存。','Connection verified and saved.'));
      }finally{
        reload.disabled=fields.disabled=false;
        test.disabled=state.readOnly||test.dataset.configured!=='true';
      }
    });
    test.onclick=async()=>{
      test.disabled=true;info.textContent=tr('正在测试…','Testing…');
      try{const result=await api('storage',{action:'test',backend});info.textContent=tr('连接成功 · ','Connected · ')+result.version;}
      catch(e){info.textContent=errorText(e);}finally{test.disabled=state.readOnly||test.dataset.configured!=='true';}
    };
  }
  async function refresh(saved){
    reload.disabled=true;options.innerHTML=hint(tr('正在读取服务器设置…','Reading server settings…'));
    try{
      const data=saved?.database?saved:await api('storage');if(!root.isConnected||!dialog.open)return;
      const {database,redisEnabled,redisManaged,redisConfigured,redisOnline,cacheEnabled,readCacheSeconds}=data;
      Object.assign(state,{database,redisEnabled,readCacheSeconds});
      $('#storageSummary').innerHTML=databaseInfo();
      for(const [backend,{pane,form,test}] of Object.entries(panes)){
        const configured=data[backend+'Configured'],managed=data[backend+'ConnectionManaged'];
        const mysql=backend==='mysql',frozen=mysql&&(database==='mysql'||data.mysqlPending);
        const source=sources[data[backend+'ConnectionSource']],current=data[backend+'Connection'];
        form.hidden=state.readOnly||managed||frozen;
        form.reset();
        if(current)for(const [key,value] of Object.entries(current))form.elements[key].value=value;
        labelChoice(form.elements.tls);
        test.dataset.configured=configured;test.disabled=state.readOnly||!configured;
        pane.querySelector('small').textContent='';
        pane.querySelector('[data-connection-status]').textContent=managed?tr(`由服务器配置锁定 · ${source}`,`Managed by the server · ${source}`):
          frozen?tr('MySQL 正在使用或等待迁移，连接已锁定。','The connection is locked while MySQL is active or awaiting migration.'):
          configured?tr(`已配置 · ${source}`,`Configured · ${source}`):tr('尚未配置连接。','No connection configured.');
      }
      options.innerHTML=`${databaseInfo()}${mysqlSwitch(data)}<div class="item"><span>Redis · ${esc(sources[data.settingsSource])}</span>${stamp(!redisConfigured?tr('未配置','Not configured'):!redisEnabled?tr('已关闭','Off'):redisOnline?tr('在线','Online'):tr('离线','Offline'),redisOnline?'ok':'neutral')}</div>
        <form id="storageSettings"><fieldset>${opCheck(tr('启用 Redis 共享限流','Enable Redis shared rate limiting'),'redisEnabled',redisEnabled)}
        ${redisManaged?hint(tr('开关由服务器 PEM_REDIS_ENABLED 锁定。','Locked by PEM_REDIS_ENABLED.')):!redisConfigured?hint(tr('先在 Redis 页保存连接，或由服务器通过 PEM_REDIS_URL 提供。','Save a connection in the Redis tab first, or set PEM_REDIS_URL on the server.')):''}
        ${opCheck(tr('使用 Redis 读缓存','Use Redis read cache'),'cacheEnabled',cacheEnabled)}
        ${hint(tr(`缓存命中 ${data.redisCacheHits} 次，未命中 ${data.redisCacheMisses} 次。`,`Cache hits: ${data.redisCacheHits}. Misses: ${data.redisCacheMisses}.`))}
        ${opField(tr('管理后台读取缓存（0–600 秒）','PEM Admin read cache (0–600 seconds)'),'readCacheSeconds',readCacheSeconds,'required min="0" max="600"','number')}
        ${hint(tr('填 0 关闭读取缓存。缓存只加速本地快照读取，不触发对邮局的远程请求。','Set 0 to disable read caching. This cache speeds up local snapshot reads only and never triggers remote requests to the mail server.'))}
        ${submit(tr('保存运行设置','Save settings'))}</fieldset></form>`;
      const form=options.querySelector('form'),els=form.elements,fields=form.querySelector('fieldset');
      if(database==='sqlite'){
        const test=options.querySelector('[data-op=testMySQL]'),change=options.querySelector('[data-op=switchMySQL]');
        const info=options.querySelector('#mysqlResult'),cancel=data.mysqlPending;
        options.querySelector('[data-op=mysqlSetup]').onclick=()=>dialog.querySelector('.settings-tabs [data-op=mysql]').click();
        test.disabled=state.readOnly||!data.mysqlConfigured;
        change.disabled=state.readOnly||data.databaseManaged||(!cancel&&!data.mysqlConfigured);
        test.onclick=async()=>{
          test.disabled=true;info.textContent=tr('正在测试…','Testing…');
          try{const result=await api('storage',{action:'test',backend:'mysql'});info.textContent=tr('连接成功，目标库为空 · ','Connected, target empty · ')+result.version;}
          catch(e){info.textContent=errorText(e);}finally{test.disabled=state.readOnly||!data.mysqlConfigured;}
        };
        change.onclick=async()=>{
          if(!await ask(cancel?tr('取消下次启动时的迁移？','Cancel migration on next startup?'):tr('确认已备份 SQLite 和 PEM_DATA，并独占目标空库？下次启动时将迁移所有邮局并切换到 MySQL，现有会话失效。','Have you backed up SQLite and PEM_DATA and reserved an empty database? The next startup will migrate all sites to MySQL and end existing sessions.')))return;
          change.disabled=true;info.textContent=tr('正在处理…','Working…');
          try{await refresh(await api('storage',{action:cancel?'cancelMySQL':'scheduleMySQL',confirm:true}));}
          catch(e){info.textContent=errorText(e);change.disabled=false;}
        };
      }
      form.querySelector('[type=submit]').hidden=state.readOnly;
      els.redisEnabled.disabled=state.readOnly||redisManaged||!redisConfigured;
      els.readCacheSeconds.disabled=state.readOnly||!!data.readCacheManaged;
      els.redisEnabled.onchange=()=>{
        els.cacheEnabled.disabled=state.readOnly||!els.redisEnabled.checked||!!data.cacheManaged;
        if(!els.redisEnabled.checked)els.cacheEnabled.checked=false;
      };
      els.redisEnabled.onchange();
      handleForm(form,async()=>{
        const update={action:'save'};
        for(const key of ['redisEnabled','cacheEnabled','readCacheSeconds']){
          const value=key==='readCacheSeconds'?Number(els[key].value):els[key].checked;
          if(!els[key].disabled&&value!==data[key])update[key]=value;
        }
        if(Object.keys(update).length===1)return settingsMessage(root,tr('设置未变更。','No changes to save.'));
        reload.disabled=fields.disabled=true;settingsMessage(root,tr('正在保存…','Saving…'));
        try{
          const saved=await api('storage',update);
          if(!root.isConnected||!dialog.open)return;
          settingsMessage(root,tr('运行设置已保存。','Settings saved.'));await refresh(saved);
        }catch(e){
          els.redisEnabled.checked=redisEnabled;els.cacheEnabled.checked=cacheEnabled;els.redisEnabled.onchange();throw e;
        }finally{reload.disabled=fields.disabled=false;}
      });
    }catch(e){options.innerHTML=hint(errorText(e));}finally{reload.disabled=false;}
  }
  reload.onclick=refresh;refresh();
}
function collectorSetup(){
  const command='runuser -u pem-collector -- /opt/pem-collector/venv/bin/python -B /opt/pem-collector/pem_collector.py --config /etc/pem-collector/collector.toml';
  const portField=(label,name,value)=>opField(label,name,value,'required min="1" max="65535"','number');
  const current=location.protocol==='https:'&&location.hostname.includes('.')&&!/^[\d.]+$/.test(location.hostname);
  return `<section data-pane="deploy">
    ${hint(tr('采集器在 Poste.io 所在主机上读取数据，主动上报给 PEM 管理后台。命令请在对应的 Compose 目录执行。','The collector reads data on the Poste.io host and reports to PEM Admin. Run commands in each Compose directory.'))}
    <form id="collectorConfig" autocomplete="off" novalidate>
    <div id="collectorInvalid" hidden><p role="status"></p><ul></ul></div>
    <details open><summary>${tr('1 · 基础设置','1 · Basic settings')}</summary>
    <div class="fields">
    ${choose(tr('部署位置','Hosts'),'layout',[['same',tr('同机 · 一份配置','Same host · one file')],['remote',tr('异机 · 两份配置','Separate hosts · two files')]],'remote')}
    ${choose(tr('上报方式','Transport'),'transport',[['https',tr('签名 HTTPS','Signed HTTPS')],['mtls',tr('直连 mTLS','Direct mTLS')]],'https')}</div>
    <h3>${tr('PEM 管理后台','PEM Admin')}</h3>
    <div class="fields">
    ${opField(tr('域名','Domain'),'webHost',current?location.hostname:'manager.example.com','required maxlength="253" spellcheck="false"')}
    ${portField(tr('HTTPS 端口','HTTPS port'),'webPublic',current&&location.port||443)}</div>
    ${choose(tr('上报地址','Reporting address'),'endpoint',[['shared',tr('跟随管理后台域名和端口','Use PEM Admin domain and port')],['dedicated',tr('独立域名','Dedicated domain')]],'shared')}
    <div class="fields" id="collectorEndpoint">
    ${opField(tr('上报主机','Reporting host'),'host','collector.example.com','required maxlength="253" spellcheck="false"')}
    ${portField(tr('上报端口','Reporting port'),'external',443)}
    ${opField(tr('后台主机 IPv4','Admin host IPv4'),'bind','10.0.0.10','required maxlength="15"')}</div>
    <p id="collectorRoute"></p>
    <h3>${tr('采集器','Collector')}</h3>
    <div class="fields">
    ${opField(tr('Poste.io 数据目录','Poste.io data directory'),'path','/home/Poste.io/data','required maxlength="512"')}
    ${choose(tr('容器只读挂载范围','Read-only container mounts'),'mounts',[
      ['all',tr('日志、队列与隔离区子目录','Log, queue and quarantine subdirectories')],
      ['logs',tr('仅日志子目录','Log subdirectories only')],
      ['root',tr('整个 Poste.io 数据目录','Entire Poste.io data directory')]],'all')}</div>
    ${hint(tr('这里只设置容器可以读取的目录。在「数据源」调整上报间隔、日志详情与预览权限；在「设置 → 功能模块」启用采集器。','This only sets which directories the container can read. Set the report interval, log details and preview access under Source. Enable the collector under Settings → Feature modules.'))}</details>
    <details><summary>${tr('高级设置 · 端口、目录与容器','Advanced · Ports, paths and containers')}</summary>
    <h3>${tr('PEM 管理后台','PEM Admin')}</h3><div class="fields">
    ${portField(tr('网页回环端口','Web loopback port'),'webPort',8007)}
    ${portField(tr('网页容器端口','Web container port'),'webInternal',8787)}
    ${portField(tr('上报宿主机端口','Report host port'),'published',8791)}
    ${portField(tr('上报容器端口','Report container port'),'port',8791)}
    ${opField(tr('管理后台服务名','Admin service name'),'managerService','PosteEmailManager','required maxlength="60"')}
    ${opField(tr('管理后台容器名','Admin container name'),'managerContainer','pem','required maxlength="64"')}
    ${opField(tr('数据目录（可写）','Data directory (writable)'),'dataDir','./data','required maxlength="240"')}
    ${opField(tr('访问策略目录','Policy directory'),'policyDir','./policy','required maxlength="240"')}</div>
    ${opField(tr('证书签发目录','Certificate issuance directory'),'tlsDir','./collector-tls','required maxlength="240"')}
    <h3>${tr('采集器','Collector')}</h3><div class="fields">
    ${opField(tr('采集器服务名','Collector service name'),'service','PEM-Collector','required maxlength="60"')}
    ${opField(tr('采集器容器名','Collector container name'),'container','collector','required maxlength="64"')}</div>
    ${opField(tr('采集器证书目录','Collector certificate directory'),'certDir',`./collector-${state.site}`,'required maxlength="240"')}
    <h3>${tr('镜像与容器配置','Image and container settings')}</h3>
    ${opField(tr('镜像','Image'),'image',typeof PEM_IMAGE==='string'?PEM_IMAGE:'','required maxlength="240"')}
    <div class="fields">
    ${opField(tr('管理后台网桥名称','Admin bridge name'),'network','pem','required maxlength="60"')}
    ${opField(tr('管理后台网桥子网','Admin bridge subnet'),'subnet','172.27.0.0/24','required maxlength="18"')}
    ${opField(tr('管理后台网桥网关','Admin bridge gateway'),'gateway','172.27.0.1','required maxlength="15"')}
    ${opField(tr('采集器网桥名称','Collector bridge name'),'collectorNetwork','pem-collector','required maxlength="60"')}
    ${opField(tr('采集器网桥子网','Collector bridge subnet'),'collectorSubnet','172.28.0.0/24','required maxlength="18"')}
    ${opField(tr('采集器网桥网关','Collector bridge gateway'),'collectorGateway','172.28.0.1','required maxlength="15"')}
    </div>
    ${hint(tr('采集器网桥默认随管理后台网桥调整；手动填写的值会保留。请避开宿主机已有的网桥和局域网网段。','The collector bridge follows the admin bridge by default and keeps custom values. Avoid existing Docker and LAN subnets on each host.'))}
    ${opButton(tr('恢复采集器网桥自动值','Restore automatic collector bridge values'),'collectorAutoNetwork')}
    <div class="fields">
    ${opField(tr('容器进程数上限','Process limit'),'pids',256,'required min="32" max="8192"','number')}
    ${opField(tr('临时目录容量（MiB）','Temporary space (MiB)'),'tmpSize',32,'required min="8" max="4096"','number')}
    ${opField(tr('单个容器日志文件大小（MiB）','Container log file size (MiB)'),'logSize',10,'required min="1" max="1024"','number')}
    ${opField(tr('容器日志文件数','Container log files'),'logCount',3,'required min="1" max="100"','number')}
    </div>${hint(tr('启动前在宿主机准备 access.json，可信代理应与实际回源地址一致。请核对网关并避开已有子网。','Prepare access.json on the host before startup. Verify the proxy address, gateway and subnet.'))}<div class="fields">
    ${choose(tr('重启策略','Restart policy'),'restart',[['unless-stopped','unless-stopped'],['always','always'],['on-failure','on-failure'],['no','no']],'unless-stopped')}</div>
    </details>
    <details><summary>${tr('2 · 签发证书与检查权限','2 · Issue certificates and check permissions')}</summary>
    ${hint(tr('两方加载同版镜像。用 root 在管理后台主机离线签发，记下 SHA-256 指纹。新增邮局时沿用签发目录和上报主机。','Load the same image on both hosts. Issue offline as root on the admin host. Record the SHA-256 fingerprint. Reuse the directory and reporting host for additional sites.'))}
    ${configBlock(tr('PEM 管理后台 · 签发证书','PEM Admin · Issue certificates'),'issue')}
    <p id="collectorTransfer"></p>
    ${configBlock(tr('采集器 · 检查证书和目录','Collector · Check certificates and directories'),'permissions')}
    ${hint(tr('采集器以 UID 10001 运行。只需授予它路径遍历、所选目录和新增文件的读取权限，保留 Poste 原属主。','UID 10001 needs traversal and read access to selected directories and incoming files. Preserve Poste ownership.'))}</details>
    <details><summary>${tr('3 · 保存完整 docker-compose.yml','3 · Save complete docker-compose.yml')}</summary>
    ${hint(tr('同机保存一份；异机在各自独立目录保存。现有 PEM 请保留原数据卷、密钥和数据库配置，按需合并。Poste.io 继续使用原有部署。','Use one file on a shared host or one per host in dedicated directories. For an existing PEM instance, merge while preserving its data, keys and database settings. Keep Poste.io in its own deployment.'))}
    ${configBlock('docker-compose.yml','manager')}
    ${configBlock(tr('采集器 · docker-compose.yml','Collector · docker-compose.yml'),'mail')}</details>
    <details><summary>${tr('4 · 启动 PEM 管理后台与配置 Caddy','4 · Start PEM Admin and configure Caddy')}</summary>
    <p id="collectorPolicy"></p>
    ${configBlock('access.json','access')}
    ${configBlock(tr('PEM 管理后台 · 校验并启动','PEM Admin · Validate and start'),'managerUp')}
    ${configBlock('Caddyfile','caddy')}
    ${hint(tr('合并配置并重载 Caddy，在「数据源」确认上报接口运行中。异机直连仅放行采集器来源 IP，HTTPS 回源端口仅限本机。','Merge the configuration, reload Caddy and check the listener under Source. Restrict remote mTLS to the collector IP and HTTP upstreams to loopback.'))}</details>
    <details><summary>${tr('5 · 绑定指纹与启动采集器','5 · Pair and start the collector')}</summary>
    ${configBlock(tr('采集器 · 核对客户端指纹','Collector · Verify the client fingerprint'),'fingerprint')}
    ${hint(tr('与第 2 步一致后，在「数据源 → 主动推送」绑定这 64 位指纹，再回这里启动。','Compare with step 2. Pair the 64-digit fingerprint under Source → Push, then return to start the service.'))}
    ${opButton(tr('去绑定指纹','Go to pairing'),'goPair')}
    ${configBlock(tr('采集器 · 验证同步并启动','Collector · Test sync and start'),'run')}
    ${hint(tr('返回数据源刷新，确认在线、目录可读及最后上报。TLS 失败检查主机名、CA、证书有效期与两端时钟；拒绝访问检查 SITE 和指纹。','Refresh Source to check online status, readable folders and last report. For TLS errors check hostname, CA, expiry and clocks. For denied access check SITE and fingerprint.'))}</details>
    <details><summary>${tr('其他方式 · docker run','Alternative · docker run')}</summary>
    ${hint(tr('分别在对应主机准备网桥；已有同名网桥时，请先用 docker network inspect 核对驱动、子网、网关及内部网络模式。将下列 PEM 运行参数放在镜像名前，合并已有同类选项。','Prepare each bridge on its respective host. If a bridge already exists, use docker network inspect to verify its driver, subnet, gateway and internal mode. Put the PEM options before the image and merge any corresponding existing options.'))}
    ${configBlock(tr('PEM 管理后台 · 创建管理网桥','PEM Admin · Create admin bridge'),'dockerAdminBridge')}
    ${configBlock(tr('采集器 · 创建采集网桥','Collector · Create collector bridge'),'dockerCollectorBridge')}
    ${configBlock(tr('PEM 管理后台 · 运行参数','PEM Admin · Runtime options'),'listener')}
    ${configBlock(tr('PEM 管理后台 · 容器启动后连接采集网桥','PEM Admin · Connect to collector bridge after starting the container'),'dockerConnect')}
    ${configBlock(tr('采集器 · 查看指纹','Collector · Fingerprint'),'dockerFingerprint')}
    ${configBlock(tr('采集器 · 绑定后验证并运行','Collector · Verify and start after pairing'),'dockerRun')}</details>
    <details><summary>${tr('非容器部署 · systemd','Native deployment · systemd')}</summary>
    <h3>${tr('1. PEM 管理后台','1. PEM Admin')}</h3>
    <p id="collectorNative"></p>
    ${configBlock('settings.toml','console')}
    <h3>${tr('2. 采集器','2. Collector')}</h3>
    ${hint(tr('将项目和虚拟环境部署到 /opt/pem-collector。按 deploy/collector.example.toml 配置。创建 pem-collector 系统用户和同名组，授予配置及证书读取权、私钥属主权限 0600、数据目录只读及遍历权限。','Deploy the project and venv in /opt/pem-collector. Follow deploy/collector.example.toml. Create the pem-collector user and group. Grant read access to config and certificates, ownership of the 0600 key, and read/traverse access to mail data.'))}
    ${hint(tr('非容器部署时请在第 1 步将数据目录改为绝对路径（如 /home/Poste.io/data），并按示例路径放置或重命名证书。','For native deployment, set an absolute data directory in step 1 (e.g. /home/Poste.io/data) and place or rename the certificates to match these paths.'))}
    ${configBlock('/etc/pem-collector/collector.toml','client')}
    <h3>${tr('3. 核对并绑定指纹','3. Verify and pair')}</h3><pre>${command} --fingerprint</pre>
    ${hint(tr('在 Poste 执行命令，在「数据源」核对站点并绑定输出的 SHA-256 指纹。','Run on Poste. Verify the site under Source and pair the SHA-256 fingerprint.'))}
    <h3>${tr('4. 单次验证成功后安装并启动服务','4. After a successful single run, install and start the service')}</h3>
    <pre>cd /opt/pem-collector\n${command} --once</pre>
    <pre>install -m 0644 deploy/pem-collector.service /etc/systemd/system/\nsystemctl daemon-reload\nsystemctl enable --now pem-collector\nsystemctl status pem-collector --no-pager\njournalctl -u pem-collector -n 30 --no-pager</pre>
    ${hint(tr('修改配置后执行 systemctl restart pem-collector，刷新状态核对最后上报时间和目录权限。','After configuration changes run systemctl restart pem-collector. Refresh status to check the last report and directory access.'))}</details></form></section>`;
}
function collectorStatus(data){
  const titles={'log/auth':tr('登录日志','Login logs'),'log/delivery':tr('投递日志','Delivery logs'),'queue/smtp':tr('SMTP 队列','SMTP queue'),'queue/submission':tr('提交队列','Submission queue'),quarantine:tr('隔离区','Quarantine')};
  const modes={push:tr('主动推送','Push'),ssh:'SSH',local:tr('本机只读目录','Local read-only directory'),off:tr('停用','Off')};
  const row=(label,value)=>`<div class="item"><span>${esc(label)}</span>${value}</div>`;
  const online=data.listener&&data.online;
  const connection=!data.fingerprint?tr('未绑定','Unpaired'):!data.listener?tr('等待上报接口','Waiting for listener'):online?tr('在线','Online'):data.lastSeen?tr('离线','Offline'):tr('等待首次上报','Waiting for first report');
  return row(tr('当前数据源','Current source'),stamp(modes[data.mode],data.mode==='off'?'neutral':'ok'))+Object.entries(data.folders||{}).map(([k,v])=>row(titles[k]||k,stamp(v?tr('目录可读','Readable'):tr('目录不可读','Unreadable'),v?'ok':'warning'))).join('')+
    row(tr('管理后台上报接口','PEM Admin listener'),stamp(data.listener?[data.httpsListener&&tr('签名 HTTPS','Signed HTTPS'),data.mtlsListener&&'mTLS'].filter(Boolean).join(' / ')||tr('运行中','Running'):tr('未运行 · 可先绑定','Stopped · Pairing available'),data.listener?'ok':'neutral'))+
    row(tr('采集器','Collector'),stamp(connection,online?'ok':data.fingerprint?'warning':'neutral'))+
    (data.fingerprint?`<code>${esc(data.fingerprint)}</code>`+
      row('Collector',esc(data.version||'—')+' · '+(data.details?tr('协议详情已开启','Protocol details enabled'):tr('协议详情关闭','Protocol details off')))+
      row(tr('实际上报间隔','Reported interval'),data.interval?esc(data.interval)+tr(' 秒',' s'):'—')+
      row(tr('预览授权','Preview access'),stamp(data.preview?tr('已授权','Granted'):tr('未授权','Not granted'),data.preview?'ok':'neutral'))+
      row(tr('最后上报','Last report'),time(data.lastSeen*1000))+
      row(tr('最后同步','Last sync'),time(data.lastSync*1000))+
      row(tr('记录 / 跳过','Rows / Skipped'),`${esc(data.rows)} / ${esc(data.skipped)}`)+
      hint(tr(`缓存保留 ${data.cacheDays} 天。采集器离线时仅可查看已有缓存，数据可能已过期。`,`Cache retention: ${data.cacheDays} days. When the collector is offline, only cached data is available and may be outdated.`)):'');
}
const syncKinds={mail:tr('邮局数据','Mail data'),health:tr('监控','Monitoring'),all:tr('全部','All')};
const syncFields={
  created:tr('创建时间','Created'),updated:tr('更新时间','Updated'),script:tr('Sieve 规则','Sieve script'),
  redirect_to:tr('转发目标','Forward to'),redirect_only:tr('仅转发','Forward only'),password_blocked:tr('密码锁定','Password blocked'),internal_only:tr('仅内部收发','Internal only'),
  storage_usage:tr('已用容量','Storage usage'),count_usage:tr('邮件数量','Message count'),count_limit:tr('邮件数量上限','Message limit'),
  name:tr('名称','Name'),address:tr('邮箱地址','Email address'),email:tr('邮箱地址','Email address'),domain:tr('域名','Domain'),
  disabled:tr('停用状态','Disabled status'),enabled:tr('启用状态','Enabled status'),super_admin:tr('超级管理员','Super admin'),domain_admin:tr('域管理员','Domain admin'),
  storage_limit:tr('存储配额','Storage quota'),storage_used:tr('已用空间','Storage used'),storage:tr('存储','Storage'),quota:tr('容量上限','Quota'),
  copy_to_sent:tr('保留已发送副本','Save sent copy'),strict_from_disabled:tr('严格 From 校验','Strict From check'),discard:tr('丢弃来信','Discard incoming mail'),
  aliases:tr('别名','Aliases'),forward:tr('转发','Forwarding'),sieve:tr('过滤规则','Filters'),last_login:tr('最后登录','Last login'),
  api:tr('管理 API','Admin API'),ms:tr('响应时间','Response time'),report:tr('监控报告','Monitoring report'),detail:tr('详情','Details'),
  status:tr('状态','Status'),summary:tr('摘要','Summary'),instance:tr('实例信息','Instance'),version:tr('版本','Version'),services:tr('组件状态','Services'),
  inventory:tr('邮局规模','Inventory'),domains:tr('域名数','Domains'),mailboxes:tr('邮箱数','Mailboxes'),queue:tr('投递队列','Queue'),
  today:tr('今日邮件活动','Mail activity today'),certificate:tr('证书','Certificate'),used_percent:tr('使用率','Usage'),free_bytes:tr('可用空间','Free space')
};
function syncTime(seconds){return seconds?esc(time(seconds*1000)):tr('暂无','None');}
function syncStatus(data){
  return ['mail','health'].map(kind=>{
    const info=data[kind],active=data.running&&(data.kind===kind||data.kind==='all');
    const paused=state.settings[kind==='mail'?'sync':'refresh']===0;
    const status=active?stamp(tr('进行中','In progress'),'warning'):paused?stamp(tr('已暂停','Paused'),'neutral'):stamp(tr('定时运行','Scheduled'));
    return `<div><div class="between"><strong>${syncKinds[kind]}</strong>${status}</div>
      <small>${tr('上次同步时间','Last attempt')} · ${syncTime(info.lastAttempt)}</small>
      ${kind==='mail'?`<small>${tr('本地数据更新时间','Last snapshot')} · ${syncTime(info.lastSnapshot??info.lastSuccess)}</small>`:''}
      <small>${tr('最近一次成功同步','Last full success')} · ${syncTime(info.lastSuccess)}</small>
      <small>${tr('下次同步','Next sync')} · ${syncTime(info.next)}</small>
      ${info.error?`<small class="error">${typeof info.error==='string'?esc(info.error):tr('同步未完成，请查看同步日志。','Sync incomplete. See the sync log.')}</small>`:''}</div>`;
  }).join('');
}
function syncRecord(run,expanded){
  const reasons={initial:tr('初始同步','Initial'),timer:tr('定时','Scheduled'),manual:tr('手动','Manual'),write:tr('写入后','After write')};
  const actions={add:tr('新增','Added'),update:tr('更新','Updated'),remove:tr('删除','Removed')};
  const objects={domain:tr('域名','Domain'),mailbox:tr('邮箱','Mailbox'),health:syncKinds.health};
  const changed=run.added+run.updated+run.removed>0;
  const status=run.status==='failed'?stamp(tr('失败','Failed'),'critical'):run.status==='partial'?stamp(tr('部分完成','Partial'),'warning'):
    changed?stamp(tr('有更新','Updated')):stamp(tr('无更新','No changes'),'neutral');
  const counts=`${actions.add} ${esc(run.added)} · ${actions.update} ${esc(run.updated)} · ${actions.remove} ${esc(run.removed)}`;
  const value=v=>v==null?'—':typeof v==='boolean'?(v?tr('是','Yes'):tr('否','No')):String(v);
  const fields=change=>change.fields.map(key=>{
    const label=String(key).split('.').map(k=>Object.hasOwn(syncFields,k)?syncFields[k]:k).join(' · ');
    const diff=change.values?.[key];
    return Array.isArray(diff)?`${label}: ${value(diff[0])} → ${value(diff[1])}`:label;
  }).join(tr('、',', '));
  return `<article class="sync-run"><div class="between"><strong>${esc(syncKinds[run.kind])} · ${esc(reasons[run.reason])}</strong>${status}</div>
    <small>${tr('开始','Started')} ${syncTime(run.started)} · ${tr('结束','Finished')} ${syncTime(run.finished)} · ${esc(run.ms)} ms</small>
    ${run.error?`<p class="error">${esc(run.error)}</p>`:''}
    ${run.changes.length||run.truncated?`<details data-run="${esc(run.id)}" ${expanded?'open':''}><summary>${counts}</summary>
      ${run.changes.map(c=>`<div class="sync-change">${esc(actions[c.action])} · ${esc(objects[c.kind])} <strong>${esc(c.name)}</strong>
        ${c.fields.length?`<small>${tr('字段','Fields')} · ${esc(fields(c))}</small>`:''}</div>`).join('')}
      ${run.truncated?hint(tr('仅展示部分变更，以上计数包含全部变更。','Only some changes are listed. Counts include all changes.')):''}</details>`:`<small>${counts}</small>`}</article>`;
}
function syncControls(log=false){
  return `<div class="sync-status" role="status">${hint(tr('正在读取同步状态…','Loading sync status…'))}</div>
    <div class="sync-actions"><strong>${tr('立即同步','Sync now')}</strong><div class="row">${['all','mail','health'].map(k=>`<button type="button" data-sync-kind="${k}">${syncKinds[k]}</button>`).join('')}</div>
      ${opButton(log?tr('刷新日志','Refresh log'):tr('查看同步日志','View sync log'),log?'syncRefresh':'syncLog')}</div>
    <small class="sync-message" role="status"></small>`;
}
async function runSync(kind='all'){
  const result=await api('sync',{kind});
  watchSync(300);
  const text=tr(`${syncKinds[kind]}同步已排队。`,`${syncKinds[kind]} sync queued.`);
  notify(text);
  document.querySelectorAll('.sync-message').forEach(el=>el.textContent=text);
  return result;
}
function bindSyncControls(root){
  const buttons=root.querySelectorAll('[data-sync-kind]');
  buttons.forEach(btn=>btn.onclick=async()=>{
    buttons.forEach(b=>b.disabled=true);
    const out=root.querySelector('.sync-message');out.textContent=tr('正在提交…','Submitting…');
    try{await runSync(btn.dataset.syncKind);}catch(e){out.textContent=errorText(e);}
    finally{buttons.forEach(b=>b.disabled=false);}
  });
}
let syncRequest=0;
async function syncUpdated(){
  const panel=$('#syncPanel'),log=$('#syncLog');
  if(!panel&&!log)return;
  const request=++syncRequest,page=Number(log?.dataset.page||1);
  const roots=[panel,log].filter(Boolean);
  try{
    const filters=log?.filterParams()||'';
    const data=await api(`sync?page=${page}&${filters}`);
    if(request!==syncRequest)return;
    const status=syncStatus(data);
    for(const root of roots){
      if(!root.isConnected)continue;
      root.querySelector('.sync-status').innerHTML=status;
      root.querySelector('.sync-message').textContent=data.running?tr(`${syncKinds[data.kind]||''}同步进行中…`,`${syncKinds[data.kind]||''} sync in progress…`):'';
    }
    if(!log?.isConnected)return;
    const list=log.querySelector('.sync-list');
    if(log.dataset.shown&&(log.dataset.shown!==String(data.page)||log.dataset.applied!==filters))list.scrollIntoView({block:'start'});
    log.dataset.applied=filters;
    list.innerHTML=data.runs.map((run,i)=>`<div class="log-entry">${syncRecord({...run,changes:[],truncated:false},false)}<button type="button" data-run="${i}">${tr('详情','Details')}</button></div>`).join('')||hint(tr('暂无同步记录。','No sync history yet.'));
    list.querySelectorAll('button[data-run]').forEach(btn=>btn.onclick=()=>logWindow(tr('同步详情','Sync details'),syncRecord(data.runs[Number(btn.dataset.run)],true)));
    log.dataset.page=log.dataset.shown=String(data.page);log.dataset.more=String(data.more);
    log.querySelector('[data-op=syncPrev]').disabled=data.page<=1;
    log.querySelector('[data-op=syncNext]').disabled=!data.more;
    log.querySelector('.sync-page').innerHTML=`<span>${data.page}${data.last_page?' / '+data.last_page:''}</span>${pageJump(data.page,data.last_page,data.more)}`;
    bindJump(log,n=>{log.dataset.page=n;syncUpdated();});
  }catch(e){
    if(request!==syncRequest)return;
    for(const root of roots){
      if(!root.isConnected)continue;
      const status=root.querySelector('.sync-status');
      if(!status.querySelector('strong'))status.replaceChildren();
      root.querySelector('.sync-message').textContent=errorText(e);
    }
    if(log?.isConnected){
      log.dataset.page=log.dataset.shown||'1';
      log.querySelector('[data-op=syncPrev]').disabled=Number(log.dataset.page)<=1;
      log.querySelector('[data-op=syncNext]').disabled=log.dataset.more!=='true';
    }
  }
}
function syncLogPage(view){
  view.innerHTML=`<section class="panel" id="syncLog" data-page="1"><strong>${esc(state.server)}</strong>${syncControls(true)}
    <div class="row log-fields sync-filter">${dateRange()}${choose(tr('任务','Task'),'kind',[['',tr('全部','All')],['mail',syncKinds.mail],['health',syncKinds.health]],'')}<input name="query" type="search" maxlength="200" placeholder="${tr('搜索对象或变更','Object or change')}">${opButton(tr('筛选','Filter'),'syncFilter')}</div>
    <div class="sync-list log-scroll"></div></section>`;
  const log=view.querySelector('#syncLog');bindSyncControls(log);
  insertPager(log.querySelector('.sync-list'),`<div class="row sync-pager">${opButton(tr('上一页','Previous'),'syncPrev')}<small class="sync-page"></small>${opButton(tr('下一页','Next'),'syncNext')}</div>`);
  const memory=filterMemory('syncLog'),saved=memory.read();
  const kind=log.querySelector('[name=kind]'),query=log.querySelector('[name=query]');
  if(['mail','health'].includes(saved.kind))kind.value=saved.kind;
  query.value=filterText(saved.query,200);
  let range=filterRange(saved.range),applied={kind:kind.value,query:query.value};
  const filter=()=>{
    applied={kind:kind.value,query:query.value.trim()};
    memory.write({...applied,range});log.dataset.page=1;syncUpdated();
  };
  const renderRange=bindRange(log,value=>{range=value;filter();});
  log.filterParams=()=>new URLSearchParams({...applied,...renderRange(range)}).toString();
  log.querySelector('[data-op=syncFilter]').onclick=filter;
  query.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)filter();};
  log.querySelector('[data-op=syncRefresh]').onclick=syncUpdated;
  for(const [op,step] of [['syncPrev',-1],['syncNext',1]]){
    const btn=log.querySelector(`[data-op=${op}]`);btn.disabled=true;
    btn.onclick=()=>{
      log.dataset.page=String(Number(log.dataset.page)+step);
      log.querySelectorAll('.sync-pager button').forEach(b=>b.disabled=true);
      return syncUpdated();
    };
  }
  return syncUpdated();
}
function preferencesPage(view){
  const s=state.settings;
  view.innerHTML=`<div class="pref-grid" id="settingsSource">
    <div class="pref-column pref-wide">${modulesPanel()}</div>
    <div class="pref-column">${securityPanels()}${databasePanel()}
    <section class="panel"><h2>${tr('网页标题','Page title')}</h2>
    ${hint(tr('登录前后均可见，最多 100 个字符。留空恢复默认标题。','Visible before and after sign-in. Up to 100 characters. Leave blank to restore the default.'))}
    <form id="pageTitle">${opField(tr('浏览器标签页标题','Browser tab title'),'title',state.title,'maxlength="100"')}${submit(tr('保存标题','Save title'))}</form></section>
    </div>
    <div class="pref-column">${sitePanel()}${connectionPanel()}
    <section class="panel" id="syncPanel"><h2>${icon('refresh')}${tr('定时同步','Scheduled sync')}</h2>
    ${hint(tr('后台服务按计划从当前邮局读取数据并写入本地数据库，关闭浏览器后仍会继续。填 0 可分别暂停对应任务。','The background service saves data from this server to the local database on schedule, even when the browser is closed. Set either interval to 0 to pause that task.'))}
    <form id="preferences"><div class="fields">${opField(tr('邮局数据（秒）','Mail data (seconds)'),'sync',s.sync??300,'min="0" max="86400" required','number')}${opField(tr('监控（秒）','Monitoring (seconds)'),'refresh',s.refresh??60,'min="0" max="3600" required','number')}</div>
    ${hint(tr('邮局数据：60–86400 秒，默认 300 秒。监控：15–3600 秒，默认 60 秒。','Mail data: 60–86400 seconds, default 300. Monitoring: 15–3600 seconds, default 60.'))}
    ${submit(tr('保存同步间隔','Save intervals'))}</form>${syncControls()}</section>
    ${networkPanel()}
    <section class="panel"><h2>${icon('globe')}${tr('界面语言','Display language')}</h2>${languageForm()}</section></div></div>`;
  organizeSettings(view);
  pemSite.picker($('#siteSelect'),state,'/');
  bindModules(view);
  bindMaintenance(view);
  const panel=view.querySelector('#syncPanel');bindSyncControls(panel);
  panel.querySelector('[data-op=syncLog]').onclick=()=>show('syncLog');
  handleForm(panel.querySelector('#preferences'),async (data,form)=>{
    const sync=Number(data.sync),refresh=Number(data.refresh);
    if(sync>0&&sync<60)throw new Error(tr('邮局数据间隔请填 0 或 60–86400 秒。','Enter 0 or 60–86400 seconds for mail data.'));
    if(refresh>0&&refresh<15)throw new Error(tr('监控间隔请填 0 或 15–3600 秒。','Enter 0 or 15–3600 seconds for monitoring.'));
    const settings=await api('preferences',{refresh,sync});
    if(!form.isConnected)return;
    state.settings=settings;
    notify(tr('同步间隔已保存。','Sync intervals saved.'));
    await syncUpdated();
  });
  syncUpdated();
}
const collectorIPv4=x=>/^(?:\d{1,3}\.){3}\d{1,3}$/.test(x)&&x.split('.').every(n=>String(Number(n))===n&&Number(n)<=255)&&x!=='0.0.0.0';
const collectorAddress=ip=>ip.split('.').reduce((v,n)=>v*256+Number(n),0);
const collectorIP=address=>[24,16,8,0].map(shift=>(address>>>shift)&255).join('.');
function collectorCIDR(value){
  const match=/^([0-9.]+)\/([89]|[12]\d|30)$/.exec(value);
  if(!match||!collectorIPv4(match[1]))return null;
  const start=collectorAddress(match[1]),size=2**(32-Number(match[2]));
  return {start,end:start+size,aligned:start%size===0};
}
function collectorBridgeSubnet(admin,reportHost){
  const pools=['172.16.0.0/12','10.0.0.0/8','192.168.0.0/16'].map(collectorCIDR);
  const local=admin?.aligned?pools.find(pool=>pool.start<=admin.start&&admin.end<=pool.end):null;
  const report=collectorIPv4(reportHost)?collectorAddress(reportHost):null;
  const occupied=[admin?.aligned?admin:null,report===null?null:{start:report,end:report+1}].filter(Boolean);
  const align=n=>Math.ceil(n/256)*256;
  for(const pool of [local,...pools.filter(pool=>pool!==local)].filter(Boolean)){
    const next=pool===local?align(admin.start)+(pool.end-pool.start>65536?65536:256):pool===pools[0]?collectorAddress('172.28.0.0'):pool.start;
    const preferred=next<pool.end?next:pool.start;
    for(const [from,to] of [[preferred,pool.end],[pool.start,preferred]]){
      for(let start=from;start<to;){
        const conflict=occupied.find(range=>start<range.end&&range.start<start+256);
        if(!conflict)return `${collectorIP(start)}/24`;
        start=align(conflict.end);
      }
    }
  }
}
function collectorDocker(d,site){
  const same=d.layout==='same',https=d.transport==='https',internal=same&&!https;
  const {service,managerService:manager,network,collectorNetwork,image,certDir:dir,tlsDir,dataDir,path}=d;
  const web=d.webHost.toLowerCase();
  const webPort=Number(d.webPort),webInternal=Number(d.webInternal),webPublic=Number(d.webPublic);
  const shared=https&&d.endpoint==='shared';
  const host=shared?web:(d.host||'').toLowerCase();
  const port=Number(d.port),published=Number(d.published),external=shared?webPublic:internal?port:Number(d.external);
  const dns=x=>x.length<=253&&x.includes('.')&&!/^[\d.]+$/.test(x)&&x.split('.').every(s=>/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(s));
  const nonLoopback=x=>collectorIPv4(x)&&!x.startsWith('127.');
  const pathError=x=>{
    if(!x?.startsWith('/')&&!x?.startsWith('./'))return tr('目录路径须以 / 或 ./ 开头。','The directory path must start with / or ./.');
    if(x.endsWith('/'))return tr('请填写目录并去掉结尾的斜杠。','Enter a directory and remove the trailing slash.');
    if(/[,:'"$\\\x00-\x1f]/.test(x))return tr('目录路径不能包含逗号、冒号、引号、美元符号、反斜杠或控制字符。','Paths cannot contain commas, colons, quotes, dollar signs, backslashes or control characters.');
    if(x.split('/').slice(1).some(s=>!s||s.trim()!==s||s==='.'||s==='..'))return tr('请去掉空路径段、.、.. 及路径段两端的空白。','Remove empty, . and .. segments and spaces at the ends of path segments.');
  };
  const overlaps=(a,b)=>a===b||a.startsWith(b+'/')||b.startsWith(a+'/');
  const errors={};
  const invalid=(field,reason,example)=>{errors[field]??={reason,example};};
  const option=(field,values,example)=>{
    if(!values.includes(d[field]))invalid(field,tr('请选择列表中的选项。','Select an option from the list.'),example);
  };
  option('layout',['same','remote'],tr('异机','Separate hosts'));
  option('transport',['https','mtls'],tr('签名 HTTPS','Signed HTTPS'));
  if(https)option('endpoint',['shared','dedicated'],tr('跟随管理后台域名和端口','Use PEM Admin domain and port'));
  option('mounts',['all','logs','root'],tr('日志、队列与隔离区子目录','Log, queue and quarantine subdirectories'));
  option('restart',['always','unless-stopped','on-failure','no'],'unless-stopped');
  if(!/^(?:default|[a-f0-9]{16})$/.test(site))invalid('site',tr('当前站点标识无效，请重新选择邮局。','The current site ID is invalid. Select the mail server again.'),'default');
  const collectorNetworkExample=network==='pem-collector'?'pem-collector-net':'pem-collector';
  const names=[['managerService',60,'PosteEmailManager'],['service',60,'PEM-Collector'],['managerContainer',64,'pem'],['container',64,'collector'],['network',60,'pem'],['collectorNetwork',60,collectorNetworkExample]];
  for(const [field,max,example] of names){
    if(!/^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(d[field])||!d[field]||d[field].length>max)invalid(field,tr(`须以字母或数字开头，最多 ${max} 个字符；仅可用字母、数字、点、下划线和连字符。`,`Start with a letter or digit. Use up to ${max} letters, digits, dots, underscores or hyphens.`),example);
  }
  const distinctNames=(a,b,reason,first,second)=>{
    if(d[a]!==d[b])return;
    invalid(a,reason,d[b]===first?`${first}-admin`:first);
    invalid(b,reason,d[a]===second?`${second}-agent`:second);
  };
  distinctNames('managerService','service',tr('管理后台与采集器的服务名不能相同。','The admin and collector service names must differ.'),'PosteEmailManager','PEM-Collector');
  distinctNames('managerContainer','container',tr('管理后台与采集器的容器名不能相同。','The admin and collector container names must differ.'),'pem','collector');
  for(const [field,example] of [['network','pem'],['collectorNetwork',collectorNetworkExample]]){
    if(['default','host','bridge','none','ingress','docker_gwbridge'].includes(d[field]?.toLowerCase()))invalid(field,tr('此名称保留给 Docker 网络，请另取网桥名。','This name is reserved for Docker networking. Choose a different bridge name.'),example);
  }
  if(network?.toLowerCase()===collectorNetwork?.toLowerCase())invalid('collectorNetwork',tr('采集器与管理后台的网桥名称不能相同。','The collector and admin bridge names must differ.'),collectorNetworkExample);
  const validImage=x=>x.length<=240&&/^(?:[a-z0-9][a-z0-9.-]*(?::\d+)?\/)?[a-z0-9]+(?:[._-]+[a-z0-9]+)*(?:\/[a-z0-9]+(?:[._-]+[a-z0-9]+)*)*(?::[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}|@sha256:[a-fA-F0-9]{64})$/.test(x);
  if(!validImage(image)){
    const example=typeof PEM_IMAGE==='string'&&validImage(PEM_IMAGE)?PEM_IMAGE:'posteemailmanager:latest';
    invalid('image',tr('请输入带标签或 SHA-256 摘要的镜像引用（最多 240 个字符），不要包含空格。','Enter an image reference with a tag or SHA-256 digest, up to 240 characters and without spaces.'),example);
  }
  const pathInfo={
    path:[tr('Poste.io 数据目录','Poste.io data directory'),'/home/Poste.io/data',512],
    certDir:[tr('采集器证书目录','Collector certificate directory'),`./collector-${site}`,240],
    tlsDir:[tr('证书签发目录','Certificate issuance directory'),'./collector-tls',240],
    dataDir:[tr('后台数据目录','Admin data directory'),'./data',240],
    policyDir:[tr('访问策略目录','Policy directory'),'./policy',240]
  };
  const validPaths=new Set();
  for(const [field,[,example,max]] of Object.entries(pathInfo)){
    const reason=pathError(d[field]);
    if(reason)invalid(field,reason,example);
    else if(d[field].length>max)invalid(field,tr(`目录路径最多 ${max} 个字符。`,`The directory path can contain up to ${max} characters.`),example);
    else validPaths.add(field);
  }
  const separate=(a,b)=>{
    if(!validPaths.has(a)||!validPaths.has(b)||!overlaps(d[a],d[b]))return;
    for(const [field,other] of [[a,b],[b,a]]){
      const [label]=pathInfo[other],example=pathInfo[field][1];
      invalid(field,tr(`不得与「${label}」相同或互为父子目录。`,`Must be separate from ${label}, with neither path inside the other.`),overlaps(example,d[other])?`./pem-${field.toLowerCase()}-separate`:example);
    }
  };
  separate('tlsDir','dataDir');separate('path','certDir');
  separate('policyDir','tlsDir');separate('policyDir','dataDir');
  if(same){
    separate('dataDir','path');separate('dataDir','certDir');separate('tlsDir','path');
    if(dir!==`${tlsDir}/${site}`)separate('certDir','tlsDir');
    separate('policyDir','path');separate('policyDir','certDir');
  }
  const domainMessage=tr('只填写完整域名；请去掉协议、端口、路径和结尾的点。','Enter a fully qualified domain without a scheme, port, path or trailing dot.');
  if(!dns(web))invalid('webHost',domainMessage,'manager.example.com');
  if(!shared&&!dns(host)){
    if(https||same)invalid('host',domainMessage,https?'collector.example.com':'collector.pem.internal');
    else if(!nonLoopback(host))invalid('host',tr('异机直连须填写可达的域名或非回环 IPv4 地址，不含协议或端口。','Enter a reachable domain or non-loopback IPv4 address for remote mTLS, without a scheme or port.'),'10.0.0.10');
  }
  if(https&&!shared&&host===web)invalid('host',tr('独立上报域名必须与管理后台域名不同。','The dedicated reporting domain must differ from the admin domain.'),web==='collector.example.com'?'reports.example.com':'collector.example.com');
  if(internal&&[service,d.container].some(name=>name?.toLowerCase()===host))invalid('host',tr('同机 mTLS 上报别名不能与采集器的服务名或容器名相同。','The same-host mTLS reporting alias must differ from the collector service and container names.'),'reports.pem.internal');
  if(!same&&!https&&!nonLoopback(d.bind))invalid('bind',tr('请输入后台主机的实际 IPv4 地址，不能用回环地址或 0.0.0.0。','Enter the admin host’s actual IPv4 address. Loopback and 0.0.0.0 are invalid.'),'10.0.0.10');
  const reportPort=https?8791:8790;
  const ports={
    webPublic:[tr('HTTPS 端口','HTTPS port'),443],webPort:[tr('网页回环端口','Web loopback port'),8007],
    webInternal:[tr('网页容器端口','Web container port'),8787],port:[tr('上报容器端口','Report container port'),reportPort],
    ...internal?{}:{published:[tr('上报宿主机端口','Report host port'),reportPort]},
    ...shared||internal?{}:{external:[tr('上报端口','Reporting port'),https?443:reportPort]}
  };
  for(const [field,min,max,example] of [...Object.entries(ports).map(([key,[,n]])=>[key,1,65535,n]),['pids',32,8192,256],['tmpSize',8,4096,32],['logSize',1,1024,10],['logCount',1,100,3]]){
    const n=Number(d[field]);
    if(!Number.isInteger(n)||n<min||n>max)invalid(field,tr(`请输入 ${min}–${max} 之间的整数。`,`Enter a whole number from ${min} to ${max}.`),example);
  }
  const differentPorts=(a,b)=>{
    if(!ports[a]||!ports[b]||!Number(d[a])||Number(d[a])!==Number(d[b]))return;
    for(const [field,other] of [[a,b],[b,a]]){
      const [label]=ports[other],example=ports[field][1];
      invalid(field,tr(`不得与「${label}」相同。`,`Must differ from ${label}.`),Number(d[other])===example?example+1:example);
    }
  };
  differentPorts('webInternal','port');differentPorts('webPublic','webPort');
  differentPorts('published','webPort');differentPorts('published','webPublic');
  if(https&&!shared){differentPorts('external','webPort');differentPorts('external','published');}
  const {policyDir,subnet,gateway,collectorSubnet,collectorGateway}=d;
  const remoteReport=!same&&!https?host:'';
  const adminCIDR=collectorCIDR(subnet),senderCIDR=collectorCIDR(collectorSubnet);
  const senderExample=collectorBridgeSubnet(adminCIDR,remoteReport);
  const checkBridge=(subnetField,gatewayField,cidr,example)=>{
    if(!cidr)invalid(subnetField,tr('请输入 IPv4 子网，前缀长度为 /8–/30。','Enter an IPv4 subnet with a prefix length from /8 to /30.'),example);
    else if(!cidr.aligned)invalid(subnetField,tr('请填子网的起始网络地址。','Enter the starting network address of the subnet.'),example);
    const ip=d[gatewayField],gatewayExample=collectorIP((cidr?.aligned?cidr:collectorCIDR(example)).start+1);
    if(!collectorIPv4(ip))invalid(gatewayField,tr('请输入有效的 IPv4 地址。','Enter a valid IPv4 address.'),gatewayExample);
    else if(cidr?.aligned&&(collectorAddress(ip)<=cidr.start||collectorAddress(ip)>=cidr.end-1))invalid(gatewayField,tr('网关须是所填子网内的可用主机地址。','The gateway must be a usable host address in the configured subnet.'),gatewayExample);
  };
  checkBridge('subnet','gateway',adminCIDR,'172.27.0.0/24');
  checkBridge('collectorSubnet','collectorGateway',senderCIDR,senderExample);
  if(internal&&senderCIDR?.aligned&&senderCIDR.end-senderCIDR.start<8)invalid('collectorSubnet',tr('同机 mTLS 的采集器网桥须容纳管理后台和采集器，请使用 /29 或更大的子网。','The same-host mTLS bridge needs addresses for both services. Use a /29 or larger subnet.'),senderExample);
  if(adminCIDR?.aligned&&senderCIDR?.aligned&&adminCIDR.start<senderCIDR.end&&senderCIDR.start<adminCIDR.end)invalid('collectorSubnet',tr(`采集器子网不能与管理后台子网 ${subnet} 重叠。`,`The collector subnet must not overlap the admin subnet ${subnet}.`),senderExample);
  if(senderCIDR?.aligned&&collectorIPv4(remoteReport)&&collectorAddress(remoteReport)>=senderCIDR.start&&collectorAddress(remoteReport)<senderCIDR.end)invalid('collectorSubnet',tr(`上报地址 ${remoteReport} 落在采集器网桥子网内，请更换子网。`,`Reporting address ${remoteReport} is inside the collector bridge subnet. Choose a different subnet.`),senderExample);
  if(Object.keys(errors).length)return {errors};
  const tls='/etc/pem-collector',server=tlsDir+'/server';
  const folders=['log/auth','log/delivery'];
  if(d.mounts==='all')folders.push('queue/smtp','queue/submission','quarantine');
  const dataVolumes=d.mounts==='root'?[[path,'/data']]:folders.map(k=>[`${path}/${k}`,`/data/${k}`]);
  const volumes=[[dir,tls],...dataVolumes];
  const bind=([src,dst,ro=true])=>`      - '${src}:${dst}:${ro?'ro':'rw'}'`;
  const addressPort=(name,n)=>n===443?name:`${name}:${n}`;
  const webSite=addressPort(web,webPublic),reportSite=addressPort(host,external);
  const origin=`https://${webSite}`,destination=`https://${reportSite}`;
  const webPublish=`127.0.0.1:${webPort}:${webInternal}`,publish=`${https?'127.0.0.1':d.bind}:${published}:${port}`;
  const webEnv={PEM_ORIGIN:origin,PEM_BIND:'0.0.0.0',PEM_PORT:webInternal};
  const receiver=https?{
    PEM_COLLECTOR_HTTPS_HOST:host,PEM_COLLECTOR_HTTPS_BIND:'0.0.0.0',PEM_COLLECTOR_HTTPS_PORT:port
  }:{PEM_COLLECTOR_BIND:'0.0.0.0',PEM_COLLECTOR_PORT:port,PEM_COLLECTOR_CA:tls+'/ca.pem',PEM_COLLECTOR_CERT:tls+'/server.pem',PEM_COLLECTOR_KEY:tls+'/server.key'};
  const sender={PEM_COLLECTOR_TRANSPORT:d.transport,PEM_COLLECTOR_URL:destination,PEM_COLLECTOR_SITE:site,PEM_POSTE_DATA:'/data'};
  const env=obj=>Object.entries(obj).map(([k,v])=>`      ${k}: "${v}"`).join('\n');
  const base=(name,container,collector=false)=>`  '${name}':
    image: ${image}
    container_name: '${container}'${collector?'\n    command: ["collector"]':''}
    restart: "${d.restart}"
    user: "10001:10001"
    read_only: true
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=${+d.tmpSize}m
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    pids_limit: ${+d.pids}
    logging:
      driver: local
      options:
        max-size: "${+d.logSize}m"
        max-file: "${+d.logCount}"
    networks:
      '${collector?collectorNetwork:network}': {}${!collector&&internal?`
      '${collectorNetwork}':
        aliases: ["${host}"]`:''}`;
  const managerYaml=`${base(manager,d.managerContainer)}
    environment:
${env({...webEnv,PEM_DATA:'/var/lib/posteemailmanager',PEM_ACCESS_FILE:'/etc/pem/access.json'})}
      # ${tr('管理后台上报接口','Push listener')}
${env(receiver)}
    ports:
      - "${webPublish}"${internal?'':`\n      - "${publish}"`}
    volumes:
${bind([policyDir,'/etc/pem'])}
${bind([dataDir,'/var/lib/posteemailmanager',false])}${https?'':'\n'+bind([server,tls])}`;
  const collectorYaml=`${base(service,d.container,true)}
    environment:
${env(sender)}
    volumes:
${volumes.map(bind).join('\n')}`;
  const bridge=(name,range,ip,isolated=false)=>`  '${name}':
    name: '${name}'
    driver: bridge${isolated?'\n    internal: true':''}
    ipam:
      config:
        - subnet: ${range}
          gateway: ${ip}`;
  const adminBridge=bridge(network,subnet,gateway),senderBridge=bridge(collectorNetwork,collectorSubnet,collectorGateway,internal);
  const file=(services,networks)=>`services:
${services.join('\n\n')}

networks:
${networks.join('\n')}`;
  const createBridge=(name,range,ip,isolated=false)=>`docker network create --driver bridge${isolated?' --internal':''} --subnet ${range} --gateway ${ip} ${name}`;
  const files=https?['client.pem','client.key']:['ca.pem','client.pem','client.key'];
  const keyPaths=files.map(k=>`'${dir}/${k}'`);
  const preflight=[...keyPaths.map(k=>`test -f ${k}`),...dataVolumes.map(([src])=>`test -d '${src}'`)].join(' && ');
  const managerPaths=[`test -f '${policyDir}/access.json'`,`test -d '${dataDir}'`];
  if(!https)managerPaths.push(...['ca.pem','server.pem','server.key'].map(k=>`test -f '${server}/${k}'`));
  const source=src=>(src.startsWith('./')?'"$PWD"/':'')+`'${src}'`;
  const mount=([src,dst])=>`-v ${source(src)}:${dst}:ro`;
  const flags='docker run --user 10001:10001 --read-only --cap-drop=ALL --security-opt=no-new-privileges';
  const vars=obj=>Object.entries(obj).map(([k,v])=>`-e ${k}=${v}`).join(' ');
  const args=`--network ${collectorNetwork} ${volumes.map(mount).join(' ')} ${vars(sender)} ${image} collector`;
  const dc='docker compose -f docker-compose.yml',compose=`${dc} run --rm --no-deps ${service} collector`;
  const keys=keyPaths.join(' ');
  const reportRoute=`    handle /pem-collector/v1/* {
        reverse_proxy 127.0.0.1:${published} {
            header_up Host ${host}
            header_up -Cookie
            header_up -Authorization
            header_down -Set-Cookie
        }
    }`;
  const caddy=`${webSite} {
${shared?reportRoute+'\n':''}    handle {
        reverse_proxy 127.0.0.1:${webPort} {
            header_up X-Forwarded-For {remote_host}
        }
    }
}${https&&!shared?`

${reportSite} {
${reportRoute}
    handle {
        respond 404
    }
}`:''}`;
  return {
    destination,host,origin,caddy,
    access:JSON.stringify({trusted_proxies:[`${gateway}/32`],allow_lan:true,allow:[],deny:[]},null,2),
    issue:`install -d -m 0700 -o 10001 -g 10001 '${dataDir}' '${tlsDir}' &&
${flags} --rm --network none -v ${source(tlsDir)}:/out:rw ${image} python collector_certs.py ${host} ${site}`,
    permissions:`chown 10001:10001 '${dir}' ${keys} &&
chmod 700 '${dir}' && chmod 600 ${keys} &&
ls -ld ${dataVolumes.map(([src])=>`'${src}'`).join(' ')}`,
    manager:same?file([managerYaml,collectorYaml],[adminBridge,senderBridge]):file([managerYaml],[adminBridge]),
    managerUp:`${managerPaths.join(' && ')} &&\n${dc} config -q && ${dc} up -d --no-deps ${manager}`,
    mail:same?'':file([collectorYaml],[senderBridge]),
    fingerprint:`${preflight} &&\n${dc} config -q && ${compose} --fingerprint`,
    run:`${preflight} &&\n${compose} --once && ${dc} up -d --no-deps ${service}`,
    dockerAdminBridge:createBridge(network,subnet,gateway),
    dockerCollectorBridge:createBridge(collectorNetwork,collectorSubnet,collectorGateway,internal),
    listener:[`--name ${d.managerContainer} --network ${network} -p ${webPublish}`,internal?'':`-p ${publish}`,https?'':mount([server,tls]),vars({...webEnv,...receiver})].filter(Boolean).join(' '),
    dockerConnect:internal?`docker network connect --alias ${host} ${collectorNetwork} ${d.managerContainer}`:'',
    dockerFingerprint:`test -f '${dir}/client.pem' &&\n${flags} --rm --network none ${mount([dir,tls])} ${image} collector --fingerprint`,
    dockerRun:`${preflight} &&\n${flags} --rm ${args} --once && ${flags} -d --restart ${d.restart} --name ${d.container} ${args}`
  };
}
function bindCollector(){
  const suffix=state.site==='default'?'':'_'+state.site;
  const root=settingsDialog(tr('采集器数据源','Collector data source'),`<div class="item"><strong>${esc(state.server)}</strong><code>${esc(state.site)}</code></div>
    <section data-pane="source"><div class="row">${opButton(tr('刷新状态','Refresh status'),'probe')}<small id="readerProgress" role="status"></small></div>
    <div id="readerStatus" aria-live="polite"></div><div id="readerSettings"></div>
    <details><summary>${tr('本机和 SSH 配置方法','Local and SSH setup')}</summary>
    ${hint(tr('在 PEM 的 settings.toml 中配置，重启后选择来源。只读挂载当前 Poste 数据，授予服务账号读取和遍历权限。SSH 参照 deploy/poste.example.conf，核对主机密钥并限制远端账号只能运行采集命令。','Configure PEM settings.toml, restart and select the source. Mount Poste data read-only with read and traverse access. For SSH follow deploy/poste.example.conf, verify host keys and restrict the remote account to the collector command.'))}
    <pre>PEM_POSTE_DATA${esc(suffix)} = "/mnt/poste-readonly"\nPEM_POSTE_SSH${esc(suffix)} = "/etc/posteemailmanager/poste.conf"</pre></details>
    </section>${collectorSetup()}`,{source:tr('数据源','Source'),deploy:tr('部署采集器','Deploy collector')});
  const generator=root.querySelector('#collectorConfig');
  generator.querySelector('[data-op=goPair]').onclick=()=>{
    dialog.querySelector('.settings-tabs [data-op=source]').click();
    root.querySelector('#collectorPair input')?.focus();
  };
  for(const key of ['manager','mail']){
    const block=generator.querySelector(`[data-config=${key}]`),row=block.parentElement.querySelector('.row');
    const save=document.createElement('button');
    save.type='button';save.textContent=tr('下载','Download');
    save.onclick=()=>{
      if(!block.textContent||row.querySelector('button').disabled)return;
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob([block.textContent+'\n'],{type:'text/yaml;charset=utf-8'}));
      link.download='docker-compose.yml';link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
    row.append(save);
  }
  const {host,bind,layout,transport,endpoint,port,external,published,webHost,webPublic,webPort,tlsDir,certDir,policyDir,network,subnet,gateway,collectorNetwork,collectorSubnet,collectorGateway}=generator.elements;
  const overrides=new Map();
  const errorSummary=generator.querySelector('#collectorInvalid'),errorStatus=errorSummary.querySelector('p'),errorList=errorSummary.querySelector('ul');
  const fields=[...generator.querySelectorAll('input[name],select[name]')].map(field=>{
    const label=field.closest('label'),text=label.firstChild,caption=document.createElement('span'),message=document.createElement('small');
    caption.id=`collector-label-${field.name}`;text.before(caption);caption.append(text);
    message.id=`collector-error-${field.name}`;message.className='collector-field-error';message.hidden=true;
    label.append(message);field.setAttribute('aria-labelledby',caption.id);
    return {field,label,caption,message};
  });
  const focusField=({field,label})=>{
    for(let detail=label.closest('details');detail;detail=detail.parentElement.closest('details'))detail.open=true;
    (label.querySelector('.choice')||field).focus({preventScroll:true});
    label.scrollIntoView({block:'center',inline:'nearest'});
  };
  const errorTextFor=({reason,example})=>tr(`${reason} 例如：${example}`,`${reason} Example: ${example}`);
  let summarized='';
  function renderErrors(errors){
    const bad=fields.filter(({field})=>Object.hasOwn(errors,field.name));
    for(const {field,label,message} of fields){
      const issue=errors[field.name];
      for(const control of [field,label.querySelector('.choice')].filter(Boolean)){
        if(issue){control.setAttribute('aria-invalid','true');control.setAttribute('aria-describedby',message.id);}
        else{control.removeAttribute('aria-invalid');control.removeAttribute('aria-describedby');}
      }
      message.hidden=!issue;
      const text=issue?errorTextFor(issue):'';
      if(message.textContent!==text)message.textContent=text;
    }
    const sections=new Set(bad.map(({label})=>label.closest('details')));
    for(const section of generator.querySelectorAll('details'))section.classList.toggle('collector-has-error',sections.has(section));
    const count=bad.length;
    errorSummary.hidden=!count&&!errors.site;
    const status=count?tr(`请修正 ${count} 个字段，点击字段名可定位。`,`Fix ${count} ${count===1?'field':'fields'}. Select a field name to jump to it.`):'';
    if(errorStatus.textContent!==status)errorStatus.textContent=status;
    const signature=bad.map(({field})=>field.name).join(',')+(errors.site?'|site':'');
    if(signature!==summarized){
      summarized=signature;
      const items=bad.map(item=>{
        const li=document.createElement('li'),button=document.createElement('button');
        button.type='button';button.textContent=item.caption.textContent;button.onclick=()=>focusField(item);
        li.append(button);return li;
      });
      if(errors.site){const li=document.createElement('li');li.textContent=errorTextFor(errors.site);items.push(li);}
      errorList.replaceChildren(...items);
    }
    return bad[0];
  }
  const blocks=[...generator.querySelectorAll('[data-config]')];
  for(const block of blocks){
    block.parentElement.querySelector('[data-op=copyConfig]').onclick=async()=>{
      try{await navigator.clipboard.writeText(block.textContent);settingsMessage(generator,tr('已复制示例。','Example copied.'));}
      catch{settingsMessage(generator,tr('请选中示例文本手动复制。','Select the example and copy it manually.'),true);}
    };
  }
  function syncFields(event){
    const same=layout.value==='same',https=transport.value==='https',internal=same&&!https;
    const shared=https&&endpoint.value==='shared',mode=https?'https':internal?'bridge':'direct';
    function follow(field,base,group=mode){
      const key=`${group}:${field.name}`;
      if(event?.target===field){
        if(field.value===base)overrides.delete(key);else overrides.set(key,field.value);
      }
      const value=overrides.get(key)??base;
      if(field.value!==value)field.value=value;
    }
    follow(port,https?'8791':'8790');
    follow(published,https?'8791':'8790');
    const suffix=webHost.value.split('.').slice(1).join('.');
    const dedicated='collector.'+(suffix.includes('.')?suffix:'example.com');
    if(shared){host.value=webHost.value;external.value=webPublic.value;}
    else{
      follow(host,https?(dedicated===webHost.value?'reports.'+suffix:dedicated):internal?'collector.pem.internal':bind.value);
      follow(external,https?'443':internal?port.value:published.value);
    }
    for(const [field,hidden] of [[endpoint,!https],[host,shared],[bind,https||same],[published,internal],[external,shared||internal]]){
      field.disabled=hidden;field.closest('label').hidden=hidden;
    }
    generator.querySelector('#collectorEndpoint').hidden=shared;
    const adminCIDR=collectorCIDR(subnet.value);
    follow(gateway,adminCIDR?.aligned?collectorIP(adminCIDR.start+1):'172.27.0.1','network');
    const networkBase=/^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(network.value)?`${network.value.slice(0,50)}-collector`:'pem-collector';
    follow(collectorNetwork,networkBase===network.value?'pem-collector-net':networkBase,'network');
    const autoSubnet=collectorBridgeSubnet(adminCIDR,!same&&!https?host.value:'');
    follow(collectorSubnet,autoSubnet,'network');
    const senderCIDR=collectorCIDR(collectorSubnet.value);
    follow(collectorGateway,collectorIP((senderCIDR?.aligned?senderCIDR:collectorCIDR(autoSubnet)).start+1),'network');
    const issued=`${tlsDir.value}/${state.site}`;
    follow(certDir,same?issued:`./collector-${state.site}`,layout.value);
    generator.querySelector('[data-config=mail]').parentElement.hidden=same;
    generator.querySelector('[data-config=dockerConnect]').parentElement.hidden=!internal;
    generator.querySelector('[data-config=manager]').parentElement.querySelector('strong').textContent=same?tr('两方共用 · docker-compose.yml','Both services · docker-compose.yml'):tr('PEM 管理后台 · docker-compose.yml','PEM Admin · docker-compose.yml');
    const files=https?'client.pem、client.key':'ca.pem、client.pem、client.key';
    generator.querySelector('#collectorTransfer').textContent=(same&&issued===certDir.value?tr(`直接挂载 ${issued}。`,`Mount ${issued} directly. `):tr(`将 ${issued} 下的 ${files} 安全复制到采集器的 ${certDir.value}。`,`Securely copy ${files.replaceAll('、',', ')} from ${issued} to ${certDir.value} on the collector. `))+tr('仅在管理后台主机保留 server，离线保管 ca.key。','Keep server on the admin host and ca.key offline.');
    generator.querySelector('#collectorPolicy').textContent=tr(`首次部署时可将下方访问策略保存为 ${policyDir.value}/access.json，自动放行内网，公网访客按 allow 放行。已有策略请保留。可信代理必须是实际反代来源（如 ${gateway.value}/32）。`,`For a new deployment, save the policy below as ${policyDir.value}/access.json. LAN clients are allowed by default; list public visitors in allow. Keep any existing policy. The trusted proxy must be the actual proxy source (e.g. ${gateway.value}/32).`);
    generator.querySelector('#collectorNative').textContent=(https?tr('按第 4 步配置 Caddy。','Configure Caddy as in step 4. '):tr('将 server 下的 ca.pem、server.pem、server.key 放到下方路径，私钥仅 posteemailmanager 可读（0600）。','Place ca.pem, server.pem and server.key from server at the paths below. Restrict the key to posteemailmanager (0600). '))+tr('合并配置后执行 systemctl restart posteemailmanager。','Merge settings and run systemctl restart posteemailmanager.');
    const webRoute=`${webHost.value}:${webPublic.value} → 127.0.0.1:${webPort.value}`;
    const reportRoute=https?`${host.value}:${external.value}/pem-collector/v1/* → 127.0.0.1:${published.value}`:internal?tr(`${host.value}:${port.value}（内部网桥 ${collectorNetwork.value}；docker run 按下方命令挂接 PEM，原生部署将别名解析到 127.0.0.1）`,`${host.value}:${port.value} (internal bridge ${collectorNetwork.value}; attach PEM using the docker run steps below, or resolve the alias to 127.0.0.1 for native installs)`):`${host.value}:${external.value} → ${bind.value}:${published.value}`;
    generator.querySelector('#collectorRoute').textContent=tr(`网页 · ${webRoute}\n上报 · ${reportRoute}`,`Web · ${webRoute}\nReports · ${reportRoute}`);
  }
  function updateGenerator(event){
    syncFields(event);
    const d=Object.fromEntries(new FormData(generator)),docker=collectorDocker(d,state.site);
    const first=renderErrors(docker.errors||{});
    if(!docker.errors){
      docker.console=`PEM_ORIGIN = "${docker.origin}"\nPEM_BIND = "127.0.0.1"\nPEM_PORT = ${Number(d.webPort)}\n`+(d.transport==='https'?`PEM_COLLECTOR_HTTPS_HOST = "${docker.host}"\nPEM_COLLECTOR_HTTPS_BIND = "127.0.0.1"\nPEM_COLLECTOR_HTTPS_PORT = ${Number(d.published)}`:`PEM_COLLECTOR_BIND = "${d.bind||'127.0.0.1'}"\nPEM_COLLECTOR_PORT = ${Number(d.published||d.port)}\nPEM_COLLECTOR_CA = "/etc/posteemailmanager/client-ca.crt"\nPEM_COLLECTOR_CERT = "/etc/posteemailmanager/server.crt"\nPEM_COLLECTOR_KEY = "/etc/posteemailmanager/server.key"`);
      if(d.path.startsWith('/'))docker.client=`PEM_COLLECTOR_TRANSPORT = "${d.transport}"\nPEM_COLLECTOR_URL = "${docker.destination}"\nPEM_COLLECTOR_SITE = ${JSON.stringify(state.site)}\nPEM_COLLECTOR_CA = "/etc/pem-collector/ca.pem"\nPEM_COLLECTOR_CERT = "/etc/pem-collector/client.pem"\nPEM_COLLECTOR_KEY = "/etc/pem-collector/client.key"\nPEM_POSTE_DATA = ${JSON.stringify(d.path)}`;
    }
    for(const block of blocks){
      const value=docker[block.dataset.config];
      const text=docker.errors?tr('修正表单中标出的字段后即可生成。','Fix the highlighted fields to generate this configuration.'):value??tr('原生部署需要绝对数据目录；请在第 1 步填入类似 /home/Poste.io/data 的路径。','Native deployment requires an absolute data directory. In step 1, enter a path such as /home/Poste.io/data.');
      if(block.textContent!==text)block.textContent=text;
      block.parentElement.querySelectorAll('.row button').forEach(button=>button.disabled=!value);
    }
    return first;
  }
  generator.querySelector('[data-op=collectorAutoNetwork]').onclick=()=>{
    for(const field of [collectorNetwork,collectorSubnet,collectorGateway])overrides.delete(`network:${field.name}`);
    updateGenerator();
  };
  generator.addEventListener('input',updateGenerator);
  generator.addEventListener('change',updateGenerator);
  generator.onsubmit=e=>{
    e.preventDefault();e.stopPropagation();
    const first=updateGenerator(e);if(first)focusField(first);
  };
  updateGenerator();
  const probe=root.querySelector('[data-op=probe]'),status=root.querySelector('#readerStatus'),progress=root.querySelector('#readerProgress'),settings=root.querySelector('#readerSettings');
  async function update(path,body,message){
    if(!root.isConnected||!dialog.open||probe.disabled)return;
    const controls=settings.querySelectorAll('fieldset');
    probe.disabled=true;controls.forEach(el=>el.disabled=true);
    settingsMessage(root,tr('正在保存…','Saving…'));
    try{
      await api(path,body);
      if(!root.isConnected||!dialog.open)return;
      settingsMessage(root,message);await refresh();
    }catch(e){settingsMessage(root,errorText(e),true);}
    finally{probe.disabled=false;controls.forEach(el=>el.disabled=false);}
  }
  function render(data){
    const paired=data.fingerprint||'',push=!!paired||data.source==='push';
    const sources=[['off',tr('停用','Off')],['local',tr('本机只读目录','Local directory')],['ssh','SSH']];
    if(push)sources.push(['push',tr('主动推送','Push')]);
    settings.innerHTML=`<form id="collectorSource"><fieldset ${push?'disabled':''}>
      ${choose(tr('当前 Poste 的数据源','Source for this Poste site'),'source',sources,data.source||'off')}
      ${hint(push?tr('已绑定主动推送。请先解绑再选择其他来源。','Unlink push before selecting another source.'):tr('默认停用。请先配置来源，并核对数据属于上方 Poste 站点。','Off by default. Configure a source and verify that its data belongs to the Poste site above.'))}
      ${push?'':submit(tr('应用数据源','Apply source'))}</fieldset></form>
      <form id="collectorPair" autocomplete="off"><fieldset><h3>${tr('主动推送 · 证书配对','Push · Certificate pairing')}</h3>
      ${input(tr('客户端证书 SHA-256 指纹','Client certificate SHA-256 fingerprint'),'fingerprint','text',tr('64 位十六进制字符','64 hexadecimal digits'),'required autocapitalize="off" spellcheck="false"')}
      <div class="row">${submit(push?tr('更换指纹','Replace fingerprint'):tr('绑定指纹','Bind fingerprint'))}${push?opButton(tr('解绑采集器','Unlink collector'),'unpair','danger'):''}</div></fieldset></form>`;
    const source=settings.querySelector('#collectorSource'),pair=settings.querySelector('#collectorPair');
    if(data.policy&&state.collectorEnabled){
      const locked=data.online?data.locked||[]:[],policy={...data.policy};
      for(const key of locked)policy[key]=data[key];
      const title=tr('主动推送 · 上报设置','Push · Reporting settings');
      settings.insertAdjacentHTML('beforeend',`<form id="collectorPolicyForm"><fieldset><h3>${title}</h3>
        ${opField(tr('上报间隔（秒）','Reporting interval (seconds)'),'interval',policy.interval,'required min="1" max="86400"','number')}
        ${opCheck(tr('允许预览隔离邮件和队列','Allow quarantine and queue previews'),'preview',policy.preview)}
        ${opCheck(tr('允许读取协议日志详情','Allow protocol details'),'details',policy.details)}
        ${hint(tr('仅对当前邮局生效，采集器下次上报时应用。预览需要只读挂载隔离区与队列目录。开启任一项时，间隔为 1–10 秒；均关闭时最长 86400 秒。','Applies to this server at the next report. Previews require read-only queue and quarantine mounts. Use 1–10 seconds with either option, up to 86400 seconds with both off.'))}
        ${locked.length?hint(tr('灰色项由采集器本机配置控制。移除对应环境变量或配置项并重建采集器后可在这里修改。','Disabled fields are managed on the collector host. Remove those overrides and recreate the collector to edit them here.')):''}
        ${locked.length<3?submit(tr('保存上报设置','Save reporting settings')):''}</fieldset></form>`);
      const form=settings.querySelector('#collectorPolicyForm'),{interval,preview,details}=form.elements;
      for(const key of locked)form.elements[key].disabled=true;
      if(locked.length<3)handleForm(form,async()=>{
        if(+interval.value>10&&(preview.checked||details.checked))throw new Error(tr('请将上报间隔改为 1–10 秒，或关闭预览和协议详情。','Set the interval to 1–10 seconds or disable both options.'));
        if(preview.checked&&!policy.preview&&!await ask(tr('允许管理后台读取本邮局隔离区和队列中的邮件内容？','Allow the manager to read quarantined and queued messages on this server?')))return;
        await update('collector/policy',{interval:+interval.value,preview:preview.checked,details:details.checked},tr('已保存，下次上报时应用。','Saved. Applies at the next report.'));
      });
    }
    for(const key of ['local','ssh'])source.querySelector(`[value=${key}]`).disabled=!data[key+'Available'];
    if(!push)handleForm(source,async({source})=>{
      if(source===data.source)return settingsMessage(root,tr('来源未变更。','Source unchanged.'));
      const label=sources.find(([key])=>key===source)[1];
      if(source!=='off'&&!await ask(tr(`请确认「${label}」的数据属于当前 Poste 站点 ${state.server}（${state.site}）。确认并启用？`,`Verify that ${label} belongs to ${state.server} (${state.site}). Confirm and enable?`)))return;
      await update('collector/source',{source,confirm:true},tr('已更新数据源。','Source updated.'));
    });
    handleForm(pair,async d=>{
      const fingerprint=d.fingerprint.replace(/^\s*sha-?256\s+fingerprint\s*=\s*/i,'').replace(/[:\s]/g,'').toLowerCase();
      if(!/^[a-f0-9]{64}$/.test(fingerprint))throw new Error(tr('请输入 64 位十六进制 SHA-256 指纹。','Enter a SHA-256 fingerprint with 64 hexadecimal digits.'));
      if(fingerprint===paired.toLowerCase())return settingsMessage(root,tr('已绑定此指纹。','Already paired.'));
      if(!await ask(tr(`确认将 ${state.server} 的来源切换为此指纹对应的主动推送？更换绑定会清空原来源缓存。`,`Use push with this fingerprint for ${state.server}? Replacing a pairing clears the previous cache.`)))return;
      await update('collector/pair',{fingerprint},tr('已绑定采集器。','Collector paired.'));
    });
    if(push)pair.querySelector('[data-op=unpair]').onclick=async()=>{
      if(await ask(tr(`解绑 ${state.server} 的采集器并清空缓存？解绑后采集停用，需手动选择其他来源。`,`Unlink the collector for ${state.server} and clear its cache? Collection stays off until another source is selected.`)))await update('collector/pair',{fingerprint:''},tr('已解绑，采集已停用。','Unlinked. Collection is off.'));
    };
  }
  async function refresh(){
    probe.disabled=true;progress.textContent=tr('正在检查采集器…','Checking collector…');settings.replaceChildren();status.replaceChildren();
    try{
      const data=await api('collector');
      if(!root.isConnected||!dialog.open)return;
      status.innerHTML=collectorStatus(data);progress.textContent=data.error||'';render(data);
    }catch(e){progress.textContent=errorText(e);}finally{probe.disabled=false;}
  }
  probe.onclick=refresh;refresh();
}
function bindMaintenance(view){
  handleForm($('#pageTitle'),async({title},form)=>{
    title=title.trim();
    if(!await ask(title?tr(`将登录页与管理后台的网页标题设为「${title}」？`,`Set the public sign-in and PEM Admin title to “${title}”?`):tr('恢复默认网页标题？','Restore the default page title?')))return;
    const result=await api('page-title',{title});
    state.title=result.title;
    document.title=result.title||tr('PosteEmailManager · 邮局管理','PosteEmailManager · Mail administration');
    form.elements.title.value=result.title;
    notify(tr('网页标题已保存','Page title saved'));
  });
}
function bindDatabase(view){
  const check=view.querySelector('[data-op=check]'),out=view.querySelector('#dbReport');
  const kinds={table:tr('缺表','Missing table'),column:tr('缺列','Missing column'),index:tr('缺索引','Missing index'),
    view:tr('同名视图占用了表名','Table name occupied by a view'),primary:tr('主键不符','Primary key mismatch'),
    required:tr('缺少必填列或带约束的列','Missing required or constrained column'),nullable:tr('可空性不符','Nullability mismatch'),
    foreign:tr('外键缺失或不符','Missing or mismatched foreign key'),type:tr('列类型不符','Column type mismatch'),
    conflict:tr('同名索引定义不同','Conflicting index definition'),unique:tr('缺唯一约束或唯一索引','Missing unique constraint or index'),
    dependency:tr('索引缺少依赖列','Missing index prerequisite'),integrity:tr('完整性检查失败，请先恢复数据库','Integrity check failed. Restore the database first.'),
    audit:tr('审计写入失败，修复暂停','Audit write failed. Repair paused.')};
  function render({database,tables,plan,manual,blocked},repair){
    const ok=!plan.length&&!manual.length;
    const rows=items=>items.map(([kind,key])=>`<div class="item"><span>${esc(kinds[kind])}</span><code>${esc(key)}</code></div>`).join('');
    out.innerHTML=`<div class="row"><strong>${database==='sqlite'?'SQLite':'MySQL'} · ${tr(`${tables} 张模型表`,`${tables} model tables`)}</strong>
      ${stamp(ok?tr('检查通过','Checks passed'):tr('发现问题','Issues found'),ok?'ok':'warning')}${repair?hint(tr('已执行修复，以下为复查结果。','Repair ran. Showing the follow-up check.')):''}</div>
      ${manual.length?`<h3>${tr('需人工处理','Manual action required')} · ${manual.length}</h3>${rows(manual)}`:''}
      ${plan.length?`<h3>${tr('待补齐','Pending additions')} · ${plan.length}</h3>${rows(plan)}${blocked?'':opButton(tr('安全修复','Repair safely'),'repair','primary')}`:''}`;
    const button=out.querySelector('[data-op=repair]');
    if(button)button.onclick=async()=>{
      if(await ask(tr(`请先备份数据库。确认执行上方 ${plan.length} 项增量？操作可能短暂锁表，部分变更会单独提交。`,`Back up the database first. Apply the ${plan.length} additions above? Tables may lock briefly and some changes commit separately.`)))run(plan);
    };
  }
  async function run(plan){
    if(check.disabled)return;
    check.disabled=true;
    const button=out.querySelector('button');if(button)button.disabled=true;
    out.setAttribute('aria-busy','true');
    try{
      const result=await api('database',plan?{action:'repair',confirm:true,plan}:{action:'check'});
      render(result,!!plan);
    }catch(e){out.innerHTML=hint(errorText(e));}finally{check.disabled=false;out.removeAttribute('aria-busy');}
  }
  check.onclick=()=>run();
}
function secretResult(password){
  return `<section class="op-secret"><strong>${tr('请立即保存密码，仅显示一次','Save this password now. It is shown only once.')}</strong><div class="row"><input readonly id="created" aria-label="${tr('新密码','New password')}" value="${esc(password)}">${button(tr('复制','Copy'),'copy','copy')}</div></section>`;
}
function attachBoxTabs(email,b,q){
  const area=$('#boxExtra');
  dialog.querySelectorAll('.segments button').forEach(btn=>btn.addEventListener('click',()=>{
    area.closest('.dialog-scroll').scrollTop=0;
  }));
  document.querySelectorAll('[data-box-tab]').forEach(tab=>tab.onclick=async()=>{
    document.querySelectorAll('dialog .segments button').forEach(x=>x.setAttribute('aria-pressed',x===tab));
    $('#profile').hidden=$('#edit').hidden=true;area.hidden=false;
    $('dialog .feedback').textContent='';area.innerHTML='<div></div>';
    const root=area.firstElementChild;
    try{
      if(tab.dataset.boxTab==='history')await loginHistory(root,email);
      if(state.webmailEnabled&&tab.dataset.boxTab==='webmail'){
        root.innerHTML=hint(tr('正在读取登录设置…','Loading sign-in settings…'));
        const options=await api('webmail',{action:'options',email});
        if(root.isConnected)mailLoginTab(root,email,options);
      }
      if(tab.dataset.boxTab==='account')accountTab(root,email,b,q);
      if(tab.dataset.boxTab==='passwords'){
        const wait=setTimeout(()=>{if(root.isConnected)root.innerHTML=hint(tr('正在读取本地记录…','Reading local records…'));},200);
        try{
          const result=await api('app-passwords',{action:'list',email});
          if(root.isConnected)passwordsTab(root,email,result);
        }finally{clearTimeout(wait);}
      }
    }catch(e){if(root.isConnected)root.innerHTML=hint(e.message);}
  });
}
function mailLoginTab(root,email,options){
  const {mode,automatic,saved,stored,appSaved}=options;
  root.innerHTML=`<form id="mailSettings" data-1p-ignore="true">
    <label>${tr('登录方式','Sign-in method')}<select name="mode"><option value="app">${tr('WebMail 应用密码','WebMail app password')}</option><option value="password">${tr('邮箱密码','Mailbox password')}</option></select></label>
    <div data-method="app">${hint(appSaved?tr('管理后台已加密保存应用密码，登录时将核对邮局记录。','Encrypted app password available. Server records are checked at sign-in.'):tr('请先确认创建应用密码并登录，再开启自动登录。','Confirm creation and sign in before enabling automatic sign-in.'))}
      <div class="row">${opButton(appSaved?tr('使用应用密码登录','Use app password'):tr('创建应用密码并登录','Create app password and sign in'),'appLogin')}${opButton(tr('管理应用密码','Manage app passwords'),'manageApps')}</div></div>
    <div data-method="password">${input(tr('保存邮箱密码','Save mailbox password'),'password','password',saved?tr('已保存，留空保留原密码','Saved. Leave blank to keep it.'):tr('留空则登录时输入','Leave blank to enter at sign-in'),'autocomplete="off" maxlength="1024"')}
      ${hint(tr('新密码仅在 IMAP 验证通过后加密存入管理后台数据库。','New passwords are encrypted in the PEM Admin database after successful IMAP verification.'))}</div>
    ${opCheck(autoMailLabel,'automatic',automatic)}
    ${submit(tr('保存登录设置','Save sign-in settings'))}
  </form>${stored?`<div class="item"><strong>${saved?tr('邮箱密码已加密保存','Mailbox password encrypted'):tr('已保存的邮箱密码不可用','Saved mailbox password unavailable')}</strong>${opButton(tr('清除邮箱密码','Clear mailbox password'),'clearMail','danger')}</div>`:''}`;
  const f=root.querySelector('form'),els=f.elements;
  els.mode.value=mode;
  function sync(){
    const app=els.mode.value==='app';
    root.querySelectorAll('[data-method]').forEach(el=>el.hidden=el.dataset.method!==els.mode.value);
    els.password.disabled=app;
    els.automatic.disabled=app?!appSaved:!saved&&!els.password.value;
    if(els.automatic.disabled)els.automatic.checked=false;
  }
  els.mode.onchange=()=>{els.automatic.checked=false;sync();};els.password.oninput=sync;sync();
  root.querySelector('[data-op=appLogin]').onclick=()=>mailChoice(email,appSaved);
  root.querySelector('[data-op=manageApps]').onclick=()=>$('[data-box-tab=passwords]').click();
  function updated(result){
    if(!root.isConnected)return;
    $('dialog .feedback').textContent='';
    mailLoginTab(root,email,result);
    root.insertAdjacentHTML('afterbegin',hint(tr('登录设置已更新。','Sign-in settings updated.')));
  }
  const clear=root.querySelector('[data-op=clearMail]');
  if(clear)clear.onclick=async()=>{
    if(!await ask(tr(`清除管理后台保存的 ${email} 邮箱密码并结束代登录会话？`,`Clear the saved mailbox password for ${email} and end delegated sessions?`)))return;
    const unlock=lockButton(clear);
    try{updated(await api('webmail',{action:'clear',email}));}catch(e){failure(e);}finally{unlock();}
  };
  handleForm(f,async d=>{
    els.password.value='';sync();
    const result=await api('webmail',{action:'save',email,mode:d.mode,password:d.password,automatic:!!d.automatic});
    if(result.mailboxLogin){els.automatic.checked=false;throw new Error(result.error);}
    updated(result);
  });
}
function accountTab(root,email,b,q){
  const fromRisk=tr('关闭严格 From 校验后，此账号可能以其他地址发信，增加冒用发件人身份的风险。','Disabling strict From checks may let this account send as other addresses, increasing the risk of impersonation.');
  const discardRisk=tr('丢弃所有来信后，新邮件将不会进入此邮箱。关闭该选项也无法找回已丢弃的邮件。','Discarding incoming mail prevents new messages from reaching this mailbox. Turning it off cannot restore discarded messages.');
  root.innerHTML=`${q||b.disabled?`<form id="quota"><h3>${tr('存储配额','Storage quota')}</h3>${opField(tr('容量上限（MB）','Storage limit (MB)'),'limit',q?.storage_limit??'','min="0" max="2147483647" required','number')}${hint(tr('以 MB 为单位，填 0 表示不限。','Enter the limit in MB. Use 0 for unlimited storage.'))}${b.disabled?hint(tr('邮箱已停用，邮局会在重新启用后显示实际配额。','Poste.io will show the saved quota when this mailbox is enabled again.')):''}${submit(tr('更新配额','Update quota'))}<output aria-live="polite"></output></form>`:''}
    ${b.super_admin?hint(tr('管理员凭据和账号策略由原邮局管理。','Poste.io manages administrator credentials and account policies.')):`<form id="account"><h3>${tr('账号资料','Account details')}</h3>${opField(tr('显示名称','Display name'),'name',b.name,'maxlength="100"')}${opCheck(tr('保留已发送副本','Save a copy in Sent'),'copyToSent',b.copy_to_sent)}${opCheck(tr('关闭严格 From 地址校验','Disable strict From address checks'),'strictFromDisabled',b.strict_from_disabled)}${hint(fromRisk)}${opCheck(tr('丢弃所有来信','Discard all incoming mail'),'discard',b.discard)}${hint(discardRisk)}${submit(tr('保存账号设置','Save account settings'))}</form>${canResetPassword(b,email)?`<div class="item"><strong>${tr('登录密码','Login password')}</strong>${opButton(tr('重置为随机密码','Reset to a random password'),'reset','danger')}</div>`:hint(tr('管理员密码请在原邮局管理。','Manage administrator passwords in Poste.io.'))}`}`;
  const refreshBox=async()=>{
    if(tab==='boxes'&&root.isConnected)dialog.dataset.refresh='1';
    for(let i=0;i<15;i++){
      if(!root.isConnected||!dialog.open)return false;
      const data=await api('sync?brief=1');
      if(!['mail','all'].includes(data.kind))break;
      if(i===14){notify(tr('已提交，后台同步后可查看最新数据。','Submitted. Reopen after the background sync.'));return false;}
      await new Promise(resolve=>setTimeout(resolve,300));
    }
    invalidateReads();
    if(!root.isConnected||!dialog.open||!await edit(email))return false;
    if(tab==='boxes')dialog.dataset.refresh='1';
    return true;
  };
  if(q||b.disabled)handleForm($('#quota'),async (d,form)=>{
    const output=form.querySelector('output');output.textContent='';
    const result=await api('account',{email,action:'quota',limit:Number(d.limit)});
    if(result.verified){if(!await refreshBox())return;$('dialog [data-box-tab=account]')?.click();}
    const target=result.verified?$('#quota output'):output;
    if(target)target.textContent=result.verified?tr('配额已更新并核验。','Quota updated and verified.'):tr(`已提交 ${result.limit} MB，启用后可核验。`,`Submitted ${result.limit} MB. Verify after enabling the mailbox.`);
  });
  if(!b.super_admin){
    handleForm($('#account'),async d=>{
      const risks=[d.discard&&discardRisk,d.strictFromDisabled&&fromRisk].filter(Boolean);
      if(risks.length&&!await ask([tr(`确认保存 ${email} 的账号设置？`,`Save account settings for ${email}?`),...risks].join('\n\n')))return;
      await api('account',{email,action:'edit',name:d.name,copyToSent:!!d.copyToSent,discard:!!d.discard,strictFromDisabled:!!d.strictFromDisabled});await refreshBox();
    });
    const reset=root.querySelector('[data-op=reset]');
    if(reset)reset.onclick=()=>resetPasswords([email]);
  }
}
function posteNativeTime(value){
  if(!value||value==='—'||value==='-')return '—';
  if(/(?:Z|\bUTC|\bGMT|[+-]\d{2}:?\d{2})$/i.test(value))return time(value);
  return `${value} ${tr('（原邮局未注明时区）','(Poste.io time zone unspecified)')}`;
}
function passwordsTab(root,email,result){
  const message={pending:tr('等待后台同步，可手动从邮局刷新。','Waiting for background sync. You can refresh from Poste.io.'),unavailable:tr('应用密码页面不可用，请核对邮局版本（2.5.29 起支持）、邮箱和代理。','App password page unavailable. Check Poste.io version (2.5.29+), mailbox and proxy.'),failed:tr('最近一次同步未完成，请手动从邮局刷新。','Last sync incomplete. Refresh from Poste.io.')};
  root.innerHTML=`${result.password?secretResult(result.password):''}<div class="row"><h3>${tr('应用密码','App passwords')}${result.checked?' · '+result.items.length:''}</h3>${opButton(tr('从邮局刷新','Refresh from Poste.io'),'refreshApps')}</div>${result.checked?hint(tr('上次读取：','Last checked: ')+time(result.checked*1000)):''}${message[result.status]?hint(message[result.status]):''}${result.items.map((x,i)=>`<div class="item"><div><strong>${esc(x.name)}</strong><small>${esc(x.permissions.replace('Read',tr('收信','Read')).replace('Send',tr('发信','Send')))} · ${tr('创建于','Created')} ${esc(posteNativeTime(x.created))}</small><small>${tr('上次使用','Last used')} ${esc(x.used==='never used'?tr('从未使用','Never'):posteNativeTime(x.used))}</small></div>${opButton(tr('撤销','Revoke'),i,'danger')}</div>`).join('')||(result.checked?hint(tr('暂未创建应用密码。','No app passwords yet.')):'')}
    <form id="appPassword">${input(tr('客户端名称','Client name'),'name','text',tr('例如：手机邮件客户端','Example: Mobile mail app'),'required maxlength="100"')}<div class="row">${opCheck(tr('收信 · IMAP / POP3','Receive · IMAP / POP3'),'read',true)}${opCheck(tr('发信 · SMTP','Send · SMTP'),'write',true)}${opCheck(tr('保存已发送副本','Save a copy in Sent'),'copy')}</div>${hint(tr(`距上次验证超过 ${state.reauthMinutes} 分钟时，创建或撤销应用密码需复核身份。`,`Creating or revoking app passwords requires verification after ${state.reauthMinutes} min.`))}${submit(tr('创建应用密码','Create app password'))}</form>`;
  const form=root.querySelector('#appPassword'),refresh=root.querySelector('[data-op=refreshApps]');
  const revokes=root.querySelectorAll('.item [data-op]');
  const busy=value=>{refresh.disabled=value;form.querySelector('[type=submit]').disabled=value;revokes.forEach(btn=>btn.disabled=value);};
  refresh.onclick=async()=>{
    busy(true);
    try{
      const data=await api('app-passwords',{email,action:'refresh'});
      if(root.isConnected)passwordsTab(root,email,data);
    }catch(e){if(root.isConnected)failure(e);}finally{busy(false);}
  };
  if(result.status==='unavailable'){
    form.remove();revokes.forEach(btn=>btn.remove());return;
  }
  handleForm(form,async d=>{
    const confirmMultiple=!!d.read && result.items.some(x=>/\b(read|full|imap)\b/i.test(x.permissions));
    if(confirmMultiple && !await ask(tr('已经有允许收信的应用密码。部分 Poste.io 版本会因多条匹配而拒绝所有应用密码的 IMAP 登录。仍要创建吗？','A read-enabled app password already exists. Some Poste.io versions reject all IMAP app passwords when more than one matches. Create anyway?')))return;
    if(!form.isConnected)return;
    busy(true);
    try{
      const data=await api('app-passwords',{email,action:'new',name:d.name,read:!!d.read,write:!!d.write,copy:!!d.copy,confirmMultiple});
      if(root.isConnected){passwordsTab(root,email,data);root.scrollIntoView({block:'nearest'});}
    }finally{busy(false);}
  });
  revokes.forEach(btn=>btn.onclick=async()=>{
    const p=result.items[Number(btn.dataset.op)];if(!await ask(tr(`撤销「${p.name}」的应用密码？`,`Revoke the app password for “${p.name}”?`))||!btn.isConnected)return;
    busy(true);
    try{
      const data=await api('app-passwords',{action:'revoke',id:p.id,name:p.name,email});
      if(root.isConnected)passwordsTab(root,email,data);
    }catch(e){if(root.isConnected)failure(e);}finally{busy(false);}
  });
}

const smtpModes=()=>({'0':tr('黑名单','Blocklist'),'1':tr('白名单','Allowlist'),'2':tr('中立','Neutral')});
const mailActions=()=>({preview:tr('查看邮件','View message'),deliver:tr('释放投递','Release for delivery'),delete:tr('删除','Delete'),push:tr('立即重试','Retry now'),discard:tr('丢弃','Discard')});
const recipientList=addresses=>addresses?.join(isEnglish()?', ':'、');
function opData(row,action){return {kind:row.kind,file:row.file,day:row.day||'',action};}
function mailCard(row,index){
  const q=row.kind==='quarantine',actions=mailActions();
  return `<article class="op-card" data-index="${index}"><div><div class="row">${stamp(q?tr('已隔离','Quarantined'):row.kind.toUpperCase(),q?'warning':'neutral')}<small>${esc(time(row.modified||row.queued))}</small></div><h3>${esc(q?row.subject||tr('无主题','No subject'):row.domain)}</h3>
    <div>${tr('发件人：','From: ')}${esc(row.sender||'—')}</div><div>${tr('收件人：','To: ')}${esc(recipientList(row.recipients)||'—')}</div>
    ${row.envelope?`<small>${tr('来源 IP','Source IP')} ${esc(row.envelope.ip)} · ${tr('信封','Envelope')} ${esc(row.envelope.sender||'<>')} → ${esc(recipientList(row.envelope.recipients))}</small>`:''}
    <small>${q?storage(row.size):tr('下次尝试：','Next attempt: ')+esc(time(row.retry))+' · '+esc(row.uid)}</small><small>${esc(row.file)}</small></div>
    <div class="row">${opButton(tr('邮局日志','Delivery log'),'deliveryLookup')}${(q?(row.envelope?['preview','deliver','delete']:['preview']):state.collectorEnabled?['preview','push','discard']:['push','discard']).map(k=>opButton(actions[k],k,['delete','discard'].includes(k)?'danger':'')).join('')}</div></article>`;
}
async function showMessage(row,current){
  const m=await api('mail-ops',opData(row,'preview'));
  if(tab!=='operations'||!current())return;
  modal(tr('邮件预览','Message preview'),`<div class="message"><code>${esc(row.uid||row.file)}</code><h3>${esc(m.subject||tr('无主题','No subject'))}</h3><p>${tr('发件人：','From: ')}${esc(m.sender)}</p><p>${tr('收件人：','To: ')}${esc(recipientList(m.recipients))}</p>
    <small>${storage(m.size)} · ${tr('纯文本安全预览','Safe plain-text preview')}</small>${m.truncated?hint(tr('内容已截断，展示前 6 MiB 内可解析的正文片段。','Preview truncated. Only readable text from the first 6 MiB is shown.')):''}
    <pre>${esc(m.text||tr('未识别到可显示的正文','No readable message body found'))}</pre>
    ${m.attachments.length?`<h3>${tr('附件','Attachments')} · ${m.attachments.length}</h3>${m.attachments.map(a=>`<div class="item">${esc(a.name)} <small>${storage(a.size)} · ${esc(a.type)}</small></div>`).join('')}`:''}
    <details><summary>${tr('全部邮件头','All headers')} · ${m.headers.length}</summary>${m.headers.map(([k,v])=>`<p><strong>${esc(k)}</strong> ${esc(v)}</p>`).join('')}</details></div>`);
}
function smtpCard(row,index,kind){
  const [ip,a,b,c,d]=row.cells;
  const info=kind==='manual'?`${tr('优先级','Priority')} ${a} · ${tr('命中','Hits')} ${b} · ${tr('上次','Last hit')} ${posteNativeTime(c)}`:
    kind==='auto'?`${tr('命中','Hits')} ${a} · ${tr('上次','Last hit')} ${posteNativeTime(b)} · ${tr('到期','Expires')} ${posteNativeTime(c)}`:
    `${tr('连接','Connections')} ${a} · ${tr('良好','Good')} ${b} · ${tr('异常','Bad')} ${c} · ${tr('到期','Expires')} ${posteNativeTime(d)}`;
  const actions=state.readOnly?'':kind==='karma'?
    opButton(tr('加入 SMTP 黑名单','Add to SMTP blocklist'),'blockIP')+opButton(tr('加入 SMTP 白名单','Add to SMTP allowlist'),'allowIP')+opButton(tr('删除','Delete'),'remove','danger'):
    (kind==='manual'?opButton(tr('编辑','Edit'),'edit'):'')+opButton(tr('移除','Remove'),'remove','danger');
  return `<article class="op-card" data-index="${index}"><div><div class="row"><strong>${esc(ip)}</strong>${kind==='manual'?stamp(smtpModes()[row.mode]||tr('未知','Unknown'),row.mode==='0'?'critical':row.mode==='1'?'ok':'neutral'):''}</div><small>${esc(info)}</small>${kind==='karma'?'':`<div>${esc(d)}</div>`}</div>${actions?`<div class="row">${actions}</div>`:''}</article>`;
}
function listEditor(row,save,{ip='',mode='0',current=()=>true}={}){
  const exact=ip?`${ip}/${ip.includes(':')?128:32}`:'';
  const [ident=exact,priority='100',,,comment='']=row?.cells||[];
  const modes=Object.entries(smtpModes()).filter(([value])=>!ip||value!=='2');
  modal(row?tr('编辑 SMTP 名单','Edit SMTP list entry'):tr('新增 SMTP 名单','Add SMTP list entry'),`<form id="smtpEdit">${opField(ip?tr('IP 地址','IP address'):tr('IP、网段或 AS 编号','IP address, subnet or AS number'),'identifier',ident,`required maxlength="80" ${row||ip?'readonly':''}`)}
  ${choose(tr('连接策略','Connection policy'),'mode',modes,row?.mode||mode)}${opField(tr('优先级','Priority'),'priority',priority,'required min="0" max="99999"','number')}${opField(tr('描述','Description'),'comment',comment,'maxlength="200"')}
  ${ip?hint(tr('此设置仅适用于 Poste.io 的 SMTP 连接。','This setting applies to Poste.io SMTP connections.')):''}
  ${hint(tr('黑名单拒收连接；中立防止自动封禁；白名单会跳过邮局的部分安全检查，仅用于可信来源。','Blocklisted sources cannot connect. Neutral entries prevent automatic bans. Allowlisted sources bypass some mail server security checks. Only allowlist trusted sources.'))}${submit(tr('保存名单','Save entry'))}</form>`);
  handleForm($('#smtpEdit'),async (d,form)=>{
    if(d.mode==='1'&&!await ask(tr(`确认将 ${d.identifier} 设为可信 SMTP 来源？`,`Trust ${d.identifier} as an SMTP source?`)))return;
    if(!form.isConnected||!dialog.open||!current()||state.readOnly)return;
    await save({...d,priority:Number(d.priority)});
    if(form.isConnected&&dialog.open)dialog.close();
  });
}
async function operationsPage(view){
  const opKinds={quarantine:tr('隔离区','Quarantine'),queue:tr('投递队列','Delivery queue'),manual:tr('SMTP 黑白名单','SMTP blocklist and allowlist'),auto:tr('自动封禁','Automatic bans'),karma:tr('信誉记录','Reputation')};
  view.innerHTML=`<section class="panel operations"><div class="segments op-tabs" role="group" aria-label="${tr('邮件管控','Mail controls')}">${Object.entries(opKinds).map(([k,title])=>opButton(title,k)).join('')}</div>
  <div id="opFilters"></div><div id="opResult" aria-live="polite"></div></section>`;
  const root=view.querySelector('.operations'),out=root.querySelector('#opResult'),tools=root.querySelector('#opFilters');
  const tabMemory=filterMemory('operations'),last=tabMemory.read().kind;
  const panes=Object.fromEntries(Object.keys(opKinds).map(k=>{
    const memory=filterMemory('operations-'+k),saved=memory.read();
    return [k,{memory,page:1,query:filterText(saved.query,200),size:mailPageSize(),range:filterRange(saved.range),reads:new Map()}];
  }));
  const isMail=k=>k==='queue'||k==='quarantine';
  let kind=typeof last==='string'&&Object.hasOwn(opKinds,last)?last:'quarantine',seq=0,rows=[];
  const searchInput=()=>tools.querySelector('input[type=search]');
  const params=(k,p)=>({kind:k,query:p.query,page:p.page,size:p.size,...k==='quarantine'?{allDays:true,...dateBounds(p.range)}:{}});
  function applyFilter(p,clear=false){
    p.page=1;p.query=clear?'':searchInput().value.trim();
    if(clear){p.range={};p.memory.clear();}
    else p.memory.write({query:p.query,range:p.range});
  }

  function read(k,p,refresh){
    const body=params(k,p),key=JSON.stringify(body),hit=p.reads.get(key);
    if(hit&&(hit.pending||!refresh&&hit.until>Date.now()))return hit;
    if(refresh)p.reads.clear();
    p.reads.delete(key);
    if(p.reads.size>=24){
      const oldest=[...p.reads].find(([,entry])=>!entry.pending);
      if(oldest)p.reads.delete(oldest[0]);
    }
    const entry={pending:true};
    p.reads.set(key,entry);
    entry.promise=api(isMail(k)?'mail-ops':'smtp-list',{...body,action:'list',refresh}).then(data=>{
      entry.until=Date.now()+(data.stale?10000:30000);
      return {data};
    },error=>{
      entry.until=Date.now()+10000;
      return {error};
    }).finally(()=>{entry.pending=false;});
    return entry;
  }

  function paint(data,p){
    const items=rows.map((row,i)=>{
      const card=isMail(kind)?mailCard(row,i):smtpCard(row,i,kind);
      if(!row.history&&!data.stale)return card;
      const fragment=document.createElement('template');fragment.innerHTML=card;
      fragment.content.querySelectorAll('button').forEach(b=>b.remove());
      const label=row.history==='expired'?tr('历史 · 已过期','History · Expired'):row.history?tr('历史 · 邮局已移除','History · Removed'):tr('上次同步记录','Last synced record');
      const article=fragment.content.querySelector('article');
      const heading=article.firstElementChild.querySelector('.row');
      if(row.history&&kind==='quarantine')heading.firstElementChild?.remove();
      heading.insertAdjacentHTML('afterbegin',stamp(label,'neutral')+(row.ended?`<small>${esc(time(row.ended*1000))}</small>`:''));
      return fragment.innerHTML;
    });
    const last=data.total!=null&&!data.errors?Math.max(1,Math.ceil(data.total/p.size)):null;
    const paging=mailPager(opButton,p.page,p.size,data.more,last,!items.length&&data.more);
    const partial=data.partialPages;
    const stale=data.stale?(partial?tr('刷新失败，正在显示上次读取的部分记录。','Refresh failed. Showing the previously read portion.'):
      tr('同步未完成，正在显示上次成功同步的记录。','Sync incomplete. Showing the last successful sync.')):'';
    const range=partial?tr(`已达到同步读取上限：仅显示邮局前 ${partial} 页。搜索和分页只覆盖已读取的记录。`,
      `Sync read limit reached: showing only the first ${partial} Poste.io pages. Search and paging cover only those records.`):'';
    const noMatch=partial?tr('已读取范围内无匹配记录','No matching records in the portion read'):
      data.stale?tr('上次成功同步无匹配记录','No matching records in the last successful sync'):tr('暂无匹配记录','No matching records');
    out.innerHTML=`${stale?hint(stale):''}${range?hint(range):''}${data.syncError?hint(data.syncError):''}
      <div class="between"><small>${esc(opKinds[kind])} · ${tr(`本页 ${items.length} 条`,`On this page: ${items.length}`)}</small><small>${tr('同步于','Synced at')} ${esc(time(data.saved*1000))}</small></div><div class="op-list">${items.join('')||empty(noMatch)}</div>`;
    insertPager(out.querySelector('.op-list'),paging);
    bindJump(out,n=>{if(n!==p.page){p.page=n;load(true);}});
    out.querySelector('select').onchange=e=>{p.size=mailPageSize(e.target.value);p.page=1;load(true);};
  }

  async function load(scroll=false,refresh=false){
    const n=++seq,k=kind,p=panes[k];
    root.querySelectorAll('.op-tabs button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.op===k));
    rows=[];
    if(k==='quarantine'&&!state.collectorEnabled){
      tools.innerHTML=collectorNotice();out.replaceChildren();out.removeAttribute('aria-busy');return;
    }
    refresh=refresh||p.refresh;
    p.refresh=false;
    const entry=read(k,p,!!refresh);
    if(entry.pending){
      tools.innerHTML=`<div class="between"><h3>${esc(opKinds[k])}</h3></div>`;
      out.setAttribute('aria-busy','true');
      out.innerHTML=hint(refresh?tr('正在从邮局同步…','Syncing from Poste.io…'):tr('正在加载记录…','Loading records…'));
    }
    const {data,error}=await entry.promise;
    if(!root.isConnected||n!==seq)return;
    out.removeAttribute('aria-busy');
    if(error){
      const reset=p.query||p.range.days||p.range.from?opButton(tr('重置','Reset'),'clear'):'';
      tools.innerHTML=`<div class="between"><h3>${esc(opKinds[k])}</h3>${reset}${opButton(tr('重试','Retry'),'refresh')}</div>`;
      out.innerHTML=hint(errorText(error));
      return;
    }
    if(p.page>1&&!data.items.length&&!data.more&&!data.errors){
      p.page=Math.max(1,Math.ceil(data.total/p.size)||1);
      return load(true);
    }
    rows=data.items;
    tools.innerHTML=`${k==='queue'&&!state.collectorEnabled?hint(tr('采集器已关闭，队列邮件无法预览。仍可查看列表、重试和丢弃邮件。','The collector is off. Queue previews are unavailable. You can still list, retry and discard messages.')):''}
      ${!isMail(k)?hint(tr('仅管理 Poste.io 邮件连接策略。管理后台登录 IP 策略由服务器单独控制。','These rules apply to Poste.io mail connections. The server separately controls IP access to PEM Admin.')):''}
      <div class="op-tools">${k==='quarantine'?dateRange():''}
        <div class="row"><input type="search" aria-label="${tr('搜索记录','Search records')}" placeholder="${isMail(k)?tr('按当前列表中的地址、主题或编号搜索','Search this list by address, subject or ID'):tr('搜索 IP 或备注','Search by IP or comment')}" value="${esc(p.query)}" maxlength="200">${opButton(tr('搜索','Search'),'search','primary')}${opButton(tr('重置','Reset'),'clear')}${opButton(tr('从邮局刷新','Refresh from Poste.io'),'refresh')}${k==='manual'&&!data.stale?opButton(tr('新增','Add'),'add','primary'):''}</div></div>
      ${data.errors?hint(tr(`${data.errors} 个文件无法解析`,`Files that could not be parsed: ${data.errors}`)):''}${k==='quarantine'&&data.total?hint(tr(`共 ${data.total} 封（含历史记录）`,`Messages including history: ${data.total}`)):''}`;
    const search=searchInput();search.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)tools.querySelector('[data-op=search]').click();};
    if(k==='quarantine'){
      const renderRange=bindRange(tools,value=>{p.range=value;applyFilter(p);load();});
      renderRange(p.range);
    }
    paint(data,p);
    if(scroll)root.scrollIntoView({block:'start'});
  }

  root.onclick=async e=>{
    const btn=e.target.closest('[data-op]');if(!btn||btn.disabled)return;
    const k=btn.dataset.op;
    if(Object.hasOwn(opKinds,k)){
      if(k!==kind){kind=k;tabMemory.write({kind});await load();}
      return;
    }
    const selected=kind,p=panes[selected],n=seq,row=rows[Number(btn.closest('[data-index]')?.dataset.index)];
    const visible=()=>root.isConnected&&kind===selected;
    const current=()=>visible()&&n===seq;
    const change=async(path,body)=>{
      let saved=false;
      try{await api(path,body);saved=true;}
      finally{
        p.reads.clear();
        if(visible())await load(false,saved);
      }
    };
    btn.disabled=true;
    try{
      if(k==='search'||k==='clear')applyFilter(p,k==='clear');
      if(k==='prev')p.page--;
      if(k==='next')p.page++;
      if(k==='deliveryLookup'){const id=row.uid||row.file;return openDeliveryLog(id.match(/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?:\.\d+)?/i)?.[0]||id);}
      if(k==='preview')return await showMessage(row,current);
      const target={...params(selected,p),sourcePage:row?.sourcePage,sourceType:row?.sourceType};
      if(k==='edit'||k==='add')return listEditor(row,d=>change('smtp-list',{...target,...d,action:'save'}),{current});
      if(selected==='karma'&&(k==='blockIP'||k==='allowIP')){
        if(state.readOnly||!row)return;
        const ip=row.cells[0];
        return listEditor(null,async d=>{
          try{await api('smtp-list',{...target,...d,action:'add',identifier:ip});}
          finally{panes.manual.reads.clear();panes.manual.refresh=true;}
          if(visible())notify(tr('已加入 SMTP 名单。','Added to the SMTP list.'));
        },{ip,mode:k==='allowIP'?'1':'0',current});
      }
      if(k==='remove'){
        if(state.readOnly||!row)return;
        const ip=row.cells[0],karma=selected==='karma';
        const message=karma?tr(`确认删除 IP ${ip} 的 SMTP 信誉记录？`,`Delete the SMTP reputation record for ${ip}?`):
          tr(`确认移除 SMTP 名单项 ${ip}？`,`Remove SMTP list entry ${ip}?`);
        if(!await ask(message)||!current())return;
        return await change('smtp-list',{...target,action:'remove',identifier:ip,...karma?{confirm:true}:{}});
      }
      const actions=mailActions();
      if(Object.hasOwn(actions,k)){
        if(!await ask(`${tr(`确认${actions[k]}这封邮件？`,`Confirm message action: ${actions[k]}?`)}\n${row.sender} → ${recipientList(row.recipients)}`)||!current())return;
        await change('mail-ops',opData(row,k));
        if(visible())notify(tr('邮局已接受操作','Mail server accepted the request'));
        return;
      }
      await load(k==='prev'||k==='next',k==='refresh');
    }catch(err){if(visible())failure(err);}finally{btn.disabled=false;}
  };
  await load();
}
