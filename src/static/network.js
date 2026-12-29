'use strict';
function networkKey(){
  return 'pem-transport:'+JSON.stringify([state.site,state.server,state.manager]);
}
function networkModes(){
  return [['server',tr('通过 PEM 中转','Via PEM')],['direct',tr('浏览器直连 Poste · PEM 界面','Browser to Poste · PEM interface')]];
}
function networkMode(){
  try{if(state.network?.gatewayEnabled&&localStorage.getItem(networkKey())==='direct')return 'direct';}catch{}
  return 'server';
}
function webmailURL(mode=networkMode()){
  return pemSite.url(mode==='direct'?'/webmail/?route=direct':'/webmail/');
}
function proxyModes(){
  return [['off',tr('不使用代理','No proxy')],['system',tr('使用 PEM 服务器系统代理','Use PEM system proxy')],['custom',tr('指定 HTTP CONNECT 代理','Custom HTTP CONNECT proxy')]];
}
function networkPanel(){
  if(!state.site)return '';
  const label=(modes,val)=>modes.find(([key])=>key===val)?.[1]||modes[0][1];
  return `<section class="panel" id="networkCard"><h2>${icon('globe')}${tr('网络与访问方式','Network and access')}</h2>
    <div class="item">WebMail ${stamp(label(networkModes(),networkMode()),'neutral')}</div>
    <div class="item">${tr('出站代理','Outbound proxy')} ${stamp(label(proxyModes(),state.network?.proxyMode),'neutral')}</div>
    ${opButton(tr('配置网络路径','Configure network route'),'network','wide')}</section>`;
}
function gatewayCommands(copy){
  const args=['docker run -d --name pem-gateway-'+state.site+' --restart unless-stopped',
    '--cap-drop=ALL --security-opt=no-new-privileges --read-only --tmpfs /tmp:size=32m,noexec,nosuid',
    '-p 127.0.0.1:8791:8787 -v pem-gateway-'+state.site+':/var/lib/posteemailmanager',
    `-e PEM_ORIGIN='${location.origin}' -e PEM_GATEWAY_POSTE='${state.server}' -e PEM_GATEWAY_SITE=${state.site}`];
  for(const key of ['imap','smtp']){
    const prefix='PEM_'+key.toUpperCase()+'_';
    const host=state[key+'Host'];if(!/^[A-Za-z0-9.:-]+$/.test(host))return null;
    args.push(`-e ${prefix}HOST=${host} -e ${prefix}PORT=${Number(state[key+'Port'])} -e ${prefix}SECURITY=${state[key+'Security']==='starttls'?'starttls':'tls'}`);
  }
  if(copy)args.push('-e PEM_GATEWAY_COPY_SENT=true');
  args.push(`${PEM_IMAGE} gateway`);
  return {gateway:args.join(' \\\n  '),caddy:'handle_path /pem-mail/* {\n    reverse_proxy 127.0.0.1:8791 {\n        header_up X-PEM-Client-IP {remote_host}\n    }\n}'};
}
function bindNetwork(view){
  const button=view.querySelector('[data-op=network]');
  if(!button)return;
  function update(){
    if(!view.isConnected)return;
    button.closest('section').outerHTML=networkPanel();bindNetwork(view);
    document.querySelectorAll('a.webmail').forEach(link=>link.href=webmailURL());
  }
  button.onclick=()=>{
    const config=state.network||{},key=networkKey();
    const ready=location.protocol==='https:'&&state.server?.startsWith('https://')&&state.server!==location.origin&&state.webmailEnabled;
    const prerequisite=tr('请启用 WebMail，并为 PEM 与 Poste 使用两个独立的 HTTPS 地址。','Enable WebMail and use separate HTTPS origins for PEM and Poste.');
    const relay=opButton(tr('改用 PEM 中转并保存','Save and use PEM relay'),'saveRelay');
    const root=settingsDialog(tr('网络与访问方式','Network and access'),`
      <section data-pane="route"><form id="accessRoute">${choose(tr('WebMail 网络路径','WebMail network route'),'route',networkModes(),networkMode())}
      <div id="routeDescription"></div>
      <div id="directActions" hidden>${opButton(tr('查看部署与诊断','Setup and diagnostics'),'showGateway')} ${relay}</div>
      ${hint(tr('按浏览器和 Poste 站点保存，两个模式使用同一套 PEM 界面。','Saved for this browser and Poste site. Both paths use the PEM interface.'))}
      ${submit(tr('保存访问方式','Save route'))}</form></section>
      <section data-pane="proxy"><form id="proxyRoute">${choose(tr('PEM 服务器出站代理','PEM outbound proxy'),'mode',proxyModes(),config.proxyMode||'off')}
      ${opField(tr('代理地址','Proxy address'),'address',config.proxyAddress||'','maxlength="320" placeholder="http://proxy.example.com:3128" autocomplete="off"')}
      <div id="proxyDescription"></div>${hint(tr('应用于当前 Poste 的管理接口、后台同步和 PEM 中转的 IMAP / SMTP。直连使用浏览器所在系统的网络设置。','Applies to the admin API, sync, and relayed IMAP / SMTP for this server. Direct mode follows the browser’s OS settings.'))}
      ${submit(tr('保存代理设置','Save proxy'))}</form></section>
      <section data-pane="deployGateway"><div class="between"><strong>${esc(state.server)}</strong>${stamp(config.gatewayEnabled?tr('入口已启用','Enabled'):tr('待对接','Pending'),'neutral')}</div>
      ${ready?hint(tr('1. 在 Poste 主机用下方 Docker 命令启动独立网关。核对镜像标签、收发主机和证书。','1. Run the Docker command below on the Poste host. Verify the image tag, mail hosts and certificates.'))+
        hint(tr('2. 在 Poste 的 HTTPS 站点添加下方 Caddy 规则，置于默认转发之前并重载。保留 Host，去掉 /pem-mail/ 前缀。','2. Add the Caddy rule before the default handler on the Poste HTTPS site and reload. Preserve Host and strip /pem-mail/.'))+
        hint(tr('3. 测试通过后回到“网络路径”保存直连。','3. Test direct access, then save it under Route.')):hint(prerequisite)}
      ${opButton(tr('测试直连','Test direct access'),'gatewayCheck')} ${relay}
      ${ready&&state.server===posteTransport.origin?`<a href="${esc(posteTransport.healthURL)}" target="_blank" rel="noopener noreferrer">${tr('打开网关健康检查','Open gateway health check')}</a>
      ${hint(tr(`应显示 gateway: PEM、ok: true。若出现 Poste 页面或 404，请检查转发；502 请检查 127.0.0.1:8791 和容器。健康正常但测试失败时，核对 PEM_ORIGIN=${location.origin}、PEM_GATEWAY_SITE=${state.site}。`,`Expect gateway: PEM and ok: true. For Poste HTML or 404 check routing; for 502 check the container and 127.0.0.1:8791. If healthy but the test fails, check PEM_ORIGIN=${location.origin} and PEM_GATEWAY_SITE=${state.site}.`))}`:''}
      <form id="gatewayExample" ${ready?'':'hidden'}>${opCheck(tr('Poste 已经自动保存已发送副本','Poste already saves sent messages'),'copy')}
      ${configBlock('Docker','gateway')}${configBlock('Caddy','caddy')}</form>
      ${config.gatewayEnabled?opButton(tr('关闭本站直连入口','Disable this site’s direct route'),'gatewayOff','danger'):''}
      ${hint(tr('部署后在网络路径中选择直连并保存。关闭入口后，若要停止已运行的网关，请在 Poste 服务器停止该容器。','Select the direct route after deployment. To take the gateway offline, stop its container on the mail server.'))}</section>`,
      {route:tr('网络路径','Route'),proxy:tr('系统代理','System proxy'),deployGateway:tr('直连部署','Gateway')});
    const form=root.querySelector('#accessRoute'),route=form.elements.route,proxy=root.querySelector('#proxyRoute'),mode=proxy.elements.mode;
    route.onchange=()=>{
      const direct=route.value==='direct';
      settingsMessage(root,'');
      form.querySelector('#directActions').hidden=!direct;
      root.querySelector('#routeDescription').innerHTML=direct?`<code>${tr('本机 → PEM（页面） · 本机 → Poste 网关（邮件）','Browser → PEM (UI) · Browser → Poste gateway (mail)')}</code>`+
        hint(ready?tr('浏览器需要独立的 PEM 网关才能访问 IMAP 和 SMTP。请先在 Poste 部署网关并配置 /pem-mail/ 转发，再用邮箱密码登录。未部署或需要管理员代登录、Sieve 编辑时，请用 PEM 中转。','Browsers need a PEM gateway for IMAP and SMTP. Deploy it on Poste and route /pem-mail/ before signing in with a mailbox password. Use the PEM relay without a gateway or for delegated login and Sieve.'):prerequisite):
        `<code>${tr('本机 → PEM → Poste','Browser → PEM → Poste')}</code>`+hint(tr('PEM 连接 Poste 并缓存邮件，支持管理员代登录。','PEM connects to Poste, caches messages and supports delegated sign-in.'));
    };
    mode.onchange=()=>{
      const field=proxy.elements.address;field.required=mode.value==='custom';field.disabled=!field.required;field.closest('label').hidden=field.disabled;
      root.querySelector('#proxyDescription').textContent=mode.value==='system'?tr(`系统代理${config.systemAvailable?'已检测到':'未配置'} · PEM_SYSTEM_PROXY 或 HTTPS_PROXY，遵循 NO_PROXY。`,`System proxy ${config.systemAvailable?'detected':'unconfigured'} · PEM_SYSTEM_PROXY or HTTPS_PROXY, respects NO_PROXY.`):
        mode.value==='custom'?tr('保存前将验证代理到 Poste 的 HTTPS 连接。请使用允许收发端口的 HTTP CONNECT 代理。','PEM verifies HTTPS via the proxy before saving. Allow mail ports on the CONNECT proxy.'):'';
    };
    mode.onchange();route.onchange();
    bindGenerator(root.querySelector('#gatewayExample'),data=>gatewayCommands(data.copy==='on'));
    const active=()=>root.isConnected&&dialog.open&&key===networkKey();
    const showGateway=()=>dialog.querySelector('.settings-tabs [data-op=deployGateway]').click();
    form.querySelector('[data-op=showGateway]').onclick=showGateway;
    let attempt=0;
    route.addEventListener('change',()=>attempt++);
    async function check(){
      const current=++attempt;
      settingsMessage(root,tr('正在验证网关…','Checking gateway…'));
      try{
        if(!ready)throw new Error(prerequisite);
        await posteTransport.check(state.server);
      }catch(e){
        if(active()&&attempt===current){showGateway();settingsMessage(root,errorText(e),true);}
        return false;
      }
      if(!active()||attempt!==current)return false;
      settingsMessage(root,tr('Poste 网关和站点验证通过。','Poste gateway and site verified.'));
      return true;
    }
    root.querySelector('[data-op=gatewayCheck]').onclick=check;
    const off=root.querySelector('[data-op=gatewayOff]');
    if(off)off.onclick=async()=>{
      attempt++;root.inert=true;
      try{
        const result=await api('network',{kind:'gateway',enabled:false});
        if(!active())return;
        state.network=result;localStorage.removeItem(key);update();dialog.close();
      }catch(e){settingsMessage(root,errorText(e),true);}
      finally{root.inert=false;}
    };
    function saveRoute(value){
      if(!active())return;
      try{localStorage.setItem(key,value);}
      catch{throw new Error(tr('请允许 PEM 使用浏览器存储后再保存。','Allow browser storage for PEM before saving.'));}
      update();dialog.close();notify(tr('网络路径已保存。','Network route saved.'));
    }
    root.querySelectorAll('[data-op=saveRelay]').forEach(btn=>btn.onclick=()=>{
      attempt++;
      try{saveRoute('server');}catch(e){settingsMessage(root,errorText(e),true);}
    });
    handleForm(form,async data=>{
      if(data.route==='server')return saveRoute('server');
      if(data.route!=='direct'||!await check()||route.value!=='direct')return;
      root.inert=true;
      try{
        if(!config.gatewayEnabled){
          const result=await api('network',{kind:'gateway',enabled:true});
          if(!active())return;
          if(!result?.gatewayEnabled)throw new Error(tr('PEM 未启用直连入口。','PEM did not enable direct access.'));
          state.network=result;
        }
        saveRoute('direct');
      }finally{root.inert=false;}
    });
    handleForm(proxy,async data=>{
      state.network=await api('network',{kind:'proxy',mode:data.mode,address:data.address||''});
      update();dialog.close();notify(tr('代理设置已保存。','Proxy settings saved.'));
    });
  };
}
async function directMailbox(email){
  const current=serial,server=state.server;
  const session=await posteTransport.check(server);
  if(current!==serial||dialog.open)return;
  if(session.user===email)return openReadyMail(webmailURL());
  modal(tr('直连 Poste','Direct mailbox login'),`<form id="gatewayLogin" method="post" autocomplete="off"><strong>${esc(email)}</strong>
    ${hint(tr(`通过 ${server} 的 HTTPS 网关验证邮箱密码，登录后将切换当前直连邮箱。`,`Sign in through the HTTPS gateway at ${server}. This switches the current direct mailbox.`))}
    ${input(tr('邮箱密码','Mailbox password'),'password','password','','required maxlength="1024" autocomplete="off"')}${submit(tr('登录 WebMail','Sign in to WebMail'))}</form>`);
  handleForm($('#gatewayLogin'),async ({password},form)=>{
    form.reset();await posteTransport.post('login',{email,password});
    if(window.BroadcastChannel){
      const events=new BroadcastChannel(pemSite.key('pem-mail-events-direct'));
      events.postMessage('session');events.close();
    }
    await posteTransport.check(server,email);
    if(current!==serial||!form.isConnected||!dialog.open)return;
    dialog.close();openReadyMail(webmailURL());
  });
}
