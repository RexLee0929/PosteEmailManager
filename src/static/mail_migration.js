'use strict';

function migrationButton(detail=false){
  if(state.readOnly||!state.webmailEnabled)return '';
  return button(detail?tr('迁入此邮箱','Import here'):tr('邮箱迁移','Migrate mail'),'migrate','boxes');
}

const migrationPath='webmail/migration';
const migrationSides=['source','target'];
function migrationBrand(id){
  const external=id==='163';
  return `<img width="24" height="24" alt="" src="/static/${external?'netease-mail.png':'poste-mail.svg'}"><span>${external?tr('网易 163','NetEase 163'):'Poste.io'}</span>`;
}
function migrationSide(id,address,progress){
  const source=id==='source',title=source?tr('源邮箱','Source mailbox'):tr('目标邮箱','Target mailbox');
  const probe=source?tr('查询邮箱数据','Inspect mailbox'):tr('验证登录状态','Verify sign-in');
  return `<section class="mf-${id}"><h3>${title}</h3>${progress?`<strong>${esc(address)}</strong>`:`
    <div class="mf-address"><input type="email" name="${id}" aria-label="${title}" value="${esc(address)}" placeholder="${tr('输入邮箱地址','Enter an email address')}" autocomplete="off" required maxlength="254" spellcheck="false" autocapitalize="none">
      <div class="mf-suggest" hidden><div class="option-scroll" id="${id}Matches" role="listbox" aria-label="${tr('匹配的邮箱','Matching addresses')}"></div></div></div>
    <label><span>${source?tr('源邮箱密码或应用密码','Source password or app password'):tr('目标邮箱密码（可选）','Target password (optional)')}</span>
      <input type="password" name="${id}Password" autocomplete="off" maxlength="1024" ${source?'required':`placeholder="${tr('留空使用 WebMail 应用密码','Blank uses WebMail app password')}"`}></label>
    <button type="button" data-probe="${id}">${icon(source?'search':'key')}${probe}</button>
    <small>${source?'':tr('留空将复用 WebMail 应用密码，如缺失会自动创建并加密保存。','Leave blank to reuse the WebMail app password or create and store it encrypted.')}</small>`}</section>
    <section class="mf-${id}-counts mf-counts" id="${id}Counts"><div class="mf-sum"><span>${source?tr('待复制','Remaining'):tr('目标邮件','At destination')}</span><b>—</b></div><div class="mf-result" role="status"></div><div class="mf-items"></div></section>`;
}
function migrationForm(target='',job=null){
  const start=tr('开始迁移','Start transfer');
  modal(tr('邮箱迁移','Migrate mail'),`<form id="migration" autocomplete="off" data-phase="${job?'running':'ready'}">
    <div class="mf-providers">
      <div role="group" aria-label="${tr('源邮箱类型','Source provider')}"><h3>${tr('源邮箱类型','Source provider')}</h3>
        ${['163','poste'].filter(id=>!job||id===job.provider).map(id=>`<button type="button" data-source="${id}" ${job?'disabled':''}>${migrationBrand(id)}</button>`).join('')}</div>
      <div><h3>${tr('目标邮箱类型','Destination')}</h3><div class="mf-bound">${migrationBrand('poste')}</div><small>${esc(state.server)}</small></div>
    </div>
    <div class="mf-main"><input type="hidden" name="provider" value="${job?.provider==='poste'?'poste':'163'}">
      ${migrationSide('source',job?.source||'',!!job)}
      <div class="mf-bridge"><button type="submit" class="mf-arrow" aria-label="${start}" title="${start}" ${job?'disabled':''}>${icon('arrow')}</button><span>${start}</span></div>
      ${migrationSide('target',job?.target||target,!!job)}
      <div class="mf-footer">${job?'<div id="migrationProgress"></div>':`<strong>${tr('目标邮箱必须完全为空，包含垃圾箱、草稿和自定义目录。','The destination must be empty, including Trash, Drafts and custom folders.')}</strong>
        <small>${tr('只读复制 IMAP 可见邮件、附件、日期和常用标记，跳过空目录。迁移期间请暂停向目标邮箱投递邮件。','Copies IMAP-visible mail, attachments, dates and common flags. Skips empty folders. Pause delivery to the destination during transfer.')}</small>`}</div>
    </div></form>`);
  const form=$('#migration'),fields=form.elements,site=pemSite.id;
  migrationPages(form,job);
  if(job){
    form.querySelector('[data-source]').setAttribute('aria-pressed','true');
    migrationProgress(form,job);return;
  }
  migrationFill(form);
  const active=()=>form.isConnected&&dialog.open&&site===pemSite.id;
  function reset(id){
    const area=$('#'+id+'Counts');
    area.querySelector('b').textContent='—';area.querySelector('.mf-result').textContent='';
    area.querySelector('.mf-items').replaceChildren();delete area.dataset.error;
    form.dataset.phase=form.querySelector('[data-error=true]')?'failed':'ready';
    form.querySelector('.mf-bridge span').textContent=form.dataset.mode==='fill'?tr('预览补全','Preview fill'):start;dialog.querySelector('.feedback').textContent='';
  }
  for(const id of migrationSides){
    const email=fields[id],password=fields[id+'Password'];
    email.addEventListener('input',()=>{password.value='';reset(id);});
    password.oninput=()=>reset(id);
    migrationSuggest(form,email,active);
  }
  function provider(mode){
    const external=mode==='163';
    if(fields.provider.value!==mode){fields.source.value='';fields.sourcePassword.value='';reset('source');}
    fields.provider.value=mode;
    form.querySelectorAll('[data-source]').forEach(el=>el.setAttribute('aria-pressed',String(mode===el.dataset.source)));
    fields.source.placeholder=external?'name@163.com':tr('输入邮箱地址','Enter an email address');
    fields.sourcePassword.previousElementSibling.textContent=external?tr('163 客户端授权码','163 authorization code'):tr('源邮箱密码或应用密码','Source password or app password');
    form.querySelector('.mf-source small').textContent=external?tr('请开启 163 IMAP 并生成客户端授权码，收取范围选择全部邮件。','Enable 163 IMAP, create a client authorization code and allow all mail.'):tr('使用已绑定邮局的邮箱凭据，源邮件会保留。','Use credentials from this server. Source mail is kept.');
  }
  form.querySelectorAll('[data-source]').forEach(el=>el.onclick=()=>provider(el.dataset.source));
  provider('163');
  form.querySelectorAll('[data-probe]').forEach(btn=>btn.onclick=async()=>{
    const id=btn.dataset.probe,email=fields[id],password=fields[id+'Password'];
    if(!email.reportValidity()||!password.reportValidity())return;
    reset(id);
    const area=$('#'+id+'Counts'),result=area.querySelector('.mf-result');
    result.textContent=tr('正在登录并读取目录…','Signing in and checking folders…');
    const locked=form.querySelectorAll('button,input');locked.forEach(el=>el.disabled=true);
    try{
      const data=await api(migrationPath,{action:id,provider:fields.provider.value,[id]:email.value.trim(),[password.name]:password.value});
      if(!active())return;
      const source=id==='source',empty=data.items.filter(row=>row.total===0).length;
      const note=!data.complete?tr('部分目录无法读取，请核对权限。','Some folders are unreadable. Check permissions.'):source?
        tr(`${data.items.length} 个目录，跳过 ${empty} 个空目录。`,`${data.items.length} folders, skipping ${empty} empty.`):
        data.total?(form.dataset.mode==='fill'?tr('可预览补全，已有邮件将保留。','Ready to compare. Existing mail will be kept.'):tr('邮箱非空，请使用智能补全。','Not empty. Use smart fill.')):tr('邮箱为空，可以迁入。','Empty and ready.');
      result.textContent=tr('登录成功 · ','Signed in · ')+note;
      area.querySelector('b').textContent=data.complete?data.total:'≥ '+data.total;
      data.items.sort((a,b)=>(b.total??Infinity)-(a.total??Infinity));
      migrationItems(area,data.items.map(row=>[row.name,row.total??tr('无法读取','Unreadable')]));
      if(!data.complete||(!source&&data.total&&form.dataset.mode!=='fill'))area.dataset.error='true';
    }catch(e){if(active()){area.dataset.error='true';result.textContent=errorText(e);}}
    finally{
      locked.forEach(el=>el.disabled=false);
      if(active())form.dataset.phase=form.querySelector('[data-error=true]')?'failed':'ready';
    }
  });
}

