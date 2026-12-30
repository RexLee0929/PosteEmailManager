(() => {
  'use strict';

  const WM=window.WM, limit=12*1024*1024;
  const esc=value=>WM.esc(String(value??''));
  const icon=id=>WM.icon(id);
  const size=n=>n>=1048576?`${(n/1048576).toFixed(2)} MiB`:n>=1024?`${(n/1024).toFixed(1)} KiB`:`${n} B`;
  const button=(action,label,symbol='',style='')=>`<button type="button" data-mr="${action}" class="${style}">${symbol?icon(symbol):''}${label}</button>`;
  const attachment=(m,a)=>'/webmail/api/attachment?'+new URLSearchParams({folder:m.folder,uid:m.uid,validity:m.validity,index:a.index});
  const downloadURL=path=>window.mailSessionURL?window.mailSessionURL(path):path;
  const fileLabel=a=>`${icon('audit')}<bdi>${esc(a.name)}</bdi><small>${size(Number(a.size))}</small>`;
  const overLimit=()=>tr('附件总大小不能超过 12 MiB','Attachments cannot exceed 12 MiB in total');

  function addresses(value) {
    const result=[];
    for (const part of String(value||'').match(/(?:"(?:\\.|[^"\\])*"|<[^<>]*>|[^,;"<])+/g)||[]) {
      const addr=(part.match(/<([^<>]+)>/)?.[1]||part).trim();
      if (/^[^\s@<>,;:]+@[^\s@<>,;:]+$/.test(addr)) result.push(addr);
    }
    return result;
  }

  function person(raw) {
    const match=raw.match(/^(?:(?:"((?:\\.|[^"\\])*)"|([^<>"@]*))\s*<([^\s<>@,;]+@[^\s<>@,;]+)>|([^\s<>@,;]+@[^\s<>@,;]+))$/);
    if (!match) return {label:raw||'—',address:'',domain:''};
    const name=(match[1]?.replace(/\\(.)/g,'$1')||match[2]||'').trim();
    const address=match[3]||match[4], domain=address.split('@')[1].toLowerCase();
    return {label:name||address,address,domain};
  }
  WM.people=value=>splitAddresses(value).map(person);

  const misses=new Map();
  async function externalAvatar(target,{address,domain}) {
    const {avatarSource:source}=WM.prefs, owner=WM.user;
    const allowed=()=>target.isConnected && owner && WM.user===owner && WM.prefs.showAvatars===true && WM.prefs.avatarSource===source;
    if (!address || address.length>254 || !allowed()) return;
    function image(url) {
      if (!allowed() || misses.get(url)>Date.now()) return false;
      const img=new Image();
      img.alt=''; img.referrerPolicy='no-referrer'; img.decoding='async'; img.fetchPriority='low';
      if (target.closest('.wm-message')) img.loading='lazy';
      img.className='mr-avatar-pending';
      img.onload=()=>{
        if (!allowed() || !img.naturalWidth) return img.remove();
        img.className='mr-avatar';
        target.replaceWith(img);
      };
      img.onerror=()=>{
        img.remove();
        if (!allowed()) return;
        if (misses.size>=128) misses.delete(misses.keys().next().value);
        misses.set(url,Date.now()+120000);
      };
      target.prepend(img);
      img.src=url;
      return true;
    }
    if (source==='duckduckgo') {
      if (!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:(?:co|com|org|net)\.[a-z]{2}|[a-z]{2,63})$/.test(domain)) return;
      if (/\.(?:local|internal|lan|test|invalid|example|localhost|onion|arpa|home)$/.test(domain)) return;
      image(`https://icons.duckduckgo.com/ip3/${domain}.ico`);
    } else if (['gravatar','libravatar'].includes(source) && window.crypto?.subtle) {
      const bytes=new TextEncoder().encode(address.toLowerCase());
      const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
      const host=source==='libravatar'?'seccdn.libravatar.org':'gravatar.com';
      image(`https://${host}/avatar/${hash}?s=120&d=404&r=g`);
    }
  }

  const avatarPeople=new WeakMap();
  const first=value=>value.normalize('NFC').match(/[\p{L}\p{N}]/u)?.[0];
  WM.senderAvatar=(target,people=avatarPeople.get(target))=>{
    avatarPeople.set(target,people);
    target.querySelector('.mr-avatar')?.remove();
    const {label='',address=''}=people[0]||{};
    const initial=first(label===address?'':label)||first(address.split('@')[0])||'?';
    const avatar=document.createElement('span');
    avatar.className='mr-avatar mr-initial';
    avatar.setAttribute('aria-hidden','true');
    avatar.textContent=Array.from(initial.toUpperCase())[0];
    target.prepend(avatar);
    if (WM.prefs.showAvatars===true && people.length===1) externalAvatar(avatar,people[0]).catch(()=>{});
  };

  function contact({label,address}) {
    const name=label!==address?`<bdi>${esc(label)}</bdi>`:'';
    const email=address?`<bdi class="mr-email" dir="ltr">${esc(address)}</bdi>`:'';
    return `<span class="mr-contact">${name}${email}</span>`;
  }

  function recipients(m,all) {
    const mine=new Set([WM.user,...WM.identities.map(i=>i.email)].map(s=>s.toLowerCase()));
    const seen=new Set();
    const unique=list=>list.filter(addr=>{
      const key=addr.toLowerCase();
      if (seen.has(key)||mine.has(key)) return false;
      seen.add(key);
      return true;
    });
    const reply=addresses(m.replyTo);
    let to=unique(reply.length?reply:addresses(m.sender));
    if (!to.length) to=unique(addresses(m.to));
    const cc=all?unique([...addresses(m.to),...addresses(m.cc)]):[];
    return {to:to.join(', '),cc:cc.join(', ')};
  }

  function webURL(value) {
    if (!value || value.length>4096 || !/^https?:\/\/[^/?#@]+(?:[/?#]|$)/i.test(value) || /[\s\p{C}<>"\\]/u.test(value)) return '';
    try {
      const url=new URL(value);
      return url.hostname&&!url.username&&!url.password?url.href:'';
    } catch { return ''; }
  }

  function externalLink(anchor,url) {
    anchor.href=url;
    anchor.target='_blank';
    anchor.rel='noopener noreferrer';
    anchor.referrerPolicy='no-referrer';
    anchor.title=url;
  }

  function linkText(node,links) {
    const text=node.data, parts=document.createDocumentFragment();
    const pattern=/(?<![a-z0-9_@./-])(?:https?:\/\/|www\.)[^\s<>"'`，。！？、；：…（）【】《》「」『』“”‘’]+/gi;
    let start=0;
    for (const match of text.matchAll(pattern)) {
      if (match[0].length>4096) continue;
      let label=match[0].replace(/[.,;:!?]+$/,'');
      for (const [open,close] of ['()','[]','{}']) {
        const excess=label.split(close).length-label.split(open).length;
        for (let i=0;i<excess && label.endsWith(close);i++) label=label.slice(0,-1);
      }
      const url=webURL(/^www\./i.test(label)?'https://'+label:label);
      if (!url) continue;
      const anchor=document.createElement('a');
      externalLink(anchor,url);
      anchor.dir='ltr';
      anchor.textContent=label;
      parts.append(text.slice(start,match.index),anchor);
      start=match.index+label.length;
      links?.add(url);
    }
    if (start) node.replaceWith(parts,text.slice(start));
  }

  function content(m,reading=false) {
    if (!m.html) return {text:m.text||''};
    const tpl=document.createElement('template');
    tpl.innerHTML=m.html;
    const root=tpl.content;
    root.querySelectorAll('meta,base,link,script,iframe,frame,object,embed,svg,math,form,template,noscript').forEach(el=>el.remove());
    const links=new Set();
    root.querySelectorAll('a,area').forEach(el=>{
      const url=webURL(el.getAttribute('href'));
      for (const key of ['href','ping','download','attributionsrc','target','rel']) el.removeAttribute(key);
      if (reading && url) {
        externalLink(el,url);
        links.add(url);
      }
    });
    if (reading) {
      const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
      const nodes=[];
      while (walker.nextNode()) {
        const node=walker.currentNode;
        if (/(?:https?:\/\/|www\.)/i.test(node.data) && !node.parentElement?.closest('a,style,title,textarea')) nodes.push(node);
      }
      for (const node of nodes) linkText(node,links);
    }
    const remote=!!root.querySelector('img[src^="https:" i]');
    const html=tpl.innerHTML;
    if (m.text?.trim()) return {html,text:m.text,links:[...links],remote};
    root.querySelectorAll('style,title').forEach(el=>el.remove());
    root.querySelectorAll('br,p,div,li,tr,h1,h2,h3,h4,h5,h6,blockquote').forEach(el=>el.after('\n'));
    const text=root.textContent.replace(/\n{3,}/g,'\n\n').trim();
    return {html,text,links:[...links],remote};
  }

  function showHtml(frame,html,remote,font) {
    if(!remote){
      const template=document.createElement('template');
      template.innerHTML=html;
      template.content.querySelectorAll('img[src^="https:" i]').forEach(img=>img.replaceWith(img.alt||''));
      html=template.innerHTML;
    }
    const policy=`default-src 'none'; script-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; style-src 'unsafe-inline'; img-src data:${remote?' https:':''}`;
    frame.srcdoc=`<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="referrer" content="no-referrer"><style>
      body{margin:0;color:#243730;background:white;overflow-wrap:anywhere;font:${font}px/1.65 system-ui,sans-serif}
      a[href]{color:#087863;overflow-wrap:anywhere;text-decoration:underline;text-underline-offset:.18em}
      img,table,video{max-width:100%}img{height:auto}pre{white-space:pre-wrap}blockquote{border-left:3px solid #ccded7;margin-inline:0;padding-left:1em}
      </style></head><body>${html}</body></html>`;
  }

  const prepared=new WeakMap();
  WM.open=function(m,row={}) {
    const reader=document.getElementById('reader');
    const body=prepared.get(m)||content(m,true), prefs=WM.prefs;
    if (body.html) prepared.set(m,body);
    const font=Math.min(32,Math.max(12,Number(prefs.fontSize)||16));
    const sender=addresses(m.sender)[0], people=WM.people(m.sender);
    const draft=row?.draft||m.draft||/(^|[./])(drafts?|草稿箱?)$/i.test(m.folder);
    const download='/webmail/api/export?'+new URLSearchParams({folder:m.folder,uids:m.uid,validity:m.validity});
    const meta=(title,value)=>value?`<dt>${title}</dt><dd>${WM.people(value).map(contact).join(' ')}</dd>`:'';
    let html=!!body.html&&prefs.preferHtml!==false, remote=prefs.remote===true;
    reader.innerHTML=`<article class="mr-read">
      <div class="mr-bar">
        ${button('back',tr('返回','Back'),'arrow','mr-back')}
        ${draft?button('edit',tr('编辑草稿','Edit draft'),'edit','primary'):''}
        ${button('reply',tr('回复','Reply'),'redirect','mr-reply')}
        ${button('all',tr('全部回复','Reply all'))}
        ${button('forward',tr('转发','Forward'),'arrow')}
      </div>
      <div class="mr-main">
        <h2 dir="auto">${esc(m.subject||tr('无主题','No subject'))}</h2>
        <div class="mr-who">
          <strong>${people.map(contact).join(' ')||'—'}</strong><time>${esc(time(m.date))}</time></div>
        <dl>${meta(tr('收件人','To'),m.to)}${meta(tr('抄送','Cc'),m.cc)}${meta(tr('回复至','Reply-To'),m.replyTo)}</dl>
        <div class="mr-tools">
          ${body.html?button('format',''):''}
          <a href="${esc(downloadURL(download))}" download>${tr('下载原文','Download .eml')}</a>
          ${sender?button('block',tr('屏蔽发件人','Block sender')):''}
        </div>
        ${m.headers?`<details ${prefs.showHeaders?'open':''}><summary>${tr('原始信头','Raw headers')}</summary><pre>${esc(m.headers)}</pre></details>`:''}
        ${m.attachments?.length?`<div class="mr-files">${m.attachments.map(a=>`<a href="${esc(downloadURL(attachment(m,a)))}" download title="${esc(a.type)}">${fileLabel(a)}</a>`).join('')}</div>`:''}
        ${m.encrypted?`<div class="mr-note">${icon('internal')}${tr('加密邮件，可下载原文在本地解密。','Encrypted message. Download the original to decrypt locally.')}</div>`:''}
        <section class="mr-body"></section>
        ${body.links?.length?`<details><summary>${tr('邮件中的网址','Links in message')} · ${body.links.length}</summary>${body.links.map(url=>`<a class="mr-link" dir="ltr" href="${esc(url)}" rel="noopener noreferrer" target="_blank">${esc(url)}</a>`).join('')}</details>`:''}
      </div></article>`;
    reader.scrollTop=0;
    const root=reader.querySelector('.mr-read'), area=root.querySelector('.mr-body');
    WM.senderAvatar(root.querySelector('.mr-who'),people);
    const control=key=>root.querySelector(`[data-mr="${key}"]`);
    function render() {
      if (body.html) control('format').textContent=html?tr('查看纯文本','Plain text'):tr('查看 HTML','View HTML');
      if (!html) {
        const plain=document.createElement('div');
        plain.className='mr-plain';
        plain.dir='auto';
        plain.style.fontSize=font+'px';
        plain.textContent=body.text||tr('无正文','No message body');
        linkText(plain.firstChild);
        area.replaceChildren(plain);
        return;
      }
      area.innerHTML=`${body.remote&&!remote?`<div class="mr-note">${icon('security')}<span>${tr('已拦截远程图片','Remote images blocked')}</span>${button('load',tr('本次加载','Load once'))}</div>`:''}
        <iframe sandbox="${body.links.length?'allow-popups allow-popups-to-escape-sandbox':''}" referrerpolicy="no-referrer" title="${tr('邮件正文','Message body')}"></iframe>`;
      showHtml(area.querySelector('iframe'),body.html,remote,font);
    }
    render();
    root.onclick=async event=>{
      const btn=event.target.closest('button[data-mr]');
      if (!btn) return;
      const action=btn.dataset.mr;
      if (action==='back') return WM.back();
      if (action==='format') { html=!html; return render(); }
      if (action==='load') { remote=true; return render(); }
      if (action==='edit') return WM.compose({draft:m});
      if (action==='block') {
        if (!await WM.ask(tr(`将来自 ${sender} 的邮件直接送至垃圾邮件？`,`Send mail from ${sender} directly to Junk?`))) return;
        btn.disabled=true;
        try {
          WM.acceptRules(await WM.api('block',{sender}));
          btn.textContent=tr('已屏蔽','Blocked');
          WM.notify(tr('已屏蔽发件人','Sender blocked'));
        } catch (err) { btn.disabled=false; WM.notify(err.message); }
        return;
      }
      if (action==='forward') return WM.compose({forward:m});
      WM.compose({reply:m,all:action==='all'});
    };
  };

  function splitAddresses(value) {
    const parts=[];
    let part='',quoted=false,escaped=false;
    function flush() {
      const raw=part.trim(), words=raw.split(/\s+/);
      if (raw) parts.push(...(words.every(w=>/^[^<>@]+@[^<>@]+$/.test(w))?words:[raw]));
      part='';
    }
    for (const c of String(value||'')) {
      if (!quoted&&/[,;，；、\r\n\t]/.test(c)) { flush(); continue; }
      if (!escaped&&c==='"') quoted=!quoted;
      escaped=quoted&&!escaped&&c==='\\';
      part+=c;
    }
    flush();
    return parts;
  }

  function addressField(input,initial,changed) {
    const box=input.parentElement;
    let composing=false;
    function insert(raw) {
      for (const value of splitAddresses(raw)) {
        const tag=document.createElement('span');
        tag.className='mr-chip';
        const name=document.createElement('bdi');
        name.textContent=value;
        name.title=tr('双击编辑','Double-click to edit');
        name.tabIndex=0;
        const remove=document.createElement('button');
        remove.type='button';
        remove.innerHTML=icon('close');
        remove.setAttribute('aria-label',tr('移除 ','Remove ')+value);
        remove.onclick=()=>{ tag.remove(); changed(); input.focus(); };
        function edit() {
          commit();
          tag.replaceWith(input);
          input.value=value;
          input.focus(); input.select();
        }
        name.ondblclick=edit;
        name.onkeydown=e=>{ if (e.key==='Enter') { e.preventDefault(); edit(); } };
        tag.append(name,remove);
        input.before(tag);
      }
    }
    function commit() {
      insert(input.value);
      input.value='';
      if (input.nextElementSibling) {
        const focused=document.activeElement===input;
        box.append(input);
        if (focused) input.focus();
      }
    }
    input.oncompositionstart=()=>{ composing=true; };
    input.oncompositionend=()=>{ composing=false; if (document.activeElement!==input) commit(); };
    input.onkeydown=e=>{
      if (e.isComposing||composing||e.keyCode===229) return;
      if (e.key==='Enter'||(/^[,;，；、]$/.test(e.key)&&!((input.value.match(/"/g)||[]).length%2))) {
        e.preventDefault(); commit();
      }
    };
    input.onblur=()=>{ if (!composing) commit(); };
    input.onpaste=e=>{
      if (composing) return;
      const raw=e.clipboardData?.getData('text/plain');
      if (!raw) return;
      e.preventDefault();
      input.setRangeText(raw.replace(/[\r\n]+/g,','),input.selectionStart,input.selectionEnd,'end');
      commit(); changed();
    };
    insert(initial);
    return ()=>{ commit(); return [...box.querySelectorAll('bdi')].map(n=>n.textContent).join(', '); };
  }

  function safeLink(url) {
    return /^(?:https?:\/\/[^\s<>"'\\]+|mailto:[a-z0-9._+\-]+@[a-z0-9.\-]+)$/i.test(url);
  }

  function richFragment(html) {
    const tpl=document.createElement('template');
    tpl.innerHTML=html;
    const allowed=new Set('a b strong i em u s strike del sub sup span div p br blockquote ul ol li h1 h2 h3 h4 h5 h6 pre code hr table thead tbody tfoot tr td th'.split(' '));
    const fragment=document.createDocumentFragment();
    function copy(parent,target) {
      for (const node of parent.childNodes) {
        if (node.nodeType===3) { target.append(node.data); continue; }
        if (node.nodeType!==1) continue;
        const tag=node.localName;
        if (['script','style','template','iframe','object','svg','math','noscript','title'].includes(tag)) continue;
        if (tag==='img') { target.append(node.getAttribute('alt')||''); continue; }
        if (!allowed.has(tag)) { copy(node,target); continue; }
        const el=document.createElement(tag);
        const url=node.getAttribute('href')||'';
        if (tag==='a'&&safeLink(url)) el.setAttribute('href',url);
        copy(node,el);
        target.append(el);
      }
    }
    copy(tpl.content,fragment);
    return fragment;
  }

  function richSource(editor) {
    const box=document.createElement('div');
    box.append(richFragment(editor.innerHTML));
    return box.innerHTML;
  }

  const formats=['plain','html','markdown'];
  function toolbar() {
    return [
      ['bold','<b>B</b>',tr('粗体','Bold')],['italic','<i>I</i>',tr('斜体','Italic')],
      ['underline','<u>U</u>',tr('下划线','Underline')],['strikeThrough','<s>S</s>',tr('删除线','Strikethrough')],
      ['h2','H₂',tr('标题','Heading')],['blockquote','❝',tr('引用','Quote')],
      ['insertUnorderedList','• ≡',tr('项目符号','Bulleted list')],['insertOrderedList','1. ≡',tr('编号列表','Numbered list')],
      ['createLink',icon('external-link'),tr('插入链接','Insert link')],['unlink','↛',tr('取消链接','Unlink')],
      ['removeFormat','Tₓ',tr('清除格式','Clear formatting')],['undo','↶',tr('撤销','Undo')],['redo','↷',tr('重做','Redo')]
    ].map(([command,glyph,label])=>`<button type="button" data-command="${command}" aria-label="${label}" title="${label}">${glyph}</button>`).join('');
  }

  function setupRich(editor,tools,changed) {
    let range;
    function remember() {
      const sel=window.getSelection();
      if (!sel.rangeCount||!editor.contains(sel.getRangeAt(0).commonAncestorContainer)) return;
      range=sel.getRangeAt(0).cloneRange();
      for (const b of tools.querySelectorAll('[data-command]')) {
        const cmd=b.dataset.command;
        if (['bold','italic','underline','strikeThrough','insertUnorderedList','insertOrderedList'].includes(cmd))
          b.setAttribute('aria-pressed',String(document.queryCommandState(cmd)));
      }
    }
    const command=(cmd,value)=>{
      editor.focus();
      if (range&&editor.contains(range.commonAncestorContainer)) {
        const sel=window.getSelection();
        sel.removeAllRanges(); sel.addRange(range);
      }
      if (!editor.contains(window.getSelection().anchorNode)) return;
      if (cmd==='h2'||cmd==='blockquote') {
        value=document.queryCommandValue('formatBlock').toLowerCase()===cmd?'p':cmd;
        cmd='formatBlock';
      }
      document.execCommand(cmd,false,value);
      changed(); remember();
    };
    editor.onkeyup=editor.onmouseup=editor.oninput=remember;
    editor.onclick=e=>{ if (e.target.closest('a')) e.preventDefault(); };
    editor.ondrop=e=>e.preventDefault();
    editor.onpaste=e=>{
      e.preventDefault();
      const raw=e.clipboardData?.getData('text/plain');
      if (raw) { remember(); command('insertText',raw); }
    };
    tools.onmousedown=e=>{ if (e.target.closest('button')) e.preventDefault(); };
    tools.onclick=e=>{
      const cmd=e.target.closest('[data-command]')?.dataset.command;
      if (!cmd) return;
      if (cmd!=='createLink') return command(cmd);
      const popup=document.createElement('dialog');
      popup.innerHTML=`<form class="dialog-scroll" tabindex="0" method="dialog"><label>${tr('链接地址','Link URL')}<input required autofocus type="url" placeholder="https://"></label><div class="wm-buttons"><button value="cancel" formnovalidate>${tr('取消','Cancel')}</button><button class="primary" value="ok">${tr('插入','Insert')}</button></div></form>`;
      const url=popup.querySelector('input');
      url.oninput=()=>url.setCustomValidity(safeLink(url.value)?'':tr('仅支持 HTTP、HTTPS 或 mailto 链接','Use HTTP, HTTPS or mailto'));
      popup.onclose=()=>{
        popup.remove();
        if (popup.returnValue!=='ok'||!safeLink(url.value)||!editor.isConnected) return;
        if (!range||range.collapsed) {
          command('insertText',url.value);
          if (!range||range.endContainer.nodeType!==3||range.endOffset<url.value.length) return;
          range.setStart(range.endContainer,range.endOffset-url.value.length);
        }
        command(cmd,url.value);
      };
      document.body.append(popup); popup.showModal();
    };
  }

  async function encode(files,source,check) {
    const result=[];
    let total=0;
    for (const file of files) {
      let blob=file;
      if (!(file instanceof Blob)) {
        check();
        const res=await (window.mailSessionFetch||fetch)(attachment(source,file),{redirect:'error',cache:'no-store',signal:AbortSignal.timeout(120000)});
        if (res.status===401) WM.endSession();
        if (!res.ok) throw new Error(tr(`附件读取失败：${file.name}`,`Cannot load attachment: ${file.name}`));
        blob=await res.blob();
      }
      total+=blob.size;
      if (total>limit) throw new Error(overLimit());
      const raw=await new Promise((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>resolve(reader.result.split(',')[1]);
        reader.onerror=()=>reject(reader.error);
        reader.readAsDataURL(blob);
      });
      result.push({name:file.name,raw});
    }
    return result;
  }

  let active;
  WM.closeCompose=async()=>!active||active.close();
  WM.composeDirty=()=>!!active?.unsaved();
  WM.expireCompose=()=>active?.expire();

  WM.compose=async function(options={}) {
    const owner=WM.user;
    if (!owner) return;
    if (active) {
      active.restore();
      if (!Object.keys(options).length||!await active.close()||active||WM.user!==owner) return;
    }
    const {draft,reply,forward,all}=options;
    const source=draft||forward||reply;
    const ids=WM.identities.length?WM.identities.map(i=>({...i})):[{email:WM.user}];
    const target=addresses(draft?.sender||reply?.to).map(a=>a.toLowerCase());
    let identity=Math.max(0,ids.findIndex(i=>target.includes(i.email.toLowerCase())));
    const files=[...((draft||forward)?.attachments||[])];
    const values=reply?recipients(reply,all):draft||options;
    const headers=(draft?.headers||'').replace(/\r?\n[ \t]+/g,' ');
    const bcc=values.bcc??headers.match(/^Bcc:[ \t]*(.*)$/im)?.[1];
    const inReplyTo=reply?.messageId||draft?.inReplyTo||headers.match(/^In-Reply-To:[ \t]*(<[^<>\s]+>)/im)?.[1];
    const title=draft?tr('编辑草稿','Edit draft'):forward?tr('转发','Forward'):reply?(all?tr('全部回复','Reply all'):tr('回复','Reply')):tr('写邮件','New message');
    let subject=source?.subject||options.subject||'', quote='';
    if (reply||forward) {
      const original=(prepared.get(source)||content(source)).text;
      if (reply) {
        if (!/^re\s*:/i.test(subject)) subject='Re: '+subject;
        quote=`\n\n${time(reply.date)} · ${reply.sender}:\n${original.replace(/^/gm,'> ')}`;
      } else {
        if (!/^fwd?\s*:/i.test(subject)) subject='Fwd: '+subject;
        quote=`\n\n---------- ${tr('转发邮件','Forwarded message')} ----------\n${tr('发件人','From')}: ${forward.sender}\n${tr('时间','Date')}: ${time(forward.date)}\n${tr('主题','Subject')}: ${forward.subject}\n${tr('收件人','To')}: ${forward.to}\n\n${original}`;
      }
    }
    const signature=index=>!draft&&WM.prefs.signature&&ids[index].signature?'\n\n'+ids[index].signature.replace(/\r\n?/g,'\n'):'';
    const dialog=document.createElement('section');
    dialog.className='mr-compose';
    dialog.setAttribute('role','dialog');
    dialog.setAttribute('aria-label',title);
    const field=(key,label)=>`<div class="mr-field"><label for="mr-${key}">${label}</label><div class="mr-address"><input id="mr-${key}" name="${key}" autocomplete="off" dir="auto" inputmode="email" spellcheck="false" placeholder="${tr('输入地址后回车','Enter address and press Enter')}"></div></div>`;
    const bodyLabel=tr('正文','Message'), previewLabel=tr('预览','Preview');
    dialog.innerHTML=`<div class="mr-top"><strong>${title}</strong><button type="button" data-mr="fold"></button><button type="button" data-mr="close" aria-label="${tr('关闭','Close')}">${icon('close')}</button></div>
      <fieldset>
        <label class="mr-field"><span>${tr('发件人','From')}</span><select name="identity">${ids.map((id,i)=>`<option value="${i}" ${i===identity?'selected':''}>${esc(id.name?`${id.name} <${id.email}>`:id.email)}</option>`).join('')}</select></label>
        ${field('to',tr('收件人','To'))}
        <details ${values.cc||bcc?'open':''}><summary>${tr('抄送 / 密送','Cc / Bcc')}</summary>${field('cc',tr('抄送','Cc'))}${field('bcc',tr('密送','Bcc'))}</details>
        <label class="mr-field"><span>${tr('主题','Subject')}</span><input name="subject" dir="auto" value="${esc(subject)}"></label>
        <div class="mr-modes">${formats.map((f,i)=>button(f,[tr('纯文本','Plain text'),tr('富文本','Rich text'),'Markdown'][i])).join('')}${button('preview',previewLabel,'eye')}</div>
        <div class="mr-toolbar" role="group" aria-label="${tr('格式工具','Formatting')}">${toolbar()}</div>
        <textarea dir="auto" aria-label="${bodyLabel}"></textarea>
        <div class="mr-rich" contenteditable="true" role="textbox" aria-multiline="true" aria-label="${bodyLabel}" dir="auto"></div>
        <iframe hidden class="mr-preview" sandbox="" referrerpolicy="no-referrer" title="${previewLabel}"></iframe>
        <div class="mr-files"></div><input hidden type="file" multiple>
      </fieldset>
      <div class="mr-status" role="alert"></div>
      <div class="mr-bottom">${button('add',tr('附件','Attach'),'plus')}<small></small>${button('draft',tr('保存草稿','Save draft'))}${button('send',tr('发送','Send'),'','primary')}</div>`;
    const $=selector=>dialog.querySelector(selector);
    const fieldset=$('fieldset'), text=$('textarea'), status=$('.mr-status'), picker=$('[type=file]');
    const input=key=>$(`[name="${key}"]`), control=key=>$(`[data-mr="${key}"]`);
    const rich=$('.mr-rich'), tools=$('.mr-toolbar'), preview=$('.mr-preview');
    let dirty=false,busy=false,expired=false,asking=false;
    let format=formats.includes(draft?.format)?draft.format:draft?.html?'html':'plain';
    const variants=new Map();
    const changed=()=>{ dirty=true; };
    const bodyChanged=()=>{ changed(); variants.clear(); };
    const people={};
    for (const key of ['to','cc','bcc']) people[key]=addressField(input(key),key==='bcc'?bcc:values[key],changed);
    const readBody=()=>format==='html'?richSource(rich):text.value;
    function display(next,value) {
      format=next;
      if (value!==undefined) {
        if (next==='html') rich.replaceChildren(richFragment(value));
        else text.value=value;
      }
      preview.hidden=true;
      rich.hidden=tools.hidden=next!=='html';
      text.hidden=next==='html';
      text.classList.toggle('mr-markdown',next==='markdown');
      text.placeholder=next==='markdown'?tr('用 Markdown 撰写…','Write in Markdown…'):tr('撰写纯文本邮件…','Write a plain text message…');
      for (const f of [...formats,'preview']) control(f).setAttribute('aria-pressed',String(f===next));
    }
    display(format,draft?draft.source??(format==='html'?draft.html:content(draft).text):(options.text||'')+signature(identity)+quote);
    setupRich(rich,tools,bodyChanged);
    text.oninput=bodyChanged;
    function restore(folded=false) {
      dialog.classList.toggle('mr-folded',folded);
      const fold=control('fold');
      fold.title=folded?tr('还原','Restore'):tr('收起','Minimize');
      fold.setAttribute('aria-label',fold.title);
      fold.setAttribute('aria-expanded',String(!folded));
      fold.innerHTML=icon(folded?'restore':'minimize');
      $('.mr-top strong').textContent=folded?input('subject').value||title:title;
    }
    restore();
    const total=()=>files.reduce((sum,f)=>sum+Number(f.size),0);
    function renderFiles() {
      $('.mr-files').innerHTML=files.map((a,i)=>`<span>${fileLabel(a)}<button type="button" data-remove="${i}" aria-label="${tr('移除','Remove')} ${esc(a.name)}">${icon('close')}</button></span>`).join('');
      $('.mr-bottom small').textContent=`${size(total())} / 12 MiB`;
      status.textContent=total()>limit?overLimit():'';
    }
    renderFiles();
    fieldset.oninput=e=>{ if (e.target!==picker) dirty=true; };
    input('identity').onchange=e=>{
      const next=Number(e.target.value), suffix=signature(identity)+quote.replace(/\r\n?/g,'\n');
      if (format!=='html'&&text.value.endsWith(suffix)) text.value=text.value.slice(0,text.value.length-suffix.length)+signature(next)+quote;
      if (format==='html'&&rich.innerText.endsWith(suffix)) {
        const tail=rich.lastChild;
        if (tail?.nodeType===3&&tail.data.endsWith(suffix)) tail.data=tail.data.slice(0,tail.data.length-suffix.length)+signature(next)+quote;
      }
      display(format);
      bodyChanged();
      identity=next;
    };
    picker.onchange=()=>{
      const added=Array.from(picker.files);
      picker.value='';
      if (added.reduce((n,f)=>n+f.size,total())>limit) { status.textContent=overLimit(); return; }
      files.push(...added);
      dirty=true;
      renderFiles();
    };
    const unsaved=()=>dirty||busy;
    const guard=e=>{
      if (WM.user!==owner) expire();
      if (unsaved()) { e.preventDefault(); e.returnValue=true; }
    };
    async function leave(e) {
      e.preventDefault(); e.stopImmediatePropagation();
      const target=e.currentTarget;
      if (await close()&&!active&&WM.user===owner) target.click();
    }
    const logout=document.getElementById('wmLogout');
    logout?.addEventListener('click',leave,true);
    const ended=tr('登录已过期，请复制邮件内容后重新登录。','Session expired. Copy your message before signing in again.');
    function lock(value) {
      busy=value;
      fieldset.inert=busy;
      control('close').disabled=busy;
      for (const key of ['add','draft','send']) control(key).disabled=busy||expired;
    }
    function expire() {
      expired=true;
      restore();
      lock(busy);
      status.textContent=ended;
    }
    function check() {
      if (expired||WM.user!==owner||!dialog.isConnected) { expire(); throw new Error(ended); }
    }
    function remove() {
      logout?.removeEventListener('click',leave,true);
      window.removeEventListener('beforeunload',guard);
      dialog.remove(); active=null;
      if (expired) location.reload();
      return true;
    }
    async function close() {
      if (busy||asking) return false;
      if (!dirty) return remove();
      asking=true;
      const prompt=document.createElement('dialog');
      prompt.className='mr-choice';
      prompt.innerHTML=`<form class="dialog-scroll" tabindex="0" method="dialog"><strong>${tr('保存对这封邮件的修改？','Save changes to this message?')}</strong><div class="wm-buttons">
        <button value="continue" autofocus>${tr('继续编辑','Keep editing')}</button><button value="discard">${tr('丢弃','Discard')}</button><button class="primary" value="draft" ${expired?'disabled':''}>${tr('保存草稿','Save draft')}</button></div></form>`;
      document.body.append(prompt);
      await new Promise(resolve=>{ prompt.onclose=resolve; prompt.showModal(); });
      asking=false;
      prompt.remove();
      if (prompt.returnValue==='discard') return remove();
      restore();
      if (prompt.returnValue==='draft') return submit('draft');
      return false;
    }
    async function render(source) {
      check();
      const data=await WM.api('render',{format,source});
      check();
      return data;
    }
    async function mode(next) {
      if (format===next||next==='preview'&&!preview.hidden) return display(format);
      const raw=readBody();
      variants.set(format,raw);
      lock(true);
      try {
        status.textContent='';
        if (next==='preview') {
          const data=await render(raw);
          const body=content(data);
          showHtml(preview,body.html||`<pre>${esc(data.text)}</pre>`,false,16);
          preview.hidden=false;
          text.hidden=rich.hidden=tools.hidden=true;
          control('preview').setAttribute('aria-pressed','true');
          return;
        }
        let value=variants.get(next);
        if (value===undefined) {
          if (format==='plain') value=next==='html'?esc(raw).replace(/\n/g,'<br>'):raw;
          else {
            const data=await render(raw);
            value=next==='html'?data.html:data.text;
          }
        }
        display(next,value); changed();
      } catch (err) { status.textContent=expired?ended:err.message; }
      finally { lock(false); }
    }
    async function submit(action) {
      if (busy||expired) return false;
      const send=action==='send';
      const payload={identity,format,source:readBody(),subject:input('subject').value.trim()};
      for (const key of ['to','cc','bcc']) payload[key]=people[key]();
      if (send&&!(payload.to||payload.cc||payload.bcc)) {
        status.textContent=tr('请填写收件人','Enter a recipient'); input('to').focus(); return false;
      }
      if (total()>limit) { status.textContent=overLimit(); return false; }
      if (draft) payload.draft={uid:draft.uid,validity:draft.validity};
      if (inReplyTo) payload.inReplyTo=inReplyTo;
      lock(true);
      try {
        check();
        if (send&&WM.prefs.confirmSend&&!await WM.ask(tr('确认发送这封邮件？','Send this message?'))) return false;
        status.textContent=send?tr('正在发送…','Sending…'):tr('正在保存…','Saving…');
        payload.text=format==='plain'?payload.source:(await render(payload.source)).text;
        payload.attachments=await encode(files,source,check);
        check();
        if (WM.identities.length&&WM.identities[identity]?.email!==ids[identity].email)
          throw new Error(tr('发件人身份已变更，请核对后重新写信。','Sender identity changed. Verify the sender and compose again.'));
        const result=await WM.api(action,payload);
        check();
        remove();
        const done=send?tr('已发送','Message sent'):tr('草稿已保存','Draft saved');
        WM.notify(result.warning?`${done} · ${result.warning}`:done);
        if (!WM.currentFolder||['drafts','sent'].includes(WM.currentFolder())) Promise.resolve(WM.refresh()).catch(err=>WM.notify(err.message));
        else WM.counts();
        return true;
      } catch (err) {
        if (!WM.user||WM.user!==owner) expire();
        restore(); status.textContent=expired?ended:err.message;
        return false;
      } finally { lock(false); }
    }
    dialog.onkeydown=e=>{
      if (e.key==='Escape'&&!e.isComposing&&!e.defaultPrevented) { e.preventDefault(); close(); }
    };
    dialog.onclick=e=>{
      const btn=e.target.closest('button');
      if (dialog.classList.contains('mr-folded')&&!btn) return restore();
      if (!btn) return;
      const action=btn.dataset.mr;
      if (action==='fold') return restore(!dialog.classList.contains('mr-folded'));
      if (busy) return;
      if (btn.hasAttribute('data-remove')) {
        files.splice(Number(btn.dataset.remove),1);
        changed(); renderFiles();
      } else if (action==='close') close();
      else if (action==='add') picker.click();
      else if (formats.includes(action)||action==='preview') mode(action);
      else if (action==='draft'||action==='send') submit(action);
    };
    active={restore,close,unsaved,expire};
    document.body.append(dialog);
    window.addEventListener('beforeunload',guard);
    (reply||draft?(format==='html'?rich:text):input('to')).focus();
    text.setSelectionRange(0,0);
  };
})();
