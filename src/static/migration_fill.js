'use strict';

const migrationFillViews=new WeakMap();
function migrationFill(form){
  const footer=form.querySelector('.mf-footer'),arrow=form.querySelector('.mf-arrow'),site=pemSite.id;
  const initial=arrow.title,fields=form.elements;
  footer.insertAdjacentHTML('afterbegin',`<div class="fill-modes" role="radiogroup" aria-label="${tr('迁移模式','Transfer mode')}">
    <label><input type="radio" name="mode" value="new" checked>${tr('全新迁移','New transfer')}</label>
    <label><input type="radio" name="mode" value="fill">${tr('智能补全','Smart fill')}</label></div>`);
  footer.insertAdjacentHTML('beforeend',`<div class="fill-note">${tr('先只读预览，仅补全缺失邮件。跳过已存在、冲突和无法核实的邮件，不删除邮件。请从预览开始暂停向目标邮箱的其他投递，直到补全结束。','Preview is read-only. Only missing messages are copied. Existing, conflicting and unverifiable messages are skipped. Nothing is deleted. Pause other deliveries to the destination from preview through completion.')}</div><div class="fill-view"></div>`);
  const view=footer.lastElementChild;
  let current;
  function clear(){
    const old=current;current=null;
    view.replaceChildren();arrow.removeAttribute('aria-disabled');
    if(old?.job?.state==='running'&&site===pemSite.id&&!old.stopping)
      api(migrationPath,{action:'cancelCompare',id:old.job.id}).catch(()=>{});
  }
  function mode(){
    clear();form.dataset.mode=fields.mode.value;
    const fill=form.dataset.mode==='fill',title=fill?tr('预览补全','Preview fill'):initial;
    arrow.title=title;arrow.setAttribute('aria-label',title);arrow.nextElementSibling.textContent=title;
    footer.querySelectorAll(':scope > strong,:scope > small').forEach(el=>el.hidden=fill);
    footer.querySelector('.fill-note').hidden=!fill;
    const area=form.querySelector('#targetCounts');
    area.querySelector('b').textContent='—';area.querySelector('.mf-result').textContent='';
    area.querySelector('.mf-items').replaceChildren();delete area.dataset.error;
    form.dataset.phase=form.querySelector('[data-error=true]')?'failed':'ready';
    dialog.querySelector('.feedback').textContent='';
  }
  mode();
  form.addEventListener('input',clear);
  form.addEventListener('change',e=>{if(e.target.name==='mode')mode();else if(current&&!current.valid())clear();});
  form.addEventListener('click',e=>{if(e.target.closest('[data-source]')&&current&&!current.valid())clear();});
  form.addEventListener('submit',e=>{if(current?.busy||form.hidden){e.preventDefault();e.stopImmediatePropagation();}},true);
  new MutationObserver(clear).observe(form,{attributes:true,attributeFilter:['hidden']});
  dialog.addEventListener('close',clear,{once:true});
  migrationFillViews.set(form,async data=>{
    const active=()=>form.isConnected&&dialog.open&&!form.hidden&&site===pemSite.id&&fields.mode.value==='fill';
    if(!active()||current?.busy)return;
    clear();
    const snapshot=['source','target','provider','sourcePassword','targetPassword'].map(k=>[k,fields[k].value]);
    const valid=()=>active()&&snapshot.every(([k,v])=>fields[k].value===v);
    const run=current={valid,busy:true};
    function live(){
      if(current!==run)return false;
      if(valid())return true;
      clear();return false;
    }
    function busy(value){
      run.busy=value;
      if(value)arrow.setAttribute('aria-disabled','true');else arrow.removeAttribute('aria-disabled');
    }
    function fail(error){if(live()){busy(false);view.textContent=error.message||String(error);}}
    busy(true);
    view.innerHTML=`<div class="fill-row"><span role="status">${tr('正在启动预览…','Starting preview…')}</span><button type="button" hidden>${tr('停止扫描','Stop scan')}</button></div><div role="alert"></div>`;
    view.scrollIntoView({block:'nearest'});
    const stop=view.querySelector('button'),status=view.querySelector('span');
    stop.onclick=async()=>{
      if(!live()||run.stopping||run.job.state!=='running')return;
      run.stopping=true;stop.disabled=true;
      try{
        await api(migrationPath,{action:'cancelCompare',id:run.job.id});
        if(live()){clear();view.textContent=tr('已停止预览','Preview stopped');}
      }catch(error){if(live()){run.stopping=false;stop.disabled=false;view.lastElementChild.textContent=error.message;}}
    };
    try{
      let {job}=await api(migrationPath,{...data,action:'compare'});
      if(!live()){
        if(site===pemSite.id&&job.state==='running')await api(migrationPath,{action:'cancelCompare',id:job.id});
        return;
      }
      while(job.state==='running'){
        run.job=job;stop.hidden=false;
        status.textContent=tr(`已扫描目录 ${job.finished}/${job.folders} · 当前：${job.folder||'—'}`,`Folders scanned ${job.finished}/${job.folders} · Current: ${job.folder||'—'}`);
        await new Promise(resolve=>setTimeout(resolve,1000));
        if(!live())return;
        if(run.stopping)continue;
        const result=await api(migrationPath+'?comparison='+encodeURIComponent(job.id));
        if(!live())return;
        if(!run.stopping)job=result.job;
      }
      run.job=job;busy(false);
      if(job.state!=='ready'){
        view.textContent=job.state==='cancelled'?tr('预览已取消','Preview cancelled'):
          [tr('预览失败','Preview failed'),...(job.errors||[]).map(e=>[e.code,e.detail].filter(Boolean).join(': '))].join(' · ');
        return;
      }
      migrationFillReview(view,job,async()=>{
        if(!live()||run.busy||!job.total)return;
        busy(true);
        try{
          const ok=await ask(tr(`确认向 ${data.target} 补全 ${job.total} 封邮件？这将替换上一次迁移的检查点。请先导出失败清单并暂停其他投递。`,`Copy ${job.total} missing messages to ${data.target}? This replaces the previous migration checkpoint. Export its failure list and pause other deliveries first.`));
          if(!live())return;
          if(!ok){busy(false);return;}
          form.inert=true;
          try{
            const result=await api(migrationPath,{...data,action:'fill',id:job.id});
            if(live())migrationForm('',result.job);
          }finally{form.inert=false;}
        }catch(error){fail(error);}
      });
    }catch(error){fail(error);}
  });
}
async function previewFill(form,data){
  return migrationFillViews.get(form)({...data});
}