function migrationSuggest(form,email,active){
  const menu=email.nextElementSibling,list=menu.firstElementChild;
  let timer,seq=0,index=-1;
  email.setAttribute('role','combobox');email.setAttribute('aria-autocomplete','list');email.setAttribute('aria-controls',list.id);
  function close(){
    clearTimeout(timer);seq++;index=-1;menu.hidden=true;list.replaceChildren();
    email.setAttribute('aria-expanded','false');email.removeAttribute('aria-activedescendant');
  }
  function pick(item){
    email.value=item.textContent;email.dispatchEvent(new Event('input'));close();form.elements[email.name+'Password'].focus();
  }
  close();
  email.oninput=()=>{
    close();const query=email.value.trim().toLowerCase(),request=seq;
    if(!query||(email.name==='source'&&form.elements.provider.value==='163'))return;
    timer=setTimeout(async()=>{
      try{
        const data=await api('boxes?showHidden=1&limit=15&query='+encodeURIComponent(query));
        if(!active()||request!==seq||document.activeElement!==email)return;
        const matches=data.results.filter(b=>b.address.toLowerCase().includes(query)&&!b.disabled&&!b.redirect_only&&(!b.super_admin||b.address===state.admin));
        if(!matches.length)return;
        list.innerHTML=matches.map((b,i)=>`<div role="option" id="${list.id}-${i}" aria-selected="false">${esc(b.address)}</div>`).join('');
        menu.hidden=false;email.setAttribute('aria-expanded','true');
      }catch{if(request===seq)close();}
    },200);
  };
  list.onmousedown=e=>e.preventDefault();
  list.onclick=e=>{const item=e.target.closest('[role=option]');if(item)pick(item);};
  email.onblur=close;
  email.onkeydown=e=>{
    if(menu.hidden||e.isComposing)return;
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();return;}
    if(e.key==='Enter'&&index>=0){e.preventDefault();pick(list.children[index]);return;}
    if(!['ArrowUp','ArrowDown'].includes(e.key))return;
    e.preventDefault();const count=list.children.length;
    index=(index+(e.key==='ArrowDown'?1:index<0?0:-1)+count)%count;
    Array.from(list.children).forEach((node,i)=>node.setAttribute('aria-selected',String(i===index)));
    const item=list.children[index];item.scrollIntoView({block:'nearest'});email.setAttribute('aria-activedescendant',item.id);
  };
}

