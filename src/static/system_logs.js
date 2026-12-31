'use strict';

async function systemLogsPage(view){
  const names={pem:'PEM',webmail:'WebMail',collector:'PEM-Collector',database:tr('数据库','Database'),redis:'Redis'};
  const descriptions={
    pem:tr('管理后台的请求结果和系统日志设置变更。','Management console request outcomes and system log settings changes.'),
    webmail:tr('PEM 服务处理的 WebMail 请求。邮局直连网关在独立服务上运行。','WebMail requests handled by PEM. Direct WebMail gateways run on separate services.'),
    collector:tr('PEM 服务端实际接收的采集器请求和连接事件。','Collector requests and connection events observed by the PEM receiver.'),
    database:tr('PEM 应用的 SQLite / MySQL 连接与操作错误。','PEM application SQLite / MySQL connections and operation errors.'),
    redis:tr('PEM 应用的 Redis 连接，以及探测、限流和缓存错误。','PEM application Redis connections and probe, rate-limit and cache errors.')
  };
  const sources={console:tr('PEM 管理后台','PEM console'),pem_webmail:tr('PEM WebMail 服务','PEM WebMail service'),
    collector_mtls:tr('采集器接收端 · mTLS','Collector receiver · mTLS'),collector_https:tr('采集器接收端 · HTTPS','Collector receiver · HTTPS'),
    sqlite:'PEM → SQLite',mysql:'PEM → MySQL',redis_pool:tr('PEM → Redis 连接池','PEM → Redis pool'),
    redis_probe:tr('PEM → Redis 探测','PEM → Redis probe'),redis_limiter:tr('PEM → Redis 限流','PEM → Redis rate limiter'),redis_cache:tr('PEM → Redis 缓存','PEM → Redis cache')};
  const events={request:tr('请求完成','Request completed'),settings_changed:tr('已保存日志设置','Log settings saved'),
    logs:tr('日志上传','Log upload'),poll:tr('采集器轮询','Collector poll'),reply:tr('任务回执','Job reply'),receive:tr('接收请求','Incoming request'),
    connected:tr('已连接','Connected'),connection_error:tr('连接错误','Connection error'),operation_error:tr('操作错误','Operation error'),
    listener_started:tr('接收端已启动','Receiver started'),listener_error:tr('接收端启动失败','Receiver failed to start')};
  const active=serial, admin=state?.role==='admin';
  const memory=filterMemory('systemLog'),saved=memory.read();
  let section=typeof saved.section==='string'&&Object.hasOwn(names,saved.section)?saved.section:'pem';
  if(section==='redis'&&!state.redisEnabled)section='pem';
  let minutes=[1,5,30].includes(saved.minutes)?saved.minutes:5;
  let bounds=null, result=null, before=[null], sequence=0, loadedSettings=false;
  view.innerHTML=`<section class="panel system-logs"><div class="row system-log-sources" role="group" aria-label="${tr('日志来源','Log sources')}"></div>
    <p class="hint" data-log-source></p>
    <div class="row system-log-period" role="group" aria-label="${tr('时间范围','Time range')}">${[1,5,30].map(n=>`<button type="button" data-log-minutes="${n}">${tr(`近 ${n} 分钟`,`Last ${n} min`)}</button>`).join('')}
      <button type="button" data-log-custom aria-expanded="false">${tr('指定时间','Custom time')}</button>
      <button type="button" data-log-reload>${tr('刷新','Refresh')}</button><button type="button" data-log-export disabled>${tr('导出文本','Export text')}</button></div>
    <div class="row system-log-custom" hidden>${input(tr('开始时间','From'),'systemFrom','datetime-local','','required')}${input(tr('结束时间（不含）','Until (exclusive)'),'systemTo','datetime-local','','required')}
      <button type="button" data-log-apply>${tr('查询','Apply')}</button><small>${tr('输入使用设备时区：','Input uses device time zone: ')}${esc(deviceZone)}</small></div>
    <p class="system-log-range" aria-live="polite"></p><p class="error" data-log-error role="alert" hidden></p>
    <div data-log-table></div><div class="row system-log-pages" hidden><button type="button" data-log-prev>${tr('上一页','Previous')}</button>
      <span></span><button type="button" data-log-next>${tr('下一页','Next')}</button></div>
    <details class="system-log-settings" hidden><summary>${tr('日志保留设置','Log retention settings')}</summary><div></div></details></section>`;
  const root=view.firstElementChild, q=s=>root.querySelector(s), attached=()=>root.isConnected&&serial===active;
  const sourceButtons=q('.system-log-sources'), custom=q('.system-log-custom'), table=q('[data-log-table]'), pages=q('.system-log-pages'),
    exportButton=q('[data-log-export]'), settings=q('.system-log-settings'), error=q('[data-log-error]'), range=q('.system-log-range'),
    customButton=q('[data-log-custom]'), from=q('[name=systemFrom]'), to=q('[name=systemTo]');
  const message=text=>{error.hidden=!text;error.textContent=text||'';};
  const params=data=>new URLSearchParams({section,from:data.from,to:data.to,snapshot:data.snapshot});
  function localField(at){
    const value=new Date(at);
    return new Date(at-value.getTimezoneOffset()*60000).toISOString().slice(0,16);
  }
  if(Number.isSafeInteger(saved.from)&&Number.isSafeInteger(saved.to)&&saved.from>=0&&saved.to>saved.from&&
      saved.to-saved.from<=31*86400000&&saved.to<=Date.now()+60000){
    bounds={from:saved.from,to:saved.to};minutes=0;
    from.value=localField(bounds.from);to.value=localField(bounds.to);
    custom.hidden=false;customButton.setAttribute('aria-expanded','true');
  }
  function paintControls(redisEnabled){
    sourceButtons.innerHTML=Object.entries(names).filter(([key])=>key!=='redis'||redisEnabled).map(([key,name])=>
      `<button type="button" data-log-section="${key}" aria-pressed="${key===section}">${esc(name)}</button>`).join('');
    q('[data-log-source]').textContent=descriptions[section];
    root.querySelectorAll('[data-log-minutes]').forEach(b=>b.setAttribute('aria-pressed',Number(b.dataset.logMinutes)===minutes));
  }
  function paintSettings(data){
    const s=data.settings, body=settings.lastElementChild;
    settings.hidden=false;
    body.innerHTML=`${hint(tr(`所有来源共享 ${data.maxTotalMiB} MiB 上限。容量达到上限时先清除最早的文件。保留天数按 UTC 日期计，含今天。`,
      `All sources share a ${data.maxTotalMiB} MiB cap. The oldest files are removed first. Retention counts UTC calendar days, including today.`))}
      ${admin?`<form class="row">${input(tr('单文件上限（MiB）','File size limit (MiB)'),'fileMiB','number','',`min="1" max="${data.maxFileMiB}" required value="${s.fileMiB}"`)}
        ${input(tr('保留天数','Days to keep'),'days','number','',`min="1" max="${data.maxDays}" required value="${s.days}"`)}${submit(tr('保存','Save'))}</form>
        ${hint(tr('新的单文件上限适用于后续写入。','The file size limit applies to subsequent writes.'))}`:
        `<p>${tr(`单文件 ${s.fileMiB} MiB · 保留 ${s.days} 天`,`Per file: ${s.fileMiB} MiB · Retention: ${s.days} days`)}</p>`}`;
    if(!admin)return;
    const form=body.querySelector('form');
    form.onsubmit=async e=>{
      e.preventDefault();e.stopPropagation();
      const save=form.querySelector('button');save.disabled=true;
      try{
        await api('system-logs/settings',{fileMiB:form.elements.fileMiB.valueAsNumber,days:form.elements.days.valueAsNumber});
        if(!attached())return;
        loadedSettings=false;notify(tr('已保存系统日志设置。','System log settings saved.'));await first();
      }catch(e){if(attached())message(e.message);}
      finally{save.disabled=false;}
    };
  }
  async function load(reopen=false,remember=false){
    const id=++sequence;
    message('');range.textContent='';pages.hidden=true;exportButton.disabled=true;
    table.innerHTML=empty(tr('正在读取日志…','Loading logs…'));
    const search=reopen?params(result):new URLSearchParams({section,...(bounds||{minutes})});
    if(reopen&&before.at(-1))search.set('before',before.at(-1));
    try{
      const data=await api('system-logs?'+search);
      if(!attached()||id!==sequence)return;
      result=data;
      if(remember)memory.write({section,...(bounds||{minutes})});
      paintControls(data.redisEnabled);
      if(!loadedSettings){paintSettings(data);loadedSettings=true;}
      range.textContent=`${time(data.from)} — ${time(data.to)} (${displayZone})`;
      exportButton.disabled=false;
      pages.hidden=before.length===1&&!data.older;
      q('[data-log-prev]').disabled=before.length===1;q('[data-log-next]').disabled=!data.older;
      pages.querySelector('span').textContent=tr(`第 ${before.length} 页`,`Page ${before.length}`);
      table.innerHTML=data.rows.length?`<div class="scroll"><table><thead><tr><th>${tr('时间','Time')}</th><th>${tr('来源','Source')}</th><th>${tr('事件','Event')}</th><th>${tr('操作','Operation')}</th><th>${tr('状态','Status')}</th><th>${tr('耗时','Duration')}</th></tr></thead>
        <tbody>${data.rows.map(row=>`<tr><td>${esc(time(row.at))}</td><td>${esc(sources[row.source])}</td><td>${esc(events[row.event]||row.event)}</td><td>${esc([row.method,row.operation].filter(Boolean).join(' ')||'—')}</td><td>${esc(row.status??'—')}</td><td>${row.ms==null?'—':esc(`${row.ms} ms`)}</td></tr>`).join('')}</tbody></table></div>`:
        empty(tr('该时段没有系统日志。','No system logs in this time range.'));
    }catch(e){if(attached()&&id===sequence){table.replaceChildren();message(e.message);}}
  }
  function first(remember=true){before=[null];return load(false,remember);}
  paintControls(state.redisEnabled);
  sourceButtons.onclick=e=>{
    const b=e.target.closest('[data-log-section]');if(!b||section===b.dataset.logSection)return;
    section=b.dataset.logSection;paintControls(!!sourceButtons.querySelector('[data-log-section=redis]'));first();
  };
  q('.system-log-period').onclick=e=>{
    const b=e.target.closest('[data-log-minutes]');if(!b)return;
    minutes=Number(b.dataset.logMinutes);bounds=null;custom.hidden=true;customButton.setAttribute('aria-expanded','false');first();
  };
  customButton.onclick=()=>{
    custom.hidden=!custom.hidden;customButton.setAttribute('aria-expanded',String(!custom.hidden));
    if(!custom.hidden&&!from.value){const now=Date.now();from.value=localField(result?.from||now-300000);to.value=localField(result?.to||now);}
  };
  q('[data-log-apply]').onclick=()=>{
    if(!from.reportValidity()||!to.reportValidity())return;
    const start=+new Date(from.value),end=+new Date(to.value);
    if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end){message(tr('结束时间须晚于开始时间。','The end must be after the start.'));return;}
    bounds={from:start,to:end};minutes=0;first();
  };
  q('[data-log-reload]').onclick=()=>first();
  q('[data-log-prev]').onclick=()=>{if(before.length>1){before.pop();load(true);}};
  q('[data-log-next]').onclick=()=>{if(result?.older){before.push(result.older);load(true);}};
  exportButton.onclick=async()=>{
    const id=sequence,session=state,exportSection=section;
    exportButton.disabled=true;
    try{
      const headers={'X-PEM-Lang':language,'X-PEM-Session':session.sessionId};
      if(pemSite.id)headers['X-PEM-Site']=pemSite.id;
      const response=await fetch('/api/system-logs/export?'+params(result),{headers,cache:'no-store'});
      if(!response.ok){
        const data=await response.json().catch(()=>({}));
        if(data.sessionError&&attached())await start();
        throw new Error(data.error||tr('导出失败。','Export failed.'));
      }
      const blob=await response.blob();
      if(!attached()||id!==sequence)return;
      const link=document.createElement('a');link.download=`pem-system-${exportSection}.txt`;link.href=URL.createObjectURL(blob);
      document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    }catch(e){if(attached()&&id===sequence)message(e.message);}
    finally{if(attached()&&id===sequence)exportButton.disabled=false;}
  };
  await first(false);
}
