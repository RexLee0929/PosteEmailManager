'use strict';

function activityButton(label,action,symbol='',variant='') {
  return button(label,action,symbol,variant).replace('data-do=', 'data-activity=');
}

const mailSizes=['20','50','100'];
function mailPageSize(value) {
  try {
    if(value===undefined)value=localStorage.getItem('pem-page-size');
    else if(mailSizes.includes(value))localStorage.setItem('pem-page-size',value);
  }catch{}
  return mailSizes.includes(value)?Number(value):20;
}
function pagerPosition(){
  try{if(localStorage.getItem('pem-pager-position')==='bottom')return 'bottom';}catch{}
  return 'top';
}
function insertPager(list,html){
  list.insertAdjacentHTML(pagerPosition()==='bottom'?'afterend':'beforebegin',html);
}
function mailPager(makeButton,page,size,next,last,continuing=false) {
  const label=last?tr(`第 ${page} / ${last} 页`,`Page ${page} of ${last}`):tr(`第 ${page} 页`,`Page ${page}`);
  const nav=(text,action,enabled)=>makeButton(text,action).replace('<button',enabled?'<button':'<button disabled');
  return `<div class="between mail-pager">${choose(tr('每页','Per page'),'mailSize',mailSizes.map(n=>[n,n]),String(size))}
    <div class="row">${nav(tr('上一页','Previous'),'prev',page>1)}<small>${esc(label)}</small>${pageJump(page,last,next)}${nav(continuing?tr('继续检索','Continue search'):tr('下一页','Next'),'next',next)}</div></div>`;
}

