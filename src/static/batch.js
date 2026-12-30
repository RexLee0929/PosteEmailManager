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
    if(panel?.open || !canWrite() || selectionScope!==scope() || !selected.size) return;
    const emails=[...selected.keys()], hosts=[...new Set(emails.map(s=>s.split('@')[1]))];
    const {win,body,close,active,dismiss}=dialog(tr('Sieve 规则','Sieve rules'),'batchTitle','sieve-panel');
    add(body,'p',tr(`已选 ${emails.length} 个邮箱 · ${hosts.length} 个域名`,`${emails.length} mailboxes across ${hosts.length} domains`),'batch-target-count');
    const editor=add(body,'section','','batch-editor');
    add(editor,'h3',tr('模板','Templates'));
    const message=add(editor,'p',tr('正在查找共有模板…','Loading shared templates…'),'hint');
    message.setAttribute('role','status');
    const list=add(editor,'div','','checks batch-options');
    const scriptHead=add(editor,'div','','between batch-script-head');
    const scriptLabel=add(scriptHead,'label',tr('Sieve 脚本','Sieve script'));
    scriptLabel.htmlFor='batchScript';
    const targetLabel=add(scriptHead,'label','','batch-preview-target');
    const label=tr('预览邮箱','Preview mailbox');
    const target=add(targetLabel,'select');
    target.setAttribute('aria-label',label);
    const script=add(editor,'textarea','','batch-script');
    script.id=scriptLabel.htmlFor;
    script.maxLength=maxScript;
    script.spellcheck=false;
    script.rows=7;
    script.dir='ltr';
    const hint=add(editor,'small','','hint');
    hint.id='batchScriptHint';
    hint.setAttribute('aria-live','polite');
    script.setAttribute('aria-describedby',hint.id);
    const preview=control(body,tr('逐个预览','Preview each mailbox'),'primary batch-preview');
    const output=add(body,'section','','batch-output');
    let shared=[], options=[], draft='', renderSequence=0;
    const rendered=new Map();
    function source() {
      const selection=shared.filter((r,i)=>options[i].checked).map(({id,revision})=>({id,revision}));
      return selection.length?{selection}:draft.trim()&&draft.length<=maxScript?{script:draft}:null;
    }
    function updatePreview() {
      preview.disabled=editor.inert||!source();
    }
    function setTargets(selection, value='') {
      targetLabel.hidden=!selection&&!rendered.size;
      target.replaceChildren(...(selection?[]:[new Option(tr('手写脚本','Manual script'),'')]),
        ...(selection?emails:[...rendered.keys()]).map(email=>new Option(email,email)));
      if([...target.options].some(option=>option.value===value))target.value=value;
    }
    async function renderBox() {
      const id=++renderSequence, rule=source(), email=target.value;
      script.readOnly=!!email;
      scriptLabel.textContent=email?tr('脚本预览','Script preview'):tr('手写脚本','Manual script');
      script.value=email?rendered.get(email)??'':draft;
      script.scrollTop=0;
      script.placeholder=email?'':tr('直接输入脚本，或选择上方模板','Write a script or choose a template above');
      hint.textContent=email?tr('只读 · 显示为此邮箱渲染的脚本。','Read-only · Script rendered for this mailbox.'):
        tr('未选择模板，可以手写脚本。','No template selected. You can write a script here.');
      if(!email||rendered.has(email)||!rule?.selection)return;
      hint.textContent=tr('正在渲染脚本…','Rendering script…');
      try {
        const data=await api('sieve/preview',{email,...rule});
        if(id!==renderSequence||!active())return;
        script.value=data.script;
        hint.textContent=tr('只读 · 显示为此邮箱渲染的脚本。','Read-only · Script rendered for this mailbox.');
      } catch(error) {
        if(id!==renderSequence||!active())return;
        hint.textContent=tr('预览失败：','Preview failed: ')+errorMessage(error.message);
      }
    }
    function invalidate() {
      rendered.clear();
      const selectedTarget=target.value;
      setTargets(!!source()?.selection,selectedTarget);
      output.replaceChildren();
      renderBox();
      updatePreview();
    }
    list.onchange=invalidate;
    target.onchange=renderBox;
    script.oninput=()=>{
      draft=script.value;
      if(rendered.size){rendered.clear();setTargets(false);}
      output.replaceChildren();
      updatePreview();
    };
    invalidate();
    win.showModal();
    const isFailure=item=>item.ok===false && typeof item.error==='string';
    preview.onclick=async()=>{
      if(!active())return dismiss();
      const rule=source();
      if(preview.disabled||!rule)return;
      const selectedTarget=target.value;
      renderSequence++;
      rendered.clear();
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
          rendered.set(email,item.script);
          const row=add(results,'div','','batch-result');
          labels.set(email,row);
          const view=control(row,email,'link');
          view.disabled=true;
          view.onclick=()=>{
            target.value=email;
            labelChoice(target);
            renderBox();
            script.focus({preventScroll:true});
            script.scrollIntoView({block:'nearest'});
          };
        }
      }
      setTargets(!!rule.selection,selectedTarget);
      renderBox();
      editor.inert=false;
      results.querySelectorAll('button').forEach(button=>button.disabled=false);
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
        results.querySelectorAll('button').forEach(button=>button.disabled=true);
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
      options=shared.map((r,i)=>{
        const input=check(list,`${i+1}. ${r.name}`);
        if(r.default)add(input.parentElement,'small',tr('默认','Default'),'badge');
        return input;
      });
      message.textContent=shared.length?
        tr('按模板库顺序执行，可多选。stop; 会跳过后续规则。','Templates run in library order. Select one or more. stop; skips subsequent rules.'):
        tr('所选域名没有共有模板，可直接编写脚本。','The selected domains have no shared templates. You can write a script here.');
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
    const prompt=add(body,'section','','batch-reset-prompt');
    add(prompt,'h3',tr(`已选 ${n} 个邮箱`,`${n} selected mailboxes`));
    add(prompt,'p',tr('管理员邮箱将跳过。','Administrator mailboxes will be skipped.'),'hint');
    const addresses=add(prompt,'ul','','batch-reset-targets');
    for(const email of emails)add(addresses,'li',email);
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
    }
    function inScope() {
      return canWrite()&&form.isConnected&&tools.contains(actions)&&selectionScope===key&&key===scope();
    }
    function allHidden() {
      return selected.size>0&&[...selected.values()].every(Boolean);
    }
    function sync() {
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
