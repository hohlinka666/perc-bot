/* Команды и рейтинг. */
(function () {
  'use strict';
  const P = window.PERC, { h, ic, rub, num } = P;
  const NAV = [['#/teams', 'Каталог'], ['#/teams/mine', 'Моя команда'], ['#/teams/rating', 'Рейтинг']];

  const teamRow = (t) => h('a', { class: 'item', href: '#/teams/' + t.id },
    h('span', { class: 'tag' }, t.tag || '—'), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, t.name),
      h('span', { class: 'item__s' }, t.members + ' ' + P.plural(t.members, 'игрок', 'игрока', 'игроков') + ' · ' + t.wins + ' ' + P.plural(t.wins, 'победа', 'победы', 'побед'))),
    t.recruitment ? P.chip('Набор', 'ok') : null, ic('chev', 'chev'));

  async function catalog() {
    let only = false, q = '';
    const box = h('div', { class: 'card card--flush' });
    let items = [];
    const draw = () => {
      const f = items.filter((t) => (!q || (t.name + ' ' + (t.tag || '')).toLowerCase().includes(q.toLowerCase())));
      box.replaceChildren(f.length ? h('div', { class: 'list' }, f.map(teamRow)) : P.empty('Ничего не нашли', only ? 'Откройте полный каталог или создайте свою команду.' : 'Измените запрос или создайте свою команду.'));
    };
    const load = async () => { box.replaceChildren(P.skeleton()); items = (await P.api('/api/teams' + (only ? '?open=1' : ''))).items; draw(); };
    const search = P.inp({ type: 'search', placeholder: 'Название или тег', 'aria-label': 'Поиск команды', oninput: (e) => { q = e.target.value; draw(); } });
    P.mount(h('div', { class: 'stack' }, P.head('Команды', 'Найдите состав или создайте свой'), P.seg(NAV, '#/teams'), search,
      h('div', { class: 'row-flex' }, P.choices([[false, 'Все'], [true, 'Идёт набор']], false, async (v) => { only = v; await load(); }), h('span', { class: 'sp' }), h('a', { class: 'btn btn--s', href: '#/teams/new' }, 'Создать команду')), box));
    await load();
  }

  const memberRow = (m, extra) => h('div', { class: 'item' }, h('span', { class: 'ava' }, P.initials(m.nick || m.name)),
    h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, (m.nick || m.name) + (m.role === 'captain' ? ' · капитан' : '')),
      h('span', { class: 'item__s' }, [m.rank, m.lanes].filter(Boolean).join(' · ') || m.name)), extra || null);

  async function teamView(m) {
    const r = await P.api('/api/teams/' + m[1]);
    const t = r.team;
    P.mount(h('div', { class: 'stack' }, P.head(t.name, '[' + (t.tag || '') + '] ' + (r.position ? 'место ' + r.position + ' в рейтинге' : 'пока вне рейтинга'), '#/teams'),
      t.description ? h('div', { class: 'card' }, h('p', { class: 'pre' }, t.description)) : null,
      h('div', { class: 'card card--flush' }, h('div', { class: 'stats' }, h('div', { class: 'stat' }, h('b', null, t.members), h('span', null, 'игроков')), h('div', { class: 'stat' }, h('b', null, t.tournaments), h('span', null, 'турниров')), h('div', { class: 'stat' }, h('b', null, t.wins), h('span', null, 'побед')))),
      h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Состав'), h('div', { class: 'list' }, r.members.map((x) => memberRow(x)))),
      r.chat_link ? h('div', { class: 'copybox' }, h('span', null, r.chat_link), h('button', { class: 'btn btn--s btn--soft', onclick: () => P.openTg(r.chat_link) }, 'Открыть чат')) : null,
      r.can_join ? h('button', { class: 'btn btn--block', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/teams/' + t.id + '/join'); P.toast('Заявка отправлена капитану', 'ok'); P.render(); }) }, 'Подать заявку в команду')
        : (!r.has_profile && t.recruitment ? h('div', { class: 'notice' }, ic('user'), h('span', null, 'Чтобы вступить, заполните анкету игрока на главной.'), h('a', { class: 'link', href: '#/home' }, 'Заполнить')) : null)));
  }

  async function mine() {
    const r = await P.api('/api/my/team');
    const kids = [P.head('Команды', 'Найдите состав или создайте свой'), P.seg(NAV, '#/teams/mine')];
    if (!r.team) {
      if (r.pending) kids.push(h('div', { class: 'card stack--s' }, h('div', { class: 'row-flex' }, h('b', null, r.pending.name), h('span', { class: 'sp' }), P.chip('Ждёт одобрения', 'wait')), h('p', { class: 'muted small' }, 'Администратор проверит заявку на создание. Мы напишем в боте о решении.')));
      else kids.push(P.empty('Вы пока без команды', 'Вступите в существующую или соберите свою.', h('div', { class: 'btns--row' }, h('a', { class: 'btn', href: '#/teams' }, 'Выбрать команду'), h('a', { class: 'btn btn--soft', href: '#/teams/new' }, 'Создать команду'))));
      (r.requests || []).length && kids.push(h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Ваши заявки'), h('div', { class: 'list' }, r.requests.map((x) => h('div', { class: 'item' }, h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.team_name || x.name || 'Команда'), h('span', { class: 'item__s' }, P.fdate(x.created_at))), P.chip({ pending: 'Ждёт ответа', accepted: 'Принята', approved: 'Принята', declined: 'Отклонена' }[x.status] || x.status, x.status === 'declined' ? 'bad' : 'wait'))))));
      P.mount(h('div', { class: 'stack' }, kids)); return;
    }
    const t = r.team, cap = t.role === 'captain';
    kids.push(h('div', { class: 'card card--flush' }, h('div', { class: 'item' }, h('span', { class: 'tag' }, t.tag || '—'), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, t.name), h('span', { class: 'item__s' }, cap ? 'Вы капитан' : 'Вы в составе')), t.position ? P.chip('Место ' + t.position, 'solid') : null),
      h('div', { class: 'stats', style: 'border-top:1px solid var(--line)' }, h('div', { class: 'stat' }, h('b', null, t.members), h('span', null, 'игроков')), h('div', { class: 'stat' }, h('b', null, t.tournaments), h('span', null, 'турниров')), h('div', { class: 'stat' }, h('b', null, t.wins), h('span', null, 'побед')))));
    if (cap && (r.requests || []).length) kids.push(h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Заявки в команду'), h('div', { class: 'list' }, r.requests.map((q) => h('div', { class: 'item', style: 'align-items:flex-start' },
      h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, q.name), h('span', { class: 'item__s pre' }, q.profile || ''),
        h('span', { class: 'btns--row', style: 'margin-top:10px' }, h('button', { class: 'btn btn--s', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/my/team/requests/' + q.id + '/accept'); P.toast('Игрок принят', 'ok'); P.render(); }) }, 'Принять'),
          h('button', { class: 'btn btn--s btn--ghost', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/my/team/requests/' + q.id + '/decline'); P.toast('Заявка отклонена', 'ok'); P.render(); }) }, 'Отклонить'))))))));
    kids.push(h('div', { class: 'card card--flush' }, h('h2', { style: 'padding:20px 20px 4px;margin:0' }, 'Состав'), h('div', { class: 'list' }, r.members.map((x) => memberRow(x, cap && x.role !== 'captain' ? h('button', { class: 'link small', onclick: async (e) => { if (await P.confirmSheet('Исключить игрока?', (x.nick || x.name) + ' выйдет из команды.', 'Исключить', true)) P.act(e.currentTarget, async () => { await P.post('/api/my/team/kick', { user_id: x.id }); P.toast('Игрок исключён', 'ok'); P.render(); }); } }, 'Исключить') : null)))));
    const links = [];
    if (t.chat_link) links.push(h('div', { class: 'copybox' }, h('span', null, t.chat_link), h('button', { class: 'btn btn--s btn--soft', onclick: () => P.openTg(t.chat_link) }, 'Открыть чат')));
    if (cap && t.invite) links.push(h('div', { class: 'copybox' }, h('span', null, t.invite), h('button', { class: 'icon-btn icon-btn--lav', 'aria-label': 'Скопировать ссылку-приглашение', onclick: () => P.copy(t.invite, 'Ссылка скопирована') }, ic('copy'))));
    kids.push(...links);
    const acts = [];
    if (cap) {
      acts.push(h('div', { class: 'row-flex' }, h('div', { style: 'flex:1' }, h('b', null, 'Набор игроков'), h('p', { class: 'muted small' }, 'Показывать команду в каталоге для заявок')), P.switchBtn(t.recruitment, async () => (await P.post('/api/my/team/recruitment')).recruitment)));
      acts.push(h('button', { class: 'btn btn--danger btn--block', onclick: async (e) => { if (await P.confirmSheet('Распустить команду?', 'Команда «' + t.name + '» будет удалена, игроки получат уведомление. Это нельзя отменить.', 'Распустить', true)) P.act(e.currentTarget, async () => { await P.post('/api/my/team/disband'); P.toast('Команда распущена', 'ok'); P.render(); }); } }, 'Распустить команду'));
    } else acts.push(h('button', { class: 'btn btn--danger btn--block', onclick: async (e) => { if (await P.confirmSheet('Выйти из команды?', 'Вернуться можно по новой заявке.', 'Выйти', true)) P.act(e.currentTarget, async () => { await P.post('/api/my/team/leave'); P.toast('Вы вышли из команды', 'ok'); P.render(); }); } }, 'Выйти из команды'));
    kids.push(h('div', { class: 'card stack' }, acts));
    P.mount(h('div', { class: 'stack' }, kids));
  }

  function create() {
    const name = P.inp({ maxlength: 32, placeholder: 'Например, Хищники' });
    const tag = P.inp({ maxlength: 5, placeholder: 'HSH' });
    const desc = h('textarea', { class: 'inp', maxlength: 500, placeholder: 'Чем живёт команда, кого ищете' });
    P.mount(h('div', { class: 'stack' }, P.head('Новая команда', 'Заявку проверит администратор', '#/teams'),
      h('form', { class: 'card form', onsubmit: (e) => e.preventDefault() }, P.field('Название', name, 'От 3 до 32 символов'), P.field('Тег', tag, 'До 5 символов, показывается на плашке'), P.field('Описание', desc),
        h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => { await P.post('/api/teams', { name: name.value, tag: tag.value, description: desc.value }); P.toast('Заявка на создание отправлена', 'ok'); P.go('#/teams/mine'); }) }, 'Отправить на проверку'))));
  }

  async function rating(m) {
    const teams = /teams/.test(location.hash.split('?')[1] || '');
    const r = await P.api('/api/rating' + (teams ? '?kind=teams' : ''));
    const sw = h('div', { class: 'seg' }, h('a', { href: '#/teams/rating', 'aria-current': teams ? null : 'page' }, 'Игроки'), h('a', { href: '#/teams/rating?kind=teams', 'aria-current': teams ? 'page' : null }, 'Команды'));
    const rows = r.items.map((x) => teams
      ? h('a', { class: 'item', href: '#/teams/' + x.id }, h('span', { class: 'place' + (x.place <= 3 ? ' top' : '') }, x.place), h('span', { class: 'tag' }, x.tag || '—'), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.name), h('span', { class: 'item__s' }, x.tournaments + ' турн.')), h('span', { class: 'item__end' }, h('b', null, x.wins), ' поб.'))
      : h('div', { class: 'item' + (x.me ? ' me-row' : '') }, h('span', { class: 'place' + (x.place <= 3 ? ' top' : '') }, x.place), h('span', { class: 'ava' }, P.initials(x.full_name)), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, x.full_name + (x.me ? ' (вы)' : '')), h('span', { class: 'item__s' }, x.rank + ' · ' + x.tournaments + ' турн.')), h('span', { class: 'item__end' }, h('b', null, x.wins), ' поб.')));
    P.mount(h('div', { class: 'stack' }, P.head('Команды', 'Найдите состав или создайте свой'), P.seg(NAV, '#/teams/rating'), sw,
      !teams && r.my_place ? h('div', { class: 'notice' }, ic('trophy'), h('span', null, 'Вы на ' + r.my_place + '-м месте среди игроков.')) : null,
      rows.length ? h('div', { class: 'card card--flush' }, h('div', { class: 'list' }, rows)) : P.empty('Рейтинг пока пуст', 'Он появится после первых сыгранных турниров.')));
  }

  P.route(/^\/teams$/, catalog, 'teams');
  P.route(/^\/teams\/mine$/, mine, 'teams');
  P.route(/^\/teams\/new$/, create, 'teams');
  P.route(/^\/teams\/rating$/, rating, 'teams');
  P.route(/^\/teams\/(\d+)$/, teamView, 'teams');
})();
