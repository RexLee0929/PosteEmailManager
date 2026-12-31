'use strict';

(() => {
  const selected=new Map(), max=100, maxScript=60000;
  let panel, dismissPanel, syncSelection, refresh, searchForm, selectionScope, hiding=false, generation=0;
  const canWrite=()=>state?.authenticated && state.readOnly===false;
  const scope=()=>JSON.stringify([pemSite.id,state?.sessionId,state?.site,state?.manager,state?.server,state?.admin,query,
    filters.status,filters.role,filters.sort,filters.showHidden,[...filters.hosts].sort()]);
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
    const top=add(win,'header','','batch-dialog-head');
    const mark=add(top,'span','','batch-dialog-icon');
    mark.innerHTML=icon(cls==='reset-panel'?'key':'rules');
    add(top,'h2',title).id=id;
    const close=control(top,'','batch-dialog-close');
    close.innerHTML=icon('close');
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
  function dialogActions(win,dismiss,confirmText,applyText){
    const footer=add(win,'footer','','batch-dialog-footer');
    const confirm=check(footer,confirmText);
    const actions=add(footer,'div','','batch-footer-actions');
    const cancel=control(actions,tr('取消','Cancel'));
    cancel.onclick=dismiss;
    const apply=control(actions,applyText,'batch-danger');
    return {footer,confirm,cancel,apply};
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
    if(panel?.open || !canWrite() || selectionScope!==scope() || !selected.size)return;
    const emails=[...selected.keys()], hosts=[...new Set(emails.map(email=>email.split('@')[1]))];
    let sourceRequest;
    const {win,body,close,active,dismiss}=dialog(tr('编辑 Sieve 规则','Edit Sieve rules'),'batchTitle','sieve-panel',()=>sourceRequest?.abort());
    const summary=add(body,'div','','batch-sieve-summary');
    add(summary,'strong',tr(`${emails.length} 个邮箱 · ${hosts.length} 个域名`,`${emails.length} mailboxes · ${hosts.length} domains`));
    add(summary,'p',tr('覆盖后，现有规则将被整份替换。','Overwriting replaces the entire existing script.'),'hint');
    const editor=add(body,'section','','batch-editor');
    add(editor,'h3',tr('规则模板','Rule templates'));
    const message=add(editor,'p',tr('正在查找共有模板…','Loading shared templates…'),'hint');
    message.setAttribute('role','status');
    const list=add(editor,'div','','checks batch-options');
    const scriptLabel=add(editor,'label',tr('手写脚本','Manual script'),'batch-script-label');
    scriptLabel.htmlFor='batchScript';
    const script=add(editor,'textarea','','batch-script');
    script.id=scriptLabel.htmlFor;
    script.maxLength=maxScript;
    script.spellcheck=false;
    script.rows=6;
    script.dir='ltr';
    const hint=add(editor,'small','','hint');
    hint.id='batchScriptHint';
    hint.setAttribute('aria-live','polite');
    script.setAttribute('aria-describedby',hint.id);
    const output=add(body,'section','','batch-output');
    const {footer,confirm,cancel,apply}=dialogActions(win,dismiss,tr('确认替换现有规则','Confirm replacing existing rules'),tr('覆盖 Sieve 规则','Overwrite Sieve rules'));
    let shared=[], options=[], draft='', sourceReady=false;
    const choices=()=>shared.filter((r,i)=>options[i].checked).map(({id,revision})=>({id,revision}));
    function source() {
      const selection=choices();
      if(selection.length)return sourceReady?{selection}:null;
      return draft.trim()&&new TextEncoder().encode(draft).length<=maxScript?{script:draft}:null;
    }
    function updateApply(){
      apply.disabled=editor.inert||!confirm.checked||!source();
    }
    async function showSource(){
      sourceRequest?.abort();
      const selection=choices(), templated=selection.length>0;
      sourceReady=false;
      confirm.checked=false;
      scriptLabel.textContent=templated?tr('模板预览（只读）','Template preview (read-only)'):tr('手写脚本','Manual script');
      script.readOnly=templated;
      script.value=templated?'':draft;
      script.scrollTop=0;
      script.placeholder=templated?'':tr('输入要应用到所选邮箱的 Sieve 脚本','Enter the Sieve script to apply to the selected mailboxes');
      hint.textContent=templated?tr('正在合并所选模板…','Combining selected templates…'):
        tr('变量 {{email}}、{{user}} 和 {{domain}} 会在应用时替换。','Variables {{email}}, {{user}}, and {{domain}} are substituted when you apply the script.');
      updateApply();
      if(!templated)return;
      const request=sourceRequest=new AbortController();
      try {
        const {script:code}=await requestApi('sieve/batch',{action:'template',selection,domains:hosts},request.signal);
        if(request.signal.aborted||!active())return;
        if(typeof code!=='string'||!code.trim())throw new Error(errorMessage());
        if(new TextEncoder().encode(code).length>maxScript)throw new Error(tr('合并后的脚本超过 60 KB。','The combined script exceeds 60 KB.'));
        script.value=code;
        sourceReady=true;
        hint.textContent=tr('按模板库顺序合并；变量在应用时才替换。','Combined in library order. Variables are substituted only when you apply the script.');
      }catch(error){
        if(request.signal.aborted||!active())return;
        hint.textContent=tr('无法显示模板源码：','Could not load the template source: ')+errorMessage(error.message);
      }
      updateApply();
    }
    list.onchange=showSource;
    script.oninput=()=>{draft=script.value;confirm.checked=false;updateApply();};
    confirm.onchange=updateApply;
    showSource();
    win.showModal();
    const isFailure=item=>item.ok===false&&typeof item.error==='string';
    apply.onclick=async()=>{
      if(!active())return dismiss();
      const rule=source();
      if(apply.disabled||!confirm.checked||!rule)return;
      close.disabled=cancel.disabled=apply.disabled=confirm.disabled=editor.inert=true;
      editor.hidden=true;
      footer.setAttribute('aria-busy','true');
      const progress=add(output,'p','','batch-progress');
      progress.setAttribute('role','status');
      const results=add(output,'div','','batch-results');
      const ready=[], tickets=new Map(), labels=new Map();
      let preflightFailed=0;
      for(let i=0;i<emails.length;i+=10){
        const group=emails.slice(i,i+10);
        progress.textContent=tr(`正在检查目标邮箱 ${i}/${emails.length}`,`Checking mailboxes ${i}/${emails.length}`);
        let matches=new Map(), error='';
        try {
          const data=await api('sieve/batch',{action:'preview',emails:group,ticketsOnly:true,...rule});
          matches=matchResults(group,data?.results,item=>isFailure(item)||item.ok===true&&typeof item.ticket==='string'&&!!item.ticket);
        }catch(e){error=e.message;}
        if(!active())return dismiss();
        for(const email of group){
          const item=matches.get(email), row=add(results,'div','','batch-result');
          add(row,'span',email);
          if(!item?.ok){
            preflightFailed++;
            add(row,'small',tr('检查失败：','Check failed: ')+errorMessage(item?.error||error),'danger');
            continue;
          }
          ready.push(email);
          tickets.set(email,item.ticket);
          labels.set(email,add(row,'small',tr('等待覆盖','Awaiting overwrite')));
        }
      }
      let success=0, failed=0, unknown=0, submitted=0;
      while(submitted<ready.length&&!unknown){
        const group=ready.slice(submitted,submitted+5);
        progress.textContent=tr(`正在覆盖规则 ${submitted}/${ready.length}`,`Overwriting rules ${submitted}/${ready.length}`);
        submitted+=group.length;
        let matches=new Map();
        try {
          const data=await api('sieve/batch',{action:'apply',confirm:true,emails:group,...rule,tickets:Object.fromEntries(group.map(email=>[email,tickets.get(email)]))});
          matches=matchResults(group,data?.results,item=>item.ok===true||isFailure(item));
        }catch{}
        if(!active())return dismiss();
        for(const email of group){
          const label=labels.get(email), item=matches.get(email);
          if(item?.ok){
            success++;
            selected.delete(email);
            label.textContent=tr('覆盖成功','Overwrite successful');
            label.className='batch-success';
          }else if(item&&!item.unknown){
            failed++;
            label.textContent=tr('失败：','Failed: ')+item.error;
            label.className='danger';
          }else{
            unknown++;
            selected.delete(email);
            label.textContent=uncertain()+(item?.error?' '+item.error:'');
            label.className='danger';
          }
        }
      }
      for(const email of ready.slice(submitted))labels.get(email).textContent=skipped();
      const remaining=ready.length-submitted;
      progress.textContent=tr(`成功 ${success} · 失败 ${failed} · 未确认 ${unknown} · 未提交 ${remaining} · 检查失败 ${preflightFailed}`,`${success} succeeded · ${failed} failed · ${unknown} unconfirmed · ${remaining} not submitted · ${preflightFailed} failed checks`);
      confirm.parentElement.hidden=apply.hidden=true;
      footer.removeAttribute('aria-busy');
      cancel.textContent=tr('关闭','Close');
      close.disabled=cancel.disabled=false;
      cancel.focus({preventScroll:true});
      if(submitted)refresh?.();
    };
    try {
      const templates=(await api('domains')).templates||{};
      if(!active())return dismiss();
      shared=(templates[hosts[0]]||[]).filter(r=>hosts.every(h=>templates[h]?.some(t=>t.id===r.id&&t.revision===r.revision)));
      options=shared.map((r,i)=>{
        const input=check(list,`${i+1}. ${r.name}`);
        if(r.default)add(input.parentElement,'small',tr('默认','Default'),'badge');
        return input;
      });
      message.textContent=shared.length?tr('可多选，按模板库顺序执行。','Select one or more templates. Rules run in library order.'):
        tr('所选域名没有共有模板，可直接编写脚本。','The selected domains have no shared templates. You can write a script here.');
    }catch(error){
      if(!active())return dismiss();
      message.textContent=tr('无法加载模板，仍可手写脚本。','Could not load templates. You can still write a script.')+' '+errorMessage(error.message);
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
    const prompt=add(body,'section','','batch-reset-prompt');
    const impact=add(prompt,'div','','batch-reset-impact');
    add(impact,'strong',tr('生成新的随机密码','Generate new random passwords'));
    add(impact,'p',tr('旧密码将立即失效，邮箱会话将结束。新密码仅显示一次，请在关闭前保存。','Old passwords stop working immediately and mailbox sessions end. Save the new passwords before closing this one-time view.'));
    const targetsHead=add(prompt,'div','','batch-reset-target-head');
    add(targetsHead,'h3',tr(`已选 ${n} 个邮箱`,`${n} selected mailboxes`));
    add(targetsHead,'small',tr('将跳过管理员邮箱','Administrator mailboxes will be skipped'));
    const addresses=add(prompt,'ul','','batch-reset-targets');
    for(const email of emails)add(addresses,'li',email);
    const {footer,confirm,cancel,apply}=dialogActions(win,dismiss,tr('我确认重置密码','I confirm the password reset'),tr('重置密码','Reset passwords'));
    apply.insertAdjacentHTML('afterbegin',icon('key'));
    apply.disabled=true;
    confirm.onchange=()=>apply.disabled=!confirm.checked;
    win.showModal();
    apply.onclick=async()=>{
      if(!active())return dismiss();
      if(!confirm.checked||apply.disabled)return;
      close.disabled=cancel.disabled=apply.disabled=confirm.disabled=true;
      footer.setAttribute('aria-busy','true');
      prompt.remove();
      const progress=add(body,'p','','batch-progress');progress.setAttribute('role','status');
      add(body,'p',tr('新密码只在本窗口显示，请在关闭前保存。','New passwords are shown only here. Save them before closing.'),'hint');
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
      confirm.parentElement.hidden=apply.hidden=true;
      footer.removeAttribute('aria-busy');
      close.disabled=cancel.disabled=false;
      cancel.textContent=rows.length?tr('关闭并清空','Close and clear'):tr('关闭','Close');
      labelClose(tr('关闭窗口','Close window'));
      cancel.focus({preventScroll:true});
      syncSelection?.();
    };
  };

  function clearBatch() {
    selected.clear();
    syncSelection?.();
    dismissPanel?.();
  }
  window.refreshBatchScope=()=>{
    if(selectionScope&&(!searchForm?.isConnected||selectionScope!==scope()||!canWrite()))clearBatch();
  };
  window.resetBatch=()=>{
    generation++;
    clearBatch();
    syncSelection=refresh=searchForm=selectionScope=null;
  };
  window.addEventListener('pagehide',clearBatch);
  window.initBatch=(items,force=false)=>{
    const tools=document.getElementById('batchTools'), head=document.getElementById('batchAll');
    const mailbox=tools?.closest('.mailbox'), form=mailbox?.querySelector('#search');
    if(!form||!head)return;
    const key=scope();
    if(searchForm!==form||selectionScope!==key||!canWrite())clearBatch();
    searchForm=form;
    selectionScope=key;
    syncSelection=refresh=null;
    const focusTools=tools.contains(document.activeElement);
    tools.replaceChildren();
    head.replaceChildren();
    const addresses=new Map(items.map(item=>[item.address,item]));
    const rows=Array.from(head.closest('table').querySelectorAll('tr[data-email]'),row=>({
      email:row.dataset.email.toLowerCase(),box:row.querySelector('.batch-check'),
      cell:row.querySelector('.batch-effect'),effect:addresses.get(row.dataset.email)?.effect,
      hidden:addresses.get(row.dataset.email)?.hidden===true
    }));
    effects(rows,force,true);
    tools.hidden=!canWrite();
    mailbox.classList.toggle('batch-mode',canWrite());
    if(!canWrite())return;
    tools.setAttribute('role','group');
    tools.setAttribute('aria-label',tr('邮箱选择','Mailbox selection'));
    const bar=add(tools,'div','','batch-selection');
    const select=add(bar,'div','','batch-select-controls');
    const all=check(head,tr('全选当前页','Select all on this page'),false);
    const pageSelection=check(select,tr('全选','Select all'));
    const clear=control(select,tr('取消选择','Deselect all'));
    const count=add(bar,'strong','','batch-count');
    count.setAttribute('role','status');
    const actions=add(tools,'div','','batch-actions');
    const hide=control(actions,tr('隐藏','Hide'));
    const reset=control(actions,tr('重置密码','Reset passwords'),'danger');
    const open=control(actions,tr('Sieve 规则','Sieve rules'));
    for(const row of rows) {
      if(selected.has(row.email))selected.set(row.email,row.hidden);
      row.input=check(row.box,row.email,false);
      row.input.onchange=()=>set([row],row.input.checked);
      row.box.closest('tr').onclick=event=>{
        if(!selected.size||hiding||event.defaultPrevented||event.target.closest('button,a,input,label,select,textarea,[role=button],[contenteditable]'))return;
        if(window.getSelection()?.isCollapsed===false)return;
        set([row],!selected.has(row.email));
      };
    }
    function inScope() {
      return canWrite()&&form.isConnected&&tools.contains(actions)&&selectionScope===key&&key===scope();
    }
    function allHidden() {
      return selected.size>0&&[...selected.values()].every(Boolean);
    }
    function sync() {
      mailbox.classList.toggle('batch-selecting',!!selected.size&&!hiding);
      let n=0;
      for(const {email,input} of rows) {
        input.checked=selected.has(email);
        if(input.checked)n++;
        input.disabled=hiding;
      }
      all.checked=pageSelection.checked=n>0 && n===rows.length;
      all.indeterminate=pageSelection.indeterminate=n>0 && n<rows.length;
      all.disabled=pageSelection.disabled=hiding||!rows.length;
      const text=tr(`已选 ${selected.size} 个（含其他页）`,`${selected.size} selected across pages`);
      if(count.textContent!==text)count.textContent=text;
      hide.textContent=allHidden()?tr('取消隐藏','Unhide'):tr('隐藏','Hide');
      clear.disabled=open.disabled=reset.disabled=hide.disabled=hiding||!selected.size;
    }
    function set(items,checked) {
      if(inScope()&&!hiding){
        if(checked && new Set([...selected.keys(),...items.map(row=>row.email)]).size>max)notify(tr(`最多可选择 ${max} 个邮箱`,`Select up to ${max} mailboxes`),true);
        else for(const {email,hidden} of items)checked?selected.set(email,hidden):selected.delete(email);
      }
      sync();
    }
    all.onchange=pageSelection.onchange=e=>set(rows,e.target.checked);
    clear.onclick=()=>{if(inScope()){selected.clear();sync();}};
    open.onclick=()=>{if(inScope()&&selected.size)openBatch();};
    reset.onclick=()=>{if(inScope()&&selected.size)resetPasswords([...selected.keys()]);};
    hide.onclick=async()=>{
      if(!inScope()||!selected.size||hiding)return;
      const emails=[...selected.keys()], hidden=!allHidden(), current=serial;
      hiding=true;
      sync();
      try {
        await api('boxes/hidden',{emails,hidden});
        if(current!==serial||!canWrite()||key!==scope())return;
        for(const email of emails)selected.delete(email);
        syncSelection?.();
        await mailboxes($('#view'),current);
        if(current===serial&&key===scope())notify(hidden?tr('所选邮箱已隐藏','Selected mailboxes hidden'):tr('所选邮箱已取消隐藏','Selected mailboxes unhidden'));
      }catch(error){if(current===serial&&key===scope())failure(error);}
      finally{hiding=false;syncSelection?.();}
    };
    syncSelection=sync;
    refresh=()=>{sync();effects(rows,true);};
    sync();
    if(focusTools)pageSelection.focus({preventScroll:true});
  };
})();