function pageJump(page,last,next){
  const links=[],max=last||Math.min(100000,page+(next?1:0));
  for(let n=Math.max(1,page-3);n<=Math.min(max,page+3);n++)links.push(`<button type="button" data-page-link="${n}" ${n===page?'aria-current="page" disabled':''}>${n}</button>`);
  return `<span class="page-links">${links.join('')}</span><span class="page-jump"><input aria-label="${tr('页码','Page number')}" data-jump type="number" min="1" max="${max}" required value="${page}"><button type="button" data-go>${tr('跳转','Go')}</button></span>`;
}
function bindJump(root,go){
  root.querySelectorAll('[data-page-link]').forEach(b=>b.onclick=()=>go(Number(b.dataset.pageLink)));
  const field=root.querySelector('[data-jump]');
  const jump=()=>{if(field.reportValidity())go(Number(field.value));};
  root.querySelector('[data-go]').onclick=jump;
  field.onfocus=()=>field.select();
  field.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();jump();}};
}
function logWindow(title,contents){
  const panel=document.createElement('dialog');panel.className='log-window';
  panel.innerHTML=`<div class="dialog-scroll" tabindex="0"><div class="between"><h2>${esc(title)}</h2><button type="button" autofocus>${tr('关闭','Close')}</button></div><div class="log-content">${contents}</div></div>`;
  document.body.append(panel);panel.onclose=()=>panel.remove();panel.querySelector('button').onclick=()=>panel.close();panel.showModal();return panel;
}
async function detailWindow(row,summary){
  const panel=logWindow(tr('SMTP 事件详情','SMTP event details'),`<h3>${tr('日志依据','Log evidence')}</h3>${summary}<section></section>`);
  if(!row.tx)return;
  const area=panel.querySelector('section');area.innerHTML=hint(tr('正在获取协议日志…','Loading protocol log…'));
  async function load(refresh=false){
  try{
    const data=await api('activity/detail?tx='+encodeURIComponent(row.tx)+(refresh?'&refresh=1':''),undefined,undefined,true);
    const label=tr('过滤协议行','Filter protocol lines');
    const scope=tr('命令参数和响应正文已隐藏。连接级协议行可能包含同一连接的其他事务。','Command arguments and response text are hidden. Connection-level lines may include other transactions on the same connection.');
    area.innerHTML=`<h3>${tr('协议日志','Protocol log')} · ${data.lines.length}</h3>${data.truncated?hint(tr('日志已截断','Log truncated')):''}`;
    if(data.lines.length){
      area.insertAdjacentHTML('beforeend',hint(scope)+`<input type="search" aria-label="${label}" placeholder="${label}"><pre></pre>`);
      const search=area.querySelector('input');search.oninput=()=>area.querySelector('pre').textContent=data.lines.filter(line=>line.toLowerCase().includes(search.value.toLowerCase())).join('\n');search.oninput();
    }else area.insertAdjacentHTML('beforeend',hint(tr('未找到可读协议记录，请核对权限与原始文件保留期。','No readable protocol entries. Check permissions and source retention.')));
    if(data.archived){
      area.insertAdjacentHTML('afterbegin',hint(tr('归档时间：','Archived: ')+time(data.archived*1000))+`<button type="button">${tr('从邮局重新读取','Reload from server')}</button>`);
      area.querySelector('button').onclick=()=>load(true);
    }
  }catch(e){area.innerHTML=hint(e.message);}
  }
  await load();
}
function openDeliveryLog(id){return show('activity',true,String(id||''));}
function activityDelivery(row) {
  const event=row.event;
  const [label,tone]={accepted:[tr('SMTP 已接收','SMTP accepted'),'neutral'],temporary:[tr('临时拒收','Temporary rejection'),'warning'],
    rejected:[tr('拒收','Rejected'),'critical'],delivered:[tr('已投递','Delivered'),'ok'],
    bounced:[tr('退信','Bounced'),'critical'],deferred:[tr('延迟投递','Deferred'),'warning']}[row.status]||['SMTP','neutral'];
  const [eventLabel,eventTone,reason]={
    mail:[label,tone,tr('有编号的邮件事务，日志记录了收件人。','Numbered mail transaction with recipients recorded.')],
    auth_failed:[tr('认证失败','Authentication failed'),'critical',tr('SMTP 535：服务器拒绝认证。','SMTP 535: The server rejected authentication.')],
    connection:[tr('仅连接','Connection only'),'neutral',tr('连接级记录，未记录信封发件人或收件人。','Connection-level entry with no envelope sender or recipients recorded.')],
    incomplete:[tr('事务未完成','Incomplete transaction'),'warning',row.recipients.length
      ?tr('有收件人记录，缺少带编号的邮件事务。','Recipients are recorded without a numbered mail transaction.')
      :tr('未记录收件人，未证实邮件已提交。','No recipients recorded; message submission is unconfirmed.')]
  }[event]||[tr('SMTP 记录','SMTP entry'),'neutral',''];
  const senderLabel=row.sender&&row.sender!=='<>'&&(!row.user||event==='auth_failed')
    ?tr('未认证声明的发件地址','Unauthenticated sender claim'):tr('信封发件人','Envelope sender');
  const sender=row.sender==='<>'
    ?tr('空反向路径 <>（可用于退信）','Null reverse-path <> (used for bounces)')
    :row.sender||tr('未记录','Not recorded');
  const account=row.user
    ?`${event==='auth_failed'?tr('日志账号','Account in log'):tr('认证账号','Authenticated account')} · ${esc(row.user)}`
    :tr('未记录认证账号','No authenticated account recorded');
  return `<div class="act-row act-delivery"><div class="act-time"><strong>${esc(time(row.time))}</strong><small>${esc(row.ip)}</small><small>${esc(row.tx)}</small></div>
    <div class="act-endpoints"><span>${senderLabel} · ${esc(sender)}</span><span>${tr('信封收件人','Envelope recipients')} · ${esc(row.recipients.join(tr('、',', '))||tr('未记录','Not recorded'))}</span><small>${account}</small></div>
    <div class="act-evidence">${stamp(eventLabel,eventTone)}<small>SMTP ${esc(row.code)}${row.direction==='out'?' · '+tr('认证提交','Authenticated submission'):row.direction==='in'?' · '+tr('入站','Inbound'):''}</small><small>${reason}</small></div></div>`;
}

function activityDeliveryFields() {
  return choose(tr('事件类型','Event type'),'event',[
    ['mail',tr('邮件事务','Mail transactions')],['all',tr('全部 SMTP 事件','All SMTP events')],
    ['non_mail',tr('连接和异常','Connections & exceptions')],['auth_failed',tr('认证失败','Authentication failed')],
    ['connection',tr('仅连接','Connection only')],['incomplete',tr('事务未完成','Incomplete transaction')],
    ['null_sender',tr('空信封发件人','Null envelope sender')]
  ],'mail')+choose(tr('SMTP 响应','SMTP response'),'status',[['',tr('全部','All')],['accepted','2xx'],['temporary','4xx'],['rejected','5xx']],'')
    +choose(tr('邮件方向','Mail direction'),'direction',[['',tr('全部','All')],['in',tr('入站','Inbound')],['out',tr('认证提交','Authenticated submission')]],'');
}

