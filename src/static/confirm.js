'use strict';
function promptDialog(title,message,controls,setup){
  if($('.prompt-dialog'))return Promise.resolve(false);
  closeChoices(true);
  const previous=document.activeElement,box=document.createElement('dialog');
  box.className='prompt-dialog';
  box.setAttribute('aria-labelledby','promptTitle');
  box.setAttribute('aria-describedby','promptText');
  box.innerHTML=`<div class="dialog-scroll" tabindex="0"><h2 id="promptTitle">${esc(title)}</h2><p id="promptText"></p>${controls}</div>`;
  box.querySelector('p').textContent=message;
  document.body.append(box);
  return new Promise(resolve=>{
    box.onclose=()=>{
      box.remove();
      if(previous?.isConnected)previous.focus({preventScroll:true});
      resolve(box.returnValue==='ok');
    };
    box.querySelector('[data-cancel]').onclick=()=>box.close();
    setup(box);
    box.showModal();
  });
}
async function ask(message){
  return promptDialog(tr('确认操作','Confirm action'),message,
    `<div class="row"><button type="button" autofocus data-cancel>${tr('取消','Cancel')}</button><button type="button" class="primary">${tr('确认','Confirm')}</button></div>`,
    box=>box.querySelector('.primary').onclick=()=>box.close('ok'));
}
async function reauthenticate(){
  const {key,password,keyFirst}=signInMethods(),admin=state.manager;
  const keyButton=key?`<button type="button" class="wide${keyFirst?' primary':''}" data-key-login ${keyFirst?'autofocus':''}>${icon('key')}${tr('使用通行密钥验证','Verify with a passkey')}</button>`:'';
  const message=tr(`已超过 ${state.reauthMinutes} 分钟的复核有效期。请验证 PEM 本地账户 ${admin}，通过后将继续本次操作。`,`Your verification has expired (${state.reauthMinutes} min). Verify local PEM account ${admin} to continue.`);
  return promptDialog(tr('再次验证身份','Verify your identity'),message,`
    ${keyFirst?keyButton:''}
    ${password?`<form method="post" data-1p-ignore="true">${input(tr('PEM 登录密码','PEM password'),'password','password','',`required ${keyFirst?'':'autofocus'} autocomplete="off"`)}
      ${hint(tr('连续两次密码错误将封禁当前 IP。','Two consecutive incorrect passwords will block this IP.'))}${submit(tr('验证并继续','Verify and continue'))}</form>`:''}
    ${keyFirst?'':keyButton}
    <div class="feedback" role="alert"></div><button type="button" class="wide" data-cancel>${tr('取消','Cancel')}</button>`,box=>{
      const form=box.querySelector('form'),key=box.querySelector('[data-key-login]'),feedback=box.querySelector('.feedback');
      const controller=new AbortController();
      box.addEventListener('close',()=>controller.abort(),{once:true});
      async function verify(useKey){
        const controls=box.querySelectorAll('input,button:not([data-cancel])');
        if(box.querySelector(':disabled'))return;
        controls.forEach(el=>el.disabled=true);feedback.textContent='';
        try{
          if(useKey)await passkey('verify',undefined,controller.signal);
          else {
            const password=form.elements.password.value;
            form.elements.password.value='';
            await api('verify',{admin,password},controller.signal);
          }
          if(box.open)box.close('ok');
        }catch(e){
          if(!box.open)return;
          controls.forEach(el=>el.disabled=false);
          feedback.textContent=errorText(e);
          if(useKey)key.focus();else form.elements.password.select();
        }
      }
      if(form)form.onsubmit=e=>{e.preventDefault();e.stopPropagation();verify(false);};
      if(key)key.onclick=()=>verify(true);
    });
}
