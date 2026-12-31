'use strict';
const $ = s => document.querySelector(s);
const app = $('#app'), dialog = $('#dialog');
let state, tab = 'overview', messageTimer, page = 1, query = '', domains = [], templates = {}, serial = 0;
const labels={overview:tr('监控面板','Dashboard'),boxes:tr('邮箱管理','Mailboxes'),rules:tr('Sieve 模板','Sieve templates'),operations:tr('邮件管控','Mail controls'),activity:tr('邮局日志','Mail logs'),syncLog:tr('同步日志','Sync log'),systemLog:tr('系统日志','System logs'),doctor:'MailDoctor',audit:tr('管理审计','Audit log'),preferences:tr('设置','Settings')};
const icon=name=>`<svg class="ui-icon" aria-hidden="true" viewBox="0 0 24 24"><use href="/static/icons.svg#${name}"/></svg>`;
const esc = s => String(s ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const brand = `<div class="brand"><img src="/static/logo.svg" alt="${tr('飞燕','Swallow')}" width="42" height="42"><span>PosteEmailManager<small>${PEM_VERSION}</small></span></div>`;
const hint = text => `<p class="hint">${esc(text)}</p>`;
const button = (text, action, symbol='', variant='') => `<button type="button" class="${variant}" data-do="${action}">${symbol ? icon(symbol) : ''}${esc(text)}</button>`;
const stamp = (text, type='ok') => `<span class="badge ${type}">${esc(text)}</span>`;
const input = (label,name,type='text',placeholder='',attrs='') => `<label>${label}<input ${attrs.includes('autocomplete="username"')||attrs.includes('autocomplete="new-password"')||attrs.includes('autocomplete="current-password"')?'':'data-1p-ignore="true"'} type="${type}" name="${name}" placeholder="${esc(placeholder)}" ${attrs}></label>`;
const submit = text => `<button class="primary" type="submit">${text}</button>`;
const empty = text => `<div class="empty">${esc(text)}</div>`;
function notify(text, bad=false) {
  clearTimeout(messageTimer);
  const el = $('#notice'); el.textContent = text; el.hidden = false; el.className = bad ? 'error' : '';
  messageTimer = setTimeout(() => el.hidden = true, 5200);
}
const reads=new Map(), effectsCache=new Map();
const cachedPaths=new Set(['health','domains','boxes','box','box/activity','sieve/effect','doctor','activity/summary','activity/delivery','activity/login']);
function filterMemory(name){
  const key=state?.authenticated&&state.manager&&state.site?'pem-filters:'+JSON.stringify([state.site,state.server,state.manager,name]):'';
  return {
    read(){
      try{
        const saved=key&&JSON.parse(localStorage.getItem(key));
        if(saved&&typeof saved==='object'&&!Array.isArray(saved))return saved;
      }catch{}
      return {};
    },
    write(value){try{if(key)localStorage.setItem(key,JSON.stringify(value));}catch{}},
    clear(){try{if(key)localStorage.removeItem(key);}catch{}}
  };
}
function filterText(value,max){
  return typeof value==='string'&&value.length<=max&&!/[\x00-\x1f\x7f]/.test(value)?value:'';
}
function shiftDay(value,n){
  const d=new Date(value+'T00:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);
}
function filterRange(saved,limit=0){
  const {days,from,to}=saved||{};
  if([1,3,7].includes(days))return {days};
  const valid=d=>typeof d==='string'&&/^\d{4}-\d\d-\d\d$/.test(d)&&Number.isFinite(Date.parse(d))&&shiftDay(d,0)===d;
  if(valid(from)&&valid(to)&&from>='1970-01-01'&&from<=to&&to<=dayText(Date.now())&&(!limit||to<=shiftDay(from,limit-1)))return {from,to};
  return limit?{days:7}:{};
}
function dateBounds(range){
  if(!range.days)return range;
  const to=dayText(Date.now());
  return {from:shiftDay(to,1-range.days),to};
}
function dateRange(limit=0){
  return `<div class="row date-range" data-limit="${limit}"><input type="hidden" name="from"><input type="hidden" name="to">${[[1,tr('今天','Today')],[3,tr('近3天','Last 3 days')],[7,tr('近7天','Last 7 days')]].map(([n,label])=>`<button type="button" data-days="${n}">${label}</button>`).join('')}<button type="button" data-calendar></button></div>`;
}
function bindRange(root,apply){
  const bar=root.querySelector('.date-range'),from=bar.querySelector('[name=from]'),to=bar.querySelector('[name=to]'),trigger=bar.querySelector('[data-calendar]');
  const limit=Number(bar.dataset.limit);
  bar.querySelectorAll('[data-days]').forEach(b=>b.onclick=()=>apply({days:Number(b.dataset.days)}));
  trigger.onclick=()=>calendarDialog(from.value,to.value,limit,(from,to)=>apply(from?{from,to}:{}));
  trigger.title=tr('选择日期','Select dates');
  return range=>{
    const bounds=dateBounds(range),{from:start='',to:end=''}=bounds;
    from.value=start;to.value=end;
    trigger.textContent=start?(start===end?start:`${start} — ${end}`):tr('指定日期','Custom dates');
    bar.querySelectorAll('[data-days]').forEach(b=>b.setAttribute('aria-pressed',range.days===Number(b.dataset.days)));
    return bounds;
  };
}
function calendarDialog(start,end,limit,apply,available=null){
  const today=dayText(Date.now()),single=!!available,box=document.createElement('dialog');
  let anchor=start||today,month=anchor.slice(0,7)+'-01',selectEnd=false;
  box.className='pem-calendar';
  box.innerHTML=`<div class="dialog-scroll" tabindex="0"><div class="between"><strong>${tr('选择日期','Select dates')}</strong><button type="button" autofocus data-close>${tr('取消','Cancel')}</button></div>
    <div class="between"><button type="button" data-month="-1" aria-label="${tr('上个月','Previous month')}">‹</button><strong data-title></strong><button type="button" data-month="1" aria-label="${tr('下个月','Next month')}">›</button></div><div class="calendar-grid"></div>
    ${single?'':`<div class="row"><button type="button" data-edge="0"></button><button type="button" data-edge="1"></button></div><div class="row calendar-span"><button type="button" data-span="-1">${tr('往前','Before')}</button><input aria-label="${tr('天数','Days')}" type="number" min="1" max="${limit||36500}" required value="3">${tr('天（含选中日）','days incl. selection')}<button type="button" data-span="1">${tr('往后','After')}</button></div><small role="alert"></small><div class="row">${limit?'':`<button type="button" data-clear>${tr('不限日期','All dates')}</button>`}<button type="button" class="primary" data-ok>${tr('确定','Apply')}</button></div>`}</div>`;
  const q=s=>box.querySelector(s);
  function draw(){
    q('[data-title]').textContent=month.slice(0,7);
    const first=new Date(month).getUTCDay(),days=new Date(Date.UTC(+month.slice(0,4),+month.slice(5,7),0)).getUTCDate();
    q('.calendar-grid').innerHTML=tr('日 一 二 三 四 五 六','Su Mo Tu We Th Fr Sa').split(' ').map(x=>`<small>${x}</small>`).join('')+Array.from({length:days},(_,i)=>{
      const date=shiftDay(month,i),disabled=single?!available.includes(date):date>today;
      return `<button type="button" data-date="${date}" ${i?'':`class="weekday-${first}"`} ${disabled?'disabled':''} aria-pressed="${date===start||date===end}" ${date>start&&date<end?'data-inside':''}>${i+1}</button>`;
    }).join('');
    q('[data-month="-1"]').disabled=month<=(single?available[0].slice(0,7)+'-01':'1970-01-01');
    q('[data-month="1"]').disabled=month.slice(0,7)>=(single?available.at(-1):today).slice(0,7);
    if(single)return;
    box.querySelectorAll('[data-edge]').forEach((b,i)=>{b.textContent=(i?tr('结束 ','To '):tr('开始 ','From '))+(i?end:start||'—');b.setAttribute('aria-pressed',i===Number(selectEnd));});
    const invalid=!start||start<'1970-01-01'||end<start||end>today||(limit&&end>shiftDay(start,limit-1));
    q('[data-ok]').disabled=!!invalid;
    q('[role=alert]').textContent=invalid&&start?(limit?tr(`请选择截至今天、最多 ${limit} 天的区间`,`Select up to ${limit} days through today`):tr('请检查日期范围','Check the date range')):'';
  }
  box.onclick=e=>{
    const b=e.target.closest('button');if(!b||b.disabled)return;
    const d=b.dataset;
    if('close' in d)return box.close();
    if('ok' in d||'clear' in d||single&&d.date){box.close();return 'clear' in d?apply('',''):apply(d.date||start,d.date||end);}
    if(d.month){const m=new Date(month);m.setUTCMonth(m.getUTCMonth()+Number(d.month));month=m.toISOString().slice(0,10);}
    if(d.edge){selectEnd=d.edge==='1';anchor=(selectEnd?end:start)||today;month=anchor.slice(0,7)+'-01';}
    if(d.date){anchor=d.date;if(selectEnd&&start){end=anchor;if(end<start)[start,end]=[end,start];}else start=end=anchor;selectEnd=!selectEnd;}
    if(d.span){const n=q('input');if(!n.reportValidity())return;const delta=Number(n.value)-1;start=d.span==='-1'?shiftDay(anchor,-delta):anchor;end=d.span==='1'?shiftDay(anchor,delta):anchor;}
    draw();
  };
  draw();document.body.append(box);box.onclose=()=>box.remove();box.showModal();
}
function invalidateReads(){
  reads.clear();effectsCache.clear();
}
function safeOptions(path,data){
  const fields=(obj,keys)=>obj&&Object.keys(obj).every(k=>keys.includes(k)&&typeof obj[k]!=='object');
  if(path==='webmail')return fields(data,['mode','automatic','saved','stored','appSaved']);
  return data.status==='ok'&&Number.isInteger(data.checked)&&Array.isArray(data.items)&&
    Object.keys(data).every(k=>['items','checked','status'].includes(k))&&data.items.every(x=>fields(x,['id','name','permissions','created','used']));
}
async function api(path,body,signal,force=false){
  const route=path.split('?')[0],get=body===undefined;
  const options=!get&&typeof body?.email==='string'&&Object.keys(body).length===2&&
    ((path==='app-passwords'&&body.action==='list')||(path==='webmail'&&body.action==='options'));
  if(!get&&!options){
    const write=!['verify','passkey/options','password','connection/test','sites/probe','doctor','sieve/preview'].includes(path)&&
      !(['mail-ops','smtp-list','sieve/batch'].includes(path)&&['list','preview'].includes(body?.action));
    if(path==='logout')invalidateReads();
    try{return await requestApi(path,body,signal,force);}
    finally{if(write)invalidateReads();}
  }
  const ttl=Number.isInteger(state?.readCacheSeconds)?Math.min(600,state.readCacheSeconds):60;
  if(signal||!state?.authenticated||ttl<=0||(!options&&!cachedPaths.has(route)))return requestApi(path,body,signal,force);
  const cache=route==='sieve/effect'?effectsCache:reads;
  const key=JSON.stringify([pemSite.id,state.site,state.server,state.manager,state.admin,language,path,body?.email]);
  const hit=cache.get(key);
  if(hit&&(hit.pending?(!force||hit.force):(!force&&hit.until>Date.now())))return hit.promise;
  const entry={pending:true,force,route};
  cache.delete(key);
  if(cache.size>=(cache===reads?64:256))cache.delete(cache.keys().next().value);
  cache.set(key,entry);
  entry.promise=requestApi(path,body,signal,force).then(data=>{
    if(data&&!data.error&&!data.unavailable&&!(route==='health'&&!data.api)&&(!options||safeOptions(path,data))){
      entry.pending=false;entry.until=Date.now()+ttl*1000;
    }
    return data;
  }).finally(()=>{if(entry.pending&&cache.get(key)===entry)cache.delete(key);});
  return entry.promise;
}
async function requestApi(path, body, signal, force) {
  const headers={'X-PEM-Lang':language,'X-PEM-Timezone':displayZone};
  if(force&&body===undefined)headers['X-PEM-Refresh']='1';
  if(pemSite.id&&!['setup','login','logout'].includes(path)&&!path.startsWith('passkey/'))headers['X-PEM-Site']=pemSite.id;
  const current=serial,session=state;
  if(session?.sessionId&&!['state','setup','login'].includes(path))headers['X-PEM-Session']=session.sessionId;
  const options=body===undefined?{cache:'no-store',headers,signal}:{method:'POST',headers:{...headers,'Content-Type':'application/json','X-PEM':'1'},body:JSON.stringify(body),signal};
  for(let attempt=0;;attempt++){
    const r=await fetch('/api/'+path,options);
    const data=await r.json().catch(()=>({error:`${tr('请求失败','Request failed')} (${r.status})`}));
    if(session!==state)throw new Error(tr('会话已切换，请重试。','Session changed. Try again.'));
    if(r.ok){
      if(body&&['account','boxes','sieve','status','monitor','connection/tls','sieve/batch'].includes(path))watchSync(300);
      return data;
    }
    if(!attempt&&(!signal||path==='webmail/migration'&&!signal.aborted)&&r.status===403&&data.reauth===true&&state?.authenticated&&current===serial){
      state.reauthMinutes=data.reauthMinutes??state.reauthMinutes;
      if(!await reauthenticate()||current!==serial)throw new Error(tr('已取消验证，操作已停止。','Verification cancelled. Action skipped.'));
      continue;
    }
    const expired=data.sessionError&&[401,409].includes(r.status)&&session?.authenticated;
    const blocked=r.status===403&&/封禁|banned|blocked/i.test(data.error);
    const changed=r.status===409&&(path==='setup'||/邮局已变更|select a connected server again/i.test(data.error));
    if(current===serial&&path!=='state'&&(expired||blocked||changed)){
      await start();
      if(expired&&!state?.authenticated&&$('.login .feedback'))$('.login .feedback').textContent=data.error;
    }
    if(path==='webmail' && r.status===409 && data.mailboxLogin) return data;
    throw new Error(data.error);
  }
}
const tlsNames = {public:tr('系统公信 CA（默认）','System trust (default)'), system:tr('服务器指定 CA','Server-configured CA'), ca:tr('上传 CA 证书','Upload CA certificate'), pin:tr('固定 SHA-256 指纹','Pin SHA-256 fingerprint'), test:tr('跳过验证 · 仅限同机测试','Skip checks · local testing only')};
const probeButton=text=>`<div class="probe-area">${button(text,'probe','pulse')}<div class="probe" role="status"></div></div>`;
function tlsFields(serverCA=state.serverCA) {
  return `<div class="tls">
    <label>${tr('证书验证方式','Certificate verification')}<select name="tlsMode">${Object.entries(tlsNames).filter(([mode])=>mode!=='system'||serverCA).map(([mode,text])=>`<option value="${mode}" ${mode==='test'&&!state.localTest?'disabled':''}>${text}${mode==='test'&&!state.localTest?tr('（已关闭）',' (unavailable)'):''}</option>`).join('')}</select></label>
    <div data-mode="public">${hint(tr('使用系统信任的 CA 校验证书和主机名，适用于公网证书。','Check the certificate and hostname against the system trust store.'))}</div>
    <div data-mode="system" hidden>${hint(tr('仅使用服务器配置的 PEM_CA 验证，适用于自建 CA。','Trust only the server’s PEM_CA for this connection.'))}</div>
    <div data-mode="ca" hidden><label>${tr('CA 公共证书','Public CA certificate')}<input type="file" name="caFile" accept=".pem,.crt,.cer" disabled></label>${hint(tr('选择 PEM 格式的 CA 证书，最大 24 KB。请勿上传私钥。','Choose a public CA certificate in PEM format, up to 24 KB. Keep the private key on the server.'))}</div>
    <div data-mode="pin" hidden><label>${tr('SHA-256 指纹','SHA-256 fingerprint')}<input name="pin" autocapitalize="off" autocomplete="off" maxlength="128" spellcheck="false" placeholder="${tr('从邮局服务器核对并粘贴指纹','Paste the fingerprint verified on the mail server')}" disabled></label>${hint(tr('信任指定证书并检查有效期。更换证书前请先切换验证方式。','Trust this certificate and check its expiry. Switch verification methods before replacing it.'))}</div>
    <div data-mode="test" hidden><label class="check"><input type="checkbox" name="confirmTest" disabled>${tr('我确认仅在同一台测试机上使用','I confirm both services run on this test machine')}</label><p class="hint danger">${tr('只允许 127.0.0.1 或 [::1]。跳过验证后，无法确认接收管理员密码的服务身份。','Only 127.0.0.1 and [::1] are allowed. Skipping verification prevents the console from confirming the identity of the server receiving the admin password.')}</p></div>
    </div>`;
}
function tlsChange(f){
  f.querySelectorAll('.tls [data-mode]').forEach(group=>{
    group.hidden=group.dataset.mode!==f.elements.tlsMode.value;
    group.querySelectorAll('input').forEach(el=>{el.disabled=group.hidden;el.required=!group.hidden;});
  });
  f.querySelector('.probe').replaceChildren();
}
async function connectionFields(f){
  const els=f.elements;
  const data={tlsMode:els.tlsMode.value,server:els.server?.value.trim()};
  if(data.tlsMode==='ca') {
    const file=els.caFile.files[0];
    if(!file || file.size>24576) throw new Error(tr('请选择不超过 24 KB 的 CA 证书','Select a CA certificate up to 24 KB.'));
    data.ca=(await file.text()).trim();
    if(!/^-----BEGIN CERTIFICATE-----/.test(data.ca)||data.ca.includes('PRIVATE KEY')) throw new Error(tr('请选择 PEM 格式的 CA 公共证书','Select a public CA certificate in PEM format.'));
  }
  if(data.tlsMode==='pin') data.pin=els.pin.value.trim();
  if(data.tlsMode==='test') data.confirmTest=els.confirmTest.checked;
  return data;
}
function probeError(out,e){
  const message=document.createElement('span');
  message.className='error';message.textContent=errorText(e);
  out.replaceChildren(message);out.scrollIntoView({block:'nearest'});
}
async function checkConnection(f){
  const out=f.querySelector('.probe');
  const loading=document.createTextNode(tr('正在验证 HTTPS 和管理 API…','Checking HTTPS and the admin API…'));
  out.replaceChildren(loading);
  try{
    const data=await connectionFields(f);
    if(!loading.isConnected)return;
    const result=await api(f.id==='siteAdd'?'sites/probe':'connection/test',data);
    if(!loading.isConnected)return;
    out.innerHTML=(result.server?hint(result.server):'')+connectionResult(result);
    out.scrollIntoView({block:'nearest'});
    return data;
  }catch(e){if(loading.isConnected)probeError(out,e);}
}
function connectionResult(r){
  return `<div class="check-result">${stamp(r.mode==='test'?tr('接口可达 · 未验证证书','API reachable · certificate unchecked'):tr('证书验证通过 · 管理接口可达','Certificate verified · API reachable'),r.mode==='test'?'warning':'ok')}<details><summary>${tr('证书详情','Certificate details')}</summary><p>${tr('有效期至','Expires')} ${esc(time(r.expires))}</p><code>SHA-256 ${esc(r.fingerprint)}</code></details></div>`;
}
const languageForm=()=>`<form id="languageSettings">${choose(tr('语言','Language'),'locale',[['zh','简体中文'],['en','English']],language)}${submit(tr('应用','Apply'))}</form>`;
const hasWebmail=()=>state.webmailEnabled&&(state.site||state.sites?.length);
const webmail=()=>!hasWebmail()?'':`<a class="webmail" href="${esc(webmailURL())}" target="_blank" rel="noopener noreferrer">WebMail${icon('external-link')}</a>`;
const credits=()=>`<div class="credits"><a href="https://github.com/RexLee0929" target="_blank" rel="noopener noreferrer">Rex Lee</a><a href="mailto:rexlee@rexleepro.com">rexlee@rexleepro.com</a><a href="https://github.com/RexLee0929/PosteEmailManager" target="_blank" rel="noopener noreferrer">GitHub ${icon('external-link')}</a><a href="https://github.com/RexLee0929/PosteEmailManager/issues" target="_blank" rel="noopener noreferrer">${tr('问题反馈','Issues')}</a></div>`;
function signInMethods(){
  const mode=state.loginMode||(state.passkeyOnly?'passkeyOnly':'passwordFirst');
  const key=mode!=='passwordOnly'&&(state.hasPasskey||mode==='passkeyOnly');
  return {key,password:mode!=='passkeyOnly',keyFirst:key&&mode!=='passwordFirst'};
}
function auth() {
  const setup = !state.initialized;
  const {key,password,keyFirst}=signInMethods();
  const keyButton=!setup&&key?button(tr('使用通行密钥登录','Sign in with a passkey'),'passkey','key',keyFirst?'wide primary':'wide'):'';
  app.innerHTML = `<div class="auth"><aside>${brand}<div class="intro"><div class="art"><svg viewBox="0 0 360 230" aria-hidden="true"><circle cx="182" cy="115" r="105"/><circle cx="182" cy="115" r="84"/><path stroke-dasharray="5 8" d="M0 160Q63 63 180 107T360 50"/><g transform="translate(111 57) rotate(-12 70 50)"><rect width="142" height="104" rx="13"/><path d="M2 8l69 55 69-55M4 98l50-49m83 49L88 49"/></g><circle class="seal" cx="248" cy="149" r="30"/><path class="tick" d="M235 149l9 9 17-19"/></svg></div><h1>${tr('管理你的邮局','Manage your mail server')}</h1><p>${tr('邮箱、过滤规则与服务状态，集中管理。','Manage mailboxes, filters and service health in one place.')}</p></div><small>POSTE.IO &nbsp; / &nbsp; MAIL ADMINISTRATION</small></aside>
  <section><div class="login"><div class="between"><div class="eyebrow">PosteEmailManager</div>${button(tr('语言','Language'),'languageSettings','globe')}</div><h1>${setup?tr('创建 PEM 管理员','Create PEM administrator'):tr('登录 PEM 管理后台','Sign in to PEM')}</h1>
  ${hint(setup?tr('创建独立的本地账户。登录后即可添加或管理 Poste.io 邮局。','Create a local account to add or manage Poste.io servers after signing in.'):tr('使用 PosteEmailManager 本地账户登录。','Use your local PosteEmailManager account.'))}
    ${setup?`<div>${input(tr('初始化口令','Setup token'),'token','password',tr('服务器生成的 15 分钟口令','15-minute token generated on the server'),'required autocomplete="off"')}<details class="token-help"><summary>${tr('如何获取口令','Get a setup token')}</summary><p>${tr('在服务器的程序目录下，以 root 身份执行（使用项目虚拟环境）','From the application directory as root, use the project virtual environment')}</p><code>${setupCommand}</code><p>${tr('Docker 部署时，在容器内以服务账号执行','For Docker, run inside the container as the service user')}</p><code>python app.py setup-token</code></details></div>`:''}
  ${keyFirst?keyButton:''}
  ${!setup&&keyFirst&&password?`<details class="login-alternative"><summary>${tr('改用账户密码登录','Use a password instead')}</summary>`:''}
  ${setup || password ? `<form method="post" id="${setup?'setup':'login'}">
    ${input(tr('PEM 登录邮箱','PEM email'),'admin','email','admin@example.com','required autocomplete="username" autocapitalize="off" spellcheck="false"')}
    ${input(tr('PEM 登录密码','PEM password'),'password','password',setup?tr('8 至 256 个字符','8 to 256 characters'):tr('请输入密码','Enter password'),setup?'required minlength="8" maxlength="256" autocomplete="new-password"':'required autocomplete="current-password"')}
    ${setup?input(tr('确认密码','Confirm password'),'confirm','password','','required minlength="8" maxlength="256" autocomplete="new-password"'):hint(tr('连续两次密码错误将封禁当前 IP。','Two consecutive incorrect passwords will block this IP.'))}
    ${submit(setup?tr('创建并登录','Create and sign in'):tr('登录','Sign in'))}</form>`:''}
  ${!setup&&keyFirst&&password?'</details>':''}
  ${keyFirst?'':keyButton}<div class="feedback" role="alert"></div>${webmail()}${credits()}</div></section></div>`;
}
function managerHome(){
  app.innerHTML=`<section class="manager-home"><div class="between">${brand}<div class="row"><span>${esc(state.manager)}</span>${button(tr('退出登录','Sign out'),'logout','logout')}</div></div>
    <div class="pref-grid"><div class="pref-column"><section class="panel"><h1>${tr('尚未绑定邮局','No mail servers linked')}</h1>
    ${hint(tr('添加 Poste.io 邮局后，即可管理邮箱和监控服务状态。','Add a Poste.io server to manage mailboxes and monitor service health.'))}
    ${button(tr('添加邮局','Add mail server'),'siteAdd','plus','primary wide')}</section>
    <section class="panel" id="runtime"></section>${networkPanel()}${databasePanel()}<section class="panel"><h2>${icon('globe')}${tr('界面语言','Display language')}</h2>${languageForm()}</section></div>
    <div class="pref-column">${securityPanels()}</div>
    <div class="pref-column pref-wide">${modulesPanel()}<details class="panel" id="unboundSystemLogs"><summary>${labels.systemLog}</summary><div></div></details></div></div>${credits()}</section>`;
  renderRuntime();
  bindModules(app);
  const logs=$('#unboundSystemLogs');
  logs.ontoggle=()=>{if(logs.open&&!logs.dataset.loaded){logs.dataset.loaded='1';systemLogsPage(logs.lastElementChild);}};
}
function ipRouteInfo(route){
  if(!route)return '';
  const labels={direct:tr('直接连接','Direct connection'),peer:tr('仅取得代理地址','Proxy address only'),
    forwarded:'X-Forwarded-For',cloudflare:'CF-Connecting-IP',proxy:'X-PEM-Client-IP'};
  const headerState=received=>received?tr('已收到','Received'):tr('未收到','Missing');
  const guidance=!route.trusted&&(route.proxyHeaderReceived||route.forwardedHeaderReceived)
    ? tr('已收到转发头。请在当前策略文件中把 Caddy 到 PEM 的直连地址加入 trusted_proxies。','Forwarding headers arrived. Add the Caddy-to-PEM connection peer to trusted_proxies in the active policy file.')
    : route.trusted&&!route.explicitHeader&&route.proxyHeaderReceived&&route.source!=='proxy'
    ? tr('已收到 X-PEM-Client-IP。启用 use_proxy_ip_header 后才会使用该头；当前采用标准转发链。','X-PEM-Client-IP arrived. Set use_proxy_ip_header to use it; PEM is currently reading the standard forwarding chain.')
    : route.cloudflareEdge
    ? tr('识别到 Cloudflare 边缘节点。请对比 Caddy 日志中的 request.client_ip 与 request.remote_ip。','A Cloudflare edge address was detected. Compare request.client_ip with request.remote_ip in the Caddy log.')
    : route.source==='peer'?tr('转发链只包含代理地址。请检查 Caddy 转发的客户端地址。','The forwarding chain contains only a proxy address. Check the client address forwarded by Caddy.'):'',
  mode=route.explicitHeader?'X-PEM-Client-IP':'X-Forwarded-For';
  return `<div class="item">${tr('直连对端','Connection peer')} <code>${esc(route.peer)}</code></div>
    <div class="item">${tr('可信代理','Trusted proxy')} ${stamp(route.trusted?tr('已匹配','Matched'):tr('未匹配','Not matched'),route.trusted?'ok':'neutral')}</div>
    <div class="item">${tr('访问 IP 来源','Client IP source')} <span>${esc(labels[route.source]||'')}</span></div>
    ${route.policyFile?`<details><summary>${tr('转发诊断','Forwarding diagnostics')}</summary>
      <div class="item">${tr('策略文件','Policy file')} <code>${esc(route.policyFile)}</code></div>
      <div class="item">${tr('转发模式','Forwarding mode')} <span>${mode}</span></div>
      <div class="item">X-PEM-Client-IP <span>${headerState(route.proxyHeaderReceived)}</span></div>
      <div class="item">X-Forwarded-For <span>${headerState(route.forwardedHeaderReceived)}</span></div></details>`:''}
    ${guidance?hint(guidance):''}`;
}
const loginMethods={
  passwordFirst:tr('账户密码优先','Password first'),passkeyFirst:tr('通行密钥优先','Passkey first'),
  passwordOnly:tr('仅账户密码','Password only'),passkeyOnly:tr('仅通行密钥','Passkey only')
};
function loginPolicyForm(){
  const current=state.loginMode||(state.passkeyOnly?'passkeyOnly':'passwordFirst');
  if(state.passkeyManaged||state.readOnly)return `<div class="item">${tr('登录方式','Sign-in method')} ${stamp(loginMethods[current])}</div>`+
    (state.passkeyManaged?hint(tr('登录方式由服务器 PEM_PASSKEY_ONLY 管理。','PEM_PASSKEY_ONLY controls sign-in on the server.')):'');
  return `<form id="loginPolicy">${choose(tr('后台登录方式','Console sign-in method'),'mode',Object.entries(loginMethods),current)}
    ${hint(tr('适用于所有后台账户的登录和身份复核。优先模式允许改用另一种方式。','Applies to sign-in and verification for all console accounts. A preferred method allows a fallback.'))}
    ${submit(tr('保存登录方式','Save sign-in method'))}</form>`;
}
function securityPanels(){
  const account=state.site?`<div class="mobile account">${esc(state.manager)}${button(tr('退出登录','Sign out'),'logout','logout')}</div>`:'';
  return `${account}${userPanel()}<section class="panel"><h2>${icon('security')}${tr('我的登录密码','My password')}</h2>
        ${hint(tr(`修改密码后，${state.manager} 的所有会话将注销。`,`Changing the password signs ${state.manager} out of all sessions.`))}
        <form id="managerPassword" method="post">
          ${input(tr('当前密码','Current password'),'currentPassword','password','','required autocomplete="current-password"')}
          ${input(tr('新密码','New password'),'newPassword','password',tr('12 至 256 个字符','12 to 256 characters'),'required minlength="12" autocomplete="new-password"')}
          ${input(tr('确认新密码','Confirm new password'),'confirm','password','','required minlength="12" autocomplete="new-password"')}
          ${submit(tr('修改密码并退出登录','Change password and sign out'))}
        </form></section>
        <div class="panel"><h2>${tr('通行密钥','Passkeys')}</h2>${hint(/^\d+\.\d+\.\d+\.\d+$|^\[/.test(location.hostname)?tr('当前通过 IP 访问。请使用受信任的 HTTPS 域名或 localhost 注册通行密钥。','Use a trusted HTTPS domain or localhost to register a passkey. IP addresses are unsupported.'):tr(`通行密钥仅用于本管理后台。距上次验证超过 ${state.reauthMinutes} 分钟时，添加或移除设备需复核身份。`,`Passkeys belong to this console. Adding or removing a device requires verification after ${state.reauthMinutes} min.`))}
        ${state.keys.map(k=>`<div class="item" data-key="${esc(k.id)}"><strong>${esc(k.name)}</strong>${button(tr('移除','Remove'),'remove','','danger')}</div>`).join('')}
        <form id="register" class="row"><input name="name" placeholder="${tr('设备名称','Device name')}" aria-label="${tr('设备名称','Device name')}" maxlength="80" required>${submit(tr('添加通行密钥','Add passkey'))}</form></div>
        <div class="panel"><h2>${tr('访问策略','Access policy')}</h2><div class="item">${tr('当前访问 IP','Current client IP')} <code>${esc(state.clientIp)}</code></div>${ipRouteInfo(state.ipRoute)}${hint(tr('后台空闲 30 分钟或登录满 8 小时后需重新登录。更换访问 IP 也会要求重新登录。','Sign in again after 30 minutes of inactivity, 8 hours total or a change of client IP.'))}${loginPolicyForm()}
        <form id="reauthWindow">${opField(tr('再次验证间隔（分钟）','Verification window (minutes)'),'reauthMinutes',state.reauthMinutes,'min="1" max="120" required','number')}
          ${hint(tr('可设为 1 至 120 分钟，默认 5 分钟。从 PEM 登录或上次复核开始计时，超时后执行敏感操作需再次验证。','Set 1–120 minutes (default 5). Sensitive actions require verification after this time since PEM sign-in or last verification.'))}
          ${submit(tr('保存复核时间','Save verification window'))}</form>
        ${hint(tr('IP 黑白名单和可信代理由服务器 access.json 管理。连续两次密码错误会自动封禁该 IP。','The server file access.json controls allowed IPs, blocked IPs and trusted proxies. Two incorrect passwords block an IP.'))}</div>`;
}
function connectionPanel(){
  return `<div class="panel connection"><h2>${tr('邮局连接','Mail server connection')}</h2><div class="item"><strong>${esc(state.server)}</strong>${stamp(state.monitor?tr('已配置监控','Monitoring configured'):tr('基础监控','Basic monitoring'),state.monitor?'ok':'neutral')}</div><div class="item">${stamp(tlsNames[state.tlsMode],state.tlsMode==='test'?'warning':'ok')}<div class="row">${button(tr('测试连接','Test connection'),'probeCurrent','pulse')}${button(tr('更改验证方式','Change TLS settings'),'tls')}</div></div><div id="currentProbe" aria-live="polite"></div>${hint(tr('在 Poste.io 的 System settings → Monitoring 启用远程监控，复制只读令牌。','Enable remote monitoring in Poste.io under System settings → Monitoring and copy its read-only token.'))}<form id="monitor" data-1p-ignore="true" class="row"><input data-1p-ignore="true" type="password" name="monitorToken" placeholder="${tr('输入新的监控令牌','Enter a new monitoring token')}" aria-label="${tr('监控令牌','Monitoring token')}" autocomplete="off" required>${submit(tr('验证并保存','Verify and save'))}</form>${state.monitor?button(tr('移除监控令牌','Remove monitoring token'),'removeMonitor','','danger'):''}</div>`;
}
function shell() {
  app.innerHTML = `<div class="shell"><aside>${brand}<nav aria-label="${tr('主要功能','Main navigation')}">${Object.entries(labels).map(([id,label],i)=>`<button type="button" data-do="${id}">${icon(id==='systemLog'?'activity':id)}<span class="desktop-title">${label}</span><span class="mobile-title">${[tr('监控','Home'),tr('邮箱','Mail'),tr('模板','Rules'),tr('管控','Controls')][i]||label}</span></button>`).join('')}${!hasWebmail()?'':button('WebMail','webmail','external-link')}${button(tr('更多','More'),'more','more','more-nav')}</nav><footer><span>${esc(state.manager)}</span>${button(tr('退出登录','Sign out'),'logout','logout')}</footer></aside>
  <section class="workspace"><header><div><div class="eyebrow">${esc(new URL(state.server).host)}</div><h1 id="title"></h1></div><div class="row">${webmail()}${button(tr('新建邮箱','New mailbox'),'new','plus','primary')}</div></header><div id="view"></div>${credits()}</section></div>`;
}
function overviewSyncError(data){
  const area=$('#domains');if(!area)return;
  let error=$('#domainSyncError');
  if(!data?.mail.error){error?.remove();return;}
  if(!error){
    error=document.createElement('p');error.id='domainSyncError';error.className='hint error';
    error.setAttribute('role','status');area.before(error);
  }
  error.textContent=(data.mail.lastSnapshot??data.mail.lastSuccess)?tr('邮局同步未完成，正在显示已保存的数据。请查看同步日志。','Mail sync incomplete. Showing saved data. See the sync log.'):tr('邮局同步失败，请查看同步日志。','Mail sync failed. See the sync log.');
}
let watchHandle,watchEpoch=0;
function watchSync(delay=5000){
  clearTimeout(watchHandle);
  const session=state,epoch=++watchEpoch;
  if(!session?.authenticated||!session.site)return;
  watchHandle=setTimeout(async()=>{
    try{
      if(document.hidden)return;
      const data=await api('sync?brief=1');
      if(state!==session||epoch!==watchEpoch)return;
      const old=state.syncStatus;
      state.syncStatus=data;
      if(data.version===old?.version&&data.kind===old.kind)return;
      const mail=data.mail.version!==old?.mail.version,healthChanged=data.health.version!==old?.health.version||data.releaseChecked!==old?.releaseChecked;
      if(mail)invalidateReads();
      else if(healthChanged)for(const [key,entry] of reads)if(entry.route==='health')reads.delete(key);
      overviewSyncError(data);syncUpdated();
      if(tab==='overview'){
        if(healthChanged)await health(false);
        if(mail&&tab==='overview')await syncOverview();
      }else if(mail&&!dialog.open&&!$('.batch-panel[open]')){
        if(tab==='boxes')await mailboxes($('#view'),serial);
        if(tab==='rules'&&!$('.editor'))await show(tab);
        if(tab==='doctor'&&!$('.doctor form'))await doctorPage($('#view'));
      }
    }catch(e){
      const out=$('.sync-message');
      if(epoch===watchEpoch&&state===session&&out)out.textContent=errorText(e);
    }
    finally{if(epoch===watchEpoch&&state===session)watchSync(session.syncStatus?.running?1200:5000);}
  },delay);
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)watchSync(0);});
async function start() {
  const current=++serial;
  ++watchEpoch;clearTimeout(watchHandle);
  invalidateReads();
  dialog.close(); dialog.innerHTML=''; $('.prompt-dialog')?.close();
  delete dialog.dataset.created;delete dialog.dataset.refresh;
  app.innerHTML=empty(tr('正在读取…','Loading…'));
  resetBatch(); domains=[]; templates={}; library=[]; resetFilters(); ruleHost=''; samples=[]; lastSample=0;
  try {
    const data=await api('state');
    if(current!==serial||!pemSite.bind(data))return;
    state=data;
    applyTableAlignment();
    document.body.dataset.role=state.role||'';
    document.title=state.title||tr('PosteEmailManager · 邮局管理','PosteEmailManager · Mail administration');
    if(!state.authenticated){tab='overview';return auth();}
    if(!state.site){tab='overview';return managerHome();}
    if(location.protocol==='https:'&&posteTransport.origin!==state.server&&!sessionStorage.getItem(pemSite.key('network-refresh'))){
      sessionStorage.setItem(pemSite.key('network-refresh'),'1');location.replace(pemSite.url('/'));return;
    }
    sessionStorage.removeItem(pemSite.key('network-refresh'));
    const requested=sessionStorage.getItem(pemSite.key('pem-view'));sessionStorage.removeItem(pemSite.key('pem-view'));
    if(Object.hasOwn(labels,requested))tab=requested;
    shell();watchSync(data.syncStatus?.running?1000:5000);await show(tab);
  } catch(e) { if(current!==serial)return; app.innerHTML=empty(e.message)+`<div class="center">${button(tr('重新连接','Reconnect'),'start')}</div>`; }
}
async function loadDomains(force=false) {
  const current=serial, data=await api('domains',undefined,undefined,force);
  if(current!==serial) throw new Error(tr('页面已切换，请重试','The page changed. Try again.'));
  domains=data.domains; templates=data.templates; library=data.library;
}
async function show(name,force=false,deliveryLookup='') {
  if(!await canSwitch()) return;
  if($('header .webmail'))$('header .webmail').hidden=name!=='overview';
  if(tab!==name) window.scrollTo(0,0);
  tab=name; const current=++serial;
  $('header [data-do=new]').hidden=!['overview','boxes'].includes(name);
  $('.more-nav').classList.toggle('selected',Object.keys(labels).indexOf(name)>3);
  $('dialog').close(); $('#title').textContent=labels[name];
  document.querySelectorAll('nav button').forEach(b=>{
    const active=b.dataset.do===name;
    b.classList.toggle('active',active);
    if(active) b.setAttribute('aria-current','page'); else b.removeAttribute('aria-current');
  });
  const view=$('#view');
  if(force)invalidateReads();
  if(['boxes','rules','audit'].includes(name))view.innerHTML=empty(tr('正在读取…','Loading…'));
  try {
    if (name==='overview') {
      await overview(view,force);
      if(current===serial)overviewSyncError(state.syncStatus);
    } else if(name==='syncLog') {
      await syncLogPage(view);
    } else if(name==='systemLog') {
      await systemLogsPage(view);
    } else if(name==='boxes') {
      await mailboxes(view,current,force);
    } else if(name==='rules') {
      await loadDomains(force); if(current===serial) ruleWorkspace();
    } else if(name==='operations') {
      await operationsPage(view);
    } else if(name==='doctor') {
      await doctorPage(view,force);
    } else if(name==='activity') {
      await activityPage(view,force,deliveryLookup);
    } else if(name==='preferences') {
      preferencesPage(view);
    } else if(name==='audit') {
      const memory=filterMemory('audit'),saved=memory.read();
      const filters=new URLSearchParams({action:filterText(saved.action,80),ip:filterText(saved.ip,45),target:filterText(saved.target,320)});
      let size=mailPageSize(),seq=0,range=filterRange(saved.range);
      async function loadAudit(num){
        const id=++seq,params=new URLSearchParams({...Object.fromEntries(filters),...dateBounds(range)});
        const {events,more,actions,last_page,page:actual}=await api(`audit?page=${num}&limit=${size}&${params}`,undefined,undefined,force);if(current!==serial||id!==seq)return;
        if(filters.get('action')&&!actions.some(([key])=>key===filters.get('action'))){
          filters.delete('action');memory.write({...Object.fromEntries(filters),range});return loadAudit(1);
        }
        num=actual;view.innerHTML=`<div class="panel"><div class="between"><h2>${tr('管理操作','Admin actions')}</h2>${button(tr('刷新','Refresh'),'audit','refresh')}</div><div class="row log-fields" id="auditFilters">${choose(tr('操作','Action'),'action',[['',tr('全部','All')],...actions],filters.get('action')||'')}${[['ip','IP'],['target',tr('对象','Target')]].map(([key,label])=>`<label>${label}<input name="${key}" type="search" maxlength="${key==='ip'?45:320}" value="${esc(filters.get(key)||'')}"></label>`).join('')}${dateRange()}<button type="button" data-filter>${tr('筛选','Filter')}</button></div><div class="scroll event-list log-scroll"><table><thead><tr><th>${tr('时间','Time')}</th><th>${tr('来源 IP','Source IP')}</th><th>${tr('操作','Action')}</th><th>${tr('对象','Target')}</th></tr></thead><tbody>${events.map((e,i)=>`<tr><td><button type="button" data-audit="${i}">${esc(time(e.time))}</button></td><td>${esc(e.ip)}</td><td>${esc(e.action)}</td><td>${esc(e.target)}</td></tr>`).join('')}</tbody></table></div></div>`;
        insertPager(view.querySelector('.event-list'),mailPager(activityButton,num,size,more,last_page));
        if(id>1)view.querySelector('.event-list').scrollIntoView({block:'start'});
        bindJump(view,n=>loadAudit(n).catch(failure));
        view.querySelectorAll('[data-audit]').forEach(btn=>btn.onclick=()=>{const e=events[Number(btn.dataset.audit)];logWindow(e.action,`<p>${esc(time(e.time))} · ${esc(e.ip)}</p><pre>${esc(e.target)}</pre>`);});
        const toolbar=view.querySelector('#auditFilters');
        const filter=()=>{
          toolbar.querySelectorAll('select,input[type=search]').forEach(f=>filters.set(f.name,f.value));
          memory.write({...Object.fromEntries(filters),range});loadAudit(1).catch(failure);
        };
        toolbar.querySelector('[data-filter]').onclick=filter;
        toolbar.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&e.target.type==='search')filter();};
        const renderRange=bindRange(toolbar,value=>{range=value;renderRange(range);filter();});
        renderRange(range);
        $('[name=mailSize]').onchange=e=>{size=mailPageSize(e.target.value);loadAudit(1).catch(failure);};
        $('[data-activity=prev]').onclick=()=>loadAudit(num-1).catch(failure);
        $('[data-activity=next]').onclick=()=>loadAudit(num+1).catch(failure);
      }
      await loadAudit(1);
    }
  } catch(e){if(current===serial) view.innerHTML=empty(e.message)+button(tr('重新加载','Reload'),'reload','refresh');}
}
const verdict = x => stamp(({ok:tr('正常','Healthy'),warning:tr('警告','Warning'),critical:tr('异常','Critical')})[x] || tr('未知','Unknown'), ['ok','warning','critical'].includes(x)?x:'neutral');
const syntax = hint(tr('支持 {{email}}、{{user}}、{{domain}}。Poste.io 可能在投递时才检查脚本语法。','Use {{email}}, {{user}} and {{domain}}. Poste.io may check the syntax only at delivery.'));
function modal(title,content){
  dialog.classList.toggle('box-dialog',title===tr('邮箱详情','Mailbox details'));
  dialog.innerHTML=`<div class="dialog-scroll" tabindex="0"><div class="between"><h2>${esc(title)}</h2><button type="button" autofocus data-do="close" aria-label="${tr('关闭','Close')}">${icon('close')}</button></div>${content}<div class="feedback" role="alert"></div></div>`;
  if(!dialog.open) dialog.showModal();
}
async function create(){
  await loadDomains();
  if(!domains.some(x=>!x.disabled)) throw new Error(tr('请先在 Poste.io 添加或启用域名','Add or enable a domain in Poste.io first.'));
  const active=domains.filter(d=>!d.disabled);
  const host=tab==='rules'?ruleHost:filters.hosts.length===1?filters.hosts[0]:'';
  modal(tr('新建邮箱','New mailbox'),`<form id="create"><div class="fields">${input(tr('邮箱前缀','Local part'),'user','text',tr('例如 sales','e.g. sales'),'required maxlength="64" autocomplete="off"')}${domainSelect(active,host)}</div>
    ${input(tr('显示名称（可选）','Display name (optional)'),'name','text',tr('例如 销售部','e.g. Sales'),'maxlength="100"')}
    <label>${tr('邮箱密码','Mailbox password')}<div class="row"><input data-1p-ignore="true" type="password" name="password" placeholder="${tr('留空自动生成 16 位强密码','Leave blank for a strong 16-character password')}" autocomplete="new-password" minlength="12" maxlength="256">${button(tr('随机生成','Generate'),'random','refresh')}${button(tr('显示','Show'),'reveal')}</div></label>
    <section id="composer"></section>${submit(tr('创建邮箱','Create mailbox'))}</form>`);
  compose($('#create').elements.domain.value);
}
function from64(s){return Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')), c=>c.charCodeAt(0));}
function to64(b){return b?btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,''):null;}
async function passkey(mode,name,signal){
  if(!window.PublicKeyCredential || !window.isSecureContext || /^\d+\.\d+\.\d+\.\d+$|^\[/.test(location.hostname)) throw new Error(tr('请通过受信任的 HTTPS 域名或 localhost 使用通行密钥，IP 地址无法注册。','Passkeys require a trusted HTTPS domain or localhost. IP addresses are unsupported.'));
  const pk=await api('passkey/options',{mode},signal);
  pk.challenge=from64(pk.challenge);
  if(pk.user) pk.user.id=from64(pk.user.id);
  for(const key of [...(pk.excludeCredentials||[]),...(pk.allowCredentials||[])]) key.id=from64(key.id);
  const c=await navigator.credentials[mode==='register'?'create':'get']({publicKey:pk,signal});
  const response={clientDataJSON:to64(c.response.clientDataJSON)};
  if(mode==='register') response.attestationObject=to64(c.response.attestationObject);
  else Object.assign(response,{authenticatorData:to64(c.response.authenticatorData),signature:to64(c.response.signature),userHandle:to64(c.response.userHandle)});
  await api('passkey/finish',{mode,name,credential:{id:c.id,rawId:to64(c.rawId),type:c.type,response,clientExtensionResults:c.getClientExtensionResults()}},signal);
}
function errorText(e){
  return e.name==='NotAllowedError'?tr('操作已取消或设备未通过验证','Cancelled or device verification failed.'):e.message;
}
function failure(e){
  const text=errorText(e);
  const feedback=$(dialog.open?'dialog .feedback':'.login .feedback');
  if(feedback) {
    feedback.textContent=text;
    feedback.scrollIntoView({block:'nearest'});
  } else notify(text,true);
}
const autoMailLabel=tr('自动登录（仍需管理员身份验证）','Sign in automatically after administrator verification');
function mailChoice(email,saved=false){
  const message=saved?tr('将使用本管理后台加密保存的 WebMail 应用密码登录。','Use the encrypted WebMail app password saved in this console.'):
    tr('是否在邮局创建名为 WebMail 的应用密码？它将获得收信（IMAP / POP3）和发信（SMTP）权限，并加密保存在管理后台数据库中。已有应用密码将保留。','Create an app password named WebMail with read (IMAP / POP3) and send (SMTP) access? It will be encrypted in the console database. Existing app passwords will be retained.');
  modal('WebMail',`<form id="mailChoice" data-email="${esc(email)}" data-action="${saved?'app':'create'}"><strong>${esc(email)}</strong>${hint(message)}
    ${opCheck(autoMailLabel,'automatic')}
    ${submit(saved?tr('使用应用密码登录','Sign in with app password'):tr('是','Yes'))}
    ${button(tr('否','No'),'close')}
    ${button(tr('使用邮箱密码登录','Use mailbox password'),'mailPassword','key')}</form>`);
}
function mailPassword(email,message='',saved=false){
  modal(tr('使用邮箱密码登录','Use mailbox password'),`<form id="mailOnce" method="post" data-1p-ignore="true" data-email="${esc(email)}">
    <strong>${esc(email)}</strong>${message?hint(message):''}
    ${input(saved?tr('邮箱密码（留空使用已保存的密码）','Mailbox password (leave blank to use saved password)'):tr('邮箱密码','Mailbox password'),'password','password','',`${saved?'':'required'} autocomplete="off" maxlength="1024"`)}
    ${opCheck(tr('保存密码（验证通过后加密存入数据库）','Save password encrypted in the database after verification'),'save',saved)}
    ${opCheck(autoMailLabel,'automatic')}
    ${submit(tr('登录 WebMail','Sign in to WebMail'))}
    ${button(tr('WebMail 登录设置','WebMail sign-in settings'),'manageMailAccess','key')}
  </form>`);
  const f=$('#mailOnce');
  f.elements.automatic.onchange=()=>{
    if(f.elements.automatic.checked){f.elements.save.checked=true;f.elements.password.required=!saved;}
  };
  f.elements.save.onchange=()=>{
    if(!f.elements.save.checked)f.elements.automatic.checked=false;
    f.elements.password.required=!saved||!f.elements.save.checked;
  };
  f.elements.password.focus();
}
async function chooseMailbox(email){
  const current=serial, options=await api('webmail',{email,action:'options'});
  if(current!==serial||dialog.open)return;
  if(options.automatic)return openMailbox(email,{action:'auto'});
  if(options.mode==='password')mailPassword(email,'',options.saved);
  else mailChoice(email,options.appSaved);
}
function openReadyMail(url){
  const popup=window.open(url,'_blank');
  if(popup){popup.opener=null;return;}
  modal('WebMail',`${hint(tr('邮箱已就绪，浏览器拦截了新窗口。','Your mailbox is ready. The browser blocked the new window.'))}<a class="primary" target="_blank" rel="noopener noreferrer" href="${esc(url)}">${tr('打开 WebMail','Open WebMail')}</a>`);
  dialog.querySelector('a').addEventListener('click',()=>dialog.close(),{once:true});
}
async function openMailbox(email,options){
  const current=serial;
  notify(tr('正在连接邮箱…','Connecting to mailbox…'));
  const result=await api('webmail',{email,...options});
  if(current!==serial)return;
  if(result.mailboxLogin){mailPassword(email,result.error);return;}
  if(!/^[a-f0-9]{32}$/.test(result.slot))throw new Error(tr('邮箱会话未就绪。','Mailbox session unavailable.'));
  if($('#mailChoice, #mailOnce')?.dataset.email===email)dialog.close();
  openReadyMail(pemSite.url('/webmail/#mail='+result.slot));
}
function lockButton(btn){
  const focused=btn===document.activeElement;
  btn.disabled=true;
  return ()=>{
    btn.disabled=false;
    if(focused&&btn.isConnected&&[document.body,dialog].includes(document.activeElement))btn.focus({preventScroll:true});
  };
}
document.addEventListener('submit',async e=>{
  e.preventDefault(); const f=e.target, b=e.submitter||f.querySelector('button[type=submit]');
  if(b.disabled) return; const unlock=lockButton(b);
  const data=Object.fromEntries(new FormData(f));
  const feedback=f.closest('.login,dialog')?.querySelector('.feedback');
  if(feedback) feedback.textContent='';
  try{
    switch(f.id){
      case 'setup': {
        const length=Array.from(data.password).length;
        if(length<8||length>256||!data.password.trim())throw new Error(tr('密码需为 8 至 256 个字符，且不能全为空白。','Use 8 to 256 characters including a non-space character.'));
        if(data.password!==data.confirm)throw new Error(tr('两次输入的密码不一致。','Passwords do not match.'));
        await api('setup',{token:$('.login [name=token]').value.trim(),admin:data.admin.trim(),password:data.password});
        location.replace(location.href);break;
      }
      case 'tls': {
        const policy=await checkConnection(f);
        if(policy){ await api('connection/tls',{...policy,password:data.password}); await start(); notify(tr('已更新证书验证方式','TLS settings updated')); }
        break;
      }
      case 'login':
        f.elements.password.value='';
        await api('login',{admin:data.admin.trim(),password:data.password});
        f.reset();await start();break;
      case 'mailChoice':
        await openMailbox(f.dataset.email,{action:f.dataset.action,automatic:!!data.automatic});break;
      case 'mailOnce':
        f.elements.password.value='';
        await openMailbox(f.dataset.email,{action:data.password?'password':'saved',password:data.password,save:!!data.save,automatic:!!data.automatic});break;
      case 'loginPolicy': {
        const mode=data.mode, previous=state.loginMode;
        if(mode===previous){notify(tr('该登录方式已生效。','This method is already active.'));break;}
        if(mode==='passkeyOnly'&&!state.hasPasskey)throw new Error(tr('请先为当前账户添加通行密钥。','Add a passkey to your account first.'));
        const exclusive=mode.endsWith('Only')||previous.endsWith('Only');
        const warning=mode==='passkeyOnly'?tr('未绑定通行密钥的账户将无法登录。','Accounts without a passkey will be unable to sign in.'):'';
        if(exclusive&&!await ask(tr(`切换为「${loginMethods[mode]}」？${warning}所有后台账户需要重新登录。`,`Switch to ${loginMethods[mode]}? ${warning} All console users will need to sign in again.`)))break;
        const result=await api('manager/login-policy',{mode,previous});
        if(result.signedOut)await start();
        else state.loginMode=mode;
        notify(tr('已更新后台登录方式。','Console sign-in method updated.'));
        break;
      }
      case 'managerPassword': {
        const {currentPassword,newPassword,confirm}=data;
        const length=Array.from(newPassword).length;
        if(length<12||length>256||!newPassword.trim())throw new Error(tr('新密码需为 12 至 256 个字符，且不能全为空白。','Use 12 to 256 characters including a non-space character.'));
        if(newPassword!==confirm)throw new Error(tr('两次输入的新密码不一致。','New passwords do not match.'));
        f.elements.currentPassword.value='';
        await api('manager/password',{currentPassword,newPassword});
        f.reset();await start();
        notify(tr('密码已修改，本账户的所有会话已注销。','Password changed. All sessions for this account signed out.'));
        break;
      }
      case 'monitor': await api(f.id,data); await start(); break;
      case 'search': await searchBoxes(f); break;
      case 'migration': await startMigration(f,data); break;
      case 'register': await passkey('register',data.name); await start(); break;
      case 'languageSettings':
        if(data.locale===language){if(dialog.open)dialog.close();else notify(tr('语言已应用','Language applied'));break;}
        if(state.authenticated)sessionStorage.setItem(pemSite.key('pem-view'),tab);
        localStorage.setItem('pem-language',data.locale);location.reload();break;
      case 'template': await changeRule('save'); break;
      case 'create': {
        const result=await api('boxes',{email:data.user.trim()+'@'+data.domain,name:data.name,password:data.password,...rulePayload(f)});
        modal(tr('邮箱已创建','Mailbox created'),`<h3>${esc(result.email)}</h3><label>${tr('请立即保存密码，关闭后无法再次查看','Save this password now. It is shown only once.')}<div class="row"><input id="created" readonly value="${esc(result.password)}">${button(tr('复制','Copy'),'copy','copy')}</div></label>
          ${result.warning?`<p class="feedback">${tr('规则应用失败','Failed to apply rules')} · ${esc(result.warning)}</p>${button(tr('重试规则','Retry rules'),'retry')}`:hint(result.sieve==='applied'?tr('Sieve 规则已应用。','Sieve rules applied.'):tr('已跳过 Sieve 规则。','Sieve rules skipped.'))}${button(tr('完成','Done'),'done','','primary wide')}`);
        dialog.dataset.created=result.email;
        if(result.warning) dialog.querySelector('[data-do=retry]').onclick=()=>edit(result.email,result.retry).catch(failure);
        break;
      }
      case 'edit':
        if(await ask(tr(`确认覆盖 ${f.dataset.email} 的现有 Sieve 规则？`,`Replace the current Sieve rules for ${f.dataset.email}?`))){
          await api('sieve',{email:f.dataset.email,...rulePayload(f)}); dialog.dataset.refresh='1'; dialog.close(); notify(tr('规则已保存','Rules saved'));
        }
        break;
    }
  }catch(e){failure(e);}finally{unlock();}
});
document.addEventListener('change',e=>{
  managementChange(e.target).catch(failure);
  if(e.target.name==='tlsMode') tlsChange(e.target.form);
});
document.addEventListener('input',e=>{
  if(e.target.closest('.tls, #siteAdd [name=server]')) e.target.form.querySelector('.probe').replaceChildren();
});
dialog.addEventListener('close',()=>{
  if(dialog.open)return;
  dialog.innerHTML='';
  if(dialog.dataset.created){delete dialog.dataset.created; resetFilters(); if(state?.authenticated && $('#view')) show('boxes');}
  else if(dialog.dataset.refresh&&tab==='boxes'&&state?.authenticated&&$('#view'))mailboxes($('#view'),serial,true).catch(failure);
  delete dialog.dataset.refresh;
});
document.addEventListener('click',async e=>{
  const btn=e.target.closest('[data-do]'); if(!btn || btn.disabled) return;
  const action=btn.dataset.do, email=btn.closest('[data-email]')?.dataset.email;
  const unlock=lockButton(btn);
  try{
    if(Object.hasOwn(labels,action)) { if(dialog.open)dialog.close(); return await show(action,action==='audit'&&!btn.closest('nav,.more-grid')); }
    switch(action){
      case 'languageSettings': modal(tr('设置','Settings'),languageForm());break;
      case 'start': await start(); break;
      case 'reload': await show(tab,true);break;
      case 'users': await userList();break;
      case 'siteAdd': addSite();break;
      case 'siteRemove': removeSite();break;
      case 'probe': {
        const f=btn.form;
        dialog.querySelector('.feedback').textContent='';
        if(f.id==='siteAdd'&&!f.elements.server.reportValidity())break;
        if(Array.from(f.querySelectorAll('.tls input')).some(el=>!el.reportValidity()))break;
        await checkConnection(f); break;
      }
      case 'probeCurrent': {
        const output=$('#currentProbe');output.textContent=tr('正在验证 HTTPS 和管理 API…','Checking HTTPS and the admin API…');
        try{output.innerHTML=connectionResult(await api('connection/test',{current:true}));}
        catch(e){if(output.isConnected)probeError(output,e);}
        break;
      }
      case 'tls': {
        modal(tr('更改验证方式','Change TLS settings'),`<form id="tls"><strong>${esc(state.server)}</strong>${tlsFields()}${probeButton(tr('测试连接','Test connection'))}${input(tr('重新输入邮局管理员密码','Re-enter your Poste.io admin password'),'password','password',tr('确认变更','Confirm change'),'required autocomplete="current-password"')}${hint(tr(`此密码用于验证邮局管理员 ${state.admin}。超过 ${state.reauthMinutes} 分钟后还需复核 PEM 本地身份。`,`This password verifies the Poste.io administrator ${state.admin}. After ${state.reauthMinutes} min, PEM also requires local verification.`))}${submit(tr('验证并保存','Verify and save'))}</form>`);
        const f=$('#tls');f.elements.tlsMode.value=state.tlsMode;f.elements.pin.value=state.pin;tlsChange(f);break;
      }
      case 'passkey': await passkey('login'); await start(); break;
      case 'logout': if(!await canSwitch())break; await api('logout',{}); tab='overview'; await start(); break;
      case 'webmail': window.open(webmailURL(),'_blank','noopener,noreferrer');break;
      case 'migrate': await openMigration(email); break;
      case 'mailLogin':
        if(networkMode()==='server')await chooseMailbox(email);
        else await directMailbox(email);
        break;
      case 'mailPassword': mailPassword(email);break;
      case 'manageMailAccess':
        if(await edit(email))$('#dialog [data-box-tab=webmail]')?.click();break;
      case 'more': modal(tr('更多功能','More tools'),`<div class="more-grid">${Object.entries(labels).slice(4).map(([id,label])=>button(label,id,id==='systemLog'?'activity':id)).join('')}${webmail()}${button(tr('退出登录','Sign out'),'logout','logout')}</div>`); break;
      case 'refresh': await runSync();break;
      case 'new': await create(); break;
      case 'prev': case 'next': await mailboxes($('#view'),serial,false,page+(action==='next'?1:-1)); break;
      case 'clear': clearSearch(btn.form);await searchBoxes(btn.form); break;
      case 'edit': await edit(email); break;
      case 'viewRule': if(await edit(email))boxTab(true); break;
      case 'disable': case 'enable':
        if(await ask(tr(`确认${action==='disable'?'停用':'启用'} ${email}？`,`${action==='disable'?'Disable':'Enable'} ${email}?`))){await api('status',{email,disabled:action==='disable'}); if(btn.isConnected)await mailboxes($('#view'),serial,true);} break;
      default: await managementAction(action,btn); break;
      case 'close': case 'done': dialog.close(); break;
      case 'random': $('#create').elements.password.value=(await api('password',{})).password; break;
      case 'reveal': {const el=$('#create').elements.password; el.type=el.type==='password'?'text':'password'; btn.textContent=el.type==='text'?tr('隐藏','Hide'):tr('显示','Show'); break;}
      case 'copy': {
        const field=$('#created');
        try { await navigator.clipboard.writeText(field.value); btn.textContent=tr('已复制','Copied'); }
        catch { field.focus(); field.select(); throw new Error(tr('已选中密码，请使用系统菜单复制','Password selected. Use the system menu to copy it.')); }
        break;
      }
      case 'remove': if(await ask(tr('确认移除此通行密钥并注销其他会话？','Remove this passkey and sign out other sessions?'))){await api('passkey/remove',{id:btn.closest('[data-key]').dataset.key}); await start();} break;
      case 'removeMonitor': if(await ask(tr('移除本管理后台保存的监控令牌？','Remove the monitoring token from this console?'))){await api('monitor',{monitorToken:''}); await start();} break;
    }
  }catch(err){failure(err);}finally{unlock();}
});
start();
