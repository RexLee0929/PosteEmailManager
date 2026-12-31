'use strict';

function migrationRecovery(form,d){
  const footer=form.querySelector('.mf-footer'),errors=d.errors||[],messages=errors.filter(e=>e.token);
  footer.querySelector('.mf-recovery')?.remove();
  const decisions=d.decisions||[],sizes=messages.filter(e=>e.code==='size');
  if(!errors.length&&!d.recoverable&&!decisions.length)return;
  const decisionNames={compat:tr('兼容迁移','Compatible copy'),retain:tr('手动保留 · 可能不完整','Manual copy · possibly incomplete'),ignore:tr('已忽略','Ignored')};
  const delta=row=>row.actualSize!=null&&row.size!=null?` · ${row.actualSize} / ${row.size} B (${row.actualSize>row.size?'+':''}${row.actualSize-row.size} B)`:'';
  const site=pemSite.id,session=state,root=document.createElement('div');
  const active=()=>root.isConnected&&dialog.open&&site===pemSite.id&&state===session;
  const controls=(action,label)=>`<button type="button" data-recovery="${action}">${label}</button>`;
  const sourceLabel=d.provider==='163'?tr('163 客户端授权码','163 authorization code'):tr('源邮箱密码或应用密码','Source password or app password');
  const fields={folder:tr('目录','Folder'),uid:'UID',code:tr('错误码','Error code'),detail:tr('原因','Reason'),subject:tr('主题','Subject'),sender:tr('发件人','From'),recipient:tr('收件人','To'),date:tr('日期','Date'),size:tr('大小（字节）','Size (bytes)'),messageId:'Message-ID',actualSize:tr('实际字节数','Actual bytes')};
  function diagnostics(row){
    return Object.entries(fields).filter(([key])=>key!=='actualSize'||row[key]!=null).map(([key,label])=>`<dt>${label}</dt><dd>${esc(row[key]??'—')||'—'}</dd>`).join('');
  }
  function title(row){return `${esc(row.subject||tr('主题未知','Unknown subject'))} · ${esc(row.folder)} · UID ${esc(row.uid??'—')}`;}
  root.className='mf-recovery';
  root.innerHTML=`<h3>${tr('迁移诊断与恢复','Diagnostics and recovery')}</h3>
    ${messages.length||d.recoverable?`<div class="mfr-auth"><label>${sourceLabel}<input type="password" aria-required="true" autocomplete="off" maxlength="1024"></label>
    <label>${tr('目标邮箱密码（可选）','Target password (optional)')}<input type="password" autocomplete="off" maxlength="1024" placeholder="${tr('留空复用 WebMail 应用密码','Blank uses WebMail app password')}"></label></div>`:''}
    <div class="mfr-actions">${messages.length?controls('retryAll',tr('重试所有失败邮件','Retry all failed messages')):''}${sizes.length?controls('compatAll',tr('批量兼容重试','Retry compatible messages')):''}${d.recoverable?controls('resume',tr('恢复全部未完成邮件','Resume all unfinished mail')):''}${controls('export',tr('导出完整清单 (JSON)','Export full list (JSON)'))}</div>
    <div role="status"></div>
    ${decisions.length?`<div class="mfr-preview"><div tabindex="0">${decisions.map(e=>esc(`${e.folder} · UID ${e.uid} · ${decisionNames[e.action]}`)).join('\n')}</div></div>`:''}
    ${messages.map(row=>`<details><summary><b>${title(row)}</b><span>${esc((row.detail||row.code)+delta(row))}${row.reviewFailed?tr(' · 复核未通过，请完整诊断',' · Recheck failed; run diagnostics'):''}</span></summary>
      <dl></dl><div class="mfr-actions">${controls('review',tr('完整诊断','Full diagnostics'))}${controls('retry',tr('重试此邮件','Retry message'))}${row.code==='size'?controls('compat',tr('兼容迁移','Compatible copy')):''}${row.code!=='uncertain'?controls('ignore',tr('忽略','Ignore')):''}${controls('preview',tr('查看邮件','View message'))}${controls('header',tr('重新读取邮件头','Reload headers'))}${controls('eml',tr('下载 EML','Download EML'))}${controls('copy',tr('复制诊断','Copy diagnostics'))}</div>
      <div role="status"></div><div class="mfr-preview" hidden></div></details>`).join('')}`;
  footer.append(root);
  const [source,target]=root.querySelectorAll('input'),rows=new WeakMap();
  root.querySelectorAll('details').forEach((item,i)=>{
    rows.set(item,messages[i]);
    item.ontoggle=()=>{if(item.open)item.querySelector('dl').innerHTML=diagnostics(messages[i]);};
  });
  root.onkeydown=e=>{if(e.key==='Enter'&&e.target.matches('input'))e.preventDefault();};
  function download(blob,name){
    const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=name;
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }
  const json=value=>JSON.stringify(value,(key,v)=>key==='token'?undefined:v,2);
  async function eml(body){
    const headers={'Content-Type':'application/json','X-PEM':'1','X-PEM-Lang':language,'X-PEM-Timezone':displayZone};
    if(site)headers['X-PEM-Site']=site;
    if(session.sessionId)headers['X-PEM-Session']=session.sessionId;
    for(let attempt=0;attempt<2&&active();attempt++){
      const r=await fetch('/api/'+migrationPath,{method:'POST',headers,body:JSON.stringify(body)});
      if(r.ok)return r.blob();
      const data=await r.json().catch(()=>({}));
      if(!attempt&&r.status===403&&data.reauth&&active()&&await reauthenticate())continue;
      throw new Error(data.error||tr('下载失败','Download failed'));
    }
  }
  root.onclick=async event=>{
    const button=event.target.closest('[data-recovery]');
    if(!button||!active()||root.dataset.busy)return;
    const action=button.dataset.recovery,item=button.closest('details'),row=rows.get(item),status=(item||root).querySelector('[role=status]');
    status.textContent='';status.className='';
    if(action==='export'){
      const {id,source,target,state,copied,failedMessages,pending,skipped,empty,items}=d;
      download(new Blob([json({id,source,target,state,copied,failedMessages,pending,skipped,empty,items,ignored:d.ignored||0,decisions,errors})],{type:'application/json'}),'migration-'+id+'.json');return;
    }
    if(action==='copy'){
      try{await navigator.clipboard.writeText(json(row));status.textContent=tr('诊断已复制','Diagnostics copied');}
      catch{status.textContent=tr('复制失败，请手动复制诊断信息。','Copy failed. Select the diagnostics manually.');}return;
    }
    if(action!=='ignore'&&!source.value){
      const note=root.querySelector('[role=status]');note.className='error';note.textContent=tr('请填写','Enter ')+sourceLabel;source.focus();return;
    }
    root.querySelector('[role=status]').textContent='';
    const body={action,id:d.id,token:row?.token||''};
    if(action!=='ignore')body.sourcePassword=source.value;
    if(['retry','retryAll','resume','compat','compatAll','retain'].includes(action))body.targetPassword=target.value;
    if(action==='retain')body.digest=button.dataset.digest;
    const count=action==='compatAll'?sizes.length:1;
    const confirmation=action==='ignore'?tr(`忽略 UID ${row.uid}？本任务将跳过该邮件，源邮件保留。`,`Skip UID ${row.uid} for this task? The original stays in place.`):
      action==='retain'?tr(`UID ${row.uid} 仅保留当前可读内容${delta(row)}。可能缺失正文或附件。将向 ${d.target} 写入带星标及可能不完整标头的副本，确认保留？`,`Keep only the readable content of UID ${row.uid}${delta(row)}? Body or attachments may be missing. Write a flagged, possibly incomplete copy to ${d.target}?`):
      ['compat','compatAll'].includes(action)?tr(`复核 ${count} 封大小异常邮件，向 ${d.target} 写入通过交叉校验的邮件？大小有偏差时要求实际至少 1024 字节、偏差最多 4 字节。仍可能缺少末尾字节，未通过的邮件将留在失败清单。`,`Recheck ${count} size failures and copy verified messages to ${d.target}? Differences require at least 1024 bytes and at most 4 bytes deviation. Trailing bytes may be missing. Others stay on the failure list.`):'';
    const locked=root.querySelectorAll('button,input');root.dataset.busy='1';locked.forEach(el=>el.disabled=true);
    status.textContent=tr('处理中…','Working…');
    try{
      if(confirmation){
        if(!await ask(confirmation)||!active()){status.textContent='';return;}
        body.confirm=action;
      }
      if(action==='eml'){
        const blob=await eml(body);if(active())download(blob,`message-${row.uid||d.id}.eml`);
      }else{
        const {job,message}=await api(migrationPath,body);if(!active())return;
        if(job){migrationForm('',job);return;}
        for(const key of ['subject','sender','recipient','date','size','messageId','actualSize'])if(message[key]!=null)row[key]=message[key];
        item.querySelector('summary b').innerHTML=title(row);item.querySelector('dl').innerHTML=diagnostics(row);
        if(action==='preview'||action==='review'){
          const box=item.querySelector('.mfr-preview');box.hidden=false;
          item.querySelector('summary span').textContent=(row.detail||row.code)+delta(row);
          const report=action==='review'?[message.reason,...message.checks.map(c=>`${c.name} · ${c.detail} · ${c.size} B`),''].join('\n')+'\n':'';
          box.innerHTML=`<div tabindex="0">${esc(report)}${esc(message.text||tr('无纯文本正文','No plain text body'))}</div>`;
          if(action==='review'){
            row.review={checks:message.checks,compatible:message.compatible,reason:message.reason};
            if(row.code==='size'&&message.manual){
              box.insertAdjacentHTML('beforeend',`<div class="mfr-actions">${controls('retain',tr('手动保留可读内容（可能不完整）','Keep readable content (possibly incomplete)'))}</div>`);
              box.querySelector('button').dataset.digest=message.digest;
            }
          }
          for(const file of message.attachments||[]){
            const line=document.createElement('p');line.textContent=tr('附件：','Attachment: ')+file.name+' · '+file.size+' B';box.firstChild.append(line);
          }
        }
      }
      status.textContent=tr('操作完成','Done');
    }catch(error){status.className='error';status.textContent=errorText(error);}
    finally{delete root.dataset.busy;locked.forEach(el=>el.disabled=false);}
  };
}
