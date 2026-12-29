(() => {
  'use strict';
  const wm = window.WM;
  const {icon, esc: text} = wm;
  const root = document.getElementById('mailSettings');
  const pages = wm.pages;
  const fields = {from: tr('发件人', 'From'), to: tr('收件人', 'To'), subject: tr('主题', 'Subject')};
  const matches = {contains: tr('包含', 'contains'), is: tr('完全等于', 'is exactly')};
  const actions = {
    junk: tr('移至垃圾邮件', 'Move to Junk'), trash: tr('移至废纸篓', 'Move to Trash'),
    archive: tr('归档', 'Archive'), read: tr('标为已读', 'Mark as read'),
    discard: tr('直接丢弃', 'Discard'), keep: tr('保留在收件箱', 'Keep in Inbox')
  };
  const discardWarning = tr('匹配的新邮件将被直接丢弃，不会进入废纸篓。', 'Matching incoming mail will be discarded without going to Trash.');
  const stopLabel = tr('匹配后停止执行后续规则', 'Stop processing further rules on match');
  const closeLabel = tr('返回邮箱', 'Back to mail');
  const retry = tr('重新加载', 'Reload');
  let section, rules, version, editor, busy = false, dirty = false;
  const filtering = () => section === 'filters';
  const items = () => filtering() ? rules : wm.identities;
  const body = () => root.querySelector('.ms-body');
  const button = (cmd, label, glyph, disabled = false, cls = '') =>
    `<button type="button" data-ms="${cmd}" class="${cls}" title="${label}" aria-label="${label}" ${disabled ? 'disabled' : ''}>${glyph ? icon(glyph) : ''}${cls.includes('ms-icon') ? '' : label}</button>`;
  const group = (glyph, label, html) => `<section class="ms-card"><h3>${icon(glyph)}${label}</h3>${html}</section>`;
  const select = (name, value, options) => `<select name="${name}">${Object.entries(options).map(([key, label]) =>
    `<option value="${key}" ${String(value) === key ? 'selected' : ''}>${label}</option>`).join('')}</select>`;
  const row = (title, control, hint = '') => `<label class="ms-row"><span>${title}${hint ? `<small>${hint}</small>` : ''}</span>${control}</label>`;
  const toggle = (name, title, data, hint) => row(title, `<input class="ms-switch" type="checkbox" data-1p-ignore="true" name="${name}" ${data[name] ? 'checked' : ''}>`, hint);
  const footer = () => `<footer>${button(editor ? 'cancel' : 'close', tr('取消', 'Cancel'))}<button type="submit" class="primary">${icon('check')}${editor ? tr('保存', 'Save') : tr('应用', 'Apply')}</button></footer>`;
  const loading = `<p role="status">${tr('正在加载…', 'Loading…')}</p>`;

  function preferences() {
    const p = {confirmImport: true, loadMode: 'count', initialCount: 15, scrollCount: 5, searchCount: 20, initialDays: 7, scrollDays: 7, ...wm.prefs};
    const number = (name, label, max) => row(label, `<input type="number" required min="1" max="${max}" name="${name}" value="${text(p[name])}">`);
    const loadingOptions = (mode, fields) => `<div data-loading="${mode}" ${p.loadMode === mode ? '' : 'hidden'}>${fields}</div>`;
    const check = (name, title, hint) => toggle(name, title, p, hint);
    const sizes = Object.fromEntries(Array.from({length: 9}, (_, i) => [i + 14, `${i + 14} px`]));
    return `<form><div class="ms-stack ms-preferences"><div class="ms-column">${group('preferences', tr('用户界面设置', 'User interface'),
      row(tr('语言', 'Language'), select('locale', language, {en: 'English', zh: '简体中文'})) +
      row(tr('列表密度', 'List density'), select('density', p.density, {normal: tr('标准', 'Normal'), compact: tr('紧凑', 'Compact')})) +
      check('showPreview', tr('显示邮件摘要', 'Show message snippets')) +
      row(tr('闲置后自动退出', 'Sign out after inactivity'), select('idle', p.idle, {15: tr('15 分钟', '15 minutes'), 30: tr('30 分钟', '30 minutes'), 60: tr('60 分钟', '60 minutes')})))}
      ${group('boxes', tr('邮件列表加载', 'Message loading'),
        row(tr('读取方式', 'Load by'), select('loadMode', p.loadMode, {count: tr('按数量', 'Messages'), days: tr('按天数', 'Days')})) +
        loadingOptions('count', number('initialCount', tr('首次读取（封）', 'Initial messages'), 100) + number('scrollCount', tr('滚动追加（封）', 'Messages per scroll'), 100)) +
        loadingOptions('days', number('initialDays', tr('首次读取（天）', 'Initial days'), 365) + number('scrollDays', tr('滚动追加（天）', 'Days per scroll'), 365) +
          `<small>${tr('按收件日期读取，含今天。超过 100 封时分批加载。', 'By arrival date, including today. Large windows load in batches of 100.')}</small>`) +
        number('searchCount', tr('搜索每批（封）', 'Search results per batch'), 100) +
        `<small>${tr('搜索整个当前文件夹，每次加载 1 至 100 封。', 'Search the entire current folder. Load 1–100 matches at a time.')}</small>`)}
      ${group('boxes', tr('显示邮件规则', 'Message display rules'),
        check('markRead', tr('打开邮件时标为已读', 'Mark messages as read on open')) +
        check('preferHtml', tr('优先显示 HTML 正文', 'Prefer HTML messages')) +
        check('remote', tr('自动加载远程图片', 'Load remote images automatically'), tr('发件人可能借此得知你打开了邮件。', 'Senders may learn when you open a message.')))}
      ${group('eye', tr('显示参数设置', 'Display options'),
        row(tr('正文字号', 'Message font size'), select('fontSize', p.fontSize, sizes)) +
        check('showHeaders', tr('显示详细邮件头', 'Show detailed message headers')) +
        check('showAvatars', tr('显示外部头像', 'Show external avatars')) +
        row(tr('头像来源', 'Avatar source'), select('avatarSource', p.avatarSource, {
          duckduckgo: 'DuckDuckGo', gravatar: 'Gravatar', libravatar: 'Libravatar'
        })) + `<small>${tr('开启后，所选服务可看到你的 IP。DuckDuckGo 接收邮箱域名以获取网站图标，Gravatar 或 Libravatar 接收邮箱地址的 SHA-256 哈希。外部头像关闭或加载失败时，显示姓名或邮箱地址的首字。', 'When enabled, the selected service sees your IP. DuckDuckGo receives email domains for site icons. Gravatar or Libravatar receives a SHA-256 hash of the email address. When external avatars are off or unavailable, the first character of the name or email address is shown.')}</small>`)}
      </div><div class="ms-column">${group('edit', tr('写邮件设置', 'Composing messages'),
        check('signature', tr('自动插入身份签名', 'Insert identity signature automatically')) +
        check('saveSent', tr('保存副本到已发送', 'Save a copy in Sent'), tr('若邮局已自动留存，WebMail 会跳过另存。关闭此项只影响 WebMail。', 'WebMail skips its copy when the server already saves one. This setting only controls WebMail.')) +
        check('confirmSend', tr('发信前确认', 'Confirm before sending')))}
      ${group('server', tr('服务端设置', 'Server settings'),
        check('confirmDelete', tr('删除邮件前确认', 'Confirm before deleting mail')) +
        check('confirmImport', tr('导入邮件前确认', 'Confirm before importing mail')) + `<div class="ms-server">${loading}</div>`)}
      ${group('security', tr('加密设置', 'Encryption'), `<div class="ms-tls"></div>` +
        check('requireTLS', tr('SMTP 发信必须通过 CA 证书校验', 'Require CA-validated TLS for SMTP'), tr('开启后，固定指纹或本地测试模式下将拒绝发信。', 'When enabled, sending is blocked in fingerprint pinning or local test mode.')))}
    </div></div>${footer()}</form>`;
  }

  async function connection() {
    const server = root.querySelector('.ms-server');
    const tls = root.querySelector('.ms-tls');
    server.innerHTML = loading;
    try {
      const c = wm.connection ||= await wm.api('connection', {});
      const verification = {system: tr('系统信任库', 'System trust store'), ca: tr('指定 CA', 'Custom CA'), pin: tr('固定指纹', 'Pinned fingerprint'), test: tr('本地测试', 'Local test')};
      const info = (label, value) => `<div class="ms-row"><span>${label}</span><strong>${text(value || '—')}</strong></div>`;
      const protocols = ['imap', 'smtp'];
      server.innerHTML = protocols.map(p => {
        const host = c[p + 'Host'];
        return info(p.toUpperCase(), `${host.includes(':') ? `[${host}]` : host}:${c[p + 'Port']} · ${c[p + 'Security'].toUpperCase()}`);
      }).join('');
      tls.innerHTML = info(tr('IMAP TLS 版本', 'IMAP TLS version'), c.tls) + protocols.map(p =>
        info(p.toUpperCase() + tr(' 证书验证', ' verification'), verification[c[p + 'Verification']])).join('');
    } catch (error) {
      server.innerHTML = `<p role="alert">${text(error.message)}</p>${button('connection', retry, 'refresh')}`;
    }
  }

  let rulesAt = 0, loadingRules, pendingSave, navigation = 0;
  wm.invalidateRules = () => { rulesAt = 0; loadingRules = null; };
  wm.acceptRules = result => {
    wm.invalidateRules();
    if (!wm.user || (filtering() && (editor || busy))) return;
    rules = result.rules;
    version = result.version;
    rulesAt = Date.now() - (result.age || 0) * 1000;
    if (filtering()) list();
  };
  wm.syncRules = (changed = false) => {
    if (changed) wm.invalidateRules();
    if (!filtering() || editor || busy || root.hidden || document.hidden || loadingRules || !wm.user || (!rules && !changed)) return;
    if (changed || Date.now() - rulesAt >= 300000) loadRules(false, true);
  };
  wm.clearSettings = () => {
    wm.invalidateRules();
    rules = version = editor = null;
    root.replaceChildren();
  };
  async function loadRules(force = false, background = false) {
    const target = body();
    const age = Date.now() - rulesAt;
    if (!background) {
      if (rules) list();
      else target.innerHTML = loading;
    }
    if (!force && age < 300000) return;
    const pending = loadingRules ||= wm.api(background ? 'filters?background=1' : 'filters', {refresh: force || !!rules});
    try {
      const result = await pending;
      if (!root.contains(target) || root.hidden || editor || busy || loadingRules !== pending) return;
      rulesAt = Date.now() - (result.age || 0) * 1000;
      root.querySelector('.ms-error').hidden = true;
      if (result.version === version) return;
      rules = result.rules;
      version = result.version;
      list();
    } catch (error) {
      if (root.contains(target) && !editor && loadingRules === pending) {
        if (rules) {
          const alert = root.querySelector('.ms-error');
          alert.textContent = error.message;
          alert.hidden = false;
        }
        else target.innerHTML = `<p role="alert">${text(error.message)}</p>${button('reload', retry, 'refresh')}`;
      }
    } finally {
      queueMicrotask(() => { if (loadingRules === pending) loadingRules = null; });
    }
  }

  function list() {
    const filter = filtering(), entries = items();
    const add = filter ? tr('新建过滤器', 'New filter') : tr('新建身份', 'New identity');
    const hint = filter ? tr('新邮件按从上到下的顺序应用已启用的 Sieve 规则。', 'Enabled Sieve rules run from top to bottom on incoming mail.') :
      tr('首位身份默认用于写信。所有身份使用当前邮箱地址。', 'The first identity is the default. All identities send from this account.');
    root.querySelector('h2').innerHTML = `${pages[section][1]} <small>${entries.length}${filter ? ' / 50' : ''}</small>`;
    body().innerHTML = `<div class="ms-stack"><div class="ms-tools"><p>${hint}</p>${filter ? button('reload', retry, 'refresh', false, 'ms-icon') : ''}${button('add', add, 'plus', filter && entries.length >= 50, 'primary')}</div>
      ${entries.map((entry, i) => {
        const status = filter ? (entry.enabled ? tr('已启用', 'Enabled') : tr('已停用', 'Disabled')) : (i === 0 ? tr('默认', 'Default') : '');
        const desc = filter ? `${fields[entry.field]} ${matches[entry.match]} “${text(entry.value)}” → ${actions[entry.action]}${entry.stop ? ' · ' + stopLabel : ''}` :
          `${text(wm.user)}${entry.replyTo ? ` · ${tr('回复至', 'Reply to')} ${text(entry.replyTo)}` : ''}`;
        return `<article class="ms-card" data-index="${i}"><div class="ms-title"><strong>${i + 1}. ${text(entry.name || wm.user)}</strong>${status ? `<span class="ms-badge ${filter && !entry.enabled ? 'ms-off' : ''}">${status}</span>` : ''}</div>
        <p>${desc}</p>${!filter && entry.signature ? `<small class="ms-sig">${text(entry.signature)}</small>` : ''}
        <div class="ms-actions">${filter ? button('toggle', entry.enabled ? tr('停用', 'Disable') : tr('启用', 'Enable')) : i ? button('default', tr('设为默认', 'Set default')) : ''}
        ${button('up', tr('上移', 'Move up'), 'arrow', !i, 'ms-icon')}${button('down', tr('下移', 'Move down'), 'arrow', i === entries.length - 1, 'ms-icon')}
        ${button('edit', tr('编辑', 'Edit'), 'edit', false, 'ms-icon')}${button('delete', tr('删除', 'Delete'), 'trash', !filter && entries.length === 1, 'ms-icon ms-danger')}</div></article>`;
      }).join('') || `<div class="ms-empty">${icon(pages[section][0])}${filter ? tr('还没有过滤器', 'No filters yet') : tr('还没有身份', 'No identities yet')}</div>`}</div>`;
  }

  function edit(index) {
    const filter = filtering();
    const entry = items()[index] || (filter ? {field: 'from', match: 'contains', action: 'archive', enabled: true, stop: true} : {});
    editor = {index, scroll: body().scrollTop};
    const input = (name, label, type = 'text', required = true) => `<label>${label}<input type="${type}" name="${name}" value="${text(entry[name])}" ${required ? 'required pattern=".*\\S.*"' : ''}></label>`;
    const title = filter ? (index < 0 ? tr('新建过滤器', 'New filter') : tr('编辑过滤器', 'Edit filter')) : (index < 0 ? tr('新建身份', 'New identity') : tr('编辑身份', 'Edit identity'));
    const content = filter ? `${input('name', tr('规则名称', 'Rule name'))}
      <div class="ms-pair"><label>${tr('匹配字段', 'Field')}${select('field', entry.field, fields)}</label><label>${tr('条件', 'Condition')}${select('match', entry.match, matches)}</label></div>
      ${input('value', tr('匹配内容', 'Value'))}<label>${tr('执行操作', 'Action')}${select('action', entry.action, actions)}</label>
      <small class="ms-danger" ${entry.action === 'discard' ? '' : 'hidden'}>${discardWarning}</small>
      ${toggle('stop', stopLabel, entry)}${toggle('enabled', tr('启用此规则', 'Enable this rule'), entry)}` :
      `${input('name', tr('显示名称', 'Display name'), 'text', false)}<label>${tr('邮箱地址', 'Email address')}<input readonly value="${text(wm.user)}"></label>
      ${input('replyTo', tr('回复地址（可选）', 'Reply-to address (optional)'), 'email', false)}
      <label>${tr('纯文本签名', 'Plain text signature')}<textarea rows="6" name="signature">${text(entry.signature)}</textarea></label>`;
    body().innerHTML = `<form><div class="ms-stack ms-editor">${group(pages[section][0], title, content + footer())}</div></form>`;
    body().scrollTop = 0;
    const name = body().querySelector('[name=name]');
    requestAnimationFrame(() => name.focus({preventScroll: true}));
  }

  function finishEdit() {
    const scroll = editor ? editor.scroll : body().scrollTop;
    editor = null;
    dirty = false;
    list();
    body().scrollTop = scroll;
  }

  async function save(entries, confirmDiscard = false) {
    if (confirmDiscard && !await wm.ask(`${discardWarning} ${tr('确定启用？', 'Enable anyway?')}`)) return;
    if (filtering()) {
      wm.invalidateRules();
      const result = await wm.api('filters', {rules: entries, version});
      rulesAt = Date.now();
      rules = result.rules;
      version = result.version;
    } else {
      const identities = entries.map(({name, replyTo, signature}) => ({name, email: wm.user, replyTo, signature}));
      wm.identities = (await wm.api('identities', {identities})).identities;
    }
    finishEdit();
    wm.notify(tr('已保存', 'Saved'));
  }

  async function submit(form) {
    const values = {};
    for (const field of form.elements) {
      if (!field.name || field.disabled) continue;
      values[field.name] = field.type === 'checkbox' ? field.checked : field.type === 'number' || ['fontSize', 'idle'].includes(field.name) ? Number(field.value) : field.name === 'signature' ? field.value : field.value.trim();
    }
    if (!editor) {
      const locale = values.locale;
      delete values.locale;
      const result = await wm.api('preferences', {prefs: Object.assign({}, wm.prefs, values)});
      wm.applyPreferences(result.prefs);
      dirty = false;
      if (locale !== language) {
        localStorage.setItem('pem-language', locale);
        location.reload();
        return;
      }
      wm.notify(tr('已保存', 'Saved'));
      return;
    }
    const entries = items().slice();
    entries[editor.index < 0 ? entries.length : editor.index] = values;
    await save(entries, values.enabled && values.action === 'discard');
  }

  async function navigate(next) {
    if (dirty && !await wm.ask(tr('放弃未保存的更改？', 'Discard unsaved changes?'))) return;
    dirty = false;
    if (next === 'cancel') {
      finishEdit();
      if (filtering() && !rulesAt) loadRules(true);
      return;
    }
    editor = null;
    section = next;
    if (!section) {
      root.hidden = true;
      root.replaceChildren();
      return true;
    }
    root.hidden = false;
    root.innerHTML = `<header><h2>${pages[section][1]}</h2>${button('close', closeLabel, 'arrow', false, 'ms-back')}</header>
      <div class="ms-error" role="alert" hidden></div><div class="ms-body"></div>`;
    if (filtering()) loadRules();
    else if (section === 'identities') list();
    else {
      body().innerHTML = preferences();
      loadingMode(root.querySelector('[name=loadMode]').value);
      connection();
    }
    return true;
  }

  async function command(cmd, index) {
    if (cmd === 'cancel') return navigate(cmd);
    if (cmd === 'connection') return connection();
    if (cmd === 'reload') {
      if (dirty && !await wm.ask(tr('放弃未保存的更改？', 'Discard unsaved changes?'))) return;
      dirty = false;
      editor = null;
      wm.invalidateRules();
      loadRules(true);
      return;
    }
    if (cmd === 'add' || cmd === 'edit') return edit(cmd === 'add' ? -1 : index);
    const entries = items().slice(), entry = entries[index];
    if (cmd === 'delete') {
      if (!await wm.ask(filtering() ? tr('确定删除这条过滤规则？', 'Delete this filter?') : tr('确定删除这个发件人身份？', 'Delete this identity?'))) return;
      entries.splice(index, 1);
    } else if (cmd === 'toggle') {
      entries[index] = Object.assign({}, entry, {enabled: !entry.enabled});
      return save(entries, !entry.enabled && entry.action === 'discard');
    } else {
      const dest = cmd === 'default' ? 0 : index + (cmd === 'up' ? -1 : 1);
      entries.splice(index, 1);
      entries.splice(dest, 0, entry);
    }
    await save(entries);
  }

  async function run(work) {
    if (busy) return;
    busy = true;
    root.inert = true;
    root.setAttribute('aria-busy', 'true');
    const alert = root.querySelector('.ms-error');
    if (alert) alert.hidden = true;
    try {
      return await work();
    } catch (error) {
      const box = root.querySelector('.ms-error');
      if (box) {
        box.innerHTML = `${text(error.message)} ${filtering() ? button('reload', retry, 'refresh') : ''}`;
        box.hidden = false;
      } else wm.notify(error.message);
    } finally {
      root.inert = false;
      root.removeAttribute('aria-busy');
      busy = false;
    }
  }

  function loadingMode(mode) {
    for (const group of root.querySelectorAll('[data-loading]')) {
      group.hidden = group.dataset.loading !== mode;
      for (const input of group.querySelectorAll('input')) input.disabled = group.hidden;
    }
  }

  function changed({target}) {
    if (target.name === 'loadMode') loadingMode(target.value);
    dirty = true;
    if (target.name === 'action') root.querySelector('.ms-editor .ms-danger').hidden = target.value !== 'discard';
  }
  root.addEventListener('input', changed);
  root.addEventListener('change', changed);
  root.addEventListener('submit', event => {
    event.preventDefault();
    if (busy) return;
    pendingSave = run(() => submit(event.target)).finally(() => { pendingSave = null; });
  });
  root.addEventListener('click', event => {
    const button = event.target.closest('button[data-ms]');
    if (!button) return;
    if (button.dataset.ms === 'close') return wm.switchPage();
    const article = button.closest('article');
    run(() => command(button.dataset.ms, article ? Number(article.dataset.index) : -1));
  });
  root.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.isComposing) {
      event.stopPropagation();
      if (editor) run(() => navigate('cancel'));
      else wm.switchPage();
    }
  });
  window.addEventListener('beforeunload', event => {
    if (!dirty || !wm.user) return;
    event.preventDefault();
    event.returnValue = true;
  });
  wm.settings = async next => {
    const id = ++navigation;
    if (pendingSave) await pendingSave;
    if (id !== navigation || !wm.user) return false;
    return run(() => navigate(next));
  };
})();
