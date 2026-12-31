'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const el = key => $('wm'+key);
  const esc = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const icon = name => `<svg aria-hidden="true" viewBox="0 0 24 24"><use href="/static/icons.svg#${esc(name)}"/></svg>`;
  const folders = {
    inbox:[tr('收件箱','Inbox'),'boxes'],drafts:[tr('草稿箱','Drafts'),'audit'],sent:[tr('已发邮件','Sent'),'plane'],
    junk:[tr('垃圾邮件','Junk'),'info'],trash:[tr('已删除邮件','Trash'),'trash'],archive:[tr('归档邮件','Archive'),'archive']
  };
  const standardFolders=Object.keys(folders);
  let customFolders=[];
  const actions = {
    read:[tr('标为已读','Mark as read'),'eye'],unread:[tr('标为未读','Mark as unread'),'eye-off'],
    flag:[tr('添加标记','Flag'),'flag'],unflag:[tr('取消标记','Unflag'),'close'],
    move:[tr('移动到','Move to'),'redirect'],copy:[tr('复制到','Copy to'),'copy'],
    export:[tr('导出邮件','Export'),'external-link'],delete:[tr('删除','Delete'),'trash']
  };
  const loading=tr('正在加载…','Loading…'), composeLabel=tr('写邮件','Compose');
  const rows=new Map(), selected=new Set();
  let folder='inbox', query='', searchField='all', descending=true, cursor='', validity='', active=0;
  let revision=0, request=0, countsRequest=0, busy=false, paging=false, failed=false, toastTimer;
  const reader=$('reader'), app=el('App'), scroll=el('Scroll'), menu=el('Context');
  const pages={
    preferences:['preferences',tr('偏好设置','Preferences')],
    identities:['user',tr('发件人身份','Identities')],
    filters:['rules',tr('过滤器','Filters')]
  };
  const currentPage=()=>Object.hasOwn(pages,app.dataset.pane)?app.dataset.pane:'';
  let expired=false, view='', menuOwner, navigation=0;
  const WM=window.WM={api,esc,icon,notify,ask,user:'',prefs:{},identities:[],refresh,counts,open:null,compose:null,settings:null,pages,switchPage,action,back,currentFolder:()=>folder};

  const messages=new Map(),pagesCache=new Map(),pendingPages=new Map(),pendingBodies=new Map();
  const staleLimit=300000;
  let channel,cacheEpoch=0,sessionTimer,deadline=Infinity,lastActivity=0;
  function armSession(){
    clearTimeout(sessionTimer);
    const remaining=Math.min(deadline,lastActivity+(WM.prefs.idle||30)*60000)-Date.now();
    if(remaining<=0) endSession();else sessionTimer=setTimeout(armSession,remaining);
  }
  function clearMessages(){cacheEpoch++;messages.clear();pagesCache.clear();pendingPages.clear();pendingBodies.clear();}
  function dropFolder(box,bodies){
    for(const [key,page] of pagesCache) if(page.folder===box) pagesCache.delete(key);
    if(bodies) for(const map of [messages,pendingBodies]){
      for(const [key,entry] of map) if(entry.folder===box) map.delete(key);
    }
  }
  function invalidateAction(body){
    cacheEpoch++;pendingPages.clear();
    const {folder:box,action,destination,uids}=body;
    dropFolder(box,false);
    if(destination) dropFolder(destination,false);
    if(action==='delete' && box!=='trash') dropFolder('trash',false);
    if(['move','delete'].includes(action)){
      for(const [key,entry] of messages) if(entry.folder===box && uids.includes(entry.uid)) messages.delete(key);
    }
  }
  function listOptions(p){return query?[p.showPreview,p.searchCount]:[p.showPreview,p.loadMode,p.initialCount,p.scrollCount,p.initialDays,p.scrollDays];}
  WM.applyPreferences=prefs=>{
    const old=WM.prefs;
    WM.prefs=prefs;armSession();
    app.classList.toggle('wm-compact',prefs.density==='compact');
    const previewChanged=old.showPreview!==prefs.showPreview;
    if(previewChanged){
      for(const row of rows.values()) paintRow(row);
    }
    if(old.avatarSource!==prefs.avatarSource || old.showAvatars!==prefs.showAvatars){
      const targets=previewChanged?'.mr-who':'.wm-message,.mr-who';
      app.querySelectorAll(targets).forEach(target=>WM.senderAvatar(target));
    }
    if(JSON.stringify(listOptions(old))!==JSON.stringify(listOptions(prefs))) refresh(false,true);
  };
  function keep(map,key,value,limit){
    map.delete(key);
    if(map.size>=limit)map.delete(map.keys().next().value);
    map.set(key,value);
  }
  function sessionEvents(){
    if(!window.BroadcastChannel) return;
    const delegated=new URL(window.mailSessionURL('/webmail/api/state'),location.origin).searchParams.has('slot');
    if(delegated) return;
    channel?.close();
    channel=new BroadcastChannel(pemSite.key(posteTransport.direct?'pem-mail-events-direct':'pem-mail-events'));
    channel.onmessage=({data})=>{
      if(!WM.user || expired) return;
      if(data==='session') return endSession();
      if(data==='filters') return WM.syncRules(true);
      if(data==='preferences'){
        request++;
        if(!currentPage()) back();else reader.replaceChildren();
        WM.applyPreferences({...WM.prefs,showAvatars:false,remote:false});
        api('state?background=1').then(state=>{
          if(state.user!==WM.user || state.site!==pemSite.id || state.viewKey!==WM.viewKey) return endSession();
          WM.applyPreferences(state.prefs);
        }).catch(error=>notify(error.message));
      }else if(data==='seen'){
        pagesCache.clear();counts(true);
      }else refresh();
    };
  }
  window.addEventListener('pagehide',()=>{clearMessages();channel?.close();});
  window.addEventListener('pageshow',event=>{if(event.persisted) location.reload();});
  function endSession(){
    if(expired) return;
    expired=true; WM.user=''; revision++; request++; countsRequest++; navigation++;
    clearTimeout(sessionTimer);clearTimeout(countTimer);channel?.close();
    clearMessages();folderStats.clear();rows.clear();selected.clear();reader.replaceChildren();el('Rows').replaceChildren();
    WM.clearSettings();WM.identities=[];WM.viewKey='';WM.connection=null;
    closeMenu();app.hidden=true;
    if(WM.composeDirty?.()) WM.expireCompose();
    else location.reload();
  }
  async function send(path,options){
    const ended=tr('登录已过期，请重新登录','Session expired. Sign in again.');
    if(expired) throw new Error(ended);
    const response=await window.mailSessionFetch('/webmail/api/'+path,options);
    if(response.status===401 && WM.user) endSession();
    if(expired) throw new Error(ended);
    return response;
  }

  WM.endSession=endSession;
  async function api(path,body={}){
    const session=path==='login'||path==='logout';
    const change=session||['action','send','draft','import'].includes(path);
    const started=Date.now();
    const invalidate=()=>{
      if(session) return clearMessages();
      if(path==='action') return invalidateAction(body);
      cacheEpoch++;pendingPages.clear();
      if(path==='import') dropFolder(body.folder,false);
      else for(const box of ['sent','drafts','trash']) dropFolder(box,false);
    };
    if(change) invalidate();
    const controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),120000);
    try{
      const response=await send(path,{method:'POST',cache:'no-store',signal:controller.signal,
        headers:{'Content-Type':'application/json','X-PEM':'1','X-PEM-Lang':tr('zh','en')},body:JSON.stringify(body)});
      const data=await response.json().catch(()=>null);
      if(expired) throw new Error(tr('登录已过期','Session expired'));
      if(!response.ok || !data || data.error || data.ok===false){
        if(data?.mailboxChanged) endSession();
        const error=new Error(data?.error || data?.message || `${tr('请求失败','Request failed')} (${response.status})`);
        error.status=response.status;throw error;
      }
      if(!path.includes('background=1')){
        lastActivity=Math.max(started,lastActivity);
        if(WM.user) armSession();
      }
      if(change){
        invalidate();
        channel?.postMessage(session?'session':'change');
      }else if(path==='preferences') channel?.postMessage('preferences');
      else if(path==='block'||(path==='filters' && body.rules)) channel?.postMessage('filters');
      return data;
    }catch(error){
      if(controller.signal.aborted) throw new Error(tr('请求超时，请刷新确认结果','Request timed out. Refresh to check the result.'));
      if(error instanceof TypeError) throw new Error(tr('连接失败，请检查网络','Connection failed. Check your network.'));
      throw error;
    }finally{ clearTimeout(timeout); }
  }
  function notify(text){
    const toast=el('Toast');
    clearTimeout(toastTimer);
    (document.querySelector('dialog[open]:last-of-type') || document.querySelector('dialog[open]') || document.body).append(toast);
    toast.textContent=text; toast.hidden=false;
    toastTimer=setTimeout(()=>{toast.hidden=true;document.body.append(toast);},4500);
  }
  function choose(message,options){
    const dialog=el('Dialog');
    if(dialog.open) return Promise.resolve('');
    el('Prompt').textContent=message;
    el('Choices').innerHTML=options?Object.entries(options).map(([value,[text,symbol]])=>`<button value="${esc(value)}">${icon(symbol)}${esc(text)}</button>`).join(''):'';
    el('Confirm').hidden=!!options;
    dialog.returnValue='';
    return new Promise(resolve=>{
      dialog.addEventListener('close',()=>resolve(dialog.returnValue),{once:true});
      dialog.showModal();
      dialog.querySelector('.dialog-scroll').scrollTop=0;
      dialog.querySelector('[autofocus]').scrollIntoView({block:'nearest'});
    });
  }
  async function ask(message){return (await choose(message))==='ok';}
  const run=fn=>async event=>{try{await fn(event);}catch(error){notify(error.message);}};
  function label(node,text){node.title=text; node.setAttribute('aria-label',text);}
  function tool(key,text,symbol,fn){
    const button=el(key); label(button,text);
    button.innerHTML=icon(symbol)+(button.closest('#wmBar')?`<span>${esc(text)}</span>`:'');
    if(fn) button.onclick=run(fn);
  }
  function go(pane){closeMenu();app.dataset.pane=pane;title();}
  function back(){
    request++; active=0; go('list');
    el('Rows').querySelector('.wm-active')?.classList.remove('wm-active');
    reader.innerHTML=`<div class="wm-empty">${icon('boxes')}<strong>${tr('选择一封邮件阅读','Select a message to read')}</strong></div>`;
  }
  function title(){
    el('Title').textContent=folders[folder][0];
    const page=currentPage();
    document.title=(WM.user?(page?pages[page][1]:folders[folder][0])+' · ':'')+'WebMail · PosteEmailManager';
    el('Options').querySelectorAll('button').forEach(b=>b.setAttribute('aria-current',String(b.dataset.section===page)));
    el('Folders').querySelectorAll('button').forEach(b=>b.setAttribute('aria-current',String(!page && b.dataset.folder===folder)));
  }
  function syncPage(){
    const id=location.hash.slice(1);
    return switchPage(Object.hasOwn(pages,id)?id:'');
  }
  async function switchPage(next=''){
    armSession();if(expired) return false;
    if(next===currentPage()) return true;
    if(await WM.settings(next)){
      navigation++;
      if(next){request++;go(next);}
      else back();
    }
    const page=currentPage(), hash=page?'#'+page:'';
    if(location.hash!==hash) history.pushState(null,'',location.pathname+location.search+hash);
    return page===next;
  }
  const folderStats=new Map();
  let countTimer, snapshot, checking=false, lastCheck=0;
  function renderFolders(){
    const button=id=>{
      const [text,symbol]=folders[id];
      return `<button data-folder="${esc(id)}">${icon(symbol)}<span dir="auto">${esc(text)}</span><small></small></button>`;
    };
    const heading=customFolders.length?`<div class="wm-folder-heading">${tr('我的文件夹','My folders')}</div>`:'';
    el('Folders').innerHTML=standardFolders.map(button).join('')+heading+customFolders.map(button).join('');
  }
  function syncFolders(items){
    const custom=items.filter(item=>/^custom-[a-f0-9]{64}$/.test(item.id));
    if(custom.length===customFolders.length && custom.every(({id,name},i)=>customFolders[i]===id && folders[id][0]===name)) return false;
    const ids=new Set(custom.map(item=>item.id));
    for(const id of customFolders){
      delete folders[id];
      if(!ids.has(id)){dropFolder(id,true);folderStats.delete(id);}
    }
    customFolders=[...ids];
    for(const {id,name} of custom) folders[id]=[name,'folder'];
    const removed=!Object.hasOwn(folders,folder);
    if(removed){
      navigation++;folder='inbox';el('Query').value=query='';
      el('SearchField').value=searchField='all';labelChoice(el('SearchField'));
    }
    renderFolders();title();
    return removed;
  }
  function applyCounts(items,complete=false){
    const removed=complete && syncFolders(items);
    for(const item of items){
      if(!Object.hasOwn(folders,item.id)) continue;
      const old=folderStats.get(item.id);
      const reset=old && (old.validity!==item.validity || item.total-old.total<item.uidNext-old.uidNext || item.total<old.total);
      if(old && (reset || item.uidNext!==old.uidNext || item.total!==old.total || item.unread!==old.unread)){
        if(item.id!==folder || reset) dropFolder(item.id,old.validity!==item.validity);
        if(reset) for(const entry of messages.values()) if(entry.folder===item.id) entry.at=0;
      }
      folderStats.set(item.id,item);
      const badge=el('Folders').querySelector(`[data-folder="${item.id}"] small`);
      badge.textContent=(item.id==='drafts'?item.total:item.unread)||'';
      badge.parentElement.title=`${folders[item.id][0]} · ${item.unread} ${tr('未读','unread')} / ${item.total}`;
      if(folder===item.id){if(!query) el('Total').textContent=item.total;snapshot=item;}
    }
    return removed;
  }
  async function counts(background=false){
    clearTimeout(countTimer);
    if(expired) return;
    const id=++countsRequest, previous=snapshot;
    try{
      const uids=[];
      if(background && validity){
        const bounds=scroll.getBoundingClientRect();
        for(const node of el('Rows').children){
          const rect=node.getBoundingClientRect();
          if(rect.top>bounds.bottom || uids.length===100) break;
          if(rect.bottom>=bounds.top) uids.push(Number(node.dataset.uid));
        }
        for(const uid of rows.keys()){
          if(uids.length===100) break;
          if(!uids.includes(uid)) uids.push(uid);
        }
      }
      const data=await api(background?'folders?background=1':'folders',{refresh:background,folder,validity,uids});
      if(id!==countsRequest) return;
      if(applyCounts(data.folders,true)) return refresh();
      if(data.flags && !busy){
        for(const uid of uids){
          const row=rows.get(uid),flags=data.flags[uid];
          if(!row || !flags || (row.seen===flags.seen && row.flagged===flags.flagged)) continue;
          paintRow(Object.assign(row,flags));
          dropFolder(folder,false);
        }
        toolbar();
      }
      if(!previous || !snapshot) return;
      const reset=snapshot.validity!==previous.validity || snapshot.total-previous.total<snapshot.uidNext-previous.uidNext;
      const changed=snapshot.uidNext!==previous.uidNext || snapshot.total!==previous.total;
      if(background && snapshot.unread!==previous.unread) dropFolder(folder,false);
      if(reset || changed){
        dropFolder(folder,snapshot.validity!==previous.validity);
        if(reset || (!busy && !paging && !document.querySelector('dialog[open]') && !scroll.scrollTop && !selected.size)){
          if(reset && !currentPage()) back();
          await refresh(false,true);
        }else{
          el('Refresh').classList.add('wm-updated');
          notify(tr('邮箱已更新，点击刷新查看','Mailbox updated. Refresh to view changes.'));
        }
      }
    }catch(error){if(id===countsRequest && !background) notify(error.message);}
  }
  async function checkMail(){
    if(document.hidden || expired || !WM.user || currentPage() || checking || paging || busy || Date.now()-lastCheck<30000) return;
    if(document.querySelector('dialog[open],.mr-compose:not(.mr-folded)')) return;
    checking=true;lastCheck=Date.now();
    try{await counts(true);}finally{checking=false;}
  }
  function size(bytes){
    if(bytes<1024) return bytes+' B';
    return bytes<1048576?Math.ceil(bytes/1024)+' KB':(bytes/1048576).toFixed(1)+' MB';
  }
  function rowHtml(row,who,people){
    const subject=row.subject||tr('（无主题）','(No subject)');
    const short=people.map(p=>p.label).join(', ')||who;
    const when=time(row.date), day=dayText(row.date);
    const stamp=day===dayText(Date.now())?when.slice(-8,-3):day.slice(0,4)===dayText(Date.now()).slice(0,4)?day.slice(5):day;
    const flagTitle=actions[row.flagged?'unflag':'flag'][0];
    const detail=[row.attachment?tr('附件','Attachment'):'',size(row.size)].filter(Boolean).join(' · ');
    return `<article data-uid="${row.uid}" class="wm-row${row.seen?'':' wm-unseen'}${active===row.uid?' wm-active':''}">
      <input type="checkbox" data-1p-ignore aria-label="${esc(tr('选择 ','Select ')+subject)}" ${selected.has(row.uid)?'checked':''}>
      <button class="wm-message" aria-haspopup="menu" aria-keyshortcuts="Shift+F10" title="${esc(who+' · '+subject)}"><span><b dir="auto">${esc(short)}</b><time title="${esc(when)}">${esc(stamp)}</time></span>
      <span><span dir="auto">${esc(subject)}</span><small>${esc(detail)}</small></span>${WM.prefs.showPreview && row.preview?`<span class="wm-preview" dir="auto">${esc(row.preview)}</span>`:''}</button>
      <button class="wm-flag" aria-pressed="${!!row.flagged}" aria-label="${flagTitle}" title="${flagTitle}">${icon('flag')}</button></article>`;
  }
  function readMode(){return [...selected].some(uid=>!rows.get(uid).seen)?'read':'unread';}
  function emptyStatus(){
    if(cursor) return tr('这批没有匹配邮件，可继续加载','No matches in this batch. Load more to continue.');
    if(query && ['all','subject'].includes(searchField)) return tr('未找到匹配邮件。可选择「主题片段」查找主题中的部分文字。','No matches. Try Partial title to find text anywhere in the subject.');
    return query?tr('未找到匹配邮件，请更换关键词或搜索范围','No matches. Try a different keyword or search field.'):tr('暂无邮件','No messages');
  }
  function toolbar(){
    if(query) el('Total').textContent=validity?`${tr('匹配','Matches')} ${rows.size}${cursor?'+':''}`:'';
    const count=selected.size, all=el('All');
    all.disabled=!rows.size; all.checked=!!count&&count===Math.min(100,rows.size); all.indeterminate=!!count&&!all.checked;
    el('Order').hidden=!!count; el('Actions').hidden=!count;
    el('Count').textContent=count?`${tr('已选','Selected')} ${count}`:`${rows.size} ${tr('封','loaded')}`;
    if(count){
      const mode=readMode();
      tool('Read',...actions[mode]);
      el('Read').querySelector('span').textContent=mode==='read'?tr('已读','Read'):tr('未读','Unread');
    }
  }
  function paintRow(row,old=el('Rows').querySelector(`[data-uid="${row.uid}"]`)){
    const who=(folder==='sent'||folder==='drafts'?row.to:row.sender)||'—', people=WM.people(who);
    const tpl=document.createElement('template');tpl.innerHTML=rowHtml(row,who,people);
    const node=tpl.content.firstElementChild;
    if(old) old.replaceWith(node);else el('Rows').append(node);
    WM.senderAvatar(node.querySelector('.wm-message'),people);
    return node;
  }
  function renderPage(data,start){
    const list=el('Rows'),reset=!start && validity && validity!==data.validity;
    if(reset){
      dropFolder(folder,true);selected.clear();rows.clear();list.replaceChildren();
      if(!currentPage()) back();
    }
    validity=data.validity;
    app.classList.toggle('wm-compact',WM.prefs.density==='compact');
    const nodes=new Map([...list.children].map(node=>[Number(node.dataset.uid),node]));
    const next=new Map(start?rows:[]);
    for(const item of data.rows){
      const uid=item.uid;
      if(!Number.isSafeInteger(uid)||uid<=0||next.has(uid)) continue;
      const old=rows.get(uid),row=old||item;
      let node=nodes.get(uid);
      if(!old || JSON.stringify(old)!==JSON.stringify(item)) node=paintRow(Object.assign(row,item),node);
      if(list.children[next.size]!==node) list.insertBefore(node,list.children[next.size]||null);
      next.set(uid,row);
    }
    for(const [uid,node] of nodes) if(!next.has(uid)){
      node.remove();selected.delete(uid);
      if(active===uid && !currentPage()) back();
    }
    rows.clear();for(const [uid,row] of next) rows.set(uid,row);
    cursor=data.next && data.next!==start?data.next:'';
    el('Refresh').classList.remove('wm-updated');
    el('Status').textContent=!rows.size?emptyStatus():data.partialSort?tr('匹配数量较多，按批次排序','Large result set. Sorted within batches.'):'';
    el('Next').hidden=!cursor;el('Next').textContent=query?tr('加载更多匹配邮件','Load more results'):tr('加载更早的邮件','Load older messages');
    toolbar();
  }
  async function load(force=false,background=false){
    if(paging||expired) return;
    const rev=revision,start=cursor,id=countsRequest,epoch=cacheEpoch;
    const params={folder,query,searchField,sort:el('Sort').value,descending,cursor,includeFolders:!start};
    const key=JSON.stringify([WM.viewKey,params,listOptions(WM.prefs)]);
    const cached=!force&&!background&&pagesCache.get(key);
    const hit=cached && Date.now()-cached.at<(start?30000:staleLimit);
    paging=true;failed=false;scroll.classList.remove('wm-failed');
    try{
      if(hit){
        if(start && cached.data.validity!==validity) return refresh();
        renderPage(cached.data,start);
        if(!start && folderStats.has(folder)) applyCounts([folderStats.get(folder)]);
        if(Date.now()-cached.at<30000) return;
      }else if(!rows.size || start){
        el('Next').hidden=true;el('Status').textContent=loading;scroll.setAttribute('aria-busy','true');
      }
      let pending=pendingPages.get(key);
      if(!pending){
        pending=api(background?'list?background=1':'list',{...params,refresh:force||!!hit}).then(data=>{
          if(epoch===cacheEpoch && pendingPages.get(key)===pending) keep(pagesCache,key,{folder:params.folder,data,at:Date.now()},24);
          return data;
        }).finally(()=>{if(pendingPages.get(key)===pending) pendingPages.delete(key);});
        pendingPages.set(key,pending);
      }
      const data=await pending;
      if(rev!==revision || expired) return;
      if(epoch!==cacheEpoch) return refresh(false,true);
      if(start && data.validity!==validity) return refresh();
      if(!start && id===countsRequest){
        if(!data.folders) counts(background);
        else if(applyCounts(data.folders,true)) return refresh();
      }
      renderPage(data,start);
    }catch(error){
      if(rev!==revision || expired) return;
      if(start && error.status===409) return refresh();
      if(error.status===409){rows.clear();selected.clear();validity='';el('Rows').replaceChildren();toolbar();if(!currentPage()) back();}
      failed=true;scroll.classList.add('wm-failed');el('Status').textContent=error.message;el('Next').hidden=false;el('Next').textContent=tr('重试','Retry');
    }finally{
      if(rev===revision){paging=false;scroll.setAttribute('aria-busy','false');}
    }
  }
  async function refresh(force=true,background=false){
    armSession();if(expired) return;
    countsRequest++;snapshot=folderStats.get(folder);
    if(force===true){
      cacheEpoch++;pendingPages.clear();dropFolder(folder,false);
      for(const entry of messages.values()) if(entry.folder===folder) entry.at=0;
    }
    revision++;cursor='';paging=false;
    if(!currentPage() && !background) back();
    const nextView=JSON.stringify([folder,query,searchField,el('Sort').value,descending]);
    if(view!==nextView){
      view=nextView;rows.clear();selected.clear();validity='';
      el('Rows').replaceChildren();scroll.scrollTop=0;el('Total').textContent=snapshot?.total??'';
    }
    toolbar();await load(force===true,background);
  }
  function markSeen(params){
    const update=row=>{if(row) row.seen=true;};
    for(const page of pagesCache.values()) if(page.folder===params.folder && page.data.validity===params.validity){
      update(page.data.rows.find(row=>row.uid===params.uid));
    }
    if(folder===params.folder && validity===params.validity){
      update(rows.get(params.uid));
      el('Rows').querySelector(`[data-uid="${params.uid}"]`)?.classList.remove('wm-unseen');
      toolbar();
    }
    if(pendingPages.size){pendingPages.clear();cacheEpoch++;}
    const stats=folderStats.get(params.folder);
    if(stats && stats.validity===params.validity && stats.unread) applyCounts([{...stats,unread:stats.unread-1}]);
    channel?.postMessage('seen');
    clearTimeout(countTimer);countTimer=setTimeout(()=>counts(true),600);
  }
  function readMessage(row){
    const params={folder,uid:row.uid,validity},draft=folder==='drafts';
    const key=JSON.stringify([pemSite.id,WM.user,WM.viewKey,params]);
    const mark=!draft && WM.prefs.markRead && !row.seen;
    const cached=!mark&&!draft&&messages.get(key);
    if(cached && cached.at){
      messages.delete(key);messages.set(key,cached);
      return cached.message;
    }
    const operation=key+':'+(mark?'mark':'peek');
    let entry=pendingBodies.get(operation);
    if(!entry){
      entry={...params};pendingBodies.set(operation,entry);
      entry.promise=api('message',{...params,peek:!mark,refresh:!!cached||mark}).then(message=>{
        if(message.uid!==params.uid || message.folder!==params.folder || message.validity!==params.validity || pendingBodies.get(operation)!==entry){
          throw new Error(tr('邮件已变更，请刷新','Message changed. Refresh the list.'));
        }
        if(mark && message.seen) markSeen(params);
        if(!draft){
          const bytes=JSON.stringify(message).length*2;
          if(bytes<=2*1024*1024){
            keep(messages,key,{...params,message,bytes,at:Date.now()},128);
            let total=0;
            for(const item of messages.values()) total+=item.bytes;
            while(total>16*1024*1024){
              const oldest=messages.keys().next().value;
              total-=messages.get(oldest).bytes;messages.delete(oldest);
            }
          }
        }
        return message;
      }).finally(()=>{if(pendingBodies.get(operation)===entry)pendingBodies.delete(operation);});
    }
    return entry.promise;
  }
  async function openMessage(uid){
    if(expired || busy || !rows.has(uid)) return;
    armSession();if(expired) return;
    const row=rows.get(uid), id=++request;
    const draft=folder==='drafts',result=readMessage(row);
    if(!draft){
      active=uid;go('reader');
      if(result instanceof Promise){
        reader.innerHTML=`<div class="wm-empty"><button>${tr('返回列表','Back to list')}</button>${loading}</div>`;
        reader.querySelector('button').onclick=back;
      }
      el('Rows').querySelector('.wm-active')?.classList.remove('wm-active');
      el('Rows').querySelector(`[data-uid="${uid}"]`).classList.add('wm-active');
    }
    try{
      const message=result instanceof Promise?await result:result;
      if(id!==request || rows.get(uid)!==row) return;
      if(draft){await WM.compose({draft:message});return;}
      reader.scrollTop=0;await WM.open(message,row);
      const bar=reader.querySelector('.mr-bar');
      if(bar && id===request){
        const button=document.createElement('button');button.type='button';
        label(button,tr('更多操作','More actions'));button.innerHTML=icon('more')+tr('更多','More');
        button.setAttribute('aria-haspopup','menu');
        button.onclick=()=>{if(id===request) showMenu([uid],button);};bar.append(button);
      }
    }catch(error){if(id===request){back();notify(error.message);if(error.status===409 && !expired) refresh();}}
  }
  async function action(name,uids,destination=''){
    const rev=revision;
    if(busy || !uids.length || !uids.every(uid=>rows.has(uid))) return false;
    if(name==='delete' && (folder==='trash'||WM.prefs.confirmDelete) && !await ask(folder==='trash'?tr(`永久删除 ${uids.length} 封邮件？此操作无法撤销。`,`Permanently delete ${uids.length} message(s)? This cannot be undone.`):tr(`将 ${uids.length} 封邮件移到已删除邮件？`,`Move ${uids.length} message(s) to Trash?`))) return false;
    if((name==='move'||name==='copy')&&!destination){
      destination=await choose(actions[name][0],Object.fromEntries(Object.entries(folders).filter(([key])=>key!==folder)));
      if(!destination) return false;
    }
    if(rev!==revision || busy) return false;
    busy=true;
    try{
      const pending=[...pendingBodies.values()].filter(m=>m.folder===folder && uids.includes(m.uid));
      if(pending.length) await Promise.allSettled(pending.map(m=>m.promise));
      if(rev!==revision) return false;
      await api('action',{folder,uids,validity,action:name,destination});
      if(rev!==revision || paging){await refresh(false);return true;}
      for(const uid of uids){
        const row=rows.get(uid), node=el('Rows').querySelector(`[data-uid="${uid}"]`);
        selected.delete(uid);
        if(name==='delete'||name==='move'){
          rows.delete(uid);node.remove();
          if(active===uid && !currentPage()) back();
          continue;
        }
        if(name==='read'||name==='unread') row.seen=name==='read';
        if(name==='flag'||name==='unflag') row.flagged=name==='flag';
        node.querySelector('input').checked=false;
        node.classList.toggle('wm-unseen',!row.seen);
        const flag=node.querySelector('.wm-flag');
        flag.setAttribute('aria-pressed',String(!!row.flagged));label(flag,actions[row.flagged?'unflag':'flag'][0]);
      }
      toolbar();
      if(name==='delete'||name==='move') snapshot=null;
      if(cursor && !rows.size) await refresh(false);else counts();
      if(!failed && !rows.size && !cursor && !paging) el('Status').textContent=emptyStatus();
      notify(tr('操作成功','Done'));return true;
    }catch(error){if(rev===revision){notify(error.message);if(error.status===409 && !expired) refresh();}return false;}
    finally{busy=false;}
  }
  async function exportMail(uids){
    const rev=revision, nav=navigation, params=new URLSearchParams({folder,validity,uids:uids.join(',')});
    try{
      const response=await send('export?'+params,{cache:'no-store'});
      if(rev!==revision || nav!==navigation) return;
      if(!response.ok) throw new Error((await response.json().catch(()=>null))?.error||tr('导出失败','Export failed'));
      const blob=await response.blob();
      if(rev!==revision || nav!==navigation) return;
      const link=document.createElement('a');link.href=URL.createObjectURL(blob);
      link.download=uids.length>1?'mail.zip':`message-${uids[0]}.eml`;link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),60000);
    }catch(error){if(rev===revision && nav===navigation) notify(error.message);}
  }
  function closeMenu(restore=false){
    if(menu.hidden) return;
    menu.hidden=true;menu.onclick=null;menu.onkeydown=null;
    menuOwner.setAttribute('aria-expanded','false');
    menuOwner.closest('article')?.classList.remove('wm-target');
    if(restore) menuOwner.focus({preventScroll:true});
    menuOwner=null;
  }
  function showMenu(uids,owner,x,y){
    if(busy || !uids.length || !owner.isConnected || el('Rows').inert) return;
    closeMenu();menuOwner=owner;
    owner.setAttribute('aria-expanded','true');owner.closest('article')?.classList.add('wm-target');
    const rev=revision, rect=owner.getBoundingClientRect();
    const caption=tr(`${uids.length} 封邮件`,`${uids.length} message(s)`);
    const item=(key,[text,symbol])=>`<button type="button" role="menuitem" tabindex="-1" data-command="${key}">${icon(symbol)}${esc(text)}</button>`;
    function draw(mode=''){
      const title=mode?actions[mode][0]:caption;
      const options=mode?item('back',[tr('返回','Back'),'arrow'])+Object.entries(folders).filter(([key])=>key!==folder).map(([key,value])=>item(key,value)).join(''):
        Object.entries(actions).map(([key,value])=>item(key,value)).join('');
      menu.innerHTML=`<div class="option-scroll"><small>${esc(title)}</small>${options}</div>`;menu.setAttribute('aria-label',title);
      menu.hidden=false;menu.scrollTop=0;
      const view=window.visualViewport,left=view?.offsetLeft||0,top=view?.offsetTop||0;
      const width=view?.width||document.documentElement.clientWidth,height=view?.height||innerHeight;
      menu.style.maxWidth=Math.max(0,width-12)+'px';
      menu.style.maxHeight=Math.max(0,height-12)+'px';
      menu.style.left=Math.max(left+6,Math.min(x??rect.left,left+width-menu.offsetWidth-6))+'px';
      menu.style.top=Math.max(top+6,Math.min(y??rect.bottom,top+height-menu.offsetHeight-6))+'px';
      const buttons=[...menu.querySelectorAll('button')];buttons[0].focus({preventScroll:true});
      menu.onclick=e=>{
        const key=e.target.closest('button')?.dataset.command;
        if(!key || rev!==revision) return;
        if(key==='back') return draw();
        if(key==='move'||key==='copy') return draw(key);
        closeMenu(true);
        if(key==='export') exportMail(uids);else action(mode||key,uids,mode?key:'');
      };
      menu.onkeydown=e=>{
        const i=buttons.indexOf(document.activeElement), n=buttons.length;
        const next={ArrowDown:(i+1)%n,ArrowUp:(i+n-1)%n,Home:0,End:n-1}[e.key];
        if(Number.isInteger(next)) buttons[next].focus();
        else if(mode && (e.key==='ArrowLeft'||e.key==='Escape')) draw();
        else if(e.key==='Escape') closeMenu(true);
        else {if(e.key==='Tab') closeMenu(true);return;}
        e.preventDefault();
      };
    }
    draw();
  }
  function contextControls(){
    const list=el('Rows');
    let timer, touch, held;
    function cancel(){clearTimeout(timer);touch=null;}
    function open(row,x,y){
      cancel();
      const uid=Number(row.dataset.uid);
      const uids=selected.has(uid)?[...selected]:[uid];
      showMenu(uids,row.querySelector('.wm-message'),x,y);
    }
    list.oncontextmenu=e=>{
      const row=e.target.closest('article');if(!row) return;
      if(touch || e.pointerType==='touch') held=row;
      e.preventDefault();open(row,e.clientX,e.clientY);
    };
    list.onkeydown=e=>{
      if(e.key!=='ContextMenu' && !(e.key==='F10' && e.shiftKey)) return;
      e.preventDefault();open(e.target.closest('article'));
    };
    list.onpointerdown=e=>{
      cancel();held=null;
      const row=e.target.closest('article');
      if(!row || e.pointerType==='mouse' || !e.isPrimary || e.button!==0) return;
      touch=e;timer=setTimeout(()=>{held=row;open(row,e.clientX,e.clientY);},520);
    };
    list.onpointermove=e=>{if(touch && Math.hypot(e.clientX-touch.clientX,e.clientY-touch.clientY)>9) cancel();};
    list.onpointerup=list.onpointercancel=list.onpointerleave=cancel;
    list.addEventListener('touchend',e=>{
      if(held?.contains(e.target) && e.cancelable) e.preventDefault();
    },{passive:false});
    list.addEventListener('click',e=>{
      if(e.detail && held?.contains(e.target)){e.preventDefault();e.stopImmediatePropagation();held=null;}
    },true);
    const outside=e=>{if(!menu.hidden && !menu.contains(e.target)) closeMenu();};
    document.addEventListener('pointerdown',outside,true);
    document.addEventListener('focusin',outside);
    window.addEventListener('blur',()=>{cancel();closeMenu();});
    window.addEventListener('resize',()=>closeMenu());
    window.visualViewport?.addEventListener('resize',()=>closeMenu());
    window.visualViewport?.addEventListener('scroll',()=>closeMenu());
    scroll.addEventListener('scroll',()=>{cancel();closeMenu();});
  }
  function resizeControls(){
    const list=el('List'), grip=el('Resize'), key='pem-webmail-list-width';
    label(grip,tr('调整邮件列表宽度，双击重置','Resize message list; double-click to reset'));
    let drag;
    function limits(){
      const rem=parseFloat(getComputedStyle(document.documentElement).fontSize);
      const min=Math.round(rem*18), max=Math.max(min,Math.floor(app.clientWidth-el('Rail').offsetWidth-rem*24));
      return {min,max};
    }
    function set(width){
      const {min,max}=limits();
      const value=Math.round(Math.max(min,Math.min(width,max)));
      app.style.setProperty('--list-width',value+'px');
    }
    function save(){
      try{localStorage.setItem(key,String(list.offsetWidth));}catch{}
    }
    try{
      const width=Number(localStorage.getItem(key));
      if(Number.isFinite(width) && width>0) app.style.setProperty('--list-width',width+'px');
    }catch{}
    new ResizeObserver(()=>{
      if(!grip.offsetWidth) return;
      const {min,max}=limits();
      grip.setAttribute('aria-valuemin',min);grip.setAttribute('aria-valuemax',max);
      grip.setAttribute('aria-valuenow',list.offsetWidth);
    }).observe(list);
    grip.onpointerdown=e=>{
      if(e.button!==0 || !e.isPrimary) return;
      drag={id:e.pointerId,x:e.clientX,width:list.offsetWidth};
      grip.setPointerCapture(e.pointerId);app.classList.add('wm-resizing');
    };
    grip.onpointermove=e=>{if(drag?.id===e.pointerId) set(drag.width+e.clientX-drag.x);};
    grip.onlostpointercapture=()=>{drag=null;app.classList.remove('wm-resizing');save();};
    grip.ondblclick=()=>{app.style.removeProperty('--list-width');try{localStorage.removeItem(key);}catch{}};
    grip.onkeydown=e=>{
      const {min,max}=limits(), width=list.offsetWidth;
      const value={ArrowLeft:width-16,ArrowRight:width+16,Home:min,End:max}[e.key];
      if(Number.isFinite(value)){e.preventDefault();set(value);save();}
    };
  }
  function search(){
    const text=el('Query').value.trim(),field=text?el('SearchField').value:'all';
    if(query===text && searchField===field && !failed) return;
    query=text;searchField=field;refresh(false);
  }
  function direction(){
    el('Direction').innerHTML=icon('arrow');el('Direction').classList.toggle('wm-desc',descending);
    label(el('Direction'),descending?tr('降序，点击切换为升序','Descending; switch to ascending'):tr('升序，点击切换为降序','Ascending; switch to descending'));
  }
  function controls(){
    for(const root of [document,el('SignIn').content]){
      root.querySelectorAll('[data-zh]').forEach(node=>node.textContent=tr(node.dataset.zh,node.textContent));
      root.querySelectorAll('.wm-brand').forEach(node=>{
        node.title=tr('打开管理后台','Open console');
        node.innerHTML=`<img src="/static/logo.svg" width="40" height="40" alt=""><div>WebMail<small>${WEBMAIL_VERSION} · PosteEmailManager · ${tr('管理后台','Console')}</small></div>`;
      });
    }
    el('Compose').innerHTML=icon('edit')+composeLabel;el('Compose').onclick=run(()=>WM.compose());
    renderFolders();
    el('Folders').onclick=run(async event=>{
      const button=event.target.closest('button');if(!button) return;
      if(!await switchPage()) return;
      navigation++;folder=button.dataset.folder;el('Query').value=query='';
      el('SearchField').value=searchField='all';labelChoice(el('SearchField'));refresh(false);
    });
    el('Options').innerHTML=Object.entries(pages).map(([id,[symbol,text]])=>`<button data-section="${id}">${icon(symbol)}${text}</button>`).join('');
    el('Options').onclick=run(event=>{
      const button=event.target.closest('button');
      if(button) return switchPage(button.dataset.section);
    });
    tool('Logout',tr('退出登录','Sign out'),'logout',async()=>{
      if(await ask(tr('退出当前邮箱？','Sign out of this mailbox?')) && await switchPage()){await api('logout');endSession();}
    });
    tool('Menu',tr('邮箱文件夹','Folders'),'arrow',()=>{request++;go('rail');});
    tool('New',composeLabel,'edit',()=>WM.compose());
    tool('Refresh',tr('刷新','Refresh'),'refresh',()=>refresh());
    tool('Import',tr('导入','Import'),'plus',()=>el('File').click());
    el('File').onchange=run(async()=>{
      const files=Array.from(el('File').files), rev=revision;
      el('File').value='';
      if(!files.length || busy) return;
      busy=true;el('Import').disabled=true;
      try{if(await WM.importFiles(files,folder) && rev===revision) await refresh();}
      finally{busy=false;el('Import').disabled=false;}
    });
    el('Query').placeholder=tr('搜索邮件','Search mail');label(el('Query'),tr('搜索当前文件夹','Search this folder'));
    tool('Find',tr('搜索','Search'),'search');
    const fields={all:tr('全文','All'),subject:tr('主题','Subject'),contains:tr('主题片段','Partial title'),from:tr('发件人','From'),to:tr('收件人','To'),body:tr('正文','Body')};
    const field=el('SearchField');label(field,tr('搜索范围','Search field'));
    for(const [value,text] of Object.entries(fields)) field.add(new Option(text,value));
    field.onchange=search;
    el('Search').onsubmit=e=>{e.preventDefault();search();};
    el('Query').oninput=e=>{if(!e.isComposing && !e.target.value && query) search();};
    el('Query').onkeydown=e=>{
      if(e.key==='Escape' && !e.isComposing){e.preventDefault();e.target.value='';search();}
    };
    label(el('Sort'),tr('排序方式','Sort by'));
    const sorts={date:tr('日期','Date'),from:tr('发件人','From'),to:tr('收件人','To'),subject:tr('主题','Subject'),size:tr('大小','Size'),arrival:tr('到达时间','Arrival')};
    el('Sort').innerHTML=Object.entries(sorts).map(([value,text])=>`<option value="${value}">${text}</option>`).join('');
    el('Sort').onchange=()=>refresh(false);direction();el('Direction').onclick=()=>{descending=!descending;direction();refresh(false);};
    label(el('All'),tr('全选已加载的邮件','Select all loaded messages'));
    const limitMessage=tr('每次最多选择 100 封邮件','Select up to 100 messages at a time');
    el('All').onchange=e=>{
      selected.clear();
      if(e.target.checked){
        if(rows.size>100) notify(limitMessage);
        for(const uid of rows.keys()){if(selected.size===100) break;selected.add(uid);}
      }
      el('Rows').querySelectorAll('input').forEach(input=>input.checked=selected.has(Number(input.closest('article').dataset.uid)));toolbar();
    };
    el('Read').onclick=()=>action(readMode(),[...selected]);
    tool('Delete',...actions.delete,()=>action('delete',[...selected]));
    tool('More',tr('更多','More'),'more',()=>showMenu([...selected],el('More')));
    contextControls();resizeControls();
    el('Rows').onchange=e=>{
      const uid=Number(e.target.closest('article').dataset.uid);
      if(e.target.checked && selected.size===100){e.target.checked=false;notify(limitMessage);return;}
      if(e.target.checked) selected.add(uid);else selected.delete(uid); toolbar();
    };
    el('Rows').onclick=run(event=>{
      const button=event.target.closest('button');if(!button) return;
      const uid=Number(button.closest('article').dataset.uid);
      if(button.classList.contains('wm-flag')) return action(rows.get(uid).flagged?'unflag':'flag',[uid]);
      return openMessage(uid);
    });
    el('Next').onclick=()=>cursor?load():refresh();
    scroll.onscroll=()=>{if(cursor && !failed && scroll.scrollTop+scroll.clientHeight>=scroll.scrollHeight-90) load();};
  }
  function start(data){
    if(!window.mailSessionBind(data))return;
    sessionEvents();
    WM.user=data.user;WM.viewKey=data.viewKey;WM.connection=data.connection;WM.prefs=data.prefs||{};WM.identities=data.identities||[];
    if(!WM.user){showLogin(data);return;}
    if(data.filters) WM.acceptRules(data.filters);
    deadline=lastActivity+(data.remaining??28800)*1000;armSession();lastCheck=Date.now();
    el('Rail').querySelector('.wm-brand').href=pemSite.url('/');
    el('Address').textContent=el('Address').title=WM.user;
    el('SignIn').remove();app.hidden=false;refresh(false);
    const sync=()=>currentPage()==='filters'?WM.syncRules():checkMail();
    setInterval(sync,15000);
    document.addEventListener('visibilitychange',sync);
    window.addEventListener('hashchange',run(syncPage));
    syncPage();
  }
  function showLogin(data,message=''){
    document.body.prepend(el('SignIn').content);
    el('Login').querySelector('.wm-brand').href=pemSite.url('/');
    if(!data?.site){
      el('Error').textContent=message||tr('请先在管理后台绑定邮局。','Connect a mail server in the console first.');
      el('Email').disabled=el('Password').disabled=true;
      el('Submit').textContent=message?tr('重新连接','Reconnect'):tr('打开管理后台','Open console');
      el('Credentials').onsubmit=event=>{event.preventDefault();if(message)location.reload();else location.assign('/');};
      return;
    }
    el('Site').parentElement.hidden=false;
    pemSite.picker(el('Site'),data,'/webmail/'+location.hash);
    el('Email').focus();
    el('Credentials').onsubmit=async event=>{
      event.preventDefault();
      const submit=el('Submit');if(submit.disabled) return;
      submit.disabled=true;submit.textContent=tr('正在登录…','Signing in…');el('Error').textContent='';
      try{
        const password=el('Password').value;
        el('Password').value='';
        const data=await api('login',{email:el('Email').value.trim(),password});
        if(!data.user) throw new Error(tr('登录失败，请检查邮箱地址和密码。','Sign-in failed. Check your email address and password.'));
        el('Credentials').reset();location.reload();
      }catch(error){
        el('Error').textContent=error.message;el('Password').focus();
        submit.disabled=false;submit.textContent=tr('登录','Sign in');
      }
    };
  }
  controls();title();
  document.addEventListener('DOMContentLoaded',async()=>{
    try{await window.mailSessionStart();start(await api('state',{includeFilters:true}));}
    catch(error){showLogin(null,error.message);}
  },{once:true});
})();
