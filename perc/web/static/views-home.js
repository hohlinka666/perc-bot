/* Главная: карточка игрока, анкета, быстрые действия. */
(function () {
  'use strict';
  const P = window.PERC, { h, ic, rub, num, dia, gem } = P;

  function crystal(u, cfg) {
    const ranks = cfg.ranks || [];
    const idx = Math.max(0, ranks.indexOf(u.rank));
    const [pre, ...rest] = String(u.rank).split(' ');
    const nx = u.next_rank;
    const strip = (label, cur, need) => {
      const n = need ? Math.min(10, Math.floor((Math.min(cur, need) / need) * 10)) : 10;
      return h('div', null, h('div', { class: 'strip__l' }, h('span', null, label), h('span', null, need ? Math.min(cur, need) + ' из ' + need : 'готово')),
        h('div', { class: 'strip__b', role: 'img', 'aria-label': label + ': ' + cur + (need ? ' из ' + need : '') }, Array.from({ length: 10 }, (_, i) => h('i', { class: i < n ? 'on' : '' }))));
    };
    return h('section', { class: 'crystal', 'aria-label': 'Карточка игрока' },
      h('div', { class: 'crystal__f', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'), h('i'), h('i')),
      h('div', { class: 'crystal__in' },
        h('div', { class: 'crystal__top' }, h('span', { class: 'crystal__name' }, u.name), h('span', null, u.position ? 'Место ' + u.position + ' в рейтинге' : 'Вне рейтинга')),
        h('div', { class: 'crystal__rank' }, h('small', null, pre), h('b', null, rest.join(' '))),
        h('div', { class: 'steps', 'aria-hidden': 'true' }, ranks.map((_, i) => h('div', null, h('span', { class: 'step' + (i < idx ? ' done' : i === idx ? ' now' : ''), style: '--i:' + i })))),
        h('div', { class: 'strips' }, nx ? [strip('Турниры до ' + nx.name, u.tournaments, nx.tournaments), strip('Победы до ' + nx.name, u.wins, nx.wins)] : null),
        nx ? null : h('p', { class: 'crystal__max' }, 'Максимальный ранг. Дальше только держать планку.')));
  }

  function profileSheet() {
    const S = P.S.session, u = S.user, cfg = S.config, pr = u.profile || {};
    const nick = P.inp({ value: pr.game_nick || '', maxlength: 24, placeholder: 'Ник в Mobile Legends' });
    const cur = P.choices(cfg.game_ranks, pr.current_rank || null);
    const best = P.choices(cfg.game_ranks, pr.highest_rank || null);
    const lanes = P.multiChoices(cfg.lanes, String(pr.lanes || '').split(',').map((s) => s.trim()).filter(Boolean));
    P.sheet('Анкета игрока', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() },
      P.field('Игровой ник', nick),
      h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Текущий ранг'), cur),
      h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Высший ранг'), best),
      h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Игровые линии'), lanes),
      h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => {
        const r = await P.post('/api/profile', { game_nick: nick.value, current_rank: cur.value() || '', highest_rank: best.value() || '', lanes: lanes.value() });
        S.user = r.user; P.toast('Анкета сохранена', 'ok'); close(); P.render();
      }) }, 'Сохранить анкету')));
  }

  P.route(/^\/home$/, async () => {
    const r = await P.api('/api/me');
    const S = P.S.session; S.user = r.user;
    const u = r.user, cfg = S.config, pr = u.profile;
    const kids = [
      h('header', { class: 'head' }, h('div', { class: 'head__text' }, h('h1', null, 'Привет, ' + String(u.name).split(' ')[0]), h('p', null, 'Ваш профиль и ближайшие шаги')), P.themeButton()),
      crystal(u, cfg),
      h('div', { class: 'card card--flush' }, h('div', { class: 'stats' },
        h('div', { class: 'stat' }, h('b', null, num(u.tournaments)), h('span', null, 'турниров')),
        h('div', { class: 'stat' }, h('b', null, num(u.wins)), h('span', null, 'побед')),
        h('div', { class: 'stat' }, h('b', null, num(u.prizes)), h('span', null, 'призов')))),
    ];
    if (u.unclaimed && u.unclaimed.n) kids.push(h('div', { class: 'claim-banner' }, gem(), h('div', null, h('b', null, u.unclaimed.diamonds + ' алмазов ждут вас'), 'Укажите Game ID, чтобы получить приз'),
      h('button', { class: 'btn btn--s', onclick: () => P.claimSheet && P.claimSheet() }, 'Указать ID')));
    kids.push(h('div', { class: 'card card--flush' }, h('div', { class: 'list' },
      h('a', { class: 'item', href: '#/more/balance' }, h('span', { class: 'item__ico' }, ic('wallet')), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, 'Баланс'), h('span', { class: 'item__s' }, 'Пополнить, вывести, история')), h('span', { class: 'item__end num' }, rub(u.balance))),
      h('a', { class: 'item', href: '#/play/duel' }, h('span', { class: 'item__ico' }, ic('swords')), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, 'Турнир 1v1 сегодня'), h('span', { class: 'item__s' }, 'Запись и состав')), ic('chev', 'chev')),
      h('a', { class: 'item', href: u.team ? '#/teams/mine' : '#/teams' }, h('span', { class: 'item__ico' }, ic('team')), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, u.team ? u.team.name : 'Команда'), h('span', { class: 'item__s' }, u.team ? (u.team.role === 'captain' ? 'Вы капитан' : 'Вы в составе') : 'Найти или создать команду')), ic('chev', 'chev')),
      h('a', { class: 'item', href: '#/casino' }, h('span', { class: 'item__ico' }, gem()), h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, 'Казино'), h('span', { class: 'item__s' }, 'Играйте за рубли, выигрывайте алмазы')), ic('chev', 'chev')))));
    kids.push(h('div', { class: 'card' },
      h('div', { class: 'sec-title', style: 'padding:0 0 12px' }, 'Анкета игрока', h('button', { class: 'link', onclick: profileSheet }, pr && pr.game_nick ? 'Изменить' : 'Заполнить')),
      pr && pr.game_nick
        ? h('dl', { class: 'kv' }, h('dt', null, 'Ник'), h('dd', null, pr.game_nick), h('dt', null, 'Ранг'), h('dd', null, pr.current_rank || 'не указан'), h('dt', null, 'Лучший ранг'), h('dd', null, pr.highest_rank || 'не указан'), h('dt', null, 'Линии'), h('dd', null, pr.lanes || 'не указаны'))
        : h('p', { class: 'muted small' }, 'Без анкеты нельзя вступать в команды. Заполните ник, ранг и линии, это займёт минуту.')));
    P.mount(h('div', { class: 'stack' }, kids));
  }, 'home');
})();