function activityLogin(row,history) {
  return `<div class="act-row act-login"><strong>${esc(time(row.time))}</strong>${history?'':`<span>${esc(row.email)}</span>`}
    <span>${esc(row.ip)}</span><div>${stamp(row.protocol,'neutral')}</div></div>`;
}

function activityMailbox({email,traffic,ips,latest,receiveIps,sendIps},partial) {
  const count=n=>n==null?'—':`${partial?'≥ ':''}${esc(n)}`;
  const sources=[[tr('收件来源 IP','Incoming IP'),receiveIps],[tr('提交 IP','Submission IP'),sendIps],[tr('登录 IP','Login IP'),ips]];
  return `<div class="act-row act-box"><div><strong>${esc(email)}</strong><small>${latest?tr(`最近登录 ${esc(time(latest))}`,`Last login ${esc(time(latest))}`):tr('未见登录记录','No login recorded')}</small></div>
    <div><span>${tr('收件','Incoming')} ${count(traffic.incoming)}</span><span>${tr('发件','Outgoing')} ${count(traffic.outgoing)}</span></div>
    <div>${sources.filter(([,list])=>list.length).map(([name,list])=>`<small>${name}</small>${esc(list.join(tr('、',', ')))}`).join('')}</div></div>`;
}

function activityNote(data,kind) {
  if(kind==='delivery'){
    const note=tr('默认显示有编号且记录了收件人的邮件事务。可用「事件类型」查看所有 SMTP 事件。SMTP 已接收表示服务器接收了邮件；后续投递结果以可用的投递日志为准。',
      'The default view shows numbered mail transactions with recipients. Use Event type to see all SMTP events. SMTP accepted means the server accepted the message; check the available delivery log for later outcomes.');
    return (data.detail?hint(data.detail):'')+hint(note)+(data.results_count!=null?`<small class="act-result-count">${tr(`${data.results_count} 条匹配记录`,`${data.results_count} matching records`)}</small>`:'');
  }
  if(data.detail)return hint(data.detail);
  if(kind==='login')return hint(tr('仅展示邮局认证日志记录的成功登录。','Only successful logins in the authentication log are shown.'));
  const period=tr(`${data.start} 至 ${data.end}`,`${data.start} to ${data.end}`);
  const note=tr('仅列出有活动的本地邮箱。按 SMTP 已接收的事务统计收件地址和认证提交账号，实际送达以投递日志为准。每类最多显示 3 个 IP。',
    'Active local mailboxes only. Counts use SMTP-accepted transactions by recipient and authenticated submitter. Check delivery logs for outcomes. Up to 3 IPs per category.');
  return hint(period)+hint(note)+(data.partial?hint(tr('日志缺失或读取不完整，仅展示已采集的活动。≥ 表示至少，— 表示未知。','Logs are missing or incomplete. Only observed activity is shown. ≥ means at least; — means unknown.')):'');
}

