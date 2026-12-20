/* Админ-панель (раздел виден только администраторам; права проверяет сервер). */
(function () {
  'use strict';
  const P = window.PERC, { h, ic, rub, num, dia } = P;
  const NAV = [['#/admin', 'Сводка'], ['#/admin/prizes', 'Призы'], ['#/admin/payments', 'Платежи'], ['#/admin/apps', 'Заявки'], ['#/admin/teams', 'Команды'], ['#/admin/tickets', 'Поддержка'], ['#/admin/users', 'Игроки'], ['#/admin/tours', 'Турниры'], ['#/admin/casino', 'Казино']];
  const seg = (cur) => { const s = P.seg(NAV, cur); s.classList.add('seg--scroll'); return s; };
  const frame = (cur, ...kids) => P.mount(h('div', { class: 'stack' }, P.head('Админ-панель', 'Только для администраторов', '#/more'), seg(cur), kids));
  const who = (u, fallback) => (u ? u.name + (u.username ? ' @' + u.username : '') : fallback || '—');
  const ask = (title, label, ok, danger, required) => new Promise((resolve) => {
    let sent = false; const t = h('textarea', { class: 'inp', maxlength: 300, placeholder: label });
    P.sheet(title, (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() }, t,
      h('button', { class: 'btn btn--block' + (danger ? ' btn--danger-solid' : ''), type: 'submit', onclick: () => { if (required && !t.value.trim()) { P.toast('Заполните поле', 'error'); return; } sent = true; resolve(t.value.trim()); close(); } }, ok)), { onclose: () => { if (!sent) resolve(null); } });
  });
  const doIt = (url, body, msg) => (e) => P.act(e.currentTarget, async () => { await P.post(url, body); P.toast(msg, 'ok'); P.render(); });

  P.route(/^\/admin$/, async () => {
    const r = await P.api('/api/admin/summary'), s = r.stats, c = r.counters;
    const t = (v, l, href) => h('a', { class: 'tile', href, style: 'text-decoration:none;color:inherit' }, h('b', { class: 'disp', style: 'font:600 20px var(--f-display);display:block' }, v), h('span', { class: 'small muted' }, l));
    const cs = r.casino;
    frame('#/admin', h('div', { class: 'game-stats', style: 'grid-template-columns:repeat(2,1fr)' }, t(r.prizes_pending, 'призов к выдаче', '#/admin/prizes'), t(c.pay, 'платежей ждут', '#/admin/payments'), t(c.apps, 'заявок на турниры', '#/admin/apps'), t(c.teams, 'команд на проверке', '#/admin/teams'), t(c.tickets, 'обращений', '#/admin/tickets')),
      h('div', { class: 'card' }, h('h2', null, 'Проект'), h('dl', { class: 'kv' }, h('dt', null, 'Игроков'), h('dd', null, num(s.users) + ' (+' + s.users_today + ' сегодня)'), h('dt', null, 'Сумма на балансах'), h('dd', null, rub(s.balance_total)), h('dt', null, 'Пополнено'), h('dd', null, rub(s.topups)), h('dt', null, 'Выведено'), h('dd', null, rub(s.withdrawn)), h('dt', null, 'Выплачено призов'), h('dd', null, rub(s.prizes_total)))),
      h('div', { class: 'card' }, h('h2', null, 'Казино сегодня'), h('dl', { class: 'kv' },
        h('dt', null, 'Орёл и решка'), h('dd', null, cs.coin.n_today + ' игр · ставки ' + rub(cs.coin.bets_today) + ' · ' + num(cs.coin.diamonds_today) + ' 💎'),
        h('dt', null, 'Минёр'), h('dd', null, cs.mines.n_today + ' игр · ставки ' + rub(cs.mines.bets_today) + ' · ' + num(cs.mines.diamonds_today) + ' 💎'),
        h('dt', null, 'Рулетка'), h('dd', null, cs.roulette.spins_today + ' прокр. · выручка ' + rub(cs.roulette.revenue_today)))));
  }, 'more');

  P.route(/^\/admin\/prizes$/, async () => {
    const st = (/status=(\w+)/.exec(location.hash) || [0, 'pending'])[1];
    const r = await P.api('/api/admin/prizes?status=' + st);
    const sub = h('div', { class: 'seg' }, [['pending', 'К выдаче'], ['need_id', 'Ждут ID'], ['issued', 'Выдано'], ['declined', 'Отклонено']].map(([k, l]) => h('a', { href: '#/admin/prizes?status=' + k, 'aria-current': k === st ? 'page' : null }, l)));
    frame('#/admin/prizes', sub, r.items.length ? r.items.map((x) => h('div', { class: 'card stack--s' }, h('div', { class: 'row-flex' }, h('b', null, x.full_name || x.user_id), h('span', { class: 'sp' }), dia(x.total)), h('p', { class: 'muted small' }, (x.n || 1) + ' выигр.' + (x.username ? ' · @' + x.username : '')),
      x.game_id ? h('div', { class: 'copybox' }, h('span', null, 'ID ' + x.game_id + ' (' + x.server_id + ')'), h('button', { class: 'icon-btn icon-btn--lav', 'aria-label': 'Скопировать ID', onclick: () => P.copy(x.game_id + ' (' + x.server_id + ')', 'ID скопирован') }, ic('copy'))) : null,
      st === 'pending' ? h('div', { class: 'btns--row' }, h('button', { class: 'btn btn--ok btn--s', onclick: async (e) => { if (await P.confirmSheet('Алмазы выданы?', 'Отметьте после пополнения аккаунта ' + x.game_id + '. Игрок получит уведомление.', 'Выдано')) doIt('/api/admin/prizes/' + x.batch + '/issued', {}, 'Отмечено как выданное')(e); } }, 'Выдано'),
        h('button', { class: 'btn btn--ghost btn--s', onclick: doIt('/api/admin/prizes/' + x.batch + '/reask', {}, 'Игрок получил просьбу') }, 'Неверный ID'),
        h('button', { class: 'btn btn--danger btn--s', onclick: async (e) => { const reason = await ask('Отклонить приз', 'Причина для игрока', 'Отклонить', true, true); if (reason) doIt('/api/admin/prizes/' + x.batch + '/decline', { reason }, 'Приз отклонён')(e); } }, 'Отклонить')) : null))
      : P.empty('Здесь пусто', 'Когда появятся заявки, они будут здесь.'));
  }, 'more');

  P.route(/^\/admin\/payments$/, async () => {
    const r = await P.api('/api/admin/payments');
    frame('#/admin/payments', r.items.length ? r.items.map((p) => {
      const isTop = p.kind === 'topup';
      return h('div', { class: 'card stack--s' }, h('div', { class: 'row-flex' }, h('b', null, (isTop ? 'Пополнение' : 'Вывод') + ' #' + p.id), h('span', { class: 'sp' }), h('b', null, rub(p.amount))),
        h('p', { class: 'muted small' }, who(p.user) + ' · ' + P.fdate(p.created_at) + ' · ' + ({ pending: isTop ? 'ждёт реквизитов' : 'ждёт выплаты', paid: 'оплату отметили' }[p.status] || p.status)),
        !isTop && p.details ? h('div', { class: 'copybox' }, h('span', { class: 'pre' }, p.details), h('button', { class: 'icon-btn icon-btn--lav', 'aria-label': 'Скопировать реквизиты', onclick: () => P.copy(p.details) }, ic('copy'))) : null,
        h('div', { class: 'btns--row' },
          isTop && p.status === 'pending' ? h('button', { class: 'btn btn--s', onclick: async (e) => { const text = await ask('Реквизиты для пополнения', 'Текст реквизитов. Пусто — выдать из пула', 'Отправить реквизиты', false, false); if (text !== null) doIt('/api/admin/payments/' + p.id + '/requisites', { text }, 'Реквизиты отправлены')(e); } }, 'Отправить реквизиты') : null,
          p.status === 'paid' || !isTop ? h('button', { class: 'btn btn--ok btn--s', onclick: async (e) => { if (await P.confirmSheet('Подтвердить ' + (isTop ? 'пополнение' : 'выплату') + '?', isTop ? rub(p.amount) + ' зачислится на баланс игрока ровно один раз.' : 'Отметьте после перевода ' + rub(p.amount) + ' по реквизитам.', 'Подтвердить')) doIt('/api/admin/payments/' + p.id + '/approve', {}, 'Подтверждено')(e); } }, 'Подтвердить') : null,
          h('button', { class: 'btn btn--danger btn--s', onclick: async (e) => { const reason = await ask('Отклонить заявку', 'Причина для игрока', 'Отклонить', true, true); if (reason) doIt('/api/admin/payments/' + p.id + '/decline', { reason }, 'Заявка отклонена')(e); } }, 'Отклонить')));
    }) : P.empty('Платежей нет', 'Все заявки обработаны.'));
  }, 'more');

  P.route(/^\/admin\/apps$/, async () => {
    const r = await P.api('/api/admin/apps');
    frame('#/admin/apps', r.items.length ? r.items.map((a) => h('div', { class: 'card stack--s' }, h('b', null, a.tour_title || 'Турнир'), h('p', { class: 'small' }, a.team_name + ' · ' + who(a.user)), h('p', { class: 'muted small pre' }, a.roster || ''),
      h('div', { class: 'btns--row' }, h('button', { class: 'btn btn--ok btn--s', onclick: async (e) => { const link = await ask('Одобрить заявку', 'Ссылка на чат' + (a.default_link ? ' (пусто — ' + a.default_link + ')' : ''), 'Одобрить', false, !a.default_link); if (link !== null) doIt('/api/admin/apps/' + a.id + '/approve', { link }, 'Заявка одобрена')(e); } }, 'Одобрить'),
        h('button', { class: 'btn btn--danger btn--s', onclick: async (e) => { const reason = await ask('Отклонить заявку', 'Причина для игрока', 'Отклонить', true, false); if (reason !== null) doIt('/api/admin/apps/' + a.id + '/decline', { reason }, 'Заявка отклонена')(e); } }, 'Отклонить')))) : P.empty('Новых заявок нет', 'Заявки на турниры появятся здесь.'));
  }, 'more');

  P.route(/^\/admin\/teams$/, async () => {
    const r = await P.api('/api/admin/teams');
    frame('#/admin/teams', r.items.length ? r.items.map((t) => h('div', { class: 'card stack--s' }, h('div', { class: 'row-flex' }, h('span', { class: 'tag' }, t.tag || '—'), h('b', null, t.name)), h('p', { class: 'muted small' }, 'Капитан: ' + who(t.owner)), h('p', { class: 'small pre' }, t.description || ''),
      h('div', { class: 'btns--row' }, h('button', { class: 'btn btn--ok btn--s', onclick: async (e) => { const link = await ask('Одобрить команду', 'Ссылка на чат команды', 'Одобрить', false, true); if (link) doIt('/api/admin/teams/' + t.id + '/approve', { link }, 'Команда одобрена')(e); } }, 'Одобрить'),
        h('button', { class: 'btn btn--danger btn--s', onclick: async (e) => { const reason = await ask('Отклонить команду', 'Причина для капитана', 'Отклонить', true, false); if (reason !== null) doIt('/api/admin/teams/' + t.id + '/decline', { reason }, 'Команда отклонена')(e); } }, 'Отклонить')))) : P.empty('Команд на проверке нет', 'Новые заявки появятся здесь.'));
  }, 'more');

  P.route(/^\/admin\/tickets$/, async () => {
    const r = await P.api('/api/admin/tickets');
    frame('#/admin/tickets', r.items.length ? r.items.map((t) => {
      const text = h('textarea', { class: 'inp', maxlength: 3000, placeholder: 'Ответ игроку' });
      return h('div', { class: 'card stack--s' }, h('div', { class: 'row-flex' }, h('b', null, '#' + t.id + ' · ' + (t.full_name || t.user_id)), h('span', { class: 'sp' }), P.chip(t.status === 'open' ? 'Ждёт ответа' : 'Отвечено', t.status === 'open' ? 'wait' : 'plain')),
        h('div', { class: 'chat' }, (t.messages || []).slice(-6).map((m) => h('div', { class: 'msg' + (m.from_admin ? ' me' : '') }, m.text, h('small', null, P.fdate(m.created_at))))), text,
        h('div', { class: 'btns--row' }, h('button', { class: 'btn btn--s', onclick: (e) => { if (!text.value.trim()) return P.toast('Напишите ответ', 'error'); doIt('/api/admin/tickets/' + t.id + '/reply', { text: text.value }, 'Ответ отправлен')(e); } }, 'Ответить'),
          h('button', { class: 'btn btn--ghost btn--s', onclick: (e) => { if (!text.value.trim()) return P.toast('Напишите ответ', 'error'); doIt('/api/admin/tickets/' + t.id + '/reply', { text: text.value, close: true }, 'Ответили и закрыли')(e); } }, 'Ответить и закрыть')));
    }) : P.empty('Обращений нет', 'Когда игроки напишут, обращения появятся здесь.'));
  }, 'more');

  function userSheet(id) {
    P.sheet('Игрок', (close) => {
      const body = h('div', { class: 'stack' }, P.skeleton());
      P.api('/api/admin/users/' + id).then((r) => {
        const u = r.user, amt = P.inp({ type: 'number', inputmode: 'decimal', placeholder: '+100 или −50' }), why = P.inp({ placeholder: 'Причина' });
        body.replaceChildren(h('dl', { class: 'kv' }, h('dt', null, 'Имя'), h('dd', null, u.full_name), h('dt', null, 'Баланс'), h('dd', null, rub(u.balance)), h('dt', null, 'Ранг'), h('dd', null, u.rank), h('dt', null, 'Турниры / победы'), h('dd', null, u.tournaments + ' / ' + u.wins), h('dt', null, 'Ник в игре'), h('dd', null, (u.profile && u.profile.game_nick) || '—')),
          h('form', { class: 'form', onsubmit: (e) => e.preventDefault() }, P.field('Изменить баланс, ₽', amt), P.field('Причина', why), h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { const v = await P.post('/api/admin/users/' + id + '/balance', { amount: amt.value, reason: why.value }); P.toast('Баланс: ' + rub(v.balance), 'ok'); close(); P.render(); }) }, 'Применить')),
          h('button', { class: 'btn btn--danger btn--block', onclick: async (e) => { const ban = !u.banned; if (await P.confirmSheet(ban ? 'Заблокировать игрока?' : 'Разблокировать игрока?', '', ban ? 'Заблокировать' : 'Разблокировать', ban)) P.act(e.currentTarget, async () => { await P.post('/api/admin/users/' + id + '/ban', { banned: ban }); P.toast(ban ? 'Игрок заблокирован' : 'Игрок разблокирован', 'ok'); close(); P.render(); }); } }, u.banned ? 'Разблокировать' : 'Заблокировать'));
      }).catch((e) => body.replaceChildren(h('p', null, e.message)));
      return body;
    });
  }
  P.route(/^\/admin\/users$/, async () => {
    const q = decodeURIComponent((/q=([^&]*)/.exec(location.hash) || [0, ''])[1]);
    const r = await P.api('/api/admin/users' + (q ? '?q=' + encodeURIComponent(q) : ''));
    const s = P.inp({ type: 'search', placeholder: 'ID или @username', value: q, 'aria-label': 'Найти игрока' });
    s.addEventListener('keydown', (e) => { if (e.key === 'Enter') location.hash = '#/admin/users?q=' + encodeURIComponent(s.value.trim()); });
    frame('#/admin/users', s, r.items.length ? h('div', { class: 'card card--flush' }, h('div', { class: 'list' }, r.items.map((u) => h('button', { class: 'item', onclick: () => userSheet(u.id) }, h('span', { class: 'ava' }, P.initials(u.name)), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, u.name), h('span', { class: 'item__s' }, '#' + u.id + (u.username ? ' · @' + u.username : ''))), u.banned ? P.chip('Блок', 'bad') : h('span', { class: 'item__end num' }, rub(u.balance)))))) : P.empty('Никого не нашли', 'Игрок должен хотя бы раз запустить бота.'));
  }, 'more');

  P.route(/^\/admin\/tours$/, async () => {
    const r = await P.api('/api/admin/tournaments');
    const create = () => {
      const f = {}; ['title', 'date', 'format', 'slots', 'prize'].forEach((k) => (f[k] = P.inp({ maxlength: 80 }))); f.description = h('textarea', { class: 'inp', maxlength: 1000 }); f.rules = h('textarea', { class: 'inp', maxlength: 1500 });
      P.sheet('Новый турнир', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() }, P.field('Название', f.title), P.field('Дата и время', f.date), P.field('Формат', f.format), P.field('Мест', f.slots, 'Например, 8 команд'), P.field('Призовой фонд', f.prize), P.field('Описание', f.description), P.field('Правила', f.rules),
        h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { const b = {}; for (const k in f) b[k] = f[k].value; await P.post('/api/admin/tournaments', b); P.toast('Турнир создан', 'ok'); close(); P.render(); }) }, 'Создать турнир')));
    };
    const sw = (t, field, label) => h('div', { class: 'row-flex' }, h('span', { class: 'small', style: 'flex:1' }, label), P.switchBtn(t[field], async () => { await P.post('/api/admin/tournaments/' + t.id + '/flag', { field, value: !t[field] }); t[field] = !t[field]; return t[field]; }));
    frame('#/admin/tours', h('button', { class: 'btn btn--block', onclick: create }, 'Создать турнир'), r.items.length ? r.items.map((t) => h('div', { class: 'card stack--s' }, h('b', null, t.title), h('p', { class: 'muted small' }, [t.date, t.format, t.slots && ('мест: ' + t.slots), 'одобрено ' + t.approved].filter(Boolean).join(' · ')), sw(t, 'active', 'Виден игрокам'), sw(t, 'reg_open', 'Регистрация открыта'), sw(t, 'finished', 'Завершён'))) : P.empty('Турниров нет', 'Создайте первый.'));
  }, 'more');

  // ───── настройки казино ─────
  const SETTINGS = [
    ['Выигрыш в алмазах', [['diamond_rate', 'Курс: ₽ за 1 💎', 'Сколько рублей выигрыша приходится на один алмаз. Выше курс — меньше алмазов.'], ['limits', 'Лимиты: мин | макс ставка | макс выигрыш', 'Ставки в ₽, максимальный выигрыш — рублёвый эквивалент.']]],
    ['Орёл и решка', [['coin_chance', 'Шанс выигрыша, %', 'Игрокам не показывается.'], ['coin_mult', 'Множитель', 'Игрок видит его на экране.']]],
    ['Минёр', [['mines_luck', 'Удача, %', '100 — честная игра. Игрокам не показывается.'], ['mines_edge', 'Комиссия, %', 'Вычитается из множителей.'], ['mines_count', 'Число мин', 'От 1 до 10, действует на новые игры.']]],
    ['Рулетка', [['roulette_win_free', 'Шанс: ежедневная, %', ''], ['roulette_win_paid', 'Шанс: платная, %', ''], ['roulette_price', 'Цена докрутки, ₽', ''], ['roulette_budget', 'Дневной бюджет, 💎', '0 — без ограничения.']]],
  ];
  P.route(/^\/admin\/casino$/, async () => {
    const s = await P.api('/api/admin/casino');
    const row = ([key, label, hint]) => {
      const i = P.inp({ value: String(s[key]), inputmode: 'decimal', 'aria-label': label });
      return h('div', { class: 'field' }, h('span', { class: 'lbl' }, label), h('div', { class: 'row-flex', style: 'flex-wrap:nowrap' }, i, h('button', { class: 'btn btn--s btn--soft', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/admin/casino/set', { key, value: i.value }); P.toast('Сохранено', 'ok'); }) }, 'Сохранить')), hint ? h('span', { class: 'hint' }, hint) : null);
    };
    const tog = (game, label) => h('div', { class: 'row-flex' }, h('b', { style: 'flex:1' }, label), P.switchBtn(s.enabled[game], async () => (await P.post('/api/admin/casino/toggle', { game })).enabled[game]));
    const uGame = P.inp({ placeholder: 'ежедн, плат, орёл, минёр или все' }), uWho = P.inp({ placeholder: 'ID или @username' }), uVal = P.inp({ placeholder: '100 или «сброс»' });
    frame('#/admin/casino', h('div', { class: 'card stack' }, h('h2', null, 'Игры'), tog('roulette', 'Рулетка'), tog('coin', 'Орёл и решка'), tog('mines', 'Минёр')),
      SETTINGS.map(([t, items]) => h('div', { class: 'card stack' }, h('h2', null, t), items.map(row))),
      h('form', { class: 'card form', onsubmit: (e) => e.preventDefault() }, h('h2', null, 'Личный шанс игроку'), P.field('Игрок', uWho), P.field('Игра', uGame), P.field('Значение', uVal, 'Личный шанс важнее общего. Игрок его не видит.'),
        h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/admin/casino/user', { user: uWho.value, game: uGame.value, value: uVal.value }); P.toast('Сохранено', 'ok'); }) }, 'Применить')));
  }, 'more');
})();