function migrationFillReview(view,job,confirm){
  const reasons={header:tr('无法读取源邮件头或大小','Source header or size unavailable'),uncertain:tr('目标读取不完整或比对依据不足','Incomplete target data or insufficient evidence'),different:tr('疑似同一邮件，内容不同或无法核实','Possible duplicate with different or unverifiable content')};
  const groups=[['missing',tr('待补全','Missing'),job.total],['conflict',tr('冲突','Conflicts'),job.conflicts],['unreadable',tr('无法核实','Unverifiable'),job.unreadable]];
  view.innerHTML=`<strong>${tr('源邮件','Source')} ${esc(job.sourceCount)} · ${tr('目标邮件','Destination')} ${esc(job.baseline)} · ${tr('已存在','Existing')} ${esc(job.matched)}</strong>
    <div class="fill-row">${groups.map(([,label,count])=>`<button type="button">${label} ${esc(count)}</button>`).join('')}</div>
    <div class="fill-list"></div><div class="fill-row fill-nav"><button type="button">${tr('上一页','Previous')}</button><span role="status"></span><button type="button">${tr('下一页','Next')}</button></div>
    ${job.total>0?`<button type="button" class="primary">${tr('确认补全','Confirm fill')} · ${esc(job.total)}</button>`:tr('没有待补全的邮件','No missing messages')}`;
  const tabs=view.querySelectorAll('.fill-row:first-of-type button'),list=view.querySelector('.fill-list'),nav=list.nextElementSibling;
  const [prev,label,next]=nav.children;
  let rows,page;
  function show(index){
    page=index;const pages=Math.ceil(rows.length/5);
    nav.hidden=pages<2;prev.disabled=!page;next.disabled=page+1>=pages;label.textContent=`${page+1} / ${pages}`;
    list.innerHTML=rows.slice(page*5,page*5+5).map(row=>`<div><b dir="auto">${esc(row.subject||tr('无主题','No subject'))}</b>
      <small>${esc([row.folder,`UID ${row.uid}`,row.sender,row.date,row.size!=null?`${row.size} B`:''].filter(Boolean).join(' · '))}</small>
      ${row.reason?`<small>${esc(reasons[row.reason]||row.reason)}</small>`:''}</div>`).join('')||tr('此分类暂无邮件','No messages in this category');
    list.scrollTop=0;
  }
  function select(index){
    tabs.forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
    rows=job.review.filter(row=>row.kind===groups[index][0]);show(0);
  }
  tabs.forEach((button,i)=>button.onclick=()=>select(i));
  prev.onclick=()=>show(page-1);next.onclick=()=>show(page+1);
  select(Math.max(0,groups.findIndex(group=>group[2]>0)));
  if(job.total>0)view.querySelector('.primary').onclick=confirm;
  view.scrollIntoView({block:'nearest'});
}
