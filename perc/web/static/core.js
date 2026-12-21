/* PERC Mini App — ядро: DOM-построитель (без innerHTML для данных), API, роутер, листы, тосты. */
(function () {
  'use strict';
  const TG = window.Telegram && window.Telegram.WebApp;
  const P = window.PERC = { S: { session: null, casino: null }, TG, routes: [], tabs: [] };

  // ───── DOM ─────
  function add(el, kids) {
    for (const c of kids.flat(Infinity)) {
      if (c == null || c === false) continue;
      el.append(c.nodeType ? c : document.createTextNode(String(c)));
    }
  }
  function h(tag, a, ...kids) {
    const el = document.createElement(tag);
    if (a) for (const k in a) {
      const v = a[k];
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'value') el.value = v;
      else if (k === 'disabled' || k === 'hidden' || k === 'checked') el[k] = !!v;
      else el.setAttribute(k, v === true ? '' : v);
    }
    add(el, kids);
    return el;
  }
  function svg(id, cls) {
    const t = document.createElement('template');
    t.innerHTML = '<svg class="' + cls + '" aria-hidden="true" focusable="false"><use href="#' + id + '"/></svg>';
    return t.content.firstChild;
  }
  const ic = (n, cls) => svg('i-' + n, 'i' + (cls ? ' ' + cls : ''));
  const gem = () => svg('gem', 'gem');
  const nf = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
  const rub = (n) => nf.format(Number(n) || 0) + '\u00a0₽';
  const num = (n) => nf.format(Number(n) || 0);
  const dia = (n, extra) => h('span', { class: 'dia' + (extra ? ' ' + extra : '') }, num(n), gem());
  function fdate(s) {
    if (!s) return '';
    const d = new Date(String(s).replace(' ', 'T'));
    if (isNaN(d)) return String(s);
    const p = (x) => String(x).padStart(2, '0');
    return p(d.getDate()) + '.' + p(d.getMonth() + 1) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }
  const plural = (n, a, b, c) => { n = Math.abs(n) % 100; const m = n % 10; return n > 10 && n < 20 ? c : m > 1 && m < 5 ? b : m === 1 ? a : c; };
  const initials = (s) => (String(s || '?').trim().match(/[\p{L}\p{N}]/u) || ['?'])[0];

  // ───── уведомления ─────
  function haptic(kind) {
    try { const H = TG && TG.HapticFeedback; if (!H) return; kind === 'ok' ? H.notificationOccurred('success') : kind === 'error' ? H.notificationOccurred('error') : H.impactOccurred('light'); } catch (e) { /* нет SDK */ }
  }
  function toast(msg, kind) {
    const box = document.getElementById('toasts');
    const t = h('div', { class: 'toast' + (kind ? ' toast--' + kind : ''), role: 'status' }, msg);
    box.append(t);
    haptic(kind);
    setTimeout(() => t.remove(), kind === 'error' ? 4500 : 2600);
  }
  async function copy(text, label) {
    try { await navigator.clipboard.writeText(text); }
    catch (e) { const ta = h('textarea', { style: 'position:fixed;opacity:0' }); ta.value = text; document.body.append(ta); ta.select(); try { document.execCommand('copy'); } catch (e2) { /* ignore */ } ta.remove(); }
    toast(label || 'Скопировано', 'ok');
  }

  // ───── запросы ─────
  async function api(path, opts) {
    opts = opts || {};
    const init = { method: opts.method || (opts.body ? 'POST' : 'GET'), headers: { 'X-Init-Data': (TG && TG.initData) || '' } };
    if (opts.body) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
    let res, data;
    try { res = await fetch(path, init); data = await res.json(); }
    catch (e) { throw new Error('Нет связи с сервером. Проверьте интернет и повторите.'); }
    if (!data.ok) {
      if (data.code === 'subscribe') gate('subscribe', data);
      else if (data.code === 'banned') gate('banned', data);
      else if (data.code === 'auth') gate('auth', data);
      const err = new Error(data.error || 'Что-то пошло не так. Повторите попытку.');
      err.code = data.code;
      throw err;
    }
    return data;
  }
  const post = (path, body) => api(path, { method: 'POST', body: body || {} });

  function gate(kind, data) {
    const g = document.getElementById('gate');
    g.replaceChildren();
    const box = h('div', { class: 'gate__box' }, svg('gem', 'gem gate__gem'));
    if (kind === 'subscribe') {
      const l = data.links || {};
      box.append(h('h1', null, 'Подпишитесь, чтобы войти'),
        h('p', { class: 'muted' }, 'Приложение открывается после подписки на канал и чат PERC.'),
        h('div', { class: 'btns', style: 'width:100%' },
          h('a', { class: 'btn btn--block', href: l.channel || '#', onclick: (e) => openLink(e, l.channel) }, 'Открыть канал'),
          h('a', { class: 'btn btn--soft btn--block', href: l.chat || '#', onclick: (e) => openLink(e, l.chat) }, 'Открыть чат'),
          h('button', { class: 'btn btn--ghost btn--block', onclick: () => location.reload() }, 'Я подписался, проверить')));
    } else if (kind === 'banned') {
      box.append(h('h1', null, 'Доступ ограничен'), h('p', { class: 'muted' }, 'Администрация ограничила ваш аккаунт. Если это ошибка, напишите в поддержку через бота.'));
    } else {
      box.append(h('h1', null, 'Откройте из Telegram'), h('p', { class: 'muted' }, 'Это приложение работает только внутри Telegram. Откройте бота PERC и нажмите «Открыть приложение».'));
    }
    g.append(box);
    g.hidden = false;
  }
  function openLink(e, url) {
    if (!url) return;
    if (TG && TG.openTelegramLink && /^https:\/\/t\.me\//.test(url)) { e.preventDefault(); TG.openTelegramLink(url); }
  }
  P.openTg = (url) => { if (TG && TG.openTelegramLink) TG.openTelegramLink(url); else window.open(url, '_blank', 'noopener'); };

  // ───── листы ─────
  function sheet(title, body, opts) {
    opts = opts || {};
    const layer = document.getElementById('layer');
    const prevFocus = document.activeElement;
    let closed = false;
    const close = () => {
      if (closed) return; closed = true;
      ov.classList.add('out');
      document.body.classList.remove('lock');
      setTimeout(() => { ov.remove(); if (prevFocus && prevFocus.focus) try { prevFocus.focus(); } catch (e) { /* ignore */ } }, 160);
      if (opts.onclose) opts.onclose();
    };
    const bodyEl = h('div', { class: 'sheet__body' });
    const sh = h('div', { class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': title, tabindex: '-1' },
      h('div', { class: 'sheet__grip' }),
      h('div', { class: 'sheet__head' }, h('h2', null, title), h('button', { class: 'icon-btn', 'aria-label': 'Закрыть', onclick: close }, ic('close'))),
      bodyEl);
    const ov = h('div', { class: 'overlay', onclick: (e) => { if (e.target === ov) close(); } }, sh);
    ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
    add(bodyEl, [typeof body === 'function' ? body(close) : body]);
    layer.append(ov);
    document.body.classList.add('lock');
    const first = sh.querySelector('input,textarea,select,button.btn');
    (opts.focus === false ? sh : first || sh).focus({ preventScroll: true });
    return { close, el: sh, body: bodyEl };
  }
  function confirmSheet(title, text, okLabel, danger) {
    return new Promise((resolve) => {
      let answered = false;
      const done = (v, close) => { answered = true; resolve(v); close(); };
      sheet(title, (close) => [
        text ? h('p', { class: 'muted pre' }, text) : null,
        h('div', { class: 'btns' },
          h('button', { class: 'btn btn--block' + (danger ? ' btn--danger-solid' : ''), onclick: () => done(true, close) }, okLabel || 'Подтвердить'),
          h('button', { class: 'btn btn--ghost btn--block', onclick: () => done(false, close) }, 'Отмена'))
      ], { onclose: () => { if (!answered) resolve(false); } });
    });
  }

  // выполнить действие с блокировкой кнопки и тостом об ошибке
  async function act(btn, fn) {
    if (btn && btn.classList.contains('is-busy')) return;
    if (btn) btn.classList.add('is-busy');
    try { return await fn(); }
    catch (e) { if (!e.code || e.code === 'x') toast(e.message, 'error'); else if (!['subscribe', 'banned', 'auth'].includes(e.code)) toast(e.message, 'error'); }
    finally { if (btn) btn.classList.remove('is-busy'); }
  }

  // ───── разметка экранов ─────
  function head(title, sub, back) {
    return h('header', { class: 'head' },
      back ? h('a', { class: 'icon-btn', href: back, 'aria-label': 'Назад' }, ic('back')) : null,
      h('div', { class: 'head__text' }, h('h1', null, title), sub ? h('p', null, sub) : null));
  }
  const empty = (title, text, action) => h('div', { class: 'empty' }, gem(), h('b', null, title), text ? h('p', null, text) : null, action || null);
  const skeleton = () => h('div', { class: 'stack' }, h('div', { class: 'skel' }), h('div', { class: 'skel' }), h('div', { class: 'skel' }));
  const chip = (text, kind) => h('span', { class: 'chip' + (kind ? ' chip--' + kind : '') }, text);
  const seg = (items, current) => h('nav', { class: 'seg', 'aria-label': 'Подразделы' },
    items.map(([href, label]) => h('a', { href, 'aria-current': href === current ? 'page' : null }, label)));
  const field = (label, input, hint) => h('div', { class: 'field' }, h('label', null, label, input), hint ? h('span', { class: 'hint' }, hint) : null);
  // поле: подпись + input (label оборачивает input)
  const inp = (attrs) => h('input', Object.assign({ class: 'inp', autocomplete: 'off' }, attrs));

  function choices(options, selected, onPick) {
    const wrap = h('div', { class: 'choices', role: 'group' });
    let cur = selected;
    const draw = () => { wrap.replaceChildren(...options.map((o) => {
      const v = Array.isArray(o) ? o[0] : o, l = Array.isArray(o) ? o[1] : o;
      return h('button', { type: 'button', class: 'choice', 'aria-pressed': String(v === cur), onclick: () => { cur = v; onPick && onPick(v); draw(); } }, l);
    })); };
    draw();
    wrap.value = () => cur;
    return wrap;
  }
  function multiChoices(options, selected) {
    const set = new Set(selected || []);
    const wrap = h('div', { class: 'choices', role: 'group' });
    const draw = () => wrap.replaceChildren(...options.map((o) => h('button', { type: 'button', class: 'choice', 'aria-pressed': String(set.has(o)), onclick: () => { set.has(o) ? set.delete(o) : set.add(o); draw(); } }, o)));
    draw();
    wrap.value = () => [...set];
    return wrap;
  }
  const switchBtn = (on, onToggle) => {
    const b = h('button', { class: 'switch-wrap', role: 'switch', 'aria-checked': String(!!on) }, h('span', { class: 'switch', 'aria-hidden': 'true', 'aria-checked': String(!!on) }));
    b.addEventListener('click', async () => {
      b.classList.add('is-busy');
      try { const v = await onToggle(); b.setAttribute('aria-checked', String(!!v)); b.firstChild.setAttribute('aria-checked', String(!!v)); }
      catch (e) { toast(e.message, 'error'); } finally { b.classList.remove('is-busy'); }
    });
    return b;
  };

  // ───── роутер ─────
  P.route = (re, fn, tab) => P.routes.push({ re, fn, tab });
  let token = 0;
  const view = () => document.getElementById('view');
  P.mount = (...nodes) => { const v = view(); v.replaceChildren(...nodes.flat().filter(Boolean)); return v; };
  P.token = () => token;
  P.stale = (t) => t !== token;

  function drawTabs(active) {
    const nav = document.getElementById('tabs');
    nav.replaceChildren(...P.tabs.map((t) => {
      const dot = t.badge && t.badge() ? h('span', { class: 'dot', 'aria-hidden': 'true' }) : null;
      return h('a', { class: 'tab', href: '#/' + t.id, 'aria-current': t.id === active ? 'page' : null }, ic(t.icon), t.label, dot);
    }));
  }
  async function render() {
    const t = ++token;
    const hash = (location.hash || '#/home').replace(/^#/, '') || '/home';
    const path = hash.split('?')[0];
    document.getElementById('toasts').replaceChildren();
    document.getElementById('layer').replaceChildren();
    document.body.classList.remove('lock');
    let m = null, r = null;
    for (const route of P.routes) { m = route.re.exec(path); if (m) { r = route; break; } }
    if (!r) { location.hash = '#/home'; return; }
    drawTabs(r.tab);
    const v = view();
    v.replaceChildren(skeleton());
    window.scrollTo(0, 0);
    if (TG && TG.BackButton) { try { path.split('/').length > 2 ? TG.BackButton.show() : TG.BackButton.hide(); } catch (e) { /* ignore */ } }
    try { await r.fn(m, t); }
    catch (e) { if (t === token && !['subscribe', 'banned', 'auth'].includes(e.code)) P.mount(head('Не получилось открыть экран'), h('div', { class: 'card stack' }, h('p', null, e.message), h('button', { class: 'btn', onclick: render }, 'Повторить'))); }
  }
  P.render = render;
  P.go = (hash) => { if (location.hash === hash) render(); else location.hash = hash; };
  window.addEventListener('hashchange', render);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && P.S.session) { if (!document.querySelector('.overlay')) render(); } });

  // ───── тема оформления ─────
  const T = () => window.PERC_THEME;
  const themeIcon = () => (T() && T().effective() === 'dark' ? 'sun' : 'moon');
  function themeButton() {
    if (!T()) return null;
    const b = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Сменить тему' }, ic(themeIcon()));
    const sync = () => { b.replaceChildren(ic(themeIcon())); b.setAttribute('aria-label', T().effective() === 'dark' ? 'Включить светлую тему' : 'Включить тёмную тему'); };
    b.addEventListener('click', () => { T().toggle(); sync(); haptic(); });
    sync();
    return b;
  }
  function themeCard() {
    if (!T()) return null;
    const names = { auto: 'Авто', light: 'Светлая', dark: 'Тёмная' };
    const wrap = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': 'Тема оформления' });
    const draw = () => wrap.replaceChildren(...T().modes.map((m) => h('button', { type: 'button', role: 'radio', 'aria-checked': String(T().get() === m), 'aria-selected': String(T().get() === m), onclick: () => { T().set(m); draw(); haptic(); } }, names[m])));
    draw();
    return h('div', { class: 'card stack--s' }, h('h2', null, 'Оформление'), wrap, h('p', { class: 'muted small' }, 'Авто — как в Telegram. Выбор запоминается.'));
  }

  Object.assign(P, { h, add, svg, ic, gem, rub, num, dia, fdate, plural, initials, toast, copy, api, post, sheet, confirmSheet, act, head, empty, skeleton, chip, seg, field, inp, choices, multiChoices, switchBtn, haptic, gate, themeButton, themeCard });
})();
