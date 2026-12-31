'use strict';
let settingsCategory='page';
const tableAlignments=[['left',tr('靠左','Left')],['center',tr('居中','Center')],['right',tr('靠右','Right')]];
function tableAlignmentKey(){return 'pem-table-alignment:'+state.manager;}
function readTableAlignment(){
  let saved;
  try{if(state.authenticated&&state.manager)saved=JSON.parse(localStorage.getItem(tableAlignmentKey()));}catch{}
  const valid=value=>tableAlignments.some(([id])=>id===value);
  return {header:valid(saved?.header)?saved.header:'center',body:valid(saved?.body)?saved.body:'left'};
}
function applyTableAlignment(){
  const {header,body}=readTableAlignment();
  document.documentElement.style.setProperty('--table-header-align',header);
  document.documentElement.style.setProperty('--table-body-align',body);
}
function organizeSettings(view){
  const root=view.querySelector('#settingsSource');
  const groups={page:tr('页面设置','Appearance'),security:tr('安全设置','Security'),mail:tr('邮局与网络','Servers & network'),modules:tr('功能模块','Modules'),sync:tr('同步设置','Sync'),data:tr('数据与存储','Data & storage')};
  const tabs=document.createElement('div');tabs.className='settings-sections';
  tabs.innerHTML=Object.entries(groups).map(([k,v])=>`<button type="button" data-section="${k}">${v}</button>`).join('');
  const pages={};
  for(const key of Object.keys(groups)){
    const page=document.createElement('section');page.className='settings-section';page.dataset.category=key;pages[key]=page;
  }
  for(const card of root.querySelectorAll('.pref-column > *')){
    const category=card.matches('.modules')?'modules':card.matches('#networkCard,.site-panel,.connection')?'mail':card.id==='syncPanel'?'sync':card.matches('.database')?'data':card.querySelector('#pageTitle,#languageSettings')?'page':'security';
    pages[category].append(card);
  }
  const security=pages.security;
  const policy=document.createElement('div'),credentials=document.createElement('div');
  policy.className=credentials.className='security-stack';
  for(const card of [...security.querySelectorAll(':scope > .panel')]){
    (card.querySelector('#managerPassword,#register')?credentials:policy).append(card);
  }
  security.append(policy,credentials);
  const alignment=readTableAlignment();
  pages.page.insertAdjacentHTML('afterbegin',`<section class="panel"><h2>${tr('列表显示','Lists')}</h2><form id="listOptions">
    ${choose(tr('分页栏位置','Pagination position'),'position',[['top',tr('列表上方','Above')],['bottom',tr('列表下方','Below')]],pagerPosition())}
    ${choose(tr('默认每页条数','Default page size'),'size',mailSizes.map(n=>[n,n]),String(mailPageSize()))}
    <div class="fields">${choose(tr('表头对齐方式','Table header alignment'),'tableHeaderAlign',tableAlignments,alignment.header)}
    ${choose(tr('表格内容对齐方式','Table body alignment'),'tableBodyAlign',tableAlignments,alignment.body)}</div>
    ${hint(tr('仅保存在当前浏览器。表格对齐方式按管理员分别保存。','Saved in this browser. Table alignment is saved separately for each administrator.'))}
    ${submit(tr('保存显示设置','Save display settings'))}</form></section>`);
  const zones=[['',tr(`跟随设备（${deviceZone}）`,`Device time zone (${deviceZone})`)],...zoneOptions.map(id=>[id,id.replaceAll('_',' ')])];
  pages.page.insertAdjacentHTML('beforeend',`<section class="panel"><h2>${tr('时区','Time zone')}</h2><form id="timezoneSettings"><input type="search" aria-label="${tr('搜索时区','Find a time zone')}" placeholder="${tr('搜索时区，例如 Tokyo、Hong Kong','Search time zones, e.g. Tokyo or London')}">${choose(tr('显示与统计时区','Display and reporting time zone'),'timezone',zones,zoneChoice||'')}<small role="status"></small>${hint(tr('适用于当前浏览器的管理后台和 WebMail，保存后刷新页面。','Applies to the admin dashboard and WebMail in this browser. Saving reloads this page.'))}${submit(tr('保存时区','Save time zone'))}</form></section>`);
  const clock=pages.page.querySelector('#timezoneSettings'),picker=clock.elements.timezone,search=clock.querySelector('[type=search]');
  function previewZone(){
    const format=new Intl.DateTimeFormat(tr('zh-CN','en-GB'),{timeZone:picker.value||deviceZone,dateStyle:'medium',timeStyle:'short'});
    clock.querySelector('small').textContent=picker.options.length?tr('当地时间 ','Local time ')+format.format(Date.now()):tr('没有匹配的时区','No matching time zones');
    clock.querySelector('[type=submit]').disabled=!picker.options.length;
  }
  search.oninput=()=>{
    const token=search.value.trim().replaceAll('_',' ').toLowerCase(),current=picker.value;
    const matches=zones.filter(([,name])=>name.toLowerCase().includes(token));
    picker.replaceChildren(...matches.map(([id,label])=>new Option(label,id,false,id===current)));
    previewZone();
  };
  picker.onchange=previewZone;previewZone();
  handleForm(clock,async d=>{
    if(d.timezone)localStorage.setItem('pem-timezone',d.timezone);else localStorage.removeItem('pem-timezone');
    sessionStorage.setItem(pemSite.key('pem-view'),'preferences');
    location.reload();
  });
  const data=document.createElement('section');data.className='panel data-retention';pages.data.prepend(data);
  root.replaceChildren(tabs,...Object.values(pages));
  handleForm(root.querySelector('#listOptions'),async d=>{
    localStorage.setItem('pem-pager-position',d.position);mailPageSize(d.size);
    localStorage.setItem(tableAlignmentKey(),JSON.stringify({header:d.tableHeaderAlign,body:d.tableBodyAlign}));
    applyTableAlignment();notify(tr('显示设置已保存','Display settings saved'));
  });
  function activate(key){
    settingsCategory=key;
    for(const [name,pane] of Object.entries(pages))pane.hidden=name!==key;
    tabs.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.section===key));
    if(key==='data'&&!data.children.length)loadPolicy(data);
  }
  tabs.onclick=e=>{if(e.target.dataset.section)activate(e.target.dataset.section);};activate(settingsCategory);
}
async function loadPolicy(root){
  root.innerHTML=hint(tr('正在读取存储信息…','Loading storage information…'));
  try{paintPolicy(root,await api('data-policy'));}catch(e){root.innerHTML=hint(errorText(e))+opButton(tr('重试','Retry'),'retry');root.querySelector('button').onclick=()=>loadPolicy(root);}
}
function paintPolicy(root,d){
  const fields={cacheDays:tr('投递与登录日志（天）','Delivery and sign-in logs (days)'),protocol:tr('协议日志（天，0 关闭）','Protocol log (days, 0 off)'),archiveMiB:tr('每个邮局的协议归档上限（MiB）','Protocol archive per server (MiB)'),controls:tr('失效管控记录（天）','Inactive mail controls (days)'),interval:tr('管控同步间隔（秒）','Mail control sync (seconds)'),trend:tr('邮箱每日统计缓存（秒，0 关闭）','Daily counts cache (seconds, 0 off)'),runs:tr('每类同步日志最多保留（条）','Sync history per task (entries)'),auditDays:tr('管理审计（天，0 长期保留）','Admin audit (days, 0 keep indefinitely)')};
  root.innerHTML=`<h2>${tr('数据保留策略','Data retention')}</h2>${hint(tr('保留设置对所有邮局生效。以下路径和用量属于当前邮局，路径为 PEM 运行环境内的位置。','Settings apply to all servers. Paths and usage reflect this server inside PEM.'))}
  <h3>${tr('主数据库','Primary database')} · ${esc(databaseName(d.backend))}</h3><code>${esc(d.primary)}</code>
  ${hint(tr('保存邮局配置、模板、审计和同步历史。邮箱资料、配额、Sieve 规则、应用密码元数据和健康状态随同步更新，保存最新一份。','Settings, templates, audit and sync history. The latest mailbox, quota, Sieve, app password metadata and health snapshots are maintained by sync.'))}
  <h3>${tr('采集数据库','Collector database')} · SQLite · ${storage(d.size)} / 512 MiB</h3><code>${esc(d.events)}</code>
  ${hint(tr(`保存投递与登录摘要、邮箱统计缓存、隔离区、投递队列、SMTP 名单、自动封禁和信誉记录。有效记录随来源更新，失效后按设置保留。协议日志已归档 ${d.count} 条，占用 ${storage(d.used)}。`,`Delivery, sign-in, daily counts, quarantine, queue, SMTP lists, bans and reputation. Active records follow Poste.io. Archived protocols: ${d.count} (${storage(d.used)}).`))}
  ${hint(tr('推送模式按采集器授权后台归档；本机或 SSH 在查看时归档。归档前过滤认证信息，达到容量上限时先清理最早的记录。邮件正文和附件在邮局保存，查看时读取。','Push archives in the background when authorized. Local and SSH archive on view. Authentication data is filtered. Oldest archives expire first. Message bodies and attachments stay at Poste.io.'))}
  <form id="retention"><div class="fields">${Object.entries(fields).map(([key,label])=>{const [,lo,hi]=d.limits[key];return opField(label,key,d.values[key],`required min="${lo}" max="${hi}" ${key==='auditDays'&&d.auditManaged?'disabled':''}`,'number');}).join('')}</div>
  ${hint(tr('缩短保留期后，超期记录会在后续查询、同步或写入时清理。Docker 日志轮转由服务器上的 docker-compose.yml 管理。','Expired records are pruned on subsequent queries, sync or writes. Docker log rotation is managed in docker-compose.yml.'))}
  ${d.auditManaged?hint(tr('审计期限已由服务器 PEM_AUDIT_DAYS 指定。','PEM_AUDIT_DAYS controls audit retention.')):''}${submit(tr('保存数据设置','Save retention'))}</form>`;
  handleForm(root.querySelector('form'),async form=>{
    const update=Object.fromEntries(Object.entries(form).filter(([k,v])=>Number(v)!==d.values[k]).map(([k,v])=>[k,Number(v)]));
    if(!Object.keys(update).length)return;
    if(!await ask(tr('设置将应用于全部邮局，缩短期限或关闭归档会清理超期数据。确认保存？','Apply to all servers? Shortening retention or disabling archiving removes expired records.')))return;
    const result=await api('data-policy',update);state.cacheDays=result.values.cacheDays;
    const old=document.querySelector('.modules [name=cacheDays]');if(old)old.value=state.cacheDays;
    if(root.isConnected)paintPolicy(root,result);notify(tr('数据设置已保存','Data settings saved'));
  });
}
