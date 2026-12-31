'use strict';

function migrationButton(detail=false){
  if(state.readOnly||!state.webmailEnabled)return '';
  return button(detail?tr('迁入此邮箱','Import here'):tr('邮箱迁移','Migrate mail'),'migrate','boxes');
}

function migrationForm(target=''){
  const passwordAttrs='required maxlength="1024" autocomplete="off"';
  modal(tr('邮箱迁移','Migrate mail'),`<form id="migration" autocomplete="off">
    <section><h3>${tr('从哪里迁出','Copy from')}</h3>
      <div class="segments"><button type="button" data-source="163" aria-pressed="true">${tr('网易 163','NetEase 163')}</button><button type="button" data-source="poste" aria-pressed="false">${tr('当前邮局','Current server')}</button></div>
      <input type="hidden" name="provider" value="163">
      <div class="fields">${input(tr('源邮箱','Source email'),'source','email','name@163.com','required maxlength="254" autocomplete="off"')}
        ${input('<span id="sourceSecret"></span>','sourcePassword','password','',passwordAttrs)}</div>
      <small id="sourceTip"></small></section>
    <section><h3>${tr('迁入当前邮局','Copy to this server')}</h3>
      <div class="fields">${input(tr('目标邮箱','Target email'),'target','email',tr('搜索或输入邮箱地址','Find or enter an address'),`list="migrationTargets" required maxlength="254" autocomplete="off" value="${esc(target)}"`)}
        ${input(tr('目标邮箱密码或应用密码','Target password or app password'),'targetPassword','password','',passwordAttrs)}</div>
      <datalist id="migrationTargets"></datalist><datalist id="migrationSources"></datalist>
      <small>${esc(state.server)}</small>
      <p class="migration-warning">${tr('目标邮箱必须完全为空。收件箱、草稿、垃圾邮件、已删除和自定义文件夹等均须为 0 封。允许已有空文件夹。','The target must have zero messages across all folders, including Drafts, Junk, Trash and custom folders. Empty folders are allowed.')}</p></section>
    <p class="hint">${tr('仅复制 IMAP 可见的邮件及其所在文件夹，含附件、日期和常用标记。跳过空目录。密码和授权码仅用于本次连接。','Copies IMAP-visible messages, attachments, dates and common flags. Empty folders are skipped. Credentials are used only for this connection.')}</p>
    ${submit(tr('开始迁移','Start migration'))}</form>`);
  const form=$('#migration'),fields=form.elements;
  function provider(mode){
    const external=mode==='163';
    if(fields.provider.value!==mode){fields.source.value='';fields.sourcePassword.value='';}
    fields.provider.value=mode;
    form.querySelectorAll('[data-source]').forEach(el=>el.setAttribute('aria-pressed',String(mode===el.dataset.source)));
    fields.source.placeholder=external?'name@163.com':tr('搜索或输入邮箱地址','Find or enter an address');
    if(external)fields.source.removeAttribute('list');else fields.source.setAttribute('list','migrationSources');
    $('#sourceSecret').textContent=external?tr('163 客户端授权码','163 authorization code'):tr('源邮箱密码或应用密码','Source password or app password');
    $('#sourceTip').textContent=external?tr('请在 163 网页邮箱的设置中开启 IMAP 服务并生成授权码。若可同步时间范围有限，请先选择全部邮件。','Enable IMAP in 163 webmail and generate a client authorization code. Select all mail if a sync range is available.'):tr('使用当前邮局的邮箱登录凭据。','Use credentials for a mailbox on this server.');
  }
  form.querySelectorAll('[data-source]').forEach(el=>el.onclick=()=>provider(el.dataset.source));
  provider('163');
  for(const el of [fields.source,fields.target]){
    let timer;
    el.onfocus=el.oninput=()=>{
      clearTimeout(timer);
      if(!el.list)return;
      const list=el.list, query=el.value.trim();
      timer=setTimeout(async()=>{
        if(!form.isConnected||el.list!==list)return;
        try{
          const data=await api('boxes?showHidden=1&limit=15&query='+encodeURIComponent(query));
          if(!form.isConnected||el.value.trim()!==query||el.list!==list)return;
          list.replaceChildren(...data.results.filter(b=>!b.disabled&&!b.redirect_only&&(!b.super_admin||b.address===state.admin)).map(b=>new Option(b.address,b.address)));
        }catch{list.replaceChildren();}
      },220);
    };
  }
}

async function startMigration(form,data){
  const source=data.source.trim().toLowerCase(),target=data.target.trim().toLowerCase();
  if(source===target)throw new Error(tr('源邮箱和目标邮箱必须不同。','Choose different mailboxes.'));
  if(data.provider==='163'&&!source.endsWith('@163.com'))throw new Error(tr('请输入 @163.com 邮箱。','Enter an @163.com email.'));
  const site=pemSite.id;
  if(!await ask(tr(`将 ${source} 的全部可见邮件复制到 ${target}？目标邮箱必须为空，迁移期间请暂停向它投递邮件。`,`Copy all visible messages from ${source} to ${target}? The target must be empty. Pause delivery to it during migration.`))||!form.isConnected||site!==pemSite.id)return;
  form.elements.sourcePassword.value=form.elements.targetPassword.value='';
  form.inert=true;
  try{
    const {job}=await api('webmail/migration',{...data,source,target,action:'start'});
    if(form.isConnected&&dialog.open&&site===pemSite.id)migrationProgress(job);
  }finally{form.inert=false;}
}