function migrationItems(area,items){
  const list=area.querySelector('.mf-items');
  if(list.children.length!==items.length){
    list.innerHTML=items.map(()=>'<div><span></span><strong></strong></div>').join('');
  }
  items.forEach(([name,count],i)=>{
    const row=list.children[i];
    if(row.firstChild.textContent!==name)row.firstChild.textContent=name;
    if(row.lastChild.textContent!==String(count))row.lastChild.textContent=count;
  });
}

async function startMigration(form,data){
  const source=data.source.trim().toLowerCase(),target=data.target.trim().toLowerCase(),site=pemSite.id;
  try{
    if(source===target)throw new Error(tr('源邮箱和目标邮箱必须不同。','Choose different mailboxes.'));
    if(data.provider==='163'&&!source.endsWith('@163.com'))throw new Error(tr('请输入 @163.com 邮箱。','Enter an @163.com email.'));
    if(form.dataset.mode==='fill')return await previewFill(form,{...data,source,target});
    const {job:previous}=await api(migrationPath);
    if(previous?.recoverable&&!await ask(tr('开始新迁移将替换上一次任务的恢复记录。请先导出失败清单，确认继续？','Starting a new transfer replaces the previous checkpoint. Export its failure list first. Continue?')))return;
    if(!form.isConnected||!dialog.open||site!==pemSite.id)return;
    form.inert=true;form.dataset.phase='running';
    form.querySelector('.mf-bridge span').textContent=tr('连接中','Connecting');
    const {job}=await api(migrationPath,{...data,source,target,action:'start'});
    if(form.isConnected&&dialog.open&&site===pemSite.id)migrationForm('',job);
  }catch(error){
    form.dataset.phase='failed';form.querySelector('.mf-bridge span').textContent=tr('重试','Retry');throw error;
  }finally{form.inert=false;}
}

