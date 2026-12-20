/* Турниры: ежедневный 1v1, список турниров, заявки. */
(function () {
  'use strict';
  const P = window.PERC, { h, ic, rub, num } = P;
  const NAV = [['#/play/duel', 'Турнир 1v1'], ['#/play/tours', 'Турниры'], ['#/play/apps', 'Мои заявки']];
  const APP_ST = { pending: ['На рассмотрении', 'wait'], approved: ['Одобрена', 'ok'], declined: ['Отклонена', 'bad'], cancelled: ['Отозвана', 'plain'], disqualified: ['Дисквалифицирован', 'bad'] };
  const seats = (taken, slots) => h('div', { class: 'seats', role: 'img', 'aria-label': 'Занято мест: ' + taken + ' из ' + slots }, Array.from({ length: slots }, (_, i) => h('i', { class: i < taken ? 'on' : '' })));

  function lanePicker() { return P.choices(P.S.session.config.lanes, null); }

  function joinSheet(d) {
    const u = P.S.session.user;
    const nick = P.inp({ value: (u.profile && u.profile.game_nick) || '', maxlength: 24, placeholder: 'Ник в Mobile Legends', required: true });
    const lane = lanePicker();
    P.sheet('Запись на турнир 1v1', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() },
      h('div', { class: 'notice' }, ic('wallet'), h('span', null, 'Взнос ' + rub(d.fee) + ' спишется с баланса. Пока идёт запись, участие можно отменить, и взнос вернётся.')),
      P.field('Игровой ник', nick),
      h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Линия'), lane),
      h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => {
        if (!lane.value()) throw new Error('Выберите линию.');
        const r = await P.post('/api/duel/join', { nick: nick.value, lane: lane.value() });
        P.S.session.user = r.user; P.toast('Вы записаны на турнир 1v1', 'ok'); close(); P.render();
      }) }, 'Записаться за ' + rub(d.fee))));
  }

  async function duelView() {
    const { duel: d } = await P.api('/api/duel');
    const kids = [P.head('Турниры', 'Ежедневный 1v1 и турниры PERC'), P.seg(NAV, '#/play/duel')];
    if (!d.enabled) { P.mount(h('div', { class: 'stack' }, kids, P.empty('Ежедневный турнир выключен', 'Загляните позже или откройте список турниров.'))); return; }
    const chipKind = { open: 'ok', upcoming: 'wait', closed: 'plain', finished: 'plain', cancelled: 'bad' }[d.phase];
    kids.push(h('article', { class: 'ticket', style: '--cut:54%' },
      h('div', { class: 'ticket__top' },
        h('div', { class: 'row-flex' }, h('h3', null, 'Дуэль 1v1 · ' + d.day), h('span', { class: 'sp' }), P.chip(d.label, chipKind)),
        h('div', { class: 'ticket__meta' }, h('span', null, 'Запись ' + d.window), h('span', null, 'Взнос ' + rub(d.fee))),
        seats(d.taken, d.slots),
        h('p', { class: 'small muted' }, 'Занято ' + d.taken + ' из ' + d.slots)),
      h('div', { class: 'ticket__line' }),
      h('div', { class: 'ticket__bot' },
        h('div', { class: 'ticket__prize' }, h('small', null, 'Приз победителю'), h('b', null, rub(d.prize))),
        d.mine
          ? (d.phase === 'open' ? h('button', { class: 'btn btn--danger btn--s', onclick: async (e) => { if (await P.confirmSheet('Отменить участие?', 'Взнос ' + rub(d.fee) + ' вернётся на баланс.', 'Отменить участие', true)) P.act(e.currentTarget, async () => { const r = await P.post('/api/duel/leave'); P.S.session.user = r.user; P.toast('Участие отменено', 'ok'); P.render(); }); } }, 'Отменить участие') : P.chip('Вы участвуете', 'ok'))
          : (d.phase === 'open' ? (d.taken >= d.slots ? P.chip('Мест нет', 'plain') : h('button', { class: 'btn', onclick: () => joinSheet(d) }, 'Записаться')) : null))));
    if (d.winner) kids.push(h('div', { class: 'notice notice--ok' }, ic('trophy'), h('span', null, 'Победитель дня: ' + d.winner)));
    kids.push(h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Состав'),
      d.entries.length ? h('div', { class: 'list' }, d.entries.map((e, i) => h('div', { class: 'item' + (e.mine ? ' me-row' : '') },
        h('span', { class: 'ava' }, P.initials(e.nick)), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, e.nick + (e.mine ? ' (вы)' : '')), h('span', { class: 'item__s' }, e.lane)), e.status === 'dq' ? P.chip('Дисквалификация', 'bad') : null)))
        : h('p', { class: 'muted small', style: 'padding:8px 20px 20px' }, 'Пока никто не записался. Станьте первым.')));
    if (d.history && d.history.length) kids.push(h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Ваши прошлые дуэли'),
      h('div', { class: 'list' }, d.history.map((x) => h('div', { class: 'item' }, h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.day), h('span', { class: 'item__s' }, x.nick + ' · ' + x.lane)), x.winner_id === P.S.session.user.id ? P.chip('Победа', 'ok') : P.chip({ finished: 'Сыграно', cancelled: 'Отменён', active: 'Идёт' }[x.duel_status] || x.duel_status, 'plain'))))));
    P.mount(h('div', { class: 'stack' }, kids));
  }

  function ticket(t) {
    const st = { open: ['Запись открыта', 'ok'], full: ['Мест нет', 'plain'], closed: ['Запись закрыта', 'plain'], finished: ['Завершён', 'plain'] }[t.state];
    return h('a', { class: 'ticket ticket--link', href: '#/play/t/' + t.id },
      h('div', { class: 'ticket__top' }, h('div', { class: 'row-flex' }, h('h3', null, t.title), h('span', { class: 'sp' }), P.chip(st[0], st[1])),
        h('div', { class: 'ticket__meta' }, t.date ? h('span', null, t.date) : null, t.format ? h('span', null, t.format) : null, t.slots ? h('span', null, 'Мест: ' + t.slots) : null)),
      h('div', { class: 'ticket__line' }),
      h('div', { class: 'ticket__bot' }, h('div', { class: 'ticket__prize' }, h('small', null, 'Призовой фонд'), h('b', null, t.prize || 'уточняется')),
        t.mine ? P.chip(APP_ST[t.mine.status] ? APP_ST[t.mine.status][0] : t.mine.status, (APP_ST[t.mine.status] || [0, 'plain'])[1]) : null));
  }

  async function toursView() {
    const r = await P.api('/api/tournaments');
    P.mount(h('div', { class: 'stack' }, P.head('Турниры', 'Ежедневный 1v1 и турниры PERC'), P.seg(NAV, '#/play/tours'),
      r.items.length ? r.items.map(ticket) : P.empty('Пока нет открытых турниров', 'Новые появятся здесь, а мы напишем в боте.')));
  }

  function applySheet(t) {
    const u = P.S.session.user, isCap = u.team && u.team.role === 'captain';
    let kind = 'solo';
    const nick = P.inp({ value: (u.profile && u.profile.game_nick) || '', maxlength: 24, placeholder: 'Ник в Mobile Legends' });
    const lane = lanePicker();
    const soloBox = h('div', { class: 'form' }, P.field('Игровой ник', nick), h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Линия'), lane));
    const teamBox = h('div', { class: 'notice', hidden: true }, ic('team'), h('span', null, 'Состав возьмём из команды «' + (u.team ? u.team.name : '') + '». Нужно минимум ' + P.S.session.config.team_min + ' игроков.'));
    P.sheet('Заявка на «' + t.title + '»', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() },
      isCap ? P.choices([['solo', 'Один'], ['team', 'Командой']], 'solo', (v) => { kind = v; soloBox.hidden = v === 'team'; teamBox.hidden = v !== 'team'; }) : null,
      soloBox, teamBox,
      h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => {
        if (kind === 'solo' && !lane.value()) throw new Error('Выберите линию.');
        await P.post('/api/tournaments/' + t.id + '/apply', kind === 'team' ? { kind: 'team' } : { kind: 'solo', nick: nick.value, lane: lane.value() });
        P.toast('Заявка отправлена', 'ok'); close(); P.render();
      }) }, 'Отправить заявку')));
  }

  async function tourView(m) {
    const { tournament: t } = await P.api('/api/tournaments/' + m[1]);
    const st = APP_ST[t.mine && t.mine.status];
    const kids = [P.head(t.title, t.date || null, '#/play/tours'), ticket(t)];
    kids[1].removeAttribute('href');
    if (t.description) kids.push(h('div', { class: 'card' }, h('p', { class: 'pre' }, t.description)));
    kids.push(h('div', { class: 'card' }, h('dl', { class: 'kv' },
      h('dt', null, 'Формат'), h('dd', null, t.format || 'уточняется'), h('dt', null, 'Мест'), h('dd', null, t.slots || 'без лимита'),
      h('dt', null, 'Одобрено'), h('dd', null, String(t.approved)), h('dt', null, 'На рассмотрении'), h('dd', null, String(t.pending)))));
    if (t.rules) kids.push(h('div', { class: 'card' }, h('h2', null, 'Правила'), h('p', { class: 'pre small' }, t.rules)));
    if (t.mine) kids.push(h('div', { class: 'card stack--s' }, h('div', { class: 'row-flex' }, h('b', null, 'Ваша заявка #' + t.mine.id), h('span', { class: 'sp' }), P.chip(st ? st[0] : t.mine.status, st ? st[1] : 'plain')), h('p', { class: 'muted small' }, t.mine.team || '')));
    else if (t.state === 'open') kids.push(h('button', { class: 'btn btn--block', onclick: () => applySheet(t) }, 'Подать заявку'));
    P.mount(h('div', { class: 'stack' }, kids));
  }

  async function appsView() {
    const r = await P.api('/api/my/applications');
    P.mount(h('div', { class: 'stack' }, P.head('Турниры', 'Ежедневный 1v1 и турниры PERC'), P.seg(NAV, '#/play/apps'),
      r.items.length ? h('div', { class: 'card card--flush' }, h('div', { class: 'list' }, r.items.map((a) => {
        const st = APP_ST[a.status] || [a.status, 'plain'];
        return h('div', { class: 'item' }, h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, a.title || ('Заявка #' + a.id)), h('span', { class: 'item__s' }, (a.team_name || '') + ' · ' + P.fdate(a.created_at))),
          h('span', { class: 'stack--s', style: 'justify-items:end' }, P.chip(st[0], st[1]),
            a.status === 'pending' || a.status === 'approved' ? h('button', { class: 'link small', onclick: async (e) => { if (await P.confirmSheet('Отозвать заявку?', 'Заявку #' + a.id + ' можно будет подать заново, пока идёт регистрация.', 'Отозвать', true)) P.act(e.currentTarget, async () => { await P.post('/api/applications/' + a.id + '/cancel'); P.toast('Заявка отозвана', 'ok'); P.render(); }); } }, 'Отозвать') : null));
      }))) : P.empty('Заявок пока нет', 'Подайте заявку на турнир, и она появится здесь.', h('a', { class: 'btn', href: '#/play/tours' }, 'Выбрать турнир'))));
  }

  P.route(/^\/play$/, (m, t) => duelView(), 'play');
  P.route(/^\/play\/duel$/, duelView, 'play');
  P.route(/^\/play\/tours$/, toursView, 'play');
  P.route(/^\/play\/apps$/, appsView, 'play');
  P.route(/^\/play\/t\/(\d+)$/, tourView, 'play');
})();