async function openMigration(target=''){
  const site=pemSite.id,current=serial;
  const {job}=await api('webmail/migration');
  if(current!==serial||site!==pemSite.id)return;
  if(job&&(job.state==='running'||!target))migrationProgress(job);
  else migrationForm(target);
}

function migrationProgress(job){
  modal(tr('邮箱迁移','Migrate mail'),'<section id="migrationProgress"></section>');
  const area=$('#migrationProgress'),site=pemSite.id;
  const active=()=>area.isConnected&&dialog.open&&site===pemSite.id;
  const phases={target:tr('连接目标邮箱','Connecting to target'),source:tr('连接源邮箱','Connecting to source'),folders:tr('读取文件夹','Listing folders'),check:tr('检查目标邮箱是否为空','Checking that the target is empty'),scan:tr('检查源邮件','Scanning source mail'),copy:tr('正在复制','Copying')};
  const states={done:tr('迁移完成','Completed'),cancelled:tr('已停止','Stopped'),partial:tr('部分迁移失败','Partially completed'),failed:tr('迁移失败','Migration failed')};
  const reasons={nonempty:tr('目标邮箱中已有邮件，迁移已阻止。请选择完全为空的邮箱。','Mail found in target. Migration blocked. Choose an empty mailbox.'),unchecked:tr('无法确认目标邮箱完全为空，已停止迁移。请检查文件夹读取权限。','Unable to verify that the target is empty. Check folder permissions.'),login:tr('登录失败，请核对邮箱密码、163 授权码和 IMAP 权限。','Check passwords, 163 authorization code and IMAP permissions.'),network:tr('连接中断，请检查服务器网络后重试。','Connection interrupted. Check connectivity and retry.'),tls:tr('证书验证失败，请检查 IMAP 主机和证书。','Check IMAP host and certificate.'),quota:tr('目标邮箱空间不足。','Target quota exceeded.'),message:tr('无法完整读取邮件。','Could not read the full message.'),append:tr('目标邮箱拒绝写入，请检查邮件大小及配额。','Write rejected. Check message size and quota.'),folder:tr('文件夹读写失败。','Could not process folder.'),imap:tr('IMAP 操作失败，请检查服务和权限。','IMAP operation failed. Check service and permissions.')};
  let timer;
  async function refresh(action){
    clearTimeout(timer);
    if(!active())return;
    try{
      const result=await api('webmail/migration',action?{action,id:job.id}:undefined);
      if(!active())return;
      if(!result.job){migrationForm();return;}
      render(result.job);
    }catch(error){if(active()){dialog.querySelector('.feedback').textContent=errorText(error);timer=setTimeout(refresh,5000);}}
  }
  function render(d){
    job=d;
    dialog.querySelector('.feedback').textContent='';
    const running=d.state==='running', label=running?(d.stopping?tr('正在停止','Stopping'):phases[d.phase]):states[d.state];
    area.innerHTML=`<p>${esc(d.source)} → ${esc(d.target)}</p><h3 role="status">${label}${d.folders?` · ${tr('已检查目录','Folders checked')} ${d.finished} / ${d.folders}`:''}</h3>
      ${running&&d.folder?`<small>${esc(d.folder)}</small>`:''}<progress aria-label="${tr('文件夹进度','Folders')}" ${d.folders?`max="${d.folders}" value="${d.finished}"`:''}></progress>
      <dl>${[['total',tr('已发现','Found')],['copied',tr('已复制','Copied')],['empty',tr('跳过空目录','Empty folders skipped')],['failed',tr('错误','Errors')]].map(([key,title])=>`<div><dt>${title}</dt><dd>${d[key]}</dd></div>`).join('')}</dl>
      ${d.errors.map(e=>`<p class="error">${esc(e.folder||phases[d.phase])} ${e.uid?'UID '+esc(e.uid):''} · ${reasons[e.code]}</p>`).join('')}
      ${running?hint(tr('关窗后任务继续运行。可从邮箱管理重新查看。','Runs in the background. Reopen from Mailboxes.')):d.copied&&d.state!=='done'?hint(tr('已写入的邮件会保留。重新迁移仍需使用完全为空的目标邮箱。','Copied messages are kept. A new migration still requires an empty target.')):''}
      <div class="row">${running?`<button type="button" class="danger" ${d.stopping?'disabled':''}>${tr('停止迁移','Stop migration')}</button>`:`<button type="button" class="primary">${tr('新建迁移','New migration')}</button>`}${button(tr('关闭','Close'),'close')}</div>`;
    const action=area.querySelector('button');
    if(running){action.onclick=()=>{action.disabled=true;refresh('cancel');};timer=setTimeout(refresh,1800);}
    else action.onclick=()=>migrationForm();
  }
  render(job);
}