async function openMigration(target=''){
  const site=pemSite.id,current=serial;
  const {job}=await api(migrationPath);
  if(current!==serial||site!==pemSite.id)return;
  migrationForm(target,job&&(job.state==='running'||!target)?job:null);
}

function migrationProgress(form,job){
  const area=$('#migrationProgress'),site=pemSite.id;
  const active=()=>form.isConnected&&dialog.open&&site===pemSite.id;
  const phases={verify:tr('核对目标邮箱和检查点','Verifying destination and checkpoint'),target:tr('连接目标邮箱','Connecting to target'),source:tr('连接源邮箱','Connecting to source'),folders:tr('读取文件夹','Listing folders'),check:tr('检查目标邮箱是否为空','Checking that the target is empty'),scan:tr('检查源邮件','Scanning source mail'),copy:tr('正在复制','Copying')};
  const states={done:tr('迁移完成','Completed'),cancelled:tr('已停止','Stopped'),partial:tr('部分迁移失败','Partially completed'),failed:tr('迁移失败','Migration failed')};
  const reasons={nonempty:tr('目标邮箱已有邮件，请选择空邮箱。','Target contains mail. Choose an empty mailbox.'),unchecked:tr('无法确认目标邮箱为空，请检查读取权限。','Unable to verify that the target is empty. Check folder permissions.'),login:tr('登录失败，请核对密码、授权码和 IMAP 权限。','Check passwords, authorization code and IMAP permissions.'),network:tr('连接中断，请检查网络。','Connection interrupted. Check connectivity.'),tls:tr('证书验证失败，请检查 IMAP 主机和证书。','Check IMAP host and certificate.'),quota:tr('目标邮箱空间不足。','Target quota exceeded.'),message:tr('无法完整读取邮件。','Could not read full message.'),append:tr('目标邮箱拒绝写入，请检查邮件大小及配额。','Write rejected. Check message size and quota.'),folder:tr('文件夹读写失败。','Could not process folder.'),imap:tr('IMAP 操作失败，请检查服务和权限。','IMAP operation failed. Check service and permissions.')};
  let timer;
  area.innerHTML=`<div role="status"></div><progress aria-label="${tr('邮件进度','Transfer progress')}"></progress><small></small><div class="error"></div><button type="button" class="danger">${tr('停止迁移','Stop transfer')}</button>`;
  const action=area.querySelector('button'),bar=area.querySelector('progress'),arrow=form.querySelector('.mf-arrow');
  async function refresh(action){
    clearTimeout(timer);if(!active())return;
    try{
      const result=await api(migrationPath,action?{action,id:job.id}:undefined);
      if(!active())return;
      if(!result.job){migrationForm();return;}
      render(result.job);
    }catch(error){if(active()){form.dataset.phase='failed';dialog.querySelector('.feedback').textContent=errorText(error);timer=setTimeout(refresh,3000);}}
  }
  function render(d){
    job=d;dialog.querySelector('.feedback').textContent='';
    const running=d.state==='running',label=running?(d.stopping?tr('正在停止','Stopping'):phases[d.phase]):states[d.state];
    const known=d.phase==='copy'||d.state==='done'||d.state==='partial'||d.copied>0;
    form.dataset.phase=d.failed?'failed':d.state;
    const caption=running?tr('传输中','In progress'):label;
    arrow.title=caption;arrow.setAttribute('aria-label',caption);arrow.nextElementSibling.textContent=caption;
    for(const id of migrationSides){
      const source=id==='source',counts=$('#'+id+'Counts');
      counts.querySelector('b').textContent=known?(source?d.total-d.copied-(d.ignored||0):(d.baseline||0)+d.copied):'—';
      migrationItems(counts,d.items.filter(row=>!source||row.total).map(row=>source?[row.name,row.total-row.copied-(row.ignored||0)]:[row.target,(row.baseline||0)+row.copied]));
    }
    area.querySelector('[role=status]').textContent=label+(running&&d.folder?' · '+d.folder:'');
    if(known){bar.max=d.total||1;bar.value=d.copied+(d.ignored||0)||(!d.total&&d.state==='done'?1:0);}
    area.querySelector('small').textContent=(known?tr(`已复制 ${d.copied} / ${d.total} 封`,`Copied ${d.copied} / ${d.total}`):tr(`已检查 ${d.finished} / ${d.folders} 个目录`,`Scanned ${d.finished} / ${d.folders} folders`))+tr(` · 跳过 ${d.empty} 个空目录 · ${d.failed} 个错误`,` · ${d.empty} empty folders skipped · ${d.failed} errors`)+(running?tr('。关闭窗口后任务继续。','. Continues after closing.'):d.copied&&d.state!=='done'?tr('。已写入的邮件会保留，重新迁移仍需空邮箱。','. Copied messages are kept. A new transfer requires an empty target.'):'');
    if(!running&&known)area.querySelector('small').textContent=tr(`共 ${d.total+d.skipped} 封 · 成功 ${d.copied} · 失败 ${d.failedMessages} · 跳过 ${d.skipped} · 待处理 ${d.pending} · 跳过 ${d.empty} 个空目录`,`Total ${d.total+d.skipped} · Copied ${d.copied} · Failed ${d.failedMessages} · Skipped ${d.skipped} · Pending ${d.pending} · ${d.empty} empty folders skipped`);
    if(d.smart)area.querySelector('small').textContent=tr(`源邮件 ${d.sourceCount} · 已存在 ${d.matched} · 补全 ${d.copied}/${d.total} · 失败 ${d.failedMessages} · 待处理 ${d.pending} · 冲突 ${d.conflicts} · 无法核实 ${d.unreadable}`,`Source ${d.sourceCount} · Existing ${d.matched} · Added ${d.copied}/${d.total} · Failed ${d.failedMessages} · Pending ${d.pending} · Conflicts ${d.conflicts} · Unverifiable ${d.unreadable}`);
    if(d.ignored)area.querySelector('small').textContent+=tr(` · 已忽略 ${d.ignored}`,` · Ignored ${d.ignored}`);
    area.querySelector('.error').innerHTML=d.errors.filter(e=>running||!e.token).map(e=>`<p>${esc(e.folder||phases[d.phase])} ${e.uid?'UID '+esc(e.uid):''} · ${esc(e.detail||reasons[e.code]||e.code)}</p>`).join('');
    if(!running)migrationRecovery(form,d);
    if(running){action.disabled=d.stopping;action.onclick=()=>{action.disabled=true;refresh('cancel');};timer=setTimeout(refresh,650);}
    else{action.disabled=false;action.className='primary';action.textContent=tr('新建迁移','New transfer');action.onclick=()=>migrationForm();}
  }
  render(job);
}