function collectorNotice(){
  return `<div class="between collector-off">${hint(tr('采集器已关闭。请在设置中启用采集器并配置只读数据源。','The collector is off. Enable it in Settings and configure a read-only data source.'))}${button(tr('设置','Settings'),'preferences','preferences')}</div>`;
}
async function activityList(element,kind,email='',force=false,lookup='') {
  if(!state.collectorEnabled){element.innerHTML=collectorNotice();return;}
  const history=!!email, summary=kind==='summary', limit=summary?31:0;
  const tabMemory=filterMemory('activity');
  if(!history&&!summary&&!lookup&&tabMemory.read().kind==='login')kind='login';
  const root=document.createElement('section');
  root.className='activity'+(history?' act-history':element.classList.contains('panel')?'':' panel');
  element.replaceChildren(root);
  const tabs=`<div class="segments" role="group" aria-label="${tr('日志类型','Log type')}">${activityButton(tr('投递日志','Delivery log'),'delivery')}${activityButton(tr('登录日志','Login log'),'login')}</div>`;
  const title=history?`<h3>${tr('登录记录','Login history')}</h3>`:summary?`<h2>${tr('邮箱活动','Mailbox activity')}</h2>`:tabs;
  const placeholder=summary?tr('搜索邮箱地址或名称','Search address or name'):tr('搜索邮箱、IP、日期或编号','Search mailbox, IP, date or ID');
  root.innerHTML=`<div class="between">${title}${activityButton(tr('刷新','Refresh'),'refresh','refresh')}</div>
    ${history?'<div class="act-latest"></div>':`<div class="row log-fields">${summary?'':'<div class="kind-fields"></div>'}<label>IP<input name="ip" maxlength="45"></label>${dateRange(limit)}</div>
    <div class="row act-filter"><input type="search" maxlength="254" placeholder="${placeholder}" aria-label="${placeholder}">${activityButton(tr('搜索','Search'),'search','','primary')}${activityButton(tr('重置','Reset'),'clear')}</div>`}
    <div class="act-results" aria-live="polite"></div>`;
  const input=root.querySelector('input[type=search]'), results=root.querySelector('.act-results');
  const status=summary?document.createElement('small'):null;
  if(summary){
    status.setAttribute('role','status');
    root.querySelector('h2').append(status);
  }
  let page=1, applied={}, latest, expanded=false, next=false, seq=0, size=mailPageSize(), memory, range;
  const renderRange=history?null:bindRange(root,value=>{range=value;load('search');});
  function restore(clear=false){
    memory=filterMemory('activity-'+kind);
    if(clear)memory.clear();
    const saved=lookup||clear?{}:memory.read();
    range=filterRange(saved.range,limit);
    input.value=lookup||filterText(saved.query,254);
    root.querySelector('[name=ip]').value=filterText(saved.ip,45);
    const fields=root.querySelector('.kind-fields');
    if(!fields)return;
    fields.innerHTML=kind==='login'?choose(tr('协议','Protocol'),'protocol',[['',tr('全部','All')],...['IMAP','SMTP','POP3','Sieve','Webmail'].map(x=>[x,x])],''):activityDeliveryFields();
    fields.querySelectorAll('select').forEach(f=>{
      if([...f.options].some(o=>o.value===saved[f.name]))f.value=saved[f.name];
    });
  }
  if(!history)restore();
  const toggleLabel=()=>expanded?tr('收起记录','Collapse'):tr('全部记录','All records');
  async function load(action) {
    if(action==='toggle'){
      expanded=!expanded;
      results.hidden=!expanded;
      const toggle=root.querySelector('[data-activity=toggle]');
      toggle.textContent=toggleLabel();toggle.setAttribute('aria-expanded',expanded);
      return;
    }
    if(summary&&action==='sync'&&(results.hasAttribute('aria-busy')||results.contains(document.activeElement)||results.contains(popup?.trigger)))return;
    const apply=!['prev','next','jump','size','sync'].includes(action);
    if(action==='prev')page=Math.max(1,page-1);
    else if(action==='next'&&next)page++;
    else if(apply||action==='size'){
      if(action==='delivery'||action==='login'){
        kind=action;lookup='';size=mailPageSize();tabMemory.write({kind});restore();
      }
      if(action==='clear'){lookup='';restore(true);}
      latest=null;page=1;
    }
    const current=++seq;
    root.querySelectorAll('.segments button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.activity===kind));
    if(apply&&!history){
      applied={query:input.value.trim()};
      root.querySelectorAll('.log-fields select,[name=ip]').forEach(f=>{if(f.value)applied[f.name]=f.value.trim();});
      if(lookup&&applied.query!==lookup)lookup='';
      if(!lookup&&(action==='search'||action==='refresh'))memory.write({...applied,range});
    }
    const params=new URLSearchParams({email,...applied,...renderRange?.(range)});
    params.set('page',String(page));params.set('size',String(size));
    results.setAttribute('aria-busy','true');
    const pager=results.querySelector('.mail-pager');
    if(pager)pager.inert=true;
    if(summary)status.textContent=tr('正在读取…','Loading…');
    else if(!pager)results.innerHTML=hint(tr('正在读取…','Loading…'));
    try {
      const data=await api(`activity/${kind}?${params}`,undefined,undefined,action==='refresh'||action==='sync');
      if(!root.isConnected||current!==seq)return;
      if(summary)status.textContent='';
      page=data.page;
      next=data.last_page!=null?page<data.last_page:data.next;
      const paging=mailPager(activityButton,page,size,next,data.last_page,!data.rows.length&&next);
      const render=summary?row=>activityMailbox(row,data.traffic_partial):kind==='delivery'?activityDelivery:row=>activityLogin(row,history);
      const rows=data.rows.map((row,i)=>`<div class="log-entry">${render(row)}${kind==='delivery'?`<button type="button" data-log="${i}">${tr('详情','Details')}</button>`:''}</div>`).join('');
      const emptyLabel=data.partial?tr('已采集的日志中未找到匹配活动。','No matching activity in collected logs.'):tr('暂无匹配记录','No matching records');
      results.hidden=false;
      const scroller=results.closest('.dialog-scroll')||document.scrollingElement, scrollTop=scroller.scrollTop;
      results.innerHTML=(history&&!data.detail?'':activityNote(data,kind))+`<div class="log-scroll">${rows||(!data.detail?hint(emptyLabel):'')}</div>`;
      const list=results.querySelector('.log-scroll');
      insertPager(list,paging);
      if(action==='sync')scroller.scrollTop=scrollTop;
      bindJump(results,n=>{page=n;load('jump');});
      results.querySelectorAll('[data-log]').forEach(b=>b.onclick=()=>{const row=data.rows[Number(b.dataset.log)];detailWindow(row,render(row));});
      results.querySelector('select').onchange=e=>{size=mailPageSize(e.target.value);load('size');};
      if(history){
        root.querySelector('.act-latest').replaceChildren();
        latest=latest||data.rows[0];
        if(latest){
          root.querySelector('.act-latest').innerHTML=`<div class="between"><div><small>${tr('最近登录','Last login')} · ${esc(latest.protocol)}</small><strong>${esc(time(latest.time))}　${esc(latest.ip)}</strong></div>${activityButton(toggleLabel(),'toggle')}</div>`;
          root.querySelector('[data-activity=toggle]').setAttribute('aria-expanded',expanded);
          results.hidden=!expanded;
        }else if(next)expanded=true;
      }
      if(['prev','next','size','jump','search','reset'].includes(action))results.scrollIntoView({block:'start'});
    } catch(error){
      if(!root.isConnected||current!==seq)return;
      const message=error instanceof TypeError?tr('连接中断，请稍后刷新重试。','Connection lost. Refresh to retry.'):error.message;
      if(summary&&results.querySelector('.mail-pager')){
        status.textContent=tr('更新失败，仍显示上次结果。','Update failed. Showing previous results. ')+message;
      }else{
        if(summary)status.textContent='';
        results.hidden=false;
        if(history)root.querySelector('.act-latest').replaceChildren();
        results.innerHTML=hint(message);
      }
    } finally {
      if(current===seq){results.removeAttribute('aria-busy');if(pager)pager.inert=false;}
    }
  }
  root.onclick=e=>{
    const btn=e.target.closest('[data-activity]');
    if(btn&&!btn.disabled)load(btn.dataset.activity);
  };
  root.onchange=e=>{
    if(!e.target.matches('.kind-fields select'))return;
    if(e.target.name==='event'&&['non_mail','auth_failed','connection','incomplete'].includes(e.target.value)){
      const direction=root.querySelector('[name=direction]');
      direction.value='';labelChoice(direction);
    }
    load('search');
  };
  root.querySelectorAll('input[type=search],[name=ip]').forEach(field=>field.onkeydown=e=>{
    if(e.key==='Enter'&&!e.isComposing){e.preventDefault();load('search');}
  });
  if(summary)element.reload=()=>load('sync');
  await load(force?'refresh':'initial');
}

async function activityPage(view,force=false,lookup='') {
  await activityList(view||$('#view'),'delivery','',force,lookup);
}
async function activitySummary(element,force=false) {
  await activityList(element,'summary','',force);
}
async function loginHistory(element,email) {
  if(email)await activityList(element,'login',email);
}
