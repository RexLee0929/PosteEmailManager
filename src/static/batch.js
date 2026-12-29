'use strict';

(() => {
  const selected=new Set(), max=100;
  let panel, refresh, generation=0;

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
    if(panel?.open || !selected.size) return;
    const emails=[...selected], hosts=[...new Set(emails.map(s=>s.split('@')[1]))];
    const win=panel=add(document.body,'dialog','','batch-panel');
    win.setAttribute('aria-labelledby','batchTitle');
    const top=add(win,'div','','between');
    add(top,'h2',tr('批量应用 Sieve 模板','Apply Sieve templates')).id='batchTitle';
    const close=control(top,tr('关闭','Close'));
    close.onclick=()=>win.close();
    win.oncancel=e=>{if(close.disabled)e.preventDefault();};
    win.onclose=()=>{win.remove();if(panel===win) panel=null;};
    const targets=add(win,'details');
    add(targets,'summary',tr(`已选 ${emails.length} 个邮箱 · ${hosts.length} 个域名（含其他页）`,`${emails.length} mailboxes across ${hosts.length} domains (all pages)`));
    add(targets,'div',emails.join('\n'),'batch-targets');
    const message=add(win,'p',tr('正在查找共有模板…','Loading shared templates…'),'hint');
    win.showModal();
    let templates;
    try {
      templates=(await api('domains')).templates;
    } catch(error) {
      message.textContent=error.message;
      return;
    }
    if(!win.open) return;
    const shared=(templates[hosts[0]]||[]).filter(r=>hosts.every(h=>templates[h]?.some(t=>t.id===r.id && t.revision===r.revision)));
    if(!shared.length) {
      message.textContent=tr('没有绑定到全部所选域名的模板。请调整邮箱选择或模板绑定。','No template is bound to every selected domain. Adjust the selection or template bindings.');
      return;
    }
    message.textContent=tr('按模板库顺序合并，可多选。stop; 会跳过后续规则。','Select one or more templates in library order. stop; skips subsequent rules.');
    const list=add(win,'div','','batch-options');
    const options=shared.map((r,i)=>check(list,`${i+1}. ${r.name}`));
    const preview=control(win,tr('逐个预览','Preview each mailbox'),'primary');
    const output=add(win,'section');
    function invalidate() {
      output.replaceChildren();
      preview.disabled=!options.some(input=>input.checked);
    }
    list.onchange=invalidate;
    invalidate();
    preview.onclick=async()=>{
      invalidate();
      preview.disabled=list.inert=true;
      const selection=shared.filter((r,i)=>options[i].checked).map(({id,revision})=>({id,revision}));
      const progress=add(output,'p');
      progress.setAttribute('role','status');
      const results=add(output,'div','','batch-results');
      const ready=[], tickets={}, labels=new Map();
      let failed=0;
      try {
        for(let i=0;i<emails.length && win.open;i+=10) {
          progress.textContent=tr(`预览中 ${i}/${emails.length}`,`Previewing ${i}/${emails.length}`);
          const data=await api('sieve/batch',{action:'preview',selection,emails:emails.slice(i,i+10)});
          if(!win.open) return;
          for(const item of data.results) {
            if(!item.ok) {
              failed++;
              add(results,'p',`${item.email} · ${item.error}`,'danger');
              continue;
            }
            ready.push(item.email);
            tickets[item.email]=item.ticket;
            const details=add(results,'details');
            labels.set(item.email,add(details,'summary',item.email));
            add(details,'pre',item.script);
            details.open=ready.length===1;
          }
        }
      } catch(error) {
        progress.textContent=tr('预览中断：','Preview interrupted: ')+error.message;
        return;
      } finally {
        preview.disabled=list.inert=false;
      }
      if(!win.open) return;
      progress.textContent=tr(`可覆盖 ${ready.length} · 预览失败并跳过 ${failed}`,`${ready.length} ready · ${failed} failed preview and skipped`);
      if(!ready.length) return;
      const confirm=check(output,tr(`确认用预览脚本完整覆盖以上 ${ready.length} 个预览成功邮箱的现有规则，无法撤销。`,`Replace all existing rules for the ${ready.length} successfully previewed mailboxes. This cannot be undone.`));
      const apply=control(output,tr(`覆盖 ${ready.length} 个邮箱`,`Overwrite ${ready.length} mailboxes`),'danger');
      apply.disabled=true;
      confirm.onchange=()=>{apply.disabled=!confirm.checked;};
      apply.onclick=async()=>{
        if(!confirm.checked || apply.disabled) return;
        close.disabled=apply.disabled=confirm.disabled=list.inert=preview.disabled=true;
        results.querySelectorAll('details').forEach(d=>d.open=false);
        let success=0, errors=0, unknown=0;
        for(let i=0;i<ready.length && win.open;i+=5) {
          const group=ready.slice(i,i+5);
          progress.textContent=tr(`覆盖中 ${i}/${ready.length}`,`Applying ${i}/${ready.length}`);
          try {
            const data=await api('sieve/batch',{action:'apply',confirm:true,selection,emails:group,tickets:Object.fromEntries(group.map(email=>[email,tickets[email]]))});
            if(!win.open) return;
            for(const item of data.results) {
              const label=labels.get(item.email);
              if(item.ok) {
                success++;
                selected.delete(item.email);
                add(label,'strong',' · '+tr('成功','Success'),'batch-success');
              } else {
                errors++;
                add(label,'strong',' · '+tr('失败：','Failed: ')+item.error,'danger');
              }
            }
          } catch(error) {
            if(!win.open) return;
            unknown+=group.length;
            for(const email of group) add(labels.get(email),'strong',' · '+tr('未确认，请核查：','Unconfirmed, verify: ')+error.message,'danger');
          }
        }
        if(!win.open) return;
        progress.textContent=tr(`成功 ${success} · 失败 ${errors} · 未确认 ${unknown} · 跳过 ${failed}`,`${success} succeeded · ${errors} failed · ${unknown} unconfirmed · ${failed} skipped`);
        confirm.parentElement.remove();
        apply.remove();
        close.disabled=false;
        refresh?.();
      };
    };
  }

  async function resetGroup(win,emails,verified=false) {
    const headers={'Content-Type':'application/json','X-PEM':'1','X-PEM-Lang':language};
    if(pemSite.id)headers['X-PEM-Site']=pemSite.id;
    const body=emails.length===1?{action:'reset',email:emails[0]}:{action:'resetBatch',emails};
    const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),60000);
    let response,data;
    try {
      response=await fetch('/api/account',{method:'POST',headers,body:JSON.stringify({...body,confirm:true}),signal:controller.signal,cache:'no-store'});
      data=await response.json();
    } finally {clearTimeout(timer);invalidateReads();}
    if(!win.open)return [];
    if(!verified&&response.status===403&&data.reauth===true){
      if(await reauthenticate()&&win.open)return resetGroup(win,emails,true);
      return [];
    }
    if(emails.length===1&&data.email===emails[0])return [data];
    if(response.ok&&Array.isArray(data.results))return data.results;
    if(response.status>=400&&response.status<500)return [{email:emails[0],error:data.error,stop:true}];
    throw new Error();
  }

  window.resetPasswords=targets=>{
    if(panel?.open||!targets.length)return;
    const emails=[...new Set(targets.map(s=>s.toLowerCase()))], n=emails.length;
    const win=panel=add(document.body,'dialog','','batch-panel reset-panel');
    const top=add(win,'div','','between');
    add(top,'h2',tr('重置邮箱密码','Reset mailbox passwords')).id='resetTitle';
    win.setAttribute('aria-labelledby','resetTitle');
    const close=control(top,tr('关闭','Close'));
    const rows=[];
    function clear(){
      for(const row of rows){row.password='';row.code.textContent='';}
      rows.length=0;
      win.replaceChildren();
      win.remove();
      if(panel===win)panel=null;
      window.removeEventListener('pagehide',dismiss);
    }
    function dismiss(){win.close();clear();}
    window.addEventListener('pagehide',dismiss);
    close.onclick=dismiss;
    win.oncancel=e=>{e.preventDefault();if(!close.disabled)dismiss();};
    win.onclose=clear;
    add(win,'p',tr('旧密码将立即失效，邮箱登录会话将结束。新密码仅在此处提供一次，请在关闭前妥善保存。','Old passwords will stop working and mailbox sessions will end. Save the new passwords before closing this one-time view.'),'hint');
    const prompt=add(win,'section');
    add(prompt,'strong',tr(`已选 ${n} 个邮箱（含其他页），管理员将跳过。`,`${n} selected across pages. Administrators will be skipped.`));
    add(prompt,'div',emails.join('\n'),'batch-targets');
    const confirm=check(prompt,tr('确认生成新的随机密码，操作无法撤销。','Generate new random passwords. This cannot be undone.'));
    const apply=control(prompt,tr(`确认重置 (${n})`,`Confirm reset (${n})`),'danger');
    apply.disabled=true;
    confirm.onchange=()=>apply.disabled=!confirm.checked;
    win.showModal();
    apply.onclick=async()=>{
      if(!confirm.checked||apply.disabled)return;
      close.disabled=apply.disabled=true;
      prompt.remove();
      const progress=add(win,'p');progress.setAttribute('role','status');
      const tools=add(win,'div','','row reset-tools');
      const feedback=add(win,'small');feedback.setAttribute('role','status');
      const list=add(win,'div','','reset-list');
      let failed=0,unknown=0,done=0,stop=false,all;
      const uncertain=tr('结果未确认，请核查。未自动重试。','Unconfirmed. Verify before proceeding. No automatic retry.');
      function show(row,visible){
        row.visible=visible;
        row.code.textContent=visible?row.password:'••••••••••••';
        row.toggle.textContent=visible?tr('隐藏','Hide'):tr('显示','Show');
        if(all)all.textContent=rows.every(r=>r.visible)?tr('全部隐藏','Hide all'):tr('全部显示','Show all');
      }
      async function copy(text,label){
        try {
          await navigator.clipboard.writeText(text);
          feedback.textContent=label;
        } catch {
          if(!win.open)return;
          const field=add(win,'textarea');
          field.readOnly=true;field.value=text;field.select();field.setSelectionRange(0,text.length);
          try {
            if(!document.execCommand('copy'))throw new Error();
            feedback.textContent=label;
          }catch{feedback.textContent=tr('复制失败，请显示密码后长按或选中复制。','Copy failed. Show the password, then press and hold or select it to copy.');}
          finally{field.value='';field.remove();}
        }
      }
      function result(item){
        const article=add(list,'article');
        add(article,'strong',item.email);
        if(item.warning)add(article,'div',item.warning,'danger');
        if(item.password){
          const line=add(article,'div','','row');
          const row={email:item.email,password:item.password,code:add(line,'code'),toggle:control(line,'')};
          rows.push(row);show(row,false);
          row.toggle.onclick=()=>show(row,!row.visible);
          control(line,tr('复制密码','Copy password')).onclick=()=>copy(row.password,tr('密码已复制：','Password copied: ')+row.email);
        }else{
          if(item.unknown)unknown++;else failed++;
          add(article,'div',item.unknown?uncertain:item.error,'danger');
        }
        if(item.password||item.unknown)selected.delete(item.email);
        done++;
        stop=!!(item.unknown||item.warning||item.stop);
      }
      while(done<n&&!stop&&win.open){
        const group=emails.slice(done,done+4);
        progress.textContent=tr(`重置中 ${done}/${n}`,`Resetting ${done}/${n}`);
        try{
          const items=await resetGroup(win,group);
          if(!win.open)return;
          if(!items.length)break;
          for(const item of items){
            if(item.email!==emails[done]||(!item.password&&!item.error))throw new Error();
            result(item);
            if(stop)break;
          }
          if(items.length!==group.length&&!stop)throw new Error();
        }catch{
          if(!win.open)return;
          for(const email of group)if(email===emails[done])result({email,unknown:true});
          break;
        }
      }
      if(!win.open)return;
      if(done<n)add(list,'p',tr('未提交：','Not submitted: ')+emails.slice(done).join(', '),'hint');
      progress.textContent=tr(`成功 ${rows.length} · 失败 ${failed} · 未确认 ${unknown} · 未提交 ${n-done}`,`${rows.length} succeeded · ${failed} failed · ${unknown} unconfirmed · ${n-done} not submitted`);
      if(rows.length>1){
        all=control(tools,tr('全部显示','Show all'));
        all.onclick=()=>{const visible=rows.some(r=>!r.visible);for(const row of rows)show(row,visible);};
        control(tools,tr('复制全部邮箱和密码','Copy all addresses and passwords')).onclick=()=>copy(rows.map(r=>r.email+'\t'+r.password).join('\n'),tr('已复制全部成功项','All successful resets copied'));
      }
      close.disabled=false;
      if(rows.length)close.textContent=tr('关闭并清空','Close and clear');
      syncSelection?.();
    };
  };

  let syncSelection;
  window.resetBatch=()=>{
    generation++;
    selected.clear();
    syncSelection=refresh=null;
    panel?.close();
    panel?.remove();
    panel=null;
  };
  window.initBatch=(items,force=false)=>{
    const tools=document.getElementById('batchTools'), head=document.getElementById('batchAll');
    if(!tools || !head) return;
    tools.replaceChildren();
    head.replaceChildren();
    const title=tr('本页全选','Select page');
    const all=check(head,title,false), mobile=check(tools,title);
    const count=add(tools,'strong');
    count.setAttribute('aria-live','polite');
    const clear=control(tools,tr('取消选择','Deselect all'),'link');
    const open=control(tools,tr('批量应用模板','Apply templates'),'primary');
    const reset=control(tools,tr('批量重置密码','Reset passwords'),'danger');
    reset.id='batchReset';
    reset.onclick=()=>resetPasswords([...selected]);
    const addresses=new Set(items.map(item=>item.address));
    const rows=[];
    for(const row of head.closest('table').querySelectorAll('tr[data-email]')) {
      if(!addresses.has(row.dataset.email)) continue;
      const email=row.dataset.email.toLowerCase();
      const box=row.querySelector('.batch-check');
      box.replaceChildren();
      const input=check(box,email,false);
      input.onchange=()=>set([email],input.checked);
      rows.push({email,input,cell:row.querySelector('.batch-effect'),effect:items.find(item=>item.address===row.dataset.email)?.effect});
    }
    function sync() {
      let n=0;
      for(const {email,input} of rows) {
        input.checked=selected.has(email);
        if(input.checked)n++;
      }
      all.checked=mobile.checked=n>0 && n===rows.length;
      all.indeterminate=mobile.indeterminate=n>0 && n<rows.length;
      all.disabled=mobile.disabled=!rows.length;
      count.textContent=tr(`已选 ${selected.size}（含其他页）`,`${selected.size} selected across pages`);
      reset.disabled=open.disabled=clear.disabled=!selected.size;
    }
    function set(emails,checked) {
      if(checked && new Set([...selected,...emails]).size>max) notify(tr(`每批最多 ${max} 个邮箱`,`Up to ${max} mailboxes per batch`),true);
      else for(const email of emails) checked?selected.add(email):selected.delete(email);
      sync();
    }
    all.onchange=mobile.onchange=e=>set(rows.map(r=>r.email),e.target.checked);
    clear.onclick=()=>{selected.clear();sync();};
    open.onclick=openBatch;
    syncSelection=sync;
    refresh=()=>{sync();effects(rows,true);};
    sync();effects(rows,force,true);
  };
})();
