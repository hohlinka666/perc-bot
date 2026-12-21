/* Ещё: баланс, рефералы, история, поддержка. */
(function () {
  'use strict';
  const P = window.PERC, { h, ic, rub, num } = P;

  P.route(/^\/more$/, async () => {
    const S = P.S.session;
    const item = (icon, t, s, href) => h('a', { class: 'item', href }, h('span', { class: 'item__ico' }, ic(icon)), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, t), h('span', { class: 'item__s' }, s)), ic('chev', 'chev'));
    P.mount(h('div', { class: 'stack' }, P.head('Ещё', 'Баланс, друзья и помощь'),
      h('div', { class: 'card card--flush' }, h('div', { class: 'list' },
        item('wallet', 'Баланс', rub(S.user.balance), '#/more/balance'), item('gift', 'Рефералы', 'Приглашайте друзей и получайте бонус', '#/more/refs'),
        item('clock', 'История', 'События по вашему аккаунту', '#/more/history'), item('chat', 'Поддержка', 'Напишите администраторам', '#/more/support'))),
      P.themeCard(),
      S.admin ? h('div', { class: 'card card--flush' }, h('div', { class: 'list' }, item('shield', 'Админ-панель', 'Заявки, игроки, настройки казино', '#/admin'))) : null,
      h('div', { class: 'card card--flush' }, h('div', { class: 'list' },
        h('a', { class: 'item', href: S.config.channel_url, onclick: (e) => { e.preventDefault(); P.openTg(S.config.channel_url); } }, h('span', { class: 'item__ico' }, ic('spark')), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, 'Канал PERC')), ic('chev', 'chev')),
        h('a', { class: 'item', href: S.config.chat_url, onclick: (e) => { e.preventDefault(); P.openTg(S.config.chat_url); } }, h('span', { class: 'item__ico' }, ic('chat')), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, 'Чат игроков')), ic('chev', 'chev'))))));
  }, 'more');

  // ───── баланс ─────
  function topupSheet(cfg) {
    const amt = P.inp({ type: 'number', inputmode: 'decimal', min: cfg.min_topup, placeholder: 'Например, ' + Math.max(cfg.min_topup, 200) });
    P.sheet('Пополнить баланс', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() },
      P.field('Сумма, ₽', amt, 'Минимум ' + rub(cfg.min_topup)),
      h('p', { class: 'muted small' }, 'Администратор пришлёт реквизиты сюда и в бота. Оплатите и нажмите «Я оплатил(а)».'),
      h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/balance/topup', { amount: amt.value }); P.toast('Заявка создана', 'ok'); close(); P.render(); }) }, 'Создать заявку')));
  }
  function withdrawSheet(cfg, balance) {
    const amt = P.inp({ type: 'number', inputmode: 'decimal', min: cfg.min_withdraw, placeholder: 'Не больше ' + num(balance) });
    const det = h('textarea', { class: 'inp', maxlength: 500, placeholder: 'Банк, номер карты или счёта, имя получателя' });
    P.sheet('Вывести деньги', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() },
      P.field('Сумма, ₽', amt, 'Минимум ' + rub(cfg.min_withdraw) + '. Сумма сразу резервируется на балансе.'), P.field('Реквизиты', det),
      h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/balance/withdraw', { amount: amt.value, details: det.value }); P.toast('Заявка на вывод создана', 'ok'); close(); P.render(); }) }, 'Вывести')));
  }

  P.route(/^\/more\/balance$/, async () => {
    const b = await P.api('/api/balance'), cfg = P.S.session.config;
    P.S.session.user.balance = b.balance;
    const kids = [P.head('Баланс', 'Пополнение, вывод, операции', '#/more'),
      h('div', { class: 'card stack' }, h('div', null, h('span', { class: 'muted small' }, 'Доступно'), h('div', { class: 'disp', style: 'font:600 28px var(--f-display)' }, rub(b.balance))),
        h('div', { class: 'btns--row' }, h('button', { class: 'btn', onclick: () => topupSheet(cfg), disabled: !!b.topup }, 'Пополнить'), h('button', { class: 'btn btn--soft', onclick: () => withdrawSheet(cfg, b.balance), disabled: !!b.withdraw }, 'Вывести')))];
    if (b.topup) {
      const t = b.topup;
      kids.push(h('div', { class: 'card stack' }, h('div', { class: 'row-flex' }, h('b', null, 'Пополнение #' + t.id + ' · ' + rub(t.amount)), h('span', { class: 'sp' }), P.chip({ pending: 'Ждём реквизиты', details: 'Ждём оплату', paid: 'Проверяем оплату' }[t.status] || t.status, t.status === 'paid' ? 'wait' : 'solid')),
        t.status === 'pending' ? h('p', { class: 'muted small' }, 'Администратор пришлёт реквизиты в течение нескольких минут. Если он занят, бот выдаст их сам.') : null,
        t.requisites_text ? h('div', { class: 'copybox' }, h('span', { class: 'pre' }, t.requisites_text), h('button', { class: 'icon-btn icon-btn--lav', 'aria-label': 'Скопировать реквизиты', onclick: () => P.copy(t.requisites_text, 'Реквизиты скопированы') }, ic('copy'))) : null,
        h('div', { class: 'btns--row' },
          t.status === 'details' ? h('button', { class: 'btn', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/balance/topup/' + t.id + '/paid', {}); P.toast('Отметили оплату, ждите подтверждения', 'ok'); P.render(); }) }, 'Я оплатил(а)') : null,
          t.status !== 'paid' ? h('button', { class: 'btn btn--ghost', onclick: async (e) => { if (await P.confirmSheet('Отменить заявку?', 'Если вы уже оплатили, не отменяйте её: напишите в поддержку.', 'Отменить заявку', true)) P.act(e.currentTarget, async () => { await P.post('/api/balance/topup/' + t.id + '/cancel', {}); P.toast('Заявка отменена', 'ok'); P.render(); }); } }, 'Отменить заявку') : null)));
    }
    if (b.withdraw) kids.push(h('div', { class: 'notice' }, ic('clock'), h('span', null, 'Заявка на вывод #' + b.withdraw.id + ' на ' + rub(b.withdraw.amount) + ' ждёт администратора.')));
    kids.push(h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Операции'),
      b.transactions.length ? h('div', { class: 'list' }, b.transactions.map((x) => h('div', { class: 'item' }, h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.reason || 'Операция'), h('span', { class: 'item__s' }, P.fdate(x.created_at))), h('span', { class: 'amt ' + (x.amount >= 0 ? 'plus' : 'minus') }, (x.amount >= 0 ? '+' : '−') + rub(Math.abs(x.amount))))))
        : h('p', { class: 'muted small', style: 'padding:8px 20px 20px' }, 'Операций пока нет.')));
    P.mount(h('div', { class: 'stack' }, kids));
  }, 'more');

  // ───── рефералы ─────
  P.route(/^\/more\/refs$/, async () => {
    const r = await P.api('/api/referrals');
    const share = () => P.openTg('https://t.me/share/url?url=' + encodeURIComponent(r.link) + '&text=' + encodeURIComponent('Играй в турниры PERC по моей ссылке'));
    P.mount(h('div', { class: 'stack' }, P.head('Рефералы', 'Бонус ' + rub(r.bonus) + ' за каждого друга', '#/more'),
      h('div', { class: 'card stack' }, h('p', { class: 'small' }, 'Друг получает доступ после подписки на канал и чат, а вы получаете бонус на баланс.'),
        h('div', { class: 'copybox' }, h('span', null, r.link), h('button', { class: 'icon-btn icon-btn--lav', 'aria-label': 'Скопировать ссылку', onclick: () => P.copy(r.link, 'Ссылка скопирована') }, ic('copy'))),
        h('button', { class: 'btn btn--block', onclick: share }, 'Поделиться ссылкой')),
      h('div', { class: 'card card--flush' }, h('div', { class: 'stats' }, h('div', { class: 'stat' }, h('b', null, r.stats.invited), h('span', null, 'приглашено')), h('div', { class: 'stat' }, h('b', null, r.stats.confirmed), h('span', null, 'подтверждено')), h('div', { class: 'stat' }, h('b', null, num(r.stats.earned)), h('span', null, 'заработано ₽')))),
      r.items.length ? h('div', { class: 'card card--flush' }, h('div', { class: 'list' }, r.items.map((x) => h('div', { class: 'item' }, h('span', { class: 'ava' }, P.initials(x.full_name)), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.full_name), h('span', { class: 'item__s' }, P.fdate(x.created_at))), x.ref_paid ? P.chip('Бонус получен', 'ok') : P.chip('Ждём подписку', 'wait')))))
        : P.empty('Пока никого', 'Отправьте ссылку другу, и он появится здесь.')));
  }, 'more');

  // ───── история ─────
  P.route(/^\/more\/history$/, async () => {
    const list = h('div', { class: 'list' });
    const card = h('div', { class: 'card card--flush' }, list);
    let page = 0, total = 0;
    const more = h('button', { class: 'btn btn--ghost btn--block', hidden: true }, 'Показать ещё');
    const load = async () => {
      const r = await P.api('/api/history?page=' + page);
      total = r.total; page += 1;
      list.append(...r.items.map((x) => h('div', { class: 'item' }, h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.title), x.text ? h('span', { class: 'item__s' }, x.text) : null), h('span', { class: 'item__end tiny' }, P.fdate(x.created_at)))));
      more.hidden = list.children.length >= total;
      if (!list.children.length) card.replaceChildren(P.empty('История пуста', 'Здесь появятся заявки, платежи и призы.'));
    };
    more.addEventListener('click', (e) => P.act(e.currentTarget, load));
    P.mount(h('div', { class: 'stack' }, P.head('История', 'Всё, что происходило с аккаунтом', '#/more'), card, more));
    await load();
  }, 'more');

  // ───── поддержка ─────
  P.route(/^\/more\/support$/, async () => {
    const r = await P.api('/api/support');
    const text = h('textarea', { class: 'inp', maxlength: 3000, placeholder: r.active ? 'Ваше сообщение' : 'Опишите вопрос: что случилось и что вы ожидали' });
    const msgs = r.messages || [];
    P.mount(h('div', { class: 'stack' }, P.head('Поддержка', r.active ? 'Обращение #' + r.active.id + ' открыто' : 'Ответим в боте и здесь', '#/more'),
      msgs.length ? h('div', { class: 'card chat' }, msgs.map((m) => h('div', { class: 'msg' + (m.from_admin ? '' : ' me') }, m.text, h('small', null, (m.from_admin ? 'Поддержка · ' : '') + P.fdate(m.created_at))))) : null,
      h('form', { class: 'card form', onsubmit: (e) => e.preventDefault() }, text,
        h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/support', { text: text.value }); P.toast('Сообщение отправлено', 'ok'); P.render(); }) }, r.active ? 'Отправить' : 'Создать обращение'),
        r.active ? h('button', { class: 'btn btn--ghost btn--block', type: 'button', onclick: async (e) => { if (await P.confirmSheet('Закрыть обращение?', 'Если вопрос останется, откройте новое.', 'Закрыть')) P.act(e.currentTarget, async () => { await P.post('/api/support/close'); P.toast('Обращение закрыто', 'ok'); P.render(); }); } }, 'Закрыть обращение') : null)));
  }, 'more');
})();
