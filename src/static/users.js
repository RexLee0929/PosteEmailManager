'use strict';
const readOnlyFields='form:not(#managerPassword,#register,#languageSettings,#listOptions,#timezoneSettings,#search,.doctor form,.prompt-dialog form,#collectorConfig,#gatewayExample)';
function lockReadOnlyFields(root){
  if(document.body.dataset.role!=='tester')return;
  for(const field of root.querySelectorAll('input,textarea,select')){
    if(!field.closest(readOnlyFields)||field.id==='siteSelect'||field.type==='search')continue;
    if(['checkbox','radio','select-one','select-multiple'].includes(field.type)){
      if(!field.disabled)field.disabled=true;
    }else if(!field.readOnly)field.readOnly=true;
  }
}
new MutationObserver(records=>{
  if(document.body.dataset.role!=='tester')return;
  for(const entry of records)if(entry.addedNodes.length&&entry.target instanceof Element)lockReadOnlyFields(entry.target);
}).observe(document.body,{childList:true,subtree:true});
function roleLabel(role){
  return {admin:tr('系统管理员','System administrator'),tester:tr('测试员 · 只读','Tester · read only'),user:tr('用户 · 暂未开放','User · unavailable')}[role];
}
function userPanel(){
  return `<section class="panel"><div class="between"><h2>${tr('后台账户','Console accounts')}</h2>${stamp(roleLabel(state.role),state.readOnly?'neutral':'ok')}</div>
    <strong>${esc(state.manager)}</strong>${hint(tr('系统管理员管理所有邮局。测试员可查看所有邮局的资料、日志、隔离邮件预览和配置，仅能管理自己的登录凭据。用户角色暂未开放。','Administrators manage every server. Testers can inspect all servers, logs, quarantine previews and settings, and manage their own credentials. The user role is unavailable.'))}
    ${button(tr('账户列表','Accounts'),'users','security','wide')}</section>`;
}
async function userList(){
  const {users}=await api('users');
  modal(tr('后台账户','Console accounts'),`<section id="consoleUsers">${state.readOnly?'':opButton(tr('添加账户','Add account'),'create','primary')}
    ${users.map((u,i)=>`<div class="item" data-user="${i}"><div><strong>${esc(u.email)}</strong><small>${roleLabel(u.role)} ${u.primary?tr(' · 初始账户',' · Initial account'):''}</small>${u.enabled?'':stamp(tr('已停用','Disabled'),'critical')}</div>
      ${state.readOnly||u.primary||u.email===state.manager?'':`<div class="row">${opButton(tr('更改角色','Change role'),'role')}${opButton(tr('重置凭据','Reset credentials'),'reset')}${opButton(u.enabled?tr('停用','Disable'):tr('启用','Enable'),u.enabled?'disable':'enable')}${opButton(tr('删除','Delete'),'delete','danger')}</div>`}</div>`).join('')}</section>`);
  const root=$('#consoleUsers');
  root.onclick=async event=>{
    const btn=event.target.closest('[data-op]');if(!btn||state.readOnly||btn.disabled)return;
    const action=btn.dataset.op, user=users[btn.closest('[data-user]')?.dataset.user];
    const title=btn.textContent;
    if(['create','role','reset'].includes(action)){
      const choices=['tester','admin'].map(role=>[role,roleLabel(role)]);
      modal(title,`<form id="userEdit" method="post" autocomplete="off">
        ${user?`<strong>${esc(user.email)}</strong>`:input(tr('登录邮箱','Sign-in email'),'email','email','name@example.com','required maxlength="254"')}
        ${action==='reset'?hint(tr('会注销该账户的全部会话并移除已绑定的通行密钥。','Ends all sessions and removes passkeys for this account.')):choose(tr('角色','Role'),'role',choices,user?.role||'tester')}
        ${action==='role'?hint(tr('更改角色后该账户需要重新登录。','Changing roles signs the account out.')):input(tr('新密码','New password'),'password','password',tr('12 至 256 个字符','12 to 256 characters'),'required minlength="12" maxlength="256" autocomplete="new-password"')+input(tr('确认密码','Confirm password'),'confirm','password','','required autocomplete="new-password"')}
        <div class="row">${submit(title)}${button(tr('取消','Cancel'),'users')}</div></form>`);
      handleForm($('#userEdit'),async d=>{
        if(d.password!==d.confirm)throw new Error(tr('两次输入的密码不一致。','Passwords do not match.'));
        const email=user?.email||d.email.trim();
        if(!await ask(`${title} · ${email}${d.role?' · '+roleLabel(d.role):''}？`))return;
        await api('users',{action,email,role:d.role,password:d.password});await userList();
      });
      return;
    }
    if(!user||!await ask(`${title} · ${user.email}？`))return;
    const unlock=lockButton(btn);
    try{await api('users',{action,email:user.email});await userList();}catch(e){failure(e);}finally{unlock();}
  };
}
