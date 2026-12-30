'use strict';

(() => {
  const selected=new Set(), max=100, maxScript=60000;
  let panel, dismissPanel, menu, syncSelection, refresh, searchForm, selectionScope, selectionVisible=false, generation=0;
  const canWrite=()=>state?.authenticated && state.readOnly===false;
  const scope=()=>JSON.stringify([pemSite.id,state?.sessionId,state?.site,state?.manager,state?.server,state?.admin,query,
    filters.status,filters.role,filters.sort,[...filters.hosts].sort()]);
  const uncertain=()=>tr('结果未确认，请核查后再操作。','Unconfirmed. Verify before taking further action.');
  const skipped=()=>tr('未提交','Not submitted');
  const errorMessage=error=>typeof error==='string'&&error?error:tr('未收到有效结果。','No valid result received.');

  function add(parent,tag,text='',cls='') {
    const el=document.createElement(tag);
    el.className=cls;
    el.textContent=text;
    parent.append(el);
    return el;
  }
  function control(parent,text,cls='') {
    const el=add(parent,'button',text,cls);
    el.type='button';
    return el;
  }
  function check(parent,text,visible=true) {
    const label=add(parent,'label','','check');
    const input=add(label,'input');
    input.type='checkbox';
    if(visible) add(label,'span',text);
    else input.setAttribute('aria-label',text);
    return input;
  }
  function sessionGuard(win) {
    const session=state, sessionId=session.sessionId, site=pemSite.id, current=serial;
    return ()=>win.open && canWrite() && state===session && state.sessionId===sessionId && pemSite.id===site && serial===current;
  }
  function dialog(title,id,cls,cleanup) {
    const win=panel=add(document.body,'dialog','','batch-panel '+cls);
    win.setAttribute('aria-labelledby',id);
    const top=add(win,'div','','batch-dialog-head');
    add(top,'h2',title).id=id;
    const close=control(top,'×','batch-dialog-close');
    const labelClose=label=>{close.setAttribute('aria-label',label);close.title=label;};
    labelClose(tr('关闭','Close'));
    const body=add(win,'div','','batch-dialog-body');
    const active=sessionGuard(win);
    const dismiss=dismissPanel=()=>{
      if(!win.isConnected)return;
      if(win.open)win.close();
      cleanup?.();
      win.replaceChildren();
      win.remove();
      if(panel===win)panel=dismissPanel=null;
    };
    close.onclick=dismiss;
    win.oncancel=e=>{e.preventDefault();if(!close.disabled)dismiss();};
    win.onclose=dismiss;
    return {win,body,close,labelClose,active,dismiss};
  }
  function targetList(parent,summary,emails,expanded=false) {
    const targets=add(parent,'details','','batch-target-list');
    targets.open=expanded;
    add(targets,'summary',summary);
    add(targets,'div',emails.join('\n'),'batch-targets');
  }
  function matchResults(group,items,valid) {
    const matches=new Map(), seen=new Set();
    if(!Array.isArray(items))return matches;
    for(const item of items) {
      const email=item?.email;
      if(!group.includes(email))continue;
      if(seen.has(email))matches.delete(email);
      else if(valid(item))matches.set(email,item);
      seen.add(email);
    }
    return matches;
  }
  function closeMenu(focus=false) {
    if(!menu || menu.options.hidden)return;
    menu.options.hidden=true;
    menu.trigger.setAttribute('aria-expanded','false');
    if(focus)menu.trigger.focus();
  }
  document.addEventListener('click',e=>{if(menu&&!menu.root.contains(e.target))closeMenu();});
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&menu&&!menu.options.hidden){e.preventDefault();closeMenu(true);}
  });
  async function effects(rows,force,initial=false) {
    const id=++generation, queue=rows.slice(), lang=tr('zh','en');
    for(const row of rows) row.cell.textContent=tr('读取中…','Loading…');
    async function worker() {
      while(id===generation && queue.length) {
        const {email,cell,retryRead,effect}=queue.shift();
        if(!cell.isConnected) return;
        try {
          const result=initial&&effect&&!retryRead?effect:await api(`sieve/effect?email=${encodeURIComponent(email)}&lang=${lang}`,undefined,undefined,force||retryRead);
          if(id!==generation || !cell.isConnected) return;
          const text=result.state==='summary' ? result.text+(result.truncated?'…':'') :
            result.state==='empty' ? tr('无脚本','No script') :
            result.state==='unsupported' ? tr('无法完整解析，请查看原文','Cannot parse fully. View source.') : tr('脚本状态未知','Unknown script status');
          cell.replaceChildren();
          const link=control(cell,text,'link');
          link.dataset.do='viewRule';
          link.title=text+' · '+tr('查看原文','View source');
        } catch {
          if(id!==generation || !cell.isConnected) return;
          cell.replaceChildren();
          const retry=control(cell,tr('读取失败 · 重试','Read failed · Retry'),'link danger');
          retry.onclick=()=>{queue.push({email,cell,retryRead:true});cell.textContent=tr('读取中…','Loading…');worker();};
        }
      }
    }
    await Promise.all([worker(),worker(),worker()]);
  }

  async function openBatch() {
    if(panel?.open || !canWrite() || selectionScope!==scope() || !selected.size) return;
    const emails=[...selected], hosts=[...new Set(emails.map(s=>s.split('@')[1]))];
    const {win,body,close,active,dismiss}=dialog(tr('Sieve 规则','Sieve rules'),'batchTitle','sieve-panel');
    targetList(body,tr(`已选 ${emails.length} 个邮箱 · ${hosts.length} 个域名（含其他页）`,`${emails.length} mailboxes across ${hosts.length} domains (all pages)`),emails);
    const editor=add(body,'div','','batch-editor');
    const modes=add(editor,'fieldset','','batch-rule-modes');
    modes.setAttribute('aria-label',tr('规则来源','Rule source'));
    function mode(text) {
      const label=add(modes,'label');
      const radio=add(label,'input');
      radio.type='radio';radio.name='batchRuleSource';
      add(label,'span',text);
      return radio;
    }
    const templateMode=mode(tr('模板','Templates')), scriptMode=mode(tr('手动脚本','Manual script'));
    templateMode.checked=true;
    const templateEditor=add(editor,'div','','batch-template-editor');
    const message=add(templateEditor,'p',tr('正在查找共有模板…','Loading shared templates…'),'hint');
    message.setAttribute('role','status');
    const list=add(templateEditor,'div','','batch-options');
    const scriptLabel=add(editor,'label','','batch-script-label');
    add(scriptLabel,'span',tr('Sieve 脚本','Sieve script'));
    const script=add(scriptLabel,'textarea');
    script.maxLength=maxScript;
    script.required=true;
    script.spellcheck=false;
    script.rows=5;
    script.dir='ltr';
    const hint=add(scriptLabel,'small',tr('为所选邮箱使用同一份脚本。','Use the same script for all selected mailboxes.'));
    hint.id='batchScriptHint';
    script.setAttribute('aria-describedby',hint.id);
    const preview=control(body,tr('逐个预览','Preview each mailbox'),'primary batch-preview');
    const output=add(body,'section','','batch-output');
    let shared=[], options=[];
    function source() {
      if(scriptMode.checked)return script.value.trim()&&script.value.length<=maxScript?{script:script.value}:null;
      const selection=shared.filter((r,i)=>options[i].checked).map(({id,revision})=>({id,revision}));
      return selection.length?{selection}:null;
    }
    function updatePreview() {
      preview.disabled=editor.inert||!source();
    }
    function invalidate() {
      scriptLabel.hidden=!scriptMode.checked;
      templateEditor.hidden=scriptMode.checked;
      output.replaceChildren();
      updatePreview();
    }
    modes.onchange=list.onchange=script.oninput=invalidate;
    invalidate();
    win.showModal();
    const isFailure=item=>item.ok===false && typeof item.error==='string';
    preview.onclick=async()=>{
      if(!active())return dismiss();
      const rule=source();
      if(preview.disabled||!rule)return;
      output.replaceChildren();
      preview.disabled=editor.inert=true;
      const progress=add(output,'p','','batch-progress');
      progress.setAttribute('role','status');
      const results=add(output,'div','','batch-results');
      const ready=[], tickets=new Map(), labels=new Map();
      for(let i=0;i<emails.length;i+=10) {
        const group=emails.slice(i,i+10);
        progress.textContent=tr(`预览中 ${i}/${emails.length}`,`Previewing ${i}/${emails.length}`);
        let matches=new Map(), error='';
        try {
          const data=await api('sieve/batch',{action:'preview',emails:group,...rule});
          matches=matchResults(group,data?.results,item=>isFailure(item)||
            item.ok===true&&typeof item.script==='string'&&typeof item.ticket==='string'&&!!item.ticket);
        } catch(e) {error=e.message;}
        if(!active())return dismiss();
        for(const email of group) {
          const item=matches.get(email);
          if(!item?.ok) {
            add(results,'p',`${email} · ${tr('预览失败：','Preview failed: ')}${errorMessage(item?.error||error)}`,'danger');
            continue;
          }
          ready.push(email);
          tickets.set(email,item.ticket);
          const details=add(results,'details');
          labels.set(email,add(details,'summary',email));
          add(details,'pre',item.script);
          details.open=ready.length===1;
        }
      }
      editor.inert=false;
      updatePreview();
      const previewFailed=emails.length-ready.length;
      progress.textContent=tr(`可覆盖 ${ready.length} · 预览失败并跳过 ${previewFailed}`,`${ready.length} ready · ${previewFailed} failed preview and skipped`);
      if(!ready.length)return;
      const confirmation=add(output,'div','','batch-confirm');
      const confirm=check(confirmation,tr(`确认用预览脚本完整覆盖以上 ${ready.length} 个预览成功邮箱的现有规则，无法撤销。`,`Replace all existing rules for the ${ready.length} successfully previewed mailboxes. This cannot be undone.`));
      const apply=control(confirmation,tr(`覆盖 ${ready.length} 个邮箱`,`Overwrite ${ready.length} mailboxes`),'danger');
      apply.disabled=true;
      confirm.onchange=()=>{apply.disabled=!confirm.checked;};
      apply.onclick=async()=>{
        if(!active())return dismiss();
        if(!confirm.checked || apply.disabled)return;
        close.disabled=apply.disabled=confirm.disabled=editor.inert=preview.disabled=true;
        results.querySelectorAll('details').forEach(d=>d.open=false);
        let success=0, failed=0, unknown=0, submitted=0;
        while(submitted<ready.length&&!unknown) {
          const group=ready.slice(submitted,submitted+5);
          progress.textContent=tr(`覆盖中 ${submitted}/${ready.length}`,`Applying ${submitted}/${ready.length}`);
          submitted+=group.length;
          let matches=new Map();
          try {
            const data=await api('sieve/batch',{action:'apply',confirm:true,emails:group,...rule,tickets:Object.fromEntries(group.map(email=>[email,tickets.get(email)]))});
            matches=matchResults(group,data?.results,item=>item.ok===true||isFailure(item));
          } catch {}
          if(!active())return dismiss();
          for(const email of group) {
            const label=labels.get(email), item=matches.get(email);
            if(item?.ok) {
              success++;
              selected.delete(email);
              add(label,'strong',' · '+tr('成功','Success'),'batch-success');
            } else if(item&&!item.unknown) {
              failed++;
              add(label,'strong',' · '+tr('失败：','Failed: ')+item.error,'danger');
            } else {
              unknown++;
              selected.delete(email);
              add(label,'strong',` · ${uncertain()}${item?.error?' '+item.error:''}`,'danger');
            }
          }
        }
        for(const email of ready.slice(submitted))add(labels.get(email),'strong',' · '+skipped(),'hint');
        const remaining=ready.length-submitted;
        progress.textContent=tr(`成功 ${success} · 失败 ${failed} · 未确认 ${unknown} · 未提交 ${remaining} · 预览失败 ${previewFailed}`,`${success} succeeded · ${failed} failed · ${unknown} unconfirmed · ${remaining} not submitted · ${previewFailed} failed preview`);
        confirmation.remove();
        close.disabled=false;
        refresh?.();
      };
    };
    try {
      const templates=(await api('domains')).templates||{};
      if(!active())return dismiss();
      shared=(templates[hosts[0]]||[]).filter(r=>hosts.every(h=>templates[h]?.some(t=>t.id===r.id && t.revision===r.revision)));
      options=shared.map((r,i)=>check(list,`${i+1}. ${r.name}`));
      message.textContent=shared.length?
        tr('按模板库顺序合并，可多选。stop; 会跳过后续规则。','Select one or more templates in library order. stop; skips subsequent rules.'):
        tr('所选域名没有共有模板。可切换到手动脚本。','The selected domains have no shared templates. You can switch to a manual script.');
      updatePreview();
    } catch(error) {
      if(!active())return dismiss();
      message.textContent=tr('无法加载模板。仍可使用手动脚本。','Could not load templates. You can still use a manual script.')+' '+errorMessage(error.message);
    }
  }

  async function resetGroup(active,emails,verified=false) {
    const headers={'Content-Type':'application/json','X-PEM':'1','X-PEM-Lang':language,'X-PEM-Timezone':displayZone};
    if(pemSite.id)headers['X-PEM-Site']=pemSite.id;
    if(state.sessionId)headers['X-PEM-Session']=state.sessionId;
    const body=emails.length===1?{action:'reset',email:emails[0]}:{action:'resetBatch',emails};
    const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),60000);
    let response,data;
    try {
      response=await fetch('/api/account',{method:'POST',headers,body:JSON.stringify({...body,confirm:true}),signal:controller.signal,cache:'no-store'});
      data=await response.json();
    } finally {clearTimeout(timer);invalidateReads();}
    if(!active())return {};
    if(!verified&&response.status===403&&data?.reauth===true){
      state.reauthMinutes=data.reauthMinutes??state.reauthMinutes;
      const verified=await reauthenticate().catch(()=>false);
      if(verified&&active())return resetGroup(active,emails,true);
      return {rejected:tr('身份验证已取消或未完成。','Verification cancelled or incomplete.')};
    }
    if(emails.length===1&&data?.email===emails[0])return {items:[data]};
    if(response.ok&&Array.isArray(data?.results))return {items:data.results};
    if(response.status>=400&&response.status<500&&typeof data?.error==='string')return {rejected:errorMessage(data.error)};
    return {};
  }

  window.resetPasswords=targets=>{
    if(panel?.open||!canWrite()||!targets.length)return;
    const emails=[...new Set(targets.map(s=>s.toLowerCase()))], n=emails.length;
    const rows=[];
    const {win,body,close,labelClose,active,dismiss}=dialog(tr('重置邮箱密码','Reset mailbox passwords'),'resetTitle','reset-panel',()=>{
      for(const row of rows){row.password='';row.code.textContent='';}
      rows.length=0;
    });
    add(body,'p',tr('旧密码将立即失效，邮箱登录会话将结束。新密码仅显示一次，请在关闭前妥善保存。','Old passwords will stop working and mailbox sessions will end. Save the new passwords before closing this one-time view.'),'batch-reset-note');
    const prompt=add(body,'section','','batch-editor');
    targetList(prompt,tr(`已选 ${n} 个邮箱（含其他页），管理员将跳过`,`${n} selected across pages; administrators will be skipped`),emails,n===1);
    const confirmation=add(prompt,'div','','batch-confirm');
    const confirm=check(confirmation,tr('确认生成新的随机密码，操作无法撤销。','Generate new random passwords. This cannot be undone.'));
    const apply=control(confirmation,tr(`确认重置 (${n})`,`Confirm reset (${n})`),'danger');
    apply.disabled=true;
    confirm.onchange=()=>apply.disabled=!confirm.checked;
    win.showModal();
    apply.onclick=async()=>{
      if(!active())return dismiss();
      if(!confirm.checked||apply.disabled)return;
      close.disabled=apply.disabled=true;
      prompt.remove();
      const progress=add(body,'p','','batch-progress');progress.setAttribute('role','status');
      const tools=add(body,'div','','row reset-tools');
      const feedback=add(body,'small','','reset-feedback');feedback.setAttribute('role','status');
      const list=add(body,'div','','reset-list');
      let failed=0,unknown=0,remaining=0,done=0,stop=false,all;
      const valid=item=>item.unknown===true?typeof item.error==='string'&&!item.password:
        typeof item.password==='string'&&!!item.password&&!item.error||typeof item.error==='string'&&!item.password;
      function show(row,visible){
        if(!active())return dismiss();
        row.visible=visible;
        row.code.textContent=visible?row.password:'••••••••••••';
        row.toggle.textContent=visible?tr('隐藏','Hide'):tr('显示','Show');
      }
      function updateToggle() {
        if(all)all.textContent=rows.every(r=>r.visible)?tr('全部隐藏','Hide all'):tr('全部显示','Show all');
      }
      async function copy(text,label){
        if(!active())return dismiss();
        try {
          await navigator.clipboard.writeText(text);
          feedback.textContent=label;
        } catch {
          if(!active())return dismiss();
          const previous=document.activeElement;
          const field=add(win,'textarea','','reset-copy-field');
          field.readOnly=true;field.value=text;field.focus({preventScroll:true});field.select();field.setSelectionRange(0,text.length);
          try {
            if(!document.execCommand('copy'))throw new Error();
            feedback.textContent=label;
          }catch{feedback.textContent=tr('复制失败，请显示密码后长按或选中复制。','Copy failed. Show the password, then press and hold or select it to copy.');}
          finally{field.value='';field.remove();previous?.focus({preventScroll:true});}
        }
      }
      function result(email,item,detail) {
        const article=add(list,'article');
        add(article,'strong',email);
        if(!item&&detail!==undefined){
          remaining++;
          add(article,'div',skipped()+(detail?' · '+detail:''),'hint');
        }else if(item?.password){
          selected.delete(email);
          add(article,'div',tr('重置成功','Reset successful'),'batch-success');
          const line=add(article,'div','','row');
          const row={email,password:item.password,code:add(line,'code'),toggle:control(line,'')};
          rows.push(row);show(row,false);
          row.toggle.onclick=()=>{show(row,!row.visible);updateToggle();};
          control(line,tr('复制密码','Copy password')).onclick=()=>copy(row.password,tr('密码已复制：','Password copied: ')+email);
        }else if(!item||item.unknown){
          unknown++;
          selected.delete(email);
          add(article,'div',item?.error||uncertain(),'danger');
        }else{
          failed++;
          add(article,'div',tr('失败：','Failed: ')+errorMessage(item.error),'danger');
        }
        if(item?.warning)add(article,'div',item.warning,'danger');
      }
      while(done<n&&!stop){
        const group=emails.slice(done,done+4);
        progress.textContent=tr(`重置中 ${done}/${n}`,`Resetting ${done}/${n}`);
        let response={};
        try {response=await resetGroup(active,group);} catch {}
        if(!active())return dismiss();
        const {items,rejected}=response;
        const matches=matchResults(group,items,valid);
        const earlyStop=items?.length>0&&items.length<=group.length&&
          items.every((item,i)=>matches.has(group[i])&&matches.get(group[i])===item&&
            (i===items.length-1?item.unknown===true||!!item.warning:!item.unknown&&!item.warning));
        for(const [i,email] of group.entries()) {
          const item=matches.get(email);
          const detail=rejected??(earlyStop&&i>=items.length?'':undefined);
          result(email,item,detail);
          if(!item||item.unknown||item.warning)stop=true;
        }
        done+=group.length;
      }
      for(const email of emails.slice(done))result(email,undefined,'');
      progress.textContent=tr(`成功 ${rows.length} · 失败 ${failed} · 未确认 ${unknown} · 未提交 ${remaining}`,`${rows.length} succeeded · ${failed} failed · ${unknown} unconfirmed · ${remaining} not submitted`);
      if(rows.length>1){
        all=control(tools,tr('全部显示','Show all'));
        all.onclick=()=>{const visible=rows.some(r=>!r.visible);for(const row of rows)show(row,visible);updateToggle();};
        control(tools,tr('复制全部邮箱和密码','Copy all addresses and passwords')).onclick=()=>copy(rows.map(r=>r.email+'\t'+r.password).join('\n'),tr('已复制全部成功项','All successful resets copied'));
      }
      close.disabled=false;
      if(rows.length)labelClose(tr('关闭并清空','Close and clear'));
      syncSelection?.();
    };
  };

  function clearBatch() {
    selected.clear();
    selectionVisible=canWrite();
    closeMenu();
    syncSelection?.();
    dismissPanel?.();
  }
  window.resetBatch=()=>{
    generation++;
    clearBatch();
    menu=syncSelection=refresh=searchForm=selectionScope=null;
  };
  window.addEventListener('pagehide',clearBatch);
  window.initBatch=(items,force=false)=>{
    const tools=document.getElementById('batchTools'), head=document.getElementById('batchAll');
    const mailbox=tools?.closest('.mailbox'), form=mailbox?.querySelector('#search');
    if(!form||!head)return;
    const key=scope();
    if(searchForm!==form||selectionScope!==key||!canWrite()){
      selected.clear();selectionVisible=canWrite();
    }
    searchForm=form;
    selectionScope=key;
    closeMenu();
    menu=syncSelection=refresh=null;
    const focused=document.activeElement;
    const focusTools=tools.contains(focused);
    tools.replaceChildren();
    head.replaceChildren();
    const prior=form.querySelector('.batch-disclosure');
    const focusMenu=prior?.contains(focused);
    prior?.remove();
    const addresses=new Map(items.map(item=>[item.address,item]));
    const rows=Array.from(head.closest('table').querySelectorAll('tr[data-email]'),row=>({
      email:row.dataset.email.toLowerCase(),box:row.querySelector('.batch-check'),
      cell:row.querySelector('.batch-effect'),effect:addresses.get(row.dataset.email)?.effect
    }));
    effects(rows,force,true);
    tools.hidden=!canWrite();
    if(!canWrite()){
      mailbox.classList.remove('batch-mode');
      return;
    }
    tools.setAttribute('role','group');
    tools.setAttribute('aria-label',tr('邮箱选择','Mailbox selection'));
    const toggle=control(tools,tr('选择邮箱','Select mailboxes'),'batch-selection-toggle');
    const bar=add(tools,'div','','batch-selection');
    bar.id='batchSelection';
    toggle.setAttribute('aria-controls',bar.id);
    const title=tr('本页全选','Select page');
    const all=check(head,title,false), pageSelection=check(bar,title);
    const count=add(bar,'strong','','batch-count');
    count.setAttribute('role','status');
    const clear=control(bar,tr('取消选择','Deselect all'),'batch-clear');
    const savedCount=add(tools,'strong','','batch-count batch-saved-count');
    savedCount.setAttribute('role','status');
    const root=add(form,'div','','batch-disclosure');
    const trigger=control(root,tr('操作','Actions'),'primary');
    const options=add(root,'div','','batch-menu');
    options.id='batchMenu';options.hidden=true;
    trigger.setAttribute('aria-controls',options.id);
    trigger.setAttribute('aria-expanded','false');
    menu={root,trigger,options};
    const hide=control(options,tr('隐藏','Hide'));
    const reset=control(options,tr('重置密码','Reset passwords'),'danger');
    const open=control(options,tr('Sieve 规则','Sieve rules'));
    for(const row of rows) {
      row.box.replaceChildren();
      row.input=check(row.box,row.email,false);
      row.input.onchange=()=>set([row.email],row.input.checked);
    }
    function inScope() {
      return canWrite()&&form.isConnected&&selectionScope===key&&key===scope();
    }
    function sync() {
      const visible=canWrite()&&selectionVisible;
      mailbox.classList.toggle('batch-mode',visible);
      toggle.setAttribute('aria-expanded',String(visible));
      bar.hidden=!visible;
      savedCount.hidden=visible||!selected.size;
      let n=0;
      for(const {email,input} of rows) {
        input.checked=selected.has(email);
        if(input.checked)n++;
      }
      all.checked=pageSelection.checked=n>0 && n===rows.length;
      all.indeterminate=pageSelection.indeterminate=n>0 && n<rows.length;
      all.disabled=pageSelection.disabled=!rows.length;
      const text=tr(`已选 ${selected.size} 个（含其他页）`,`${selected.size} selected across pages`);
      if(count.textContent!==text)count.textContent=savedCount.textContent=text;
      clear.disabled=open.disabled=reset.disabled=!selected.size;
      hide.disabled=!visible;
    }
    function set(emails,checked) {
      if(inScope()&&selectionVisible){
        if(checked && new Set([...selected,...emails]).size>max)notify(tr(`最多可选择 ${max} 个邮箱`,`Select up to ${max} mailboxes`),true);
        else for(const email of emails)checked?selected.add(email):selected.delete(email);
      }
      sync();
    }
    all.onchange=pageSelection.onchange=e=>set(rows.map(r=>r.email),e.target.checked);
    toggle.onclick=()=>{if(inScope()){selectionVisible=!selectionVisible;sync();}};
    clear.onclick=()=>{if(inScope()){selected.clear();sync();}};
    trigger.onclick=()=>{
      if(!inScope())return;
      if(!options.hidden)return closeMenu();
      options.hidden=false;
      trigger.setAttribute('aria-expanded','true');
    };
    open.onclick=()=>{closeMenu(true);if(inScope()&&selected.size)openBatch();};
    reset.onclick=()=>{closeMenu(true);if(inScope()&&selected.size)resetPasswords([...selected]);};
    hide.onclick=()=>{
      if(!inScope())return;
      closeMenu();
      selectionVisible=false;
      sync();
      toggle.focus();
    };
    syncSelection=sync;
    refresh=()=>{sync();effects(rows,true);};
    sync();
    if(focusMenu)trigger.focus({preventScroll:true});
    if(focusTools)toggle.focus({preventScroll:true});
  };
})();
