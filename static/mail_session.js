'use strict';
(() => {
  const key=()=>pemSite.key('pem-mail-tab');
  let slot='';
  window.mailSessionStart=()=>{
    const hash=location.hash.match(/^#mail=([a-f0-9]{32})$/);
    if(hash)history.replaceState(history.state,'',location.pathname+location.search);
    slot=hash?.[1]||(pemSite.id&&sessionStorage.getItem(key()))||'';
    if(hash&&pemSite.id)sessionStorage.setItem(key(),slot);
  };
  window.mailSessionURL=path=>{
    const url=new URL(path,location.origin);
    if(url.origin!==location.origin||!url.pathname.startsWith('/webmail/api/'))throw new TypeError();
    if(slot)url.searchParams.set('slot',slot);
    if(window.WM?.viewKey)url.searchParams.set('view',WM.viewKey);
    return pemSite.url(url);
  };
  window.mailSessionFetch=async(path,options={})=>{
    const headers=new Headers(options.headers);
    headers.set('X-PEM-Timezone',displayZone);
    if(pemSite.id)headers.set('X-PEM-Site',pemSite.id);
    if(slot)headers.set('X-PEM-Mailbox',slot);
    if(window.WM?.user)headers.set('X-PEM-User',WM.user);
    const url=new URL(path,location.origin);
    if(window.WM?.viewKey)url.searchParams.set('view',WM.viewKey);
    const response=await fetch(pemSite.url(url),{...options,headers});
    if(slot&&path.endsWith('/logout')){
      sessionStorage.removeItem(key());
      slot='';
    }
    return response;
  };
  window.mailSessionBind=data=>{
    if(!pemSite.bind(data)){
      sessionStorage.removeItem(key());
      return false;
    }
    if(slot&&data.user)sessionStorage.setItem(key(),slot);
    else if(slot){sessionStorage.removeItem(key());slot='';}
    return true;
  };
})();
