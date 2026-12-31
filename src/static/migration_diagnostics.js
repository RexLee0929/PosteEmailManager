function migrationPages(form,job){
  const site=pemSite.id;
  form.insertAdjacentHTML('beforebegin',`<div class="md-pages" role="group" aria-label="${tr('迁移工具','Migration tools')}">
    <button type="button" aria-controls="migration" aria-pressed="true">${tr('邮箱迁移','Migrate mail')}</button>
    <button type="button" aria-controls="migrationDiagnostics" aria-pressed="false">${tr('邮件诊断','Message diagnostics')}</button></div>`);
  form.insertAdjacentHTML('afterend',`<section id="migrationDiagnostics" hidden>
    <div class="md-fields">
      <div class="mf-providers"><div role="group" aria-label="${tr('源邮箱类型','Source provider')}">
        <h3>${tr('源邮箱类型','Source provider')}</h3><input type="hidden" name="provider">
        ${['163','poste'].map(id=>`<button type="button" data-provider="${id}">${migrationBrand(id)}</button>`).join('')}
      </div></div>
      <label>${tr('源邮箱','Source mailbox')}<input name="source" type="email" autocomplete="off" maxlength="254" required></label>
      <label><span></span><input name="sourcePassword" type="password" autocomplete="off" maxlength="1024" required></label>
    </div><div class="md-fields">
      <label>${tr('源邮箱目录','Source folder')}<select name="folder"><option>INBOX</option></select></label>
      <button type="button" data-action="source">${tr('加载目录','Load folders')}</button>
      <label>${tr('邮件 UID（最多 20 个）','Message UIDs (up to 20)')}<input name="uids" autocomplete="off" maxlength="512" placeholder="123, 456, 789"></label>
    </div><div class="md-actions">
      <button type="button" data-action="lookup">${tr('查询邮件头','Look up headers')}</button>
      <button type="button" class="primary" data-action="diagnose">${tr('完整诊断','Full diagnostics')}</button>
      <button type="button" hidden>${tr('取消','Cancel')}</button><span role="status"></span>
    </div><div class="md-results"></div></section>`);
  const tabs=form.previousElementSibling.children,panel=form.nextElementSibling;
  const [provider,source,password,folder,uids]=panel.querySelectorAll('input,select');
  const actions=panel.querySelectorAll('[data-action]'),cancel=panel.querySelector('button[hidden]');
  const status=panel.querySelector('[role=status]'),results=panel.lastElementChild;
  let controller;
  function busy(value){
    actions.forEach(button=>button.disabled=value);cancel.hidden=!value;
  }
  function stop(){
    controller?.abort();controller=null;busy(false);
    status.textContent=tr('已取消','Cancelled');
  }
  function clear(){
    stop();results.replaceChildren();status.textContent='';
  }
  function reset(){
    clear();password.value='';uids.value='';folder.replaceChildren(new Option('INBOX','INBOX'));
    password.previousElementSibling.textContent=provider.value==='163'?tr('163 客户端授权码','163 authorization code'):tr('源邮箱密码或应用密码','Source password or app password');
  }
  const providers=panel.querySelectorAll('[data-provider]');
  function selectProvider(id){
    provider.value=id;
    providers.forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.provider===id)));
    source.value='';reset();
  }
  const scroll=panel.closest('.dialog-scroll'),positions=[0,0];
  let synced=-1,revision=0;
  form.addEventListener('input',e=>{if(['source','sourcePassword'].includes(e.target.name))revision++;});
  form.addEventListener('click',e=>{
    const button=e.target.closest('[data-source]');
    if(button&&button.dataset.source!==form.elements.provider.value)revision++;
  },true);
  function show(diagnostics){
    if(diagnostics===form.hidden)return;
    positions[Number(form.hidden)]=scroll?.scrollTop||0;
    form.hidden=diagnostics;panel.hidden=!diagnostics;
    tabs[0].setAttribute('aria-pressed',String(!diagnostics));tabs[1].setAttribute('aria-pressed',String(diagnostics));
    if(diagnostics&&synced!==revision){
      selectProvider(form.elements.provider.value);
      source.value=job?.source||form.elements.source?.value||'';
      password.value=form.elements.sourcePassword?.value||'';
      synced=revision;positions[1]=0;
    }
    scroll?.scrollTo(0,positions[Number(diagnostics)]);
  }
  tabs[0].onclick=()=>show(false);tabs[1].onclick=()=>show(true);
  const observer=new MutationObserver(()=>{
    if(!dialog.open||!panel.isConnected){observer.disconnect();reset();source.value='';}
  });
  observer.observe(dialog,{attributes:true,attributeFilter:['open'],childList:true,subtree:true});
  providers.forEach(button=>button.onclick=()=>{
    if(button.dataset.provider!==provider.value)selectProvider(button.dataset.provider);
  });
  source.oninput=reset;
  password.oninput=()=>{clear();folder.replaceChildren(new Option('INBOX','INBOX'));};
  folder.onchange=uids.oninput=clear;cancel.onclick=stop;

  function render(m,error=''){
    const card=document.createElement('details');card.open=!results.childElementCount;
    const rows=[[tr('目录','Folder'),folder.value],['UID',m.uid]];
    if(error||m.unavailable)rows.push([tr('错误','Error'),error||tr('未找到或邮件头不可读。','Not found or headers unavailable.')]);
    else{
      rows.push([tr('主题','Subject'),m.subject],[tr('发件人','From'),m.sender],[tr('收件人','To'),m.recipient],[tr('日期','Date'),m.date],[tr('大小（字节）','Size (bytes)'),m.size],['Message-ID',m.messageId]);
      if(m.actualSize!=null)rows.push([tr('实际字节数','Actual bytes'),m.actualSize]);
      if(typeof m.compatible==='boolean')rows.push([tr('兼容性','Compatibility'),m.compatible?tr('兼容','Compatible'):tr('不兼容','Incompatible')]);
      if(m.reason)rows.push([tr('原因','Reason'),m.reason]);
      for(const check of m.checks||[]){
        const verdict=check.ok?tr('通过','Passed'):tr('失败','Failed');
        const detail=check.detail===verdict?'':check.detail;
        rows.push([check.name,[verdict,detail,check.size&&!detail?`${check.size} B`:''].filter(Boolean).join(' · ')]);
      }
      for(const file of m.attachments||[])rows.push([tr('附件','Attachment'),`${file.name} · ${file.size} B`]);
      if(m.text)rows.push([tr('正文预览','Text preview'),m.text.slice(0,4000)]);
    }
    card.classList.toggle('md-error',!!(error||m.unavailable||m.compatible===false));
    const copy=tr('复制结果','Copy result');
    card.innerHTML=`<summary>UID ${esc(m.uid)} · ${esc(m.subject||error||(m.unavailable?tr('不可用','Unavailable'):tr('无主题','No subject')))}</summary>
      <dl>${rows.map(([key,value])=>`<dt>${esc(key)}</dt><dd>${esc(String(value??'—'))}</dd>`).join('')}</dl><button type="button">${copy}</button>`;
    const button=card.querySelector('button');
    button.onclick=async()=>{
      try{await navigator.clipboard.writeText(rows.map(([key,value])=>`${key}: ${value??'—'}`).join('\n'));button.textContent=tr('已复制','Copied');}
      catch{button.textContent=tr('复制失败，请手动复制','Copy failed; copy manually');}
    };
    results.append(card);
  }
  async function run(action){
    clear();
    if(!source.reportValidity()||!password.reportValidity())return;
    const ids=[...new Set(uids.value.split(/[\s,，;；]+/).filter(Boolean))];
    if(action!=='source'&&(!ids.length||ids.length>20||ids.some(id=>!/^[1-9]\d{0,9}$/.test(id)||Number(id)>4294967295))){
      status.textContent=tr('请输入 1 至 20 个有效 UID，以逗号或空格分隔。','Enter 1–20 valid UIDs separated by commas or spaces.');uids.focus();return;
    }
    controller=new AbortController();const {signal}=controller;
    const active=()=>!signal.aborted&&panel.isConnected&&dialog.open&&site===pemSite.id;
    const request=extra=>api(migrationPath,{action,source:source.value.trim(),provider:provider.value,sourcePassword:password.value,...extra},signal);
    busy(true);status.textContent=tr('正在读取…','Loading…');
    try{
      if(action==='source'){
        const {items}=await request({});if(!active())return;
        const previous=folder.value;
        folder.replaceChildren(new Option('INBOX','INBOX'));
        for(const item of items){
          const label=`${item.name} (${item.total})`;
          if(item.name==='INBOX')folder.options[0].textContent=label;
          else folder.add(new Option(label,item.name));
        }
        if(items.some(item=>item.name===previous))folder.value=previous;
        status.textContent=tr('目录已加载','Folders loaded');return;
      }
      const batches=action==='lookup'?[ids]:Array.from({length:Math.ceil(ids.length/5)},(_,i)=>ids.slice(i*5,i*5+5));
      for(const batch of batches){
        if(!active())return;
        status.textContent=`${tr('正在读取','Reading')} ${results.childElementCount+1}/${ids.length} · UID ${batch.join(', ')}`;
        try{
          const {messages}=await request({folder:folder.value,uids:batch.join(',')});if(!active())return;
          for(const uid of batch)render(messages.find(m=>String(m.uid)===uid)||{uid,unavailable:true});
        }catch(error){if(!active())return;for(const uid of batch)render({uid},errorText(error));}
      }
      status.textContent=`${tr('已处理','Processed')} ${results.childElementCount}/${ids.length}`;
    }catch(error){if(active())status.textContent=errorText(error);}
    finally{if(controller?.signal===signal){controller=null;busy(false);}}
  }
  actions.forEach(button=>button.onclick=()=>run(button.dataset.action));
}
