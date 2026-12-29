'use strict';
const posteTransport=(()=>{
  const origin=document.querySelector('meta[name=pem-poste]')?.content;
  const direct=location.pathname==='/webmail/'&&new URLSearchParams(location.search).get('route')==='direct';
  const inactive=()=>new Error(tr('请刷新 PEM 页面后再配置 Poste 直连。','Reload the console to configure direct access.'));
  const healthURL=origin+'/pem-mail/webmail/api/health';
  async function diagnose(){
    try{
      const res=await fetch(healthURL,{mode:'cors',credentials:'omit',redirect:'error',cache:'no-store',referrerPolicy:'no-referrer',signal:AbortSignal.timeout(5000)});
      if(res.ok&&res.headers.get('X-PEM-Gateway')==='1'){
        const data=await res.json();
        if(data?.gateway==='PEM'&&data.ok===true)return tr('网关在线，但会话检查失败。请核对反向代理是否放行 OPTIONS、POST 和 X-PEM 请求头。','Gateway online. Check that the proxy allows OPTIONS, POST and X-PEM headers.');
      }
      return tr(`健康检查返回 HTTP ${res.status}，请核对 Poste 的 /pem-mail/ 转发、Host 和网关版本。`,`Health check returned HTTP ${res.status}. Verify the Poste /pem-mail/ route, Host and gateway version.`);
    }catch{
      return tr('无法验证 Poste 网关。请在“直连部署”打开健康检查，核对 HTTPS 证书和 PEM_ORIGIN。','Cannot verify the Poste gateway. Open the health check under Gateway and verify HTTPS and PEM_ORIGIN.');
    }
  }
  async function send(path,options={}){
    const uri=new URL(path,location.origin);
    if(!origin?.startsWith('https://')||!pemSite.id||uri.origin!==location.origin||!/^\/webmail\/api\/[a-z-]+$/.test(uri.pathname)||uri.searchParams.has('slot'))throw inactive();
    const headers=new Headers(options.headers);
    headers.set('X-PEM-Timezone',displayZone);
    headers.set('X-PEM','1');headers.set('X-PEM-Lang',tr('zh','en'));headers.set('X-PEM-Site',pemSite.id);
    if(window.WM?.user)headers.set('X-PEM-User',WM.user);
    let res;
    try{
      res=await fetch(origin+'/pem-mail'+uri.pathname+uri.search,{...options,headers,credentials:'include',redirect:'error',mode:'cors',cache:'no-store',referrerPolicy:'no-referrer'});
    }catch(e){
      if(!direct&&uri.pathname==='/webmail/api/state')throw new Error(await diagnose());
      if(options.signal?.aborted)throw e;
      throw new Error(tr('无法连接 Poste 网关。请在 PEM 的“网络与访问方式”中测试直连或选择 PEM 中转。','Cannot reach the Poste gateway. Test direct access or choose the PEM relay in Network and access.'));
    }
    if(res.headers.get('X-PEM-Gateway')!=='1')throw new Error(tr(`HTTP ${res.status}：缺少 PEM 网关标识，请检查 Poste 的 /pem-mail/ 转发。`,`HTTP ${res.status}: missing PEM gateway header. Check the Poste /pem-mail/ route.`));
    return res;
  }
  async function post(action,body={}){
    const res=await send('/webmail/api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(action==='state'?10000:30000)});
    const data=await res.json().catch(()=>null);
    if(!data||typeof data!=='object')throw new Error(tr('网关响应格式无效，请检查 Poste 的 /pem-mail/ 转发。','Invalid gateway response. Check the Poste /pem-mail/ route.'));
    if(!res.ok||data.error)throw new Error(data.error||`HTTP ${res.status}`);
    return data;
  }
  async function check(server,email){
    if(server!==origin)throw inactive();
    const data=await post('state');
    if(data.site!==pemSite.id)throw new Error(tr('网关站点 ID 不匹配，请核对 PEM_GATEWAY_SITE。','Incorrect gateway site ID. Check PEM_GATEWAY_SITE.'));
    if(typeof data.user!=='string')throw new Error(tr('网关会话响应无效，请核对 PEM 网关版本。','Invalid session response. Check the PEM gateway version.'));
    if(email&&data.user!==email)throw new Error(tr('直连会话不可用，请允许分区 Cookie 或切换到 PEM 中转。','Allow partitioned cookies or switch to the PEM relay.'));
    return data;
  }
  if(direct){
    window.mailSessionStart=()=>{};
    window.mailSessionURL=path=>{
      const url=new URL(path,location.origin);
      if(window.WM?.viewKey)url.searchParams.set('view',WM.viewKey);
      return pemSite.url(url);
    };
    window.mailSessionFetch=async(path,options)=>{
      const response=await send(window.mailSessionURL(path),options);
      if(path.endsWith('/login')&&response.ok)await check(origin,(await response.clone().json()).user);
      return response;
    };
    window.mailSessionBind=data=>data.site===pemSite.id;
    document.addEventListener('click',async event=>{
      const link=event.target.closest('a[download]');
      if(!link||!link.href.startsWith(location.origin+'/webmail/api/'))return;
      event.preventDefault();
      try{
        const result=await send(link.href);
        if(!result.ok)throw new Error((await result.json()).error);
        const disposition=result.headers.get('Content-Disposition')||'';
        const filename=disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
        const a=document.createElement('a');a.href=URL.createObjectURL(await result.blob());
        a.download=(filename?decodeURIComponent(filename):disposition.match(/filename="?([^";]+)/i)?.[1])||'download';
        a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
      }catch(e){WM.notify(e.message);}
    },true);
  }
  return {origin,healthURL,check,post,direct};
})();
