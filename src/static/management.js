'use strict';
let filters, ruleHost='', focusedRule='', ruleSnapshot='', samples=[], popup, healthSerial=0;
const boxStatuses=[['',tr('全部状态','All statuses')],['active',tr('已启用','Enabled')],['disabled',tr('已停用','Disabled')],['blocked',tr('密码锁定','Password locked')],['hidden',tr('已隐藏','Hidden')]];
const boxRoles=[['',tr('全部类型','All types')],['admin',tr('管理员','Admin')],['user',tr('普通用户','User')],['redirect',tr('仅转发','Forward only')],['internal',tr('仅内部','Internal only')]];
const boxSortFields={address:tr('邮箱地址','Email address'),name:tr('名称','Name'),role:tr('角色','Role'),type:tr('类型','Type'),status:tr('状态','Status'),created:tr('创建日期','Created'),updated:tr('更新日期','Updated')};
const boxSortOptions=[['',tr('默认排序','Default order')],...Object.entries(boxSortFields).flatMap(([key,label])=>[[key,`${label} ↑`],['-'+key,`${label} ↓`]])];
let boxMemory;
function resetFilters(host='') {
  filters={hosts:host?[host]:[],status:'',role:'',sort:'',showHidden:false};
  query='';page=1;boxMemory=null;
  if(host)saveBoxFilters();
}
function saveBoxFilters(){
  boxMemory??=filterMemory('boxes');
  if(!query&&!filters.hosts.length&&!boxFiltersActive())boxMemory.clear();
  else boxMemory.write({...filters,query});
}
function restoreBoxFilters(){
  boxMemory=filterMemory('boxes');
  const saved=boxMemory.read();
  query=filterText(saved.query,254).trim();
  if(Array.isArray(saved.hosts))filters.hosts=saved.hosts.filter(h=>typeof h==='string');
  for(const [key,options] of [['status',boxStatuses],['role',boxRoles],['sort',boxSortOptions]]){
    if(options.some(([id])=>id===saved[key]))filters[key]=saved[key];
  }
  filters.showHidden=saved.showHidden===true;
}
function databaseName(backend){
  return backend==='sqlite'?'SQLite':backend==='mysql'?'MySQL':backend;
}
function choose(label,name,options,value) {
  return `<label>${esc(label)}<select name="${name}">${options.map(([id,text])=>`<option value="${esc(id)}" ${id===value?'selected':''}>${esc(text)}</option>`).join('')}</select></label>`;
}
function domainSelect(items,selected) {
  return choose(tr('邮箱域名','Mailbox domain'),'domain',items.map(d=>[d.name,d.name]),selected);
}
function positionChoices() {
  if(!popup) return;
  const {menu,trigger}=popup,r=trigger.getBoundingClientRect(),view=window.visualViewport;
  const x=view?.offsetLeft||0,y=view?.offsetTop||0;
  const width=view?.width||document.documentElement.clientWidth,height=view?.height||innerHeight;
  const w=Math.min(width-12,r.width),below=y+height-r.bottom-11,above=r.top-y-11;
  if(w<=0||above>=height||below>=height||r.right<=x||r.left>=x+width) return closeChoices();
  popup.top=r.top;popup.left=r.left;
  menu.style.width=w+'px';
  menu.style.left=Math.max(x+6,Math.min(r.left,x+width-w-6))+'px';
  const up=below<Math.min(320,menu.firstElementChild.scrollHeight+16)&&above>below;
  menu.style.maxHeight=Math.max(0,Math.min(320,height-12,Math.max(48,up?above:below)))+'px';
  const h=menu.getBoundingClientRect().height;
  menu.style.top=Math.max(y+6,Math.min(up?r.top-h-5:r.bottom+5,y+height-h-6))+'px';
}
const choiceResize=new ResizeObserver(positionChoices);
function closeChoices(focus=false) {
  if(!popup) return;
  choiceResize.disconnect();
  const {menu,trigger}=popup; popup=null;
  menu.remove(); trigger.setAttribute('aria-expanded','false');
  if(focus) trigger.focus({preventScroll:true});
}
function labelChoice(select) {
  const trigger=select.nextElementSibling;
  if(!trigger?.classList.contains('choice')) return;
  const value=select.selectedOptions[0]?.label||tr('请选择','Select an option');
  trigger.innerHTML=`<span>${esc(value)}</span><i></i>`;
  trigger.title=value;
  trigger.disabled=select.disabled||!select.options.length;
  const label=select.getAttribute('aria-label')||select.labels[0]?.firstChild?.textContent.trim()||select.title||'';
  trigger.setAttribute('aria-label',`${label} ${value}`.trim());
  if(popup?.trigger===trigger) closeChoices();
}
function openChoices(select,trigger) {
  const old=popup?.trigger; closeChoices(); if(old===trigger) return;
  const menu=document.createElement('div'); menu.className='options'; menu.setAttribute('role','listbox');
  menu.setAttribute('aria-label',trigger.getAttribute('aria-label'));
  const scroll=document.createElement('div');scroll.className='option-scroll';menu.append(scroll);
  scroll.innerHTML=Array.from(select.options,(o,i)=>o.hidden?'':`<button type="button" tabindex="-1" role="option" data-index="${i}" aria-selected="${o.selected}" ${o.matches(':disabled')?'disabled':''}>${esc(o.label)}</button>`).join('');
  (trigger.closest('dialog')||document.body).append(menu);
  const items=Array.from(menu.querySelectorAll('button:enabled'));
  if(!items.length){menu.remove();return;}
  popup={menu,trigger}; trigger.setAttribute('aria-expanded','true');
  positionChoices();
  if(!popup) return;
  choiceResize.observe(trigger);
  const focus=b=>{
    if(!b)return;
    b.focus({preventScroll:true});
    const top=b.offsetTop,bottom=top+b.offsetHeight;
    if(top<scroll.scrollTop||b.offsetHeight>scroll.clientHeight) scroll.scrollTop=top;
    else if(bottom>scroll.scrollTop+scroll.clientHeight) scroll.scrollTop=bottom-scroll.clientHeight;
  };
  focus(items.find(b=>b.getAttribute('aria-selected')==='true')||items[0]);
  menu.onclick=e=>{
    const option=e.target.closest('button:enabled'); if(!option) return;
    closeChoices(true); const index=Number(option.dataset.index);
    if(select.selectedIndex!==index){select.selectedIndex=index;select.dispatchEvent(new Event('change',{bubbles:true}));}
  };
  menu.onkeydown=e=>{
    const i=items.indexOf(document.activeElement),n=items.length;
    const next={ArrowDown:(i+1)%n,ArrowUp:(i+n-1)%n,Home:0,End:n-1}[e.key];
    if(next!==undefined){e.preventDefault();focus(items[next]);}
    if(e.key==='Escape'||e.key==='Tab'){if(e.key==='Escape') e.preventDefault(); e.stopPropagation(); closeChoices(true);}
    if(e.key.length===1&&e.key!==' ') focus(items.slice(i+1).concat(items).find(b=>b.textContent.toLowerCase().startsWith(e.key.toLowerCase())));
  };
}
new MutationObserver(records=>{
  const fields=':is(form,input,textarea,select,[contenteditable=true]):not(#setup,#login,#setup *,#login *)';
  for(const {addedNodes} of records)for(const node of addedNodes){
    if(node.nodeType!==1)continue;
    if(node.matches(fields))node.setAttribute('data-1p-ignore','true');
    node.querySelectorAll(fields).forEach(el=>el.setAttribute('data-1p-ignore','true'));
  }
  const changed=new Set();
  for(const {target} of records){
    const select=target.closest('select');
    if(select) changed.add(select);
  }
  changed.forEach(labelChoice);
  if(popup&&(!popup.trigger.isConnected||popup.trigger.matches(':disabled')||!popup.trigger.getClientRects().length)) closeChoices();
  enhanceChoices();
}).observe(document.body,{childList:true,subtree:true,attributeFilter:['disabled','selected','label','hidden','open']});
function enhanceChoices(){
  document.querySelectorAll('select:not([hidden])').forEach(select=>{
    if(select.multiple||select.size>1) return;
    select.hidden=true;
    const trigger=document.createElement('button'); trigger.type='button';trigger.className='choice';
    trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');
    select.after(trigger);labelChoice(select);
    select.addEventListener('click',e=>{e.preventDefault();trigger.click();});
    select.addEventListener('change',()=>labelChoice(select));
    trigger.onclick=()=>openChoices(select,trigger);
    trigger.onkeydown=e=>{if(['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();openChoices(select,trigger);}};
  });
}
enhanceChoices();
document.addEventListener('reset',e=>queueMicrotask(()=>e.target.querySelectorAll('select').forEach(labelChoice)));
document.addEventListener('pointerdown',e=>{if(popup&&!popup.menu.contains(e.target)&&!popup.trigger.contains(e.target))closeChoices();},true);
document.addEventListener('scroll',e=>{
  if(!popup||popup.menu.contains(e.target))return;
  const r=popup.trigger.getBoundingClientRect();
  if(r.top!==popup.top||r.left!==popup.left)closeChoices();
},true);
window.addEventListener('resize',positionChoices);
window.visualViewport?.addEventListener('resize',positionChoices);
window.visualViewport?.addEventListener('scroll',positionChoices);

let library=[];
function boundDomains(f){return new FormData(f).getAll('domains');}
function signature(){
  const f=$('#template');return f?JSON.stringify([f.elements.name.value,f.elements.script.value,f.elements.default.checked,boundDomains(f)]):'';
}
async function canSwitch(){
  if(state?.readOnly)return true;
  const f=$('#template');
  return !f||(!f.dataset.busy&&(signature()===ruleSnapshot||await ask(tr('放弃尚未保存的模板修改？','Discard unsaved template changes?'))));
}
function matchesRuleHost(r){return ruleHost==='*'?!r.domains.length:!ruleHost||r.domains.includes(ruleHost);}
function bindingFields(item){
  const selected=new Set(item.domains),hosts=new Map(domains.map(d=>[d.name,d.disabled?tr('已停用','Disabled'):'']));
  selected.forEach(h=>{if(!hosts.has(h))hosts.set(h,tr('邮局中已移除','Removed from the server'));});
  return `<fieldset class="rule-bindings"><legend>${tr('绑定域名 · 可多选','Bind domains · Select multiple')}</legend>
    <div class="between"><small id="bindingCount" aria-live="polite"></small>${hosts.size?`<div class="row">${button(tr('全选','Select all'),'bindAll','','link')}${button(tr('取消选择','Deselect all'),'unbindAll','','link')}</div>`:''}</div>
    ${hosts.size?`<div class="binding-options">${Array.from(hosts,([host,state])=>`<label class="check"><input type="checkbox" name="domains" value="${esc(host)}" ${selected.has(host)?'checked':''}><span>${esc(host)}${state?` · ${state}`:''}</span></label>`).join('')}</div>`:''}</fieldset>`;
}
function bindingCount(){
  const n=boundDomains($('#template')).length;
  $('#bindingCount').textContent=n?tr(`已选 ${n} 个域名 · 共享脚本、默认设置和执行顺序`,`Domains selected: ${n} · Shared script, defaults and execution order`):tr('未绑定 · 仅保存在模板库中','Unbound · Saved in the library only');
}
function templateCount(rows){
  const n=rows.filter(r=>r.default).length;
  return tr(`${rows.length} 个模板 · ${n} 个默认`,`Templates: ${rows.length} · Defaults: ${n}`);
}
function ruleWorkspace(id, draft) {
  if(ruleHost!=='*'&&!domains.some(d=>d.name===ruleHost))ruleHost='';
  if(id&&library.some(r=>r.id===id&&!matchesRuleHost(r)))ruleHost='';
  const rows=library.filter(matchesRuleHost),current=rows.find(r=>r.id===(id??rows[0]?.id));
  focusedRule=current?.id||'';
  const item=current||draft||{default:!rows.length,name:'',script:'',domains:ruleHost&&ruleHost!=='*'?[ruleHost]:[]};
  const index=ruleHost==='*'?-1:rows.indexOf(current);
  const options=[['',tr('全部模板','All templates')],['*',tr('未绑定域名','Unbound templates')],...domains.map(d=>[d.name,d.name])];
  $('#view').innerHTML=`<section class="rule-space"><div class="panel library">
    <div class="between"><h2>${icon('rules')}${tr('共享模板库','Shared templates')}</h2>${button(tr('新建','New'),'addRule','plus','primary')}</div>
    ${choose(tr('按绑定域名筛选','Filter by domain'),'domain',options,ruleHost)}<div class="between"><small>${templateCount(rows)}</small><small>${tr('执行顺序 ↓','Execution order ↓')}</small></div>
    ${rows.length>5?`<input type="search" id="ruleFilter" placeholder="${tr('查找模板','Find templates')}" aria-label="${tr('查找模板','Find templates')}">`:''}
    <div class="rule-list">${rows.map((r,i)=>`<button type="button" data-do="selectRule" data-id="${esc(r.id)}" aria-pressed="${r===current}"><b>${String(i+1).padStart(2,'0')}</b><span class="rule-meta">${esc(r.name)}<small>${esc(r.domains.join(tr('、',', '))||tr('未绑定','Unbound'))}</small></span>${r.default?stamp(tr('默认','Default')):''}</button>`).join('')||hint(ruleHost?tr('当前筛选下暂无模板。','No templates match this filter.'):tr('可先保存模板，稍后再绑定域名。','You can save a template now and bind domains later.'))}</div>
    ${hint(tr('新建邮箱时会勾选该域名的所有默认模板。已有邮箱可在详情中单独应用。','All default templates for the domain are selected when creating a mailbox. Apply them individually to existing mailboxes in mailbox details.'))}</div>
    <div class="panel editor"><div class="between"><h2>${state.readOnly?tr('模板详情','Template details'):current?tr('编辑模板','Edit template'):tr('新建模板','New template')}</h2><div class="row">${index>0?button(tr('上移','Move up'),'up'):''}${index>=0&&index<rows.length-1?button(tr('下移','Move down'),'down'):''}${current?button(tr('复制','Duplicate'),'duplicate','copy'):''}</div></div>
    <form id="template" data-revision="${current?.revision||0}"><div class="name-row">${input(tr('模板名称','Template name'),'name','text',tr('例如 垃圾邮件归档','e.g. Archive spam'),`required maxlength="80" value="${esc(item.name)}"`)}<label class="check"><input type="checkbox" name="default" ${item.default?'checked':''}>${tr('建箱默认勾选','Selected by default for new mailboxes')}</label></div>
    ${bindingFields(item)}
    <div class="source"><div class="between"><strong>${tr('Sieve 脚本','Sieve script')}</strong><div class="row">${button(tr('垃圾邮件示例','Spam example'),'spam')}${button(tr('标记已读示例','Mark as read example'),'seen')}</div></div><textarea aria-label="${tr('Sieve 脚本','Sieve script')}" name="script" required rows="10" spellcheck="false" placeholder="${tr('输入脚本，或选择上方示例','Enter a script or choose an example above')}"></textarea>
    <div class="between"><div class="row"><small>${tr('插入变量','Insert variable')}</small>${['email','user','domain'].map(k=>`<button type="button" data-do="variable" class="link">{{${k}}}</button>`).join('')}</div><small id="bytes"></small></div></div>
    ${hint(tr('按列表从上到下执行。匹配到 stop; 时，后面的规则会跳过。','Rules run from top to bottom. Reaching stop; skips all remaining rules.'))}
    <div class="between"><div class="row">${submit(tr('保存模板','Save template'))}${button(tr('预览','Preview'),'previewTemplate','rules')}</div>${current?button(tr('删除模板','Delete template'),'deleteTemplate','','danger'):''}</div></form></div></section>`;
  const field=$('#template textarea');field.value=item.script;
  bindingCount();ruleSnapshot=draft?'':signature();
  field.oninput=()=>$('#bytes').textContent=new TextEncoder().encode(field.value).length.toLocaleString()+' / 60,000 B';field.oninput();
  if($('#ruleFilter'))$('#ruleFilter').oninput=e=>document.querySelectorAll('.rule-list button').forEach(b=>b.hidden=!b.textContent.toLowerCase().includes(e.target.value.toLowerCase()));
  const list=$('.rule-list'),active=list.querySelector('[aria-pressed=true]');
  if(active)list.scrollTop=active.getBoundingClientRect().top-list.getBoundingClientRect().top-list.clientHeight/2;
}
async function changeRule(action) {
  const f=$('#template'),row=library.find(r=>r.id===focusedRule);
  if(f.dataset.busy||action!=='save'&&!await canSwitch())return;
  if(focusedRule&&(!row||row.revision!==Number(f.dataset.revision)))throw new Error(tr('模板已变更，请刷新后重试','Template changed. Refresh and try again.'));
  if(action==='delete'&&!await ask(tr(`从模板库删除「${row.name}」并移除全部 ${row.domains.length} 个域名绑定？`,`Delete “${row.name}” and remove all domain bindings (${row.domains.length})?`)))return;
  const data={action,id:focusedRule,revision:Number(f.dataset.revision)};
  if(action==='save')Object.assign(data,{domains:boundDomains(f),name:f.elements.name.value,script:f.elements.script.value,default:f.elements.default.checked});
  else if(ruleHost&&ruleHost!=='*')data.domain=ruleHost;
  f.dataset.busy='1';f.inert=true;
  try{
    const result=await api('template',data);
    if(!f.isConnected)return;
    domains=result.domains;templates=result.templates;library=result.library;
    ruleWorkspace(action==='delete'?undefined:result.id);
    notify(action==='save'?tr('模板已保存','Template saved'):action==='delete'?tr('模板已删除','Template deleted'):tr('执行顺序已更新','Execution order updated'));
  }finally{delete f.dataset.busy;f.inert=false;}
}
function compose(host,original='') {
  const rows=templates[host]||[],editing=!!$('#edit'),box=$('#composer');
  box.dataset.host=host;
  box.innerHTML=`<div class="between"><h2>${icon('rules')}${tr('Sieve 规则','Sieve rules')}</h2><small id="selected"></small></div>
    ${rows.length?`<div class="between"><small>${tr('按下列顺序执行，stop; 可中止后续规则','Rules run in order. Use stop; to skip remaining rules.')}</small><div class="row">${button(tr('默认','Default'),'defaults','','link')}${button(tr('全选','Select all'),'allRules','','link')}${button(tr('取消选择','Deselect all'),'none','','link')}</div></div>
    <div class="checks">${rows.map((r,i)=>`<label class="check"><input type="checkbox" name="rule" value="${r.id}" ${!editing&&r.default?'checked':''}><small>${i+1}</small><strong>${esc(r.name)}</strong>${r.default?stamp(tr('默认','Default')):''}</label>`).join('')}</div>`:hint(tr('此域名暂无模板，可直接编写脚本。','This domain has no templates. You can write a script directly.'))}
    <div class="between"><label class="check"><input type="checkbox" name="custom" ${editing?'checked':''}>${editing?tr('编辑当前脚本','Edit current script'):tr('使用自定义脚本','Use a custom script')}</label>${button(tr('预览结果','Preview result'),'preview','rules')}</div>
    <div id="custom"><textarea name="script" rows="7" spellcheck="false" aria-label="${tr('自定义脚本','Custom script')}"></textarea>${syntax}</div>
    <div id="preview" hidden><small></small><pre></pre></div>`;
  box.querySelector('textarea').value=original;syncComposer();
}
let previewSequence=0;
function showRulePreview(open){
  const box=$('#composer'),btn=box.querySelector('[data-do=preview]');
  previewSequence++;
  $('#preview').hidden=!open;
  $('#custom').hidden=open||!box.querySelector('[name=custom]').checked;
  btn.setAttribute('aria-controls','preview');
  btn.setAttribute('aria-expanded',String(open));
  btn.lastChild.textContent=open?tr('收起预览','Hide preview'):tr('预览结果','Preview result');
}
function syncComposer(){
  const box=$('#composer'), custom=box.querySelector('[name=custom]').checked;
  const n=box.querySelectorAll('[name=rule]:checked').length;
  showRulePreview(false);
  $('#selected').textContent=custom?tr('自定义脚本','Custom script'):n?tr(`已选 ${n} 条`,`${n} selected`):tr('未选择规则','No rules selected');
  box.querySelector('[data-do=preview]').disabled=!custom&&!n;
  if($('#edit'))$('#edit button[type=submit]').disabled=!custom&&!n;
  if($('#create'))$('#create button[type=submit]').textContent=custom||n?tr('创建并应用规则','Create and apply rules'):tr('仅创建邮箱','Create mailbox only');
}
function rulePayload(f){
  if(f.elements.custom.checked)return {apply:true,script:f.elements.script.value};
  const rows=templates[$('#composer').dataset.host]||[];
  const selection=Array.from(f.querySelectorAll('[name=rule]:checked'),el=>{
    const row=rows.find(r=>r.id===el.value);return {id:row.id,revision:row.revision};
  });
  return {apply:!!selection.length,selection};
}
async function previewRules(f){
  if(!$('#preview').hidden){showRulePreview(false);return;}
  const seq=++previewSequence;
  const email=()=>f.dataset.email||`${f.elements.user.value.trim()||'preview'}@${f.elements.domain.value}`;
  const body=()=>({email:email(),...rulePayload(f)}), request=body();
  const {script}=await api('sieve/preview',request);
  if(!f.isConnected||seq!==previewSequence||JSON.stringify(request)!==JSON.stringify(body()))return;
  $('#preview small').textContent=tr('应用到 ','Apply to ')+request.email;$('#preview pre').textContent=script;
  showRulePreview(true);
  $('#preview').scrollIntoView({block:'nearest'});
}

const metric=(title,value,sub='',extra='')=>`<div class="card"><small>${esc(title)}</small><strong>${esc(value??'—')}</strong>${extra}<small>${esc(sub)}</small></div>`;
const meter=(v,max=100)=>Number.isFinite(v)&&max>0?`<progress max="${Number(max)}" value="${v}" aria-label="${tr('占比','Percentage')}"></progress>`:'';
const roleName=row=>row.super_admin?tr('超级管理员','Super admin'):row.domain_admin?tr('域管理员','Domain admin'):tr('普通用户','User');
const statusMark=row=>row.disabled?stamp(tr('已停用','Disabled'),'neutral'):row.password_blocked?stamp(tr('密码锁定','Password locked'),'warning'):row.disabled===false?stamp(tr('已启用','Enabled')):stamp(tr('未知','Unknown'),'neutral');
function boxBadge(kind,label){
  return `<span class="box-badge box-${kind}">${icon(kind==='super'?'admin':kind)}${esc(label)}</span>`;
}
function canResetPassword(b,email){
  return b.super_admin===false&&b.domain_admin===false&&email.toLowerCase()!==state.admin.toLowerCase();
}
function boxSortHeader(key){
  const asc=filters.sort===key,desc=filters.sort==='-'+key;
  const sort=asc?'ascending':desc?'descending':'';
  const action=asc?tr('降序排列','Sort descending'):tr('升序排列','Sort ascending');
  return `<th scope="col"${sort?` aria-sort="${sort}"`:''}><button type="button" class="box-sort" data-do="sortBoxes" data-sort="${key}" title="${action}">${boxSortFields[key]}${sort?`<span aria-hidden="true">${asc?'↑':'↓'}</span>`:''}</button></th>`;
}
function boxAddress(email){
  const label=tr('复制邮箱地址','Copy email address');
  return `<span class="box-address"><button type="button" class="link address" data-do="edit">${esc(email)}</button><button type="button" class="link box-copy" data-do="copyAddress" title="${label}" aria-label="${label} ${esc(email)}">${icon('copy')}</button></span>`;
}
async function copyMailboxAddress(btn){
  const email=btn.closest('[data-email]').dataset.email;
  try{await navigator.clipboard.writeText(email);}
  catch{
    if(!btn.isConnected)return;
    const field=document.createElement('textarea');
    field.className='reset-copy-field';field.readOnly=true;field.value=email;
    (btn.closest('dialog')||document.body).append(field);
    try{
      field.focus({preventScroll:true});field.select();field.setSelectionRange(0,email.length);
      if(!document.execCommand('copy'))throw new Error();
    }catch{throw new Error(tr('复制失败，请在邮箱详情中长按或选中地址复制。','Copy failed. Open mailbox details and press and hold or select the address to copy.'));}
    finally{field.remove();}
  }
  if(!btn.isConnected)return;
  if(btn.classList.contains('box-copy'))notify(tr('邮箱地址已复制','Email address copied'));
  else btn.textContent=tr('已复制','Copied');
}
let boxSequence=0;
async function mailboxes(view,current,force=false,target=page,locate=''){
  const seq=++boxSequence,form=view.querySelector('#search');
  if(!boxMemory)restoreBoxFilters();
  refreshBatchScope();
  const list=view.querySelector('.mail-list');
  list?.setAttribute('aria-busy','true');
  let data,summary;
  try{
    const domainsRequest=form&&!force?null:api('domains?summary=1',undefined,undefined,force);
    if(domainsRequest&&filters.hosts.length){
      const directory=await domainsRequest;
      if(current!==serial||seq!==boxSequence)return;
      const selected=new Set(filters.hosts),hosts=directory.domains.map(d=>d.name).filter(h=>selected.has(h));
      if(hosts.length!==filters.hosts.length){filters.hosts=hosts;saveBoxFilters();refreshBatchScope();}
    }
    const p=new URLSearchParams({page:target,limit:mailPageSize(),query,status:filters.status,role:filters.role,
      sort:filters.sort.replace(/^-/,'')||'address',direction:filters.sort.startsWith('-')?'desc':'asc'});
    if(filters.showHidden)p.set('showHidden','1');
    if(locate)p.set('locate',locate);
    filters.hosts.forEach(h=>p.append('domain',h));
    [data,summary]=await Promise.all([api('boxes?'+p,undefined,undefined,force),domainsRequest]);
  }catch(e){
    if(current===serial&&seq===boxSequence)throw e;
    return;
  }finally{if(seq===boxSequence)list?.removeAttribute('aria-busy');}
  if(current!==serial||seq!==boxSequence)return;
  page=data.page;
  const heading=`<div class="between"><h2>${icon('boxes')}${tr('邮箱列表','Mailboxes')} ${stamp(data.results_count+tr(' 个',''),'neutral')}</h2><small>${tr('启用 ','Enabled ')}${data.results_count-data.disabled}${tr('\u3000停用 ',' · Disabled ')}${data.disabled}${tr('\u3000管理员 ',' · Admins ')}${data.admins}</small>${migrationButton()}</div>`;
  const hosts=summary?.domains.map(d=>`<label><input type="checkbox" name="host" value="${esc(d.name)}" ${filters.hosts.includes(d.name)?'checked':''}><span>${esc(d.name)}</span><b>${esc(data.counts[d.name]??0)}</b></label>`).join('');
  if(!form)view.innerHTML=`<section class="panel mailbox">${heading}
  <form id="search"><div class="searchbar"><input name="query" type="search" value="${esc(query)}" maxlength="254" placeholder="${tr('搜索邮箱地址或名称','Search by address or name')}" aria-label="${tr('搜索邮箱','Search mailboxes')}"><button class="primary" type="submit">${tr('搜索','Search')}</button>${button(tr('重置','Reset'),'clear')}</div>
  <details class="advanced" ${window.matchMedia('(min-width:50.01rem)').matches||boxFiltersActive()?'open':''}><summary>${boxFilterSummary()}</summary><div class="filterbar">${choose(tr('账号状态','Account status'),'status',boxStatuses,filters.status)}${choose(tr('账号类型','Account type'),'role',boxRoles,filters.role)}${choose(tr('排序方式','Sort by'),'sort',boxSortOptions,filters.sort)}</div><label class="check batch-show-hidden"><input type="checkbox" name="showHidden" ${filters.showHidden?'checked':''} ${filters.status==='hidden'?'disabled':''}>${tr('包括已隐藏邮箱','Include hidden mailboxes')}</label></details>
  <div class="host-filter"><small>${tr('域名 · 可多选','Domains · Select multiple')}</small><div class="row"><button type="button" data-do="allHosts" aria-pressed="${!filters.hosts.length}">${tr('全部','All')}</button>${hosts}</div></div></form>
  <div id="batchTools"></div><div class="mail-list"></div></section>`;
  else{
    form.previousElementSibling.outerHTML=heading;
    if(summary){
      const all=form.querySelector('[data-do=allHosts]');
      all.setAttribute('aria-pressed',!filters.hosts.length);
      all.parentElement.replaceChildren(all);all.insertAdjacentHTML('afterend',hosts);
    }else form.querySelectorAll('[name=host]').forEach(el=>el.parentElement.querySelector('b').textContent=data.counts[el.value]??0);
  }
  const results=view.querySelector('.mail-list');
  const left=results.scrollLeft;
  results.innerHTML=`<table><thead><tr><th id="batchAll"></th>${boxSortHeader('address')}${boxSortHeader('name')}${boxSortHeader('role')}${boxSortHeader('type')}<th>${tr('规则效果','Rule effects')}</th>${boxSortHeader('status')}${boxSortHeader('created')}<th>${tr('操作','Actions')}</th></tr></thead>
  <tbody>${data.results.map(b=>`<tr data-email="${esc(b.address)}"><td class="batch-check"></td>
    <td>${boxAddress(b.address)}</td><td>${esc(b.name||tr('未设置名称','No name'))}</td>
    <td>${boxBadge(b.super_admin?'super':b.domain_admin?'admin':'user',roleName(b))}</td>
    <td>${b.redirect_only?boxBadge('redirect',tr('仅转发','Forward only')):b.internal_only?boxBadge('internal',tr('仅内部','Internal only')):boxBadge('boxes',tr('标准邮箱','Standard'))}</td>
    <td class="batch-effect"></td><td>${statusMark(b)}${b.hidden?`<small>${stamp(tr('已隐藏','Hidden'),'neutral')}</small>`:''}</td><td>${esc(dayText(b.created)||'—')}</td>
    <td><div class="row">${button(b.pinned?tr('取消置顶','Unpin'):tr('置顶','Pin'),b.pinned?'unpinBox':'pinBox','',b.pinned?'primary':'')}${button(state.readOnly?tr('详情','Details'):tr('编辑','Edit'),'edit')}${state.webmailEnabled&&!b.disabled&&!b.redirect_only&&(!b.super_admin||b.address===state.admin)?button('WebMail','mailLogin','external-link'):''}${canResetPassword(b,b.address)?button(tr('重置密码','Reset password'),'resetPassword','','danger'):''}${!b.super_admin?button(b.disabled?tr('启用','Enable'):tr('停用','Disable'),b.disabled?'enable':'disable'):''}</div></td></tr>`).join('')}</tbody></table>`;
  results.scrollLeft=left;
  while(results.nextElementSibling)results.nextElementSibling.remove();
  results.parentElement.querySelector('.mail-pager')?.remove();
  insertPager(results,mailPager(button,page,data.limit,page<data.last_page,data.last_page));
  if(!data.results.length)results.insertAdjacentHTML('afterend',empty(tr('没有符合条件的邮箱，请调整域名或筛选条件','No matching mailboxes. Try changing the domain or filters.')));
  bindJump(view,n=>mailboxes(view,current,false,n).catch(failure));
  view.querySelector('[name=mailSize]').onchange=e=>{mailPageSize(e.target.value);mailboxes(view,current,false,1).catch(failure);};
  initBatch(data.results,force);
  if(locate){
    const index=data.results.findIndex(b=>b.address===locate);
    results.querySelectorAll('tbody tr')[index]?.querySelector('[data-do=unpinBox]')?.focus();
  }
}
function boxFiltersActive(){
  return filters.status||filters.role||filters.sort||filters.showHidden;
}
function boxFilterSummary(){
  return tr('状态、类型与排序','Status, type and sorting')+(boxFiltersActive()?tr(' · 已筛选',' · Filtered'):'');
}
function clearSearch(f){
  f.elements.query.value='';
  f.elements.showHidden.checked=false;
  f.querySelectorAll('select').forEach(el=>{el.selectedIndex=0;labelChoice(el);});
  f.querySelectorAll('[name=host]').forEach(el=>el.checked=false);
}
async function searchBoxes(f){
  const data=new FormData(f);page=1;query=data.get('query').trim();
  filters={hosts:data.getAll('host'),status:data.get('status'),role:data.get('role'),sort:data.get('sort'),showHidden:f.elements.showHidden.checked};
  f.elements.showHidden.disabled=filters.status==='hidden';
  f.querySelector('[data-do=allHosts]').setAttribute('aria-pressed',!filters.hosts.length);
  f.querySelector('summary').textContent=boxFilterSummary();
  saveBoxFilters();
  await mailboxes($('#view'),serial);
}
function trend(rows){
  if(!state.collectorEnabled)return hint(tr('采集器已关闭，无法显示每日收发统计。','The collector is off. Daily mail statistics are unavailable.'));
  if(!rows?.length)return hint(tr('邮局暂未返回每日收发统计','Daily mail statistics are unavailable'));
  const total=key=>rows.every(r=>Number.isFinite(r[key]))?rows.reduce((s,r)=>s+r[key],0):'—';
  const max=Math.max(1,...rows.flatMap(d=>[d.incoming||0,d.outgoing||0]));
  const bars=rows.map((d,i)=>`<g transform="translate(${i*16} 0)"><title>${esc(dayText(d.day))} · ${tr('收 ','In ')}${esc(d.incoming??'—')} / ${tr('发 ','Out ')}${esc(d.outgoing??'—')}</title>${[d.incoming,d.outgoing].map((v,j)=>{const h=Number.isFinite(v)?75*v/max:0;return `<rect x="${j*6+2}" y="${80-h}" rx="1" width="5" height="${h}" fill="${j?'#c38534':'#158272'}"/>`;}).join('')}</g>`).join('');
  return `<div class="traffic"><div class="between"><strong>${tr(`最近 ${rows.length} 天`,`Last ${rows.length} days`)}</strong><div class="row"><b>${tr('收件 ','Incoming ')}${total('incoming')}</b><b>${tr('发件 ','Outgoing ')}${total('outgoing')}</b></div></div>
  ${rows.every(d=>d.incoming===0&&d.outgoing===0)?hint(tr('邮局在此期间的每日收发统计均为 0。','No incoming or outgoing mail was recorded during this period.')):`<svg viewBox="0 0 ${rows.length*16} 82" preserveAspectRatio="none" aria-label="${tr('每日收发量','Daily mail volume')}">${bars}</svg>`}<div class="between"><small>${esc(dayText(rows[0].day))}</small><small>${esc(dayText(rows.at(-1).day))}</small></div>
  <details><summary>${tr('查看逐日明细','View daily breakdown')}</summary>${rows.slice().reverse().map(d=>`<div class="item">${esc(dayText(d.day))}<span>${tr('收 ','In ')}${esc(d.incoming??'—')}　${tr('发 ','Out ')}${esc(d.outgoing??'—')}</span></div>`).join('')}</details></div>`;
}
async function edit(email,retry=''){
  const current=serial;
  modal(tr('邮箱详情','Mailbox details'),`<strong>${esc(email)}</strong>`);
  const marker=dialog.firstElementChild;
  const active=()=>current===serial&&dialog.open&&dialog.firstElementChild===marker;
  let data;
  try{
    [data]=await Promise.all([api('box?stats=0&email='+encodeURIComponent(email)),loadDomains()]);
  }catch(e){
    if(active())dialog.querySelector('.hint').textContent=errorText(e);
    return false;
  }
  if(!active())return false;
  const {profile:b,quota:q,script,detail}=data;
  const yes=v=>v==null?'—':v?tr('是','Yes'):tr('否','No');
  const facts=[[tr('显示名称','Display name'),b.name||'—'],[tr('账号角色','Role'),roleName(b)],[tr('创建时间','Created'),time(b.created)],[tr('更新时间','Updated'),time(b.updated)],[tr('仅内部收发','Internal only'),yes(b.internal_only)],[tr('密码锁定','Password locked'),yes(b.password_blocked)],[tr('仅转发','Forward only'),yes(b.redirect_only)],[tr('转发目标','Forward to'),b.redirect_to?.join(', ')||'—'],[tr('复制到已发送','Copy to Sent'),yes(b.copy_to_sent)],[tr('丢弃来信','Discard incoming mail'),yes(b.discard)]];
  const quota=(title,key,unit)=>{const used=q[key+'_usage'],limit=q[key+'_limit'];return metric(title,used==null?'—':used+' '+unit,limit===0?tr('不限额度','Unlimited'):tr('上限 ','Limit: ')+(limit??'—')+' '+unit,limit?meter(used,limit):'');};
  modal(tr('邮箱详情','Mailbox details'),`<div class="between identity" data-email="${esc(email)}"><strong>${esc(email)}</strong><div class="row">${statusMark(b)}${!b.disabled&&!b.redirect_only&&(!b.super_admin||email===state.admin)?migrationButton(true):''}${button(tr('复制地址','Copy address'),'copyAddress','copy')}</div></div>
    <div class="segments">${button(tr('邮箱资料与用量','Profile & usage'),'profile')}${button(tr('Sieve 规则','Sieve rules'),'sieveTab')}<button type="button" data-box-tab="account">${tr('账号与配额','Account & quota')}</button><button type="button" data-box-tab="passwords">${tr('应用密码','App passwords')}</button>${state.webmailEnabled?`<button type="button" data-box-tab="webmail">${tr('WebMail 登录设置','WebMail sign-in settings')}</button>`:''}<button type="button" data-box-tab="history">${tr('登录记录','Login history')}</button></div>
    <div class="box-scroll"><section id="boxExtra" hidden></section>
    <section id="profile">${detail?hint(detail):''}${b.disabled?hint(tr('停用期间无法读取实际配额。','Quota is unavailable while this mailbox is disabled.')):''}${q?`<div class="cards">${quota(tr('存储空间','Storage'),'storage','MB')}${quota(tr('邮件数量','Message count'),'count',tr('封','messages'))}</div>`:''}<div id="boxTrend">${state.collectorEnabled?hint(tr('正在读取每日统计…','Loading daily counts…')):trend(null)}</div><dl>${facts.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl></section>
    <form id="edit" data-email="${esc(email)}">${data.sieveReadFailed?`<div class="alert warning">${esc(tr('Poste.io 返回 500。空白或缺失的 Default 脚本可能导致此错误。先在邮局核对现有规则，确认无规则后可填入一行注释，保存时会覆盖原脚本。','Poste.io returned 500. The Default script may be empty or missing. Check the original on the server first. If no rules are needed, insert a comment and confirm the overwrite.'))}${button(tr('插入空规则注释','Insert no-rule comment'),'emptySieve')}</div>`:script==null?hint(tr('读取当前脚本失败，请确认原有内容后再覆盖。','Could not load the current script. Check the original before overwriting it.')):''}<section id="composer"></section>${submit(tr('覆盖保存规则','Overwrite rules'))}</form></div>`);
  if(state.readOnly)$('#edit').innerHTML=`<pre>${esc(script??tr('无可用脚本','No script available'))}</pre>`;
  else compose(email.split('@')[1],retry||script||'');
  boxTab(!!retry); attachBoxTabs(email,b,q);
  const chart=$('#boxTrend');
  if(state.collectorEnabled)api('box/activity?email='+encodeURIComponent(email)).then(({stats,sampledAt,cached})=>{
    if(!chart.isConnected||!dialog.open)return;
    const gaps=stats.some(d=>d.incoming==null||d.outgoing==null);
    chart.innerHTML=(gaps?hint(tr('按所选时区逐日统计，仅计入已采集的记录。破折号表示数据不完整。','Daily totals use your selected time zone. Only collected events are counted. A dash means incomplete data.')):'')+trend(stats)+hint((cached?tr('本地缓存 · ','Cached · '):tr('统计时间 · ','Sampled · '))+time(sampledAt*1000));
  }).catch(e=>{if(chart.isConnected&&dialog.open)chart.innerHTML=hint(errorText(e));});
  return true;
}
function boxTab(rules){
  $('dialog .feedback').textContent='';
  $('#boxExtra').hidden=true;
  document.querySelectorAll('[data-box-tab]').forEach(b=>b.setAttribute('aria-pressed','false'));
  $('#profile').hidden=rules;$('#edit').hidden=!rules;
  $('dialog .segments [data-do=profile]').setAttribute('aria-pressed',!rules);
  $('dialog .segments [data-do=sieveTab]').setAttribute('aria-pressed',rules);
}
function duration(s){
  if(s==null)return '—'; if(s<60)return s+tr(' 秒',' s');
  if(s<3600)return Math.floor(s/60)+tr(' 分 ',' min ')+s%60+tr(' 秒',' s');
  return (s>=86400?Math.floor(s/86400)+tr(' 天 ',' d '):'')+Math.floor(s/3600)%24+tr(' 小时 ',' h ')+Math.floor(s/60)%60+tr(' 分',' min');
}
function storage(n){
  if(!Number.isFinite(n))return '—';let i=0;
  while(n>=1024&&i<5){n/=1024;i++;}return Number(n.toFixed(2))+' '+['B','KB','MB','GB','TB','PB'][i];
}
async function overview(view,force=false){
  view.innerHTML=`<div class="between"><h2>${icon('pulse')}${tr('邮局监控','Server monitoring')}</h2><div class="row"><small id="clock"></small>${button(tr('同步日志','Sync log'),'syncLog')}${button(tr('立即同步','Sync now'),'refresh','refresh')}</div></div><section id="runtime" class="panel"></section><section id="report">${empty(tr('正在检查邮局状态…','Checking server status…'))}</section><section class="panel"><div class="between"><h2>${icon('server')}${tr('接入域名','Connected domains')}</h2>${button(tr('管理模板','Manage templates'),'rules','rules')}</div><div id="domains"></div></section>`;
  const area=$('#domains');
  area.closest('section').insertAdjacentHTML('beforebegin',state.collectorEnabled?'<section id="activitySummary" class="panel"></section>':`<section class="panel"><h2>${tr('邮箱活动','Mailbox activity')}</h2>${collectorNotice()}</section>`);
  scheduleOverview(area);
  await Promise.all([health(force),syncDomains(area,force)]);
}
let domainSequence=0;
async function syncDomains(area,force=true){
  const seq=++domainSequence;
  await api('domains?summary=1',undefined,undefined,force).then(({domains,templates})=>{
    if(area.isConnected&&seq===domainSequence)area.innerHTML=domains.map(d=>`<div class="item" data-host="${esc(d.name)}"><div class="row">${stamp(d.disabled?tr('已停用','Disabled'):tr('已启用','Enabled'),d.disabled?'neutral':'ok')}<strong>${esc(d.name)}</strong></div><div class="row"><small>${templateCount(templates[d.name])}</small>${button(tr('查看邮箱','View mailboxes'),'domainBoxes')}${button(tr('编辑模板','Edit template'),'domainRules')}</div></div>`).join('')||empty(tr('暂无域名','No domains'));
  }).catch(e=>{if(area.isConnected&&seq===domainSequence)area.innerHTML=empty(e.message);});
}
function latency(){
  if(samples.length<2)return `<small>${tr('等待下次采样','Waiting for the next sample')}</small>`;
  const max=Math.max(1,...samples.map(s=>s.ms));
  return `<svg class="spark" viewBox="0 0 180 32" preserveAspectRatio="none" aria-label="${tr(`最近 ${samples.length} 次 API 响应时间`,`API response times for the last ${samples.length} samples`)}"><polyline points="${samples.map((s,i)=>`${i*178/(samples.length-1)+1},${30-28*s.ms/max}`).join(' ')}"/>${samples.map((s,i)=>`<circle cx="${i*178/(samples.length-1)+1}" cy="${30-28*s.ms/max}" r="2"><title>${esc(s.time)} · ${s.ms} ms</title></circle>`).join('')}</svg>`;
}
function monitorMessage(message){
  const original=esc(message);
  if(isEnglish())return original;
  const localized=String(message).replace(/\b(Clamd|p0f|redis|rspamd|cron|php-fpm|smtp|imap|http|submission) (?:is )?not running\b/gi,(_,name)=>`${name.toLowerCase()==='clamd'?'ClamAV 病毒扫描':name.toUpperCase()}进程未运行`).replace(/\b(clamav|p0f|redis|rspamd|cron|php-fpm|smtp|imap|http|submission) (warning|critical)\s*\(/gi,(_,name,level)=>`${name.toUpperCase()} ${level.toLowerCase()==='warning'?'警告':'严重错误'} (`);
  return localized===message?original:`<details><summary>${esc(localized)}</summary>${original}</details>`;
}
function releaseInfo(release){
  if(!release)return '';
  const version=esc(release.latest),label=release.update?stamp(tr(`有新版本 ${version}`,`Update available: ${version}`),'warning'):
    release.latest?tr(`官方最新 ${version}`,`Latest release ${version}`):'';
  const info=release.checked?tr(`每小时检查 · 上次 ${time(release.checked*1000)}`,`Hourly · Checked ${time(release.checked*1000)}`):tr('等待首次版本检查','Waiting for first release check');
  const error=release.failed?`<strong>${tr('检查失败','Check failed')}${release.success?' · '+tr('沿用 ','Last known ')+esc(time(release.success*1000)):''}</strong>`:'';
  return `<small class="release" role="status">${label}${error}<span>${esc(info)}</span><a href="https://poste.io/changelog" target="_blank" rel="noopener noreferrer">${tr('更新日志','Changelog')}</a></small>`;
}
let lastSample=0;
async function health(force=true){
  renderRuntime();
  const area=$('#report'),seq=++healthSerial;if(!area)return;
  let data;
  try{data=await api('health',undefined,undefined,force);}
  catch(e){if(area.isConnected&&seq===healthSerial)throw e;return;}
  if(!area.isConnected||seq!==healthSerial)return;
  const {api:online,ms,report:r,detail}=data;
  const now=data.sampledAt?time(data.sampledAt*1000):'',refresh=state.settings.refresh;
  $('#clock').textContent=(now?tr(`上次成功 ${now}`,`Last success ${now}`):tr('暂无成功记录','No successful samples'))+' · '+(refresh?tr(`${refresh} 秒同步`,`Sync every ${refresh} s`):tr('手动同步','Manual sync'));
  if(online&&data.sampledAt!==lastSample){lastSample=data.sampledAt;samples.push({time:now,ms});samples=samples.slice(-30);}
  const services=Object.entries(r?.services||{}).sort((a,b)=>Number(a[1].status==='ok')-Number(b[1].status==='ok'));
  const normal=services.filter(([,v])=>v.status==='ok').length;
  const c=r?.today?.counts||{},disk=r?.storage||{},cert=r?.certificate||{},q=r?.queue||{};
  const names={smtp:tr('接收邮件','Incoming mail'),submission:tr('提交邮件','Mail submission'),imap:tr('读取邮件','Mail access'),http:tr('网页服务','Web service'),'php-fpm':tr('应用进程','Application process'),redis:tr('缓存','Cache'),clamav:tr('病毒扫描','Virus scanner'),rspamd:tr('反垃圾邮件','Spam filter'),cron:tr('定时任务','Scheduled jobs'),p0f:tr('网络识别','Network fingerprinting')};
  const groups=[[tr('SMTP 响应','SMTP responses'),{accepted:tr('已接收','Accepted'),temporary:tr('临时拒收','Temporary failure'),rejected:tr('拒收','Rejected')}],[tr('已接收来源','Accepted by source'),{submitted:tr('认证提交','Authenticated'),inbound:tr('非认证接入','Unauthenticated')}],[tr('信封收件人','Recipients'),{recipients:tr('收件人次','Total recipients')}]];
  const highest=keys=>Math.max(1,...Object.keys(keys).map(k=>c[k]).filter(Number.isFinite));
  area.innerHTML=`<div class="panel summary"><div><h2>${icon('server')} Poste.io ${esc(r?.instance?.version)} ${r?verdict(r.status):''}</h2><small>${tr('持续运行 ','Uptime ')}${esc(duration(r?.instance?.uptime_seconds))}${tr('\u3000报告时间 ',' · Report time ')}${esc(time(r?.timestamp))}</small>${releaseInfo(data.release)}</div>
    <div class="latency"><div>${tr('管理 API ','Admin API ')}${stamp(online?tr('在线','Online'):tr('离线','Offline'),online?'ok':'critical')} <strong>${online?ms+' ms':'—'}</strong></div>${latency()}</div></div>
    ${detail?`<div class="alert critical">${esc(detail)}</div>`:''}
    ${!r?`<div class="panel"><h2>${tr('详细监控','Detailed monitoring')}</h2>${hint(tr('在设置中配置有效的 Poste.io 监控令牌，即可查看队列、存储、证书和组件指标。','Add a Poste.io monitoring token in Settings to see queue, storage, certificate and service metrics.'))}${button(tr('配置监控','Configure monitoring'),'preferences','server')}</div>`:`
    ${r.status!=='ok'&&r.summary?`<div class="alert ${r.status==='critical'?'critical':'warning'}">${icon('pulse')}<strong>${tr('邮局告警','Mail server alert')}</strong><div>${monitorMessage(r.summary)}</div></div>`:''}
    <div class="cards">${metric(tr('邮箱总数','Mailboxes'),r.inventory?.mailboxes,tr(`已接入 ${r.inventory?.domains??'—'} 个域名`,`Connected domains: ${r.inventory?.domains??'—'}`))}${metric(tr('待投递邮件','Queued messages'),q.messages,q.messages===0?tr('队列为空','Queue empty'):tr('最早等待 ','Oldest wait: ')+duration(q.oldest_age_seconds),verdict(q.status))}${metric(tr('存储使用率','Storage usage'),disk.used_percent==null?'—':disk.used_percent+'%',tr('可用 ','Free ')+storage(disk.free_bytes),verdict(disk.status))}${metric(tr('证书剩余时间','Certificate validity'),cert.expires_in_seconds==null?'—':cert.expires_in_seconds<0?tr('已过期','Expired'):Math.floor(cert.expires_in_seconds/86400)+tr(' 天',' d'),tr('到期 ','Expires ')+time(cert.not_after),verdict(cert.status))}</div>
    <div class="dashboard">${state.collectorEnabled?`<div class="panel"><div class="between"><h2>${icon('boxes')}${tr('今日邮件活动','Mail activity today')}</h2><small>${tr('今日 00:00 起','Since 00:00 today')}${r.today?.partial||!r.today?tr(' · 日志不完整',' · Partial logs'):''}</small></div>
    <div class="counters">${groups.map(([title,keys])=>`<div><h3>${title}</h3>${Object.entries(keys).map(([k,v])=>`<div class="counter"><div class="between"><span>${v}</span><strong>${r.today?.partial&&c[k]?'≥ ':''}${esc(c[k]??'—')}</strong></div>${meter(c[k],highest(keys))}</div>`).join('')}</div>`).join('')}</div></div>`:''}
    <div class="panel storage"><div class="between"><h2>${icon('server')}${tr('磁盘空间','Disk space')}</h2><small>${storage(disk.total_bytes)}</small></div>
    <div class="disk"><svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="42"/><circle cx="50" cy="50" r="42" pathLength="100" stroke-dasharray="${Number(disk.used_percent)||0} 100"/></svg><strong>${disk.used_percent==null?'—':esc(disk.used_percent)+'%'}</strong></div><div class="between"><small>${tr('已用 ','Used ')}${storage(disk.used_bytes)}</small><small>${tr('可用 ','Free ')}${storage(disk.free_bytes)}</small></div></div></div>
    <div class="panel"><div class="between"><h2>${icon('pulse')}${tr('组件状态','Service status')}</h2><small>${normal} / ${services.length}${tr(' 正常',' healthy')}</small></div><div class="services">${services.map(([k,v])=>`<div class="item"><div><strong>${esc(k.toUpperCase())}</strong><small>${esc(names[k])}</small></div>${verdict(v.status)}${v.message?`<div class="hint">${monitorMessage(v.message)}</div>`:''}</div>`).join('')}</div></div>`}`;
}

async function managementChange(el){
  if(el.closest('#search')&&el.name!=='query')searchBoxes(el.form).catch(failure);
  if(el.name==='domain'){
    if(el.closest('#create')){
      const f=el.form;
      if(f.elements.script.value&&!await ask(tr('切换域名会重置本次选择和自定义脚本，继续？','Switching domains will reset your selection and custom script. Continue?'))){el.value=$('#composer').dataset.host;labelChoice(el);return;}
      compose(el.value);
    }else if(await canSwitch()){ruleHost=el.value;ruleWorkspace();}
    else{el.value=ruleHost;labelChoice(el);}
  }
  if(el.name==='domains'&&el.closest('#template'))bindingCount();
  if(el.name==='rule'||el.name==='custom'){
    if(el.name==='rule')el.form.elements.custom.checked=false;
    else if(el.checked)el.form.querySelectorAll('[name=rule]').forEach(c=>c.checked=false);
    syncComposer();
  }
}
document.addEventListener('input',e=>{if(e.target.closest('#composer,#create [name=user]'))showRulePreview(false);});
async function managementAction(action,btn){
  const f=btn.form,host=btn.closest('[data-host]')?.dataset.host;
  switch(action){
    case 'emptySieve':{
      const field=f.elements.script;
      if(field.value.trim()&&!await ask(tr('替换编辑框里的内容？点击覆盖保存后才会写入邮局。','Replace the editor contents? Only saving will update the mail server.')))break;
      if(!field.isConnected)break;
      f.elements.custom.checked=true;field.value='# No custom filters';syncComposer();field.focus();break;
    }
    case 'pinBox':case 'unpinBox':{
      const email=btn.closest('[data-email]').dataset.email,pinned=action==='pinBox',current=serial,seq=boxSequence;
      await api('boxes/pin',{email,pinned});
      if(current!==serial||tab!=='boxes')break;
      await mailboxes($('#view'),current,false,page,pinned&&seq===boxSequence?email:'');
      if(current===serial)notify(email+' · '+(pinned?tr('已置顶','Pinned'):tr('已取消置顶','Unpinned')));
      break;
    }
    case 'selectRule':case 'addRule':case 'duplicate':{
      if(!await canSwitch())break;
      const row=library.find(r=>r.id===focusedRule);
      if(action==='duplicate'&&!row)throw new Error(tr('模板已变更，请刷新后重试','Template changed. Refresh and try again.'));
      const draft=action==='duplicate'?{...row,name:row.name.slice(0,80-tr(' 副本',' copy').length)+tr(' 副本',' copy'),default:false,domains:row.domains.filter(h=>domains.some(d=>d.name===h))}:null;
      ruleWorkspace(btn.dataset.id||'',draft);
      if(matchMedia('(max-width:65rem)').matches)$('.editor').scrollIntoView({block:'start'});
      if(action!=='selectRule')$('#template [name=name]').focus({preventScroll:true});break;
    }
    case 'spam':case 'seen':{
      const field=f.elements.script;
      if(field.value&&!await ask(tr('替换编辑器中的内容？','Replace the editor contents?')))break;
      field.value=action==='spam'?'require ["fileinto"];\n\nif header :contains "X-Spam-Flag" "YES" {\n    fileinto "Junk";\n    stop;\n}':'require "imap4flags";\n\nif header :contains "Subject" "[通知]" {\n    addflag "\\\\Seen";\n}';
      field.oninput();break;
    }
    case 'variable':{
      const field=f.elements.script;field.setRangeText(btn.textContent,field.selectionStart,field.selectionEnd,'end');field.focus();field.oninput();break;
    }
    case 'previewTemplate':{
      const snapshot=signature(),email='preview@'+(boundDomains(f)[0]||'example.com');
      const {script}=await api('sieve/preview',{email,script:f.elements.script.value});
      if(f.isConnected&&!dialog.open&&snapshot===signature())modal(tr('模板预览','Template preview'),`${hint(tr('示例邮箱：','Sample mailbox: ')+email)}<pre class="template-preview">${esc(script)}</pre>`);
      break;
    }
    case 'bindAll':case 'unbindAll':
      f.querySelectorAll('[name=domains]').forEach(c=>c.checked=action==='bindAll');bindingCount();break;
    case 'deleteTemplate':await changeRule('delete');break;
    case 'up':case 'down':await changeRule(action);break;
    case 'allRules':case 'defaults':case 'none':{
      const rows=templates[host];f.elements.custom.checked=false;
      f.querySelectorAll('[name=rule]').forEach((c,i)=>c.checked=action==='allRules'||(action==='defaults'&&rows[i].default));syncComposer();break;
    }
    case 'preview':await previewRules(f);break;
    case 'profile':case 'sieveTab':boxTab(action==='sieveTab');break;
    case 'domainRules':ruleHost=host;await show('rules');break;
    case 'domainBoxes':resetFilters(host);await show('boxes');break;
    case 'resetPassword':resetPasswords([btn.closest('[data-email]').dataset.email]);break;
    case 'allHosts':f.querySelectorAll('[name=host]').forEach(el=>el.checked=false);await searchBoxes(f);break;
    case 'sortBoxes':{
      const form=$('#search'),key=btn.dataset.sort,sort=form.elements.sort;
      sort.value=filters.sort===key?'-'+key:key;
      labelChoice(sort);
      await searchBoxes(form);
      if(form.isConnected&&document.activeElement===document.body)form.closest('.mailbox').querySelector('th[aria-sort] button')?.focus({preventScroll:true});
      break;
    }
    case 'copyAddress':await copyMailboxAddress(btn);break;
  }
}

async function renderRuntime(){
  const area=$('#runtime');if(!area)return;
  try{
    const data=await api('runtime',undefined,undefined,true);
    const names={pem:'PosteEmailManager',webmail:'WebMail',collector:'Collector'};
    const labels={ready:'已就绪',disabled:'已关闭',unlinked:'未绑定',unavailable:'不可用',unconfigured:'未配置',configured:'已配置',online:'在线',offline:'离线',warning:'异常'};
    area.innerHTML=`<div class="runtime-grid">${Object.entries(names).map(([key,title])=>{
      const c=data[key],t=c.uptimeSeconds;
      const status=key==='pem'?verdict(c.health):stamp(tr(labels[c.status]||c.status,c.status),['online','ready'].includes(c.status)?'ok':['offline','warning','unavailable'].includes(c.status)?'warning':'neutral');
      const health=ok=>ok?tr('正常','Healthy'):tr('异常','Warning');
      const fields=key==='pem'?[
        [tr('运行时长','Uptime'),`<span data-uptime="${t}"></span>`],[tr('启动时间','Started'),time(c.startedAt*1000)],
        [tr('常驻内存','Resident memory'),storage(c.memoryBytes)],[tr('线程数 / CPU 累计用时','Threads / CPU time'),`${c.threads} / ${c.cpuSeconds} s`],
        [tr('数据库','Database'),`${esc(databaseName(c.databaseType))} · ${health(c.database)}`],[tr('定时任务','Scheduler'),health(c.scheduler)],
        [tr('磁盘可用 / 总量','Free / total disk'),`${storage(c.diskFree)} / ${storage(c.diskTotal)}`],
        [tr('系统','Platform'),`${esc(c.system)} ${esc(c.architecture)} · Python ${esc(c.python)}`]
      ]:key==='collector'?[
        [tr('采集方式','Source'),esc(({push:tr('主动上报','Push'),local:tr('本机目录','Local'),ssh:'SSH',off:tr('未启用','Off')})[c.mode])],
        [tr('最近上报','Last report'),syncTime(c.lastSeen)],[tr('最近入库','Last write'),syncTime(c.lastSync)],
        [tr('已入库 / 跳过','Saved / skipped'),`${c.rows} / ${c.skipped}`],[tr('上报间隔','Interval'),c.interval?`${c.interval} s`:'—'],
        [tr('邮件预览','Message preview'),c.preview?tr('已授权','Granted'):'—'],[tr('协议日志','Protocol logs'),c.details?tr('已授权','Granted'):'—']
      ]:[[tr('服务类型','Service'),tr('内置邮件客户端','Built-in client')],[tr('空闲退出','Idle timeout'),`${state.webmailIdle} min`],[tr('当前邮局','Mail server'),esc(state.server||'—')],[tr('状态采样时间','Sampled'),time(data.sampledAt*1000)]];
      return `<div><div class="row"><strong>${title}</strong>${status}</div><small>${key==='collector'&&!c.reported?tr('随附版本 ','Bundled '):''}${esc(c.version)} ${c.update?stamp(tr('可更新 ','Update ')+esc(c.latest),'warning'):''}</small><dl>${fields.map(([label,v])=>`<dt>${label}</dt><dd>${v}</dd>`).join('')}</dl></div>`;
    }).join('')}</div>`;
    const counter=area.querySelector('[data-uptime]'),since=performance.now();
    function tick(){
      if(!counter.isConnected)return;
      const seconds=Number(counter.dataset.uptime)+Math.floor((performance.now()-since)/1000);
      counter.textContent=[Math.floor(seconds/86400),Math.floor(seconds/3600)%24,Math.floor(seconds/60)%60,seconds%60].map((n,i)=>n+tr([' 天',' 小时',' 分',' 秒'][i],['d','h','m','s'][i])).join(' ');
      setTimeout(tick,1000);
    }
    tick();
  }catch(e){area.innerHTML=hint(e.message);}
}
