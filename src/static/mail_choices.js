(() => {
  'use strict';
  const triggers = new WeakMap();
  let popup;

  function close(focus = false) {
    if (!popup) return;
    const {menu, trigger} = popup;
    popup = null;
    resize.disconnect();
    menu.remove();
    trigger.setAttribute('aria-expanded', 'false');
    trigger.removeAttribute('aria-controls');
    if (focus) trigger.focus({preventScroll: true});
  }

  function sync(select) {
    const trigger = triggers.get(select);
    if (!trigger) return;
    const value = select.selectedOptions[0]?.label || tr('请选择', 'Select an option');
    const label = select.getAttribute('aria-label') || select.labels[0]?.firstChild?.textContent.trim() || select.title || '';
    if (trigger.firstChild.textContent !== value) trigger.firstChild.textContent = value;
    trigger.setAttribute('aria-label', `${label} ${value}`.trim());
    trigger.title = value;
    trigger.disabled = select.disabled || !select.options.length;
    if (popup?.trigger === trigger) close();
  }

  function position() {
    if (!popup) return;
    const {menu, trigger} = popup;
    const r = popup.anchor = trigger.getBoundingClientRect();
    const view = window.visualViewport;
    const x = view?.offsetLeft || 0, y = view?.offsetTop || 0;
    const width = view?.width || document.documentElement.clientWidth, height = view?.height || innerHeight;
    const w = Math.min(width - 12, r.width);
    const below = y + height - r.bottom - 11, above = r.top - y - 11;
    if (w <= 0 || above >= height || below >= height || r.right <= x || r.left >= x + width) return close();
    menu.style.width = w + 'px';
    menu.style.left = Math.max(x + 6, Math.min(r.left, x + width - w - 6)) + 'px';
    const up = below < Math.min(320, menu.firstElementChild.scrollHeight + 16) && above > below;
    menu.style.maxHeight = Math.max(0, Math.min(320, height - 12, Math.max(48, up ? above : below))) + 'px';
    const h = menu.getBoundingClientRect().height;
    menu.style.top = Math.max(y + 6, Math.min(up ? r.top - h - 5 : r.bottom + 5, y + height - h - 6)) + 'px';
  }
  const resize = new ResizeObserver(position);

  function open(select, trigger) {
    const toggle = popup?.trigger === trigger;
    close();
    if (toggle || trigger.matches(':disabled')) return;
    const menu = document.createElement('div');
    menu.className = 'options wm-options';
    menu.id = 'wmChoiceOptions';
    menu.setAttribute('role', 'listbox');
    menu.setAttribute('aria-label', trigger.getAttribute('aria-label'));
    const scroll = document.createElement('div');
    scroll.className = 'option-scroll';
    menu.append(scroll);
    for (const option of select.options) {
      if (option.hidden) continue;
      const item = document.createElement('button');
      item.type = 'button';
      item.tabIndex = -1;
      item.disabled = option.matches(':disabled');
      item.dataset.index = option.index;
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', option.selected);
      item.textContent = option.label;
      scroll.append(item);
    }
    const items = Array.from(menu.querySelectorAll('button:enabled'));
    if (!items.length) return;
    (trigger.closest('dialog') || document.body).append(menu);
    popup = {menu, trigger, anchor: trigger.getBoundingClientRect()};
    trigger.setAttribute('aria-expanded', 'true');
    trigger.setAttribute('aria-controls', menu.id);
    position();
    if (!popup) return;
    resize.observe(trigger);
    function focus(item) {
      item.focus({preventScroll: true});
      const top = item.offsetTop, bottom = top + item.offsetHeight;
      if (top < scroll.scrollTop || item.offsetHeight > scroll.clientHeight) scroll.scrollTop = top;
      else if (bottom > scroll.scrollTop + scroll.clientHeight) scroll.scrollTop = bottom - scroll.clientHeight;
    }
    focus(items.find(item => item.getAttribute('aria-selected') === 'true') || items[0]);
    menu.onclick = event => {
      event.stopPropagation();
      const item = event.target.closest('button:enabled');
      if (!item) return;
      close(true);
      const index = Number(item.dataset.index);
      if (index === select.selectedIndex) return;
      select.selectedIndex = index;
      select.dispatchEvent(new Event('input', {bubbles: true}));
      select.dispatchEvent(new Event('change', {bubbles: true}));
    };
    menu.onkeydown = event => {
      const i = items.indexOf(document.activeElement), n = items.length;
      const next = {ArrowDown: (i + 1) % n, ArrowUp: (i + n - 1) % n, Home: 0, End: n - 1}[event.key];
      if (next !== undefined) {
        event.preventDefault();
        focus(items[next]);
      } else if (event.key === 'Escape' || event.key === 'Tab') {
        if (event.key === 'Escape') event.preventDefault();
        event.stopPropagation();
        close(true);
      } else if (event.key.length === 1 && event.key !== ' ') {
        const match = items.slice(i + 1).concat(items).find(item => item.textContent.toLowerCase().startsWith(event.key.toLowerCase()));
        if (match) focus(match);
      }
    };
  }

  function enhance(select) {
    if (select.multiple || select.size > 1 || select.hidden || triggers.has(select)) return;
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'choice';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.innerHTML = '<span></span><i></i>';
    select.hidden = true;
    select.after(trigger);
    triggers.set(select, trigger);
    sync(select);
    select.addEventListener('change', () => sync(select));
    select.addEventListener('input', () => sync(select));
    select.addEventListener('click', event => {
      event.preventDefault();
      trigger.click();
    });
    trigger.onclick = event => {
      event.stopPropagation();
      open(select, trigger);
    };
    trigger.onkeydown = event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        open(select, trigger);
      }
    };
  }

  window.labelChoice = sync;
  function scan(root) {
    const selector = 'select,input,textarea,[contenteditable=true]';
    function init(control) {
      control.setAttribute('data-1p-ignore', 'true');
      if (control.matches('select')) enhance(control);
    }
    if (root.matches(selector)) init(root);
    root.querySelectorAll(selector).forEach(init);
  }
  scan(document.body);
  new MutationObserver(records => {
    const changed = new Set();
    for (const {target, addedNodes, removedNodes} of records) {
      const select = target.closest('select');
      if (select) changed.add(select);
      for (const node of addedNodes) if (node.nodeType === 1) scan(node);
      for (const node of removedNodes) triggers.get(node)?.remove();
    }
    changed.forEach(sync);
    if (popup && (!popup.trigger.isConnected || popup.trigger.matches(':disabled') || !popup.trigger.getClientRects().length)) close();
  }).observe(document.body, {subtree: true, childList: true, attributeFilter: ['disabled', 'selected', 'label', 'hidden', 'open']});
  document.addEventListener('reset', event => queueMicrotask(() => event.target.querySelectorAll('select').forEach(sync)));
  for (const type of ['pointerdown', 'focusin']) document.addEventListener(type, event => {
    if (popup && !popup.menu.contains(event.target) && !popup.trigger.contains(event.target)) close();
  }, true);
  document.addEventListener('scroll', event => {
    if (!popup || popup.menu.contains(event.target)) return;
    const {trigger, anchor} = popup;
    const rect = trigger.getBoundingClientRect();
    if (rect.left !== anchor.left || rect.top !== anchor.top) close();
  }, true);
  window.addEventListener('resize', position);
  window.visualViewport?.addEventListener('resize', position);
  window.visualViewport?.addEventListener('scroll', position);
})();
