'use strict';
(() => {
  function message(field){
    const v=field.validity;
    if(v.customError)return field.validationMessage;
    if(v.badInput)return tr('请输入有效的数值或日期。','Enter a valid number or date.');
    if(v.valueMissing){
      if(field.matches('select,[type=radio],[type=file]'))return tr('请选择一项。','Make a selection.');
      if(field.type==='checkbox')return tr('请勾选此项。','Check this box to continue.');
      if(field.type==='password')return tr('请输入密码或授权码。','Enter a password or authorization code.');
      if(field.type==='email')return tr('请输入邮箱地址。','Enter an email address.');
      return tr('请填写此项。','Fill in this field.');
    }
    if(v.typeMismatch&&field.type==='email')return tr('请输入完整的邮箱地址，例如 name@example.com。','Enter a complete email address, such as name@example.com.');
    if(v.typeMismatch&&field.type==='url')return tr('请输入完整网址，例如 https://mail.example.com。','Enter a full URL, such as https://mail.example.com.');
    if(v.tooShort)return tr(`请至少输入 ${field.minLength} 个字符。`,`Enter at least ${field.minLength} characters.`);
    if(v.tooLong)return tr(`最多允许 ${field.maxLength} 个字符。`,`Enter at most ${field.maxLength} characters.`);
    if(v.rangeUnderflow)return tr(`最小允许值为 ${field.min}。`,`The minimum is ${field.min}.`);
    if(v.rangeOverflow)return tr(`最大允许值为 ${field.max}。`,`The maximum is ${field.max}.`);
    if(v.stepMismatch)return tr(`请按 ${field.step||1} 的步长输入。`,`Use increments of ${field.step||1}.`);
    return tr('请检查输入格式。','Check the input format.');
  }
  const tip=document.createElement('div');
  tip.id='pemFieldError';tip.setAttribute('role','alert');
  let anchor,pending;
  function clear(){
    if(!anchor)return;
    anchor.removeAttribute('aria-invalid');anchor.removeAttribute('aria-errormessage');
    anchor=null;tip.remove();
  }
  function position(){
    if(!anchor)return;
    const r=anchor.getBoundingClientRect(),view=window.visualViewport;
    const x=view?.offsetLeft||0,y=view?.offsetTop||0,w=view?.width||document.documentElement.clientWidth,h=view?.height||innerHeight;
    if(!r.width||r.bottom<y||r.top>y+h)return clear();
    tip.style.maxWidth=Math.max(0,w-20)+'px';
    const top=r.bottom+8+tip.offsetHeight<=y+h-8?r.bottom+8:r.top-tip.offsetHeight-8;
    tip.style.left=Math.max(x+10,Math.min(r.left,x+w-tip.offsetWidth-10))+'px';
    tip.style.top=Math.max(y+8,Math.min(top,y+h-tip.offsetHeight-8))+'px';
  }
  document.addEventListener('invalid',event=>{
    event.preventDefault();
    if(pending)return;
    pending=event.target;
    requestAnimationFrame(()=>{
      const field=pending;pending=null;clear();
      if(!field.isConnected||field.validity.valid)return;
      const control=field.nextElementSibling?.matches('.choice')?field.nextElementSibling:field;
      const host=field.closest('dialog')||document.body;
      control.focus({preventScroll:true});control.scrollIntoView({block:'nearest',inline:'nearest'});
      anchor=control.getClientRects().length?control:field.form||host;
      anchor.setAttribute('aria-invalid','true');anchor.setAttribute('aria-errormessage',tip.id);
      tip.textContent=message(field);host.append(tip);position();
    });
  },true);
  for(const name of ['input','change','reset','pointerdown','close','focusin'])document.addEventListener(name,clear,true);
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&anchor){e.preventDefault();clear();}},true);
  document.addEventListener('scroll',position,true);
  window.addEventListener('resize',position);
  window.visualViewport?.addEventListener('resize',position);
  window.visualViewport?.addEventListener('scroll',position);
})();
