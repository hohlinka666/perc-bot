/* Казино: ставка в рублях, выигрыш только в алмазах. Рулетка, «Орёл и решка», «Минёр». */
(function () {
  'use strict';
  const P = window.PERC, { h, ic, rub, num, dia, gem } = P;
  const NAV = [['#/casino', 'Игры'], ['#/casino/roulette', 'Рулетка'], ['#/casino/coin', 'Монета'], ['#/casino/mines', 'Минёр']];
  const load = async () => (P.S.casino = await P.api('/api/casino'));
  const keep = (r) => { if (r && r.casino) P.S.casino = r.casino; return r; };

  // ───── получение алмазов (Game ID + Server ID) ─────
  P.claimSheet = function () {
    const c = P.S.casino, un = (c && c.unclaimed) || (P.S.session.user.unclaimed ? { n: P.S.session.user.unclaimed.n, diamonds: P.S.session.user.unclaimed.diamonds } : { diamonds: 0 });
    const idf = P.inp({ placeholder: '123456789 (1234)', inputmode: 'numeric', 'aria-label': 'Game ID и Server ID' });
    P.sheet('Получить ' + num(un.diamonds || 0) + ' алмазов', (close) => h('form', { class: 'form', onsubmit: (e) => e.preventDefault() },
      h('p', { class: 'muted small' }, 'Откройте профиль в Mobile Legends: Game ID и Server ID стоят рядом с ником. Пришлите их один раз, и они применятся ко всем вашим призам.'),
      P.field('Game ID и Server ID', idf, 'Пример: 123456789 (1234)'),
      h('div', { class: 'notice' }, ic('clock'), h('span', null, 'Вывод алмазов проводится от ' + P.S.session.config.min_payout + ' алмазов. Администратор пополнит аккаунт вручную и напишет вам в боте.')),
      h('button', { class: 'btn btn--block', type: 'submit', onclick: (e) => P.act(e.currentTarget, async () => {
        const r = keep(await P.post('/api/roulette/claim', { text: idf.value }));
        P.toast('Заявка отправлена администратору', 'ok'); close();
        P.S.session.user.unclaimed = { n: 0, diamonds: 0 }; P.render();
      }) }, 'Отправить заявку')));
  };
  const claimBanner = (c) => c.unclaimed && c.unclaimed.n ? h('div', { class: 'claim-banner' }, gem(), h('div', null, h('b', null, num(c.unclaimed.diamonds) + ' алмазов ждут вас'), 'Укажите Game ID, чтобы получить приз'), h('button', { class: 'btn btn--s', onclick: P.claimSheet }, 'Указать ID')) : null;
  const balanceStrip = (c) => h('div', { class: 'card balance-strip' }, h('div', null, h('span', { class: 'muted small' }, 'На балансе'), h('b', { style: 'display:block' }, rub(c.balance))), h('a', { class: 'btn btn--s btn--soft', href: '#/more/balance' }, 'Пополнить'));
  const nav = (cur) => P.seg(NAV, cur);
  const rule = () => h('p', { class: 'rule' }, 'Ставка списывается в рублях, выигрыш выдаётся алмазами: 1 алмаз = ' + P.S.casino.rate + ' ₽ выигрыша. Рубли на баланс не возвращаются.');

  // ───── выбор ставки ─────
  function betPicker(c, onChange) {
    let v = c.presets[0] || c.min_bet;
    const box = h('div', { class: 'stack--s' });
    const input = P.inp({ type: 'number', inputmode: 'decimal', min: c.min_bet, max: c.max_bet, step: '1', value: String(v), 'aria-label': 'Ставка в рублях' });
    const draw = () => box.replaceChildren(h('div', { class: 'bet-row' }, c.presets.map((p) => h('button', { type: 'button', class: 'choice', 'aria-pressed': String(Number(input.value) === p), onclick: () => { input.value = p; v = p; draw(); onChange && onChange(p); } }, num(p) + ' ₽'))), h('div', { class: 'field' }, h('label', null, 'Своя ставка, ₽', input), h('span', { class: 'hint' }, 'От ' + num(c.min_bet) + ' до ' + num(c.max_bet) + ' ₽')));
    input.addEventListener('input', () => { v = Number(input.value); onChange && onChange(v); box.querySelectorAll('.choice').forEach((b, i) => b.setAttribute('aria-pressed', String(c.presets[i] === v))); });
    draw();
    return { el: box, value: () => Number(input.value) };
  }
  const winDia = (c, bet, mult) => Math.max(1, Math.min(c.max_win_diamonds, Math.floor((bet * mult) / c.rate)));

  // ───── хаб ─────
  async function hub() {
    const c = await load();
    const g = (ico, t, s, href, off) => h('a', Object.assign({ class: 'game-card', href: off ? null : href }, off ? { 'aria-disabled': 'true', style: 'opacity:.55' } : {}), h('span', { class: 'game-card__ico' }, ico), h('span', null, h('b', null, t), h('small', null, off ? 'Сейчас на паузе' : s)), ic('chev', 'chev'));
    P.mount(h('div', { class: 'stack' }, P.head('Казино', 'Играйте за рубли, выигрывайте алмазы'), balanceStrip(c), claimBanner(c), nav('#/casino'),
      h('div', { class: 'card card--flush' }, g(gem(), 'Рулетка', c.roulette.free_available ? 'Бесплатная прокрутка ждёт' : 'Докрутки за рубли', '#/casino/roulette', !c.roulette.enabled),
        g(ic('swords'), 'Орёл и решка', 'Угадайте сторону: выигрыш ×' + c.coin.mult, '#/casino/coin', !c.coin.enabled),
        g(ic('bomb'), 'Минёр', c.mines.active ? 'У вас есть незавершённая игра' : 'Поле 5×5, мин: ' + c.mines.count, '#/casino/mines', !c.mines.enabled)),
      rule()));
  }

  // ───── орёл и решка ─────
  async function coin() {
    const c = await load();
    if (!c.coin.enabled) { P.mount(h('div', { class: 'stack' }, P.head('Орёл и решка'), nav('#/casino/coin'), P.empty('Игра на паузе', 'Загляните позже.'))); return; }
    const stage = h('div', { class: 'coin-stage' });
    const out = h('div', { class: 'stack' });
    let spin = 0;
    const face = (cls, label, inner) => h('div', { class: 'coin__face' + cls }, inner, h('span', null, label));
    const coinEl = h('div', { class: 'coin', role: 'img', 'aria-label': 'Монета' }, face('', 'Орёл', gem()), face(' coin__face--t', 'Решка', h('b', null, 'Р')));
    stage.append(coinEl);
    const bp = betPicker(c, () => hint());
    const hintEl = h('p', { class: 'muted small center' });
    const hint = () => { const b = bp.value(); hintEl.textContent = b >= c.min_bet && b <= c.max_bet ? 'Выигрыш при победе: ' + num(winDia(c, b, c.coin.mult)) + ' алмазов' : ''; };
    hint();
    const play = (side) => (e) => P.act(e.currentTarget, async () => {
      const bet = bp.value();
      const r = await P.post('/api/casino/coin', { bet, side });
      keep(r);
      spin += 1800;
      coinEl.style.transform = 'rotateY(' + (spin + (r.result.result === 'h' ? 0 : 180)) + 'deg)';
      await new Promise((ok) => setTimeout(ok, matchMedia('(prefers-reduced-motion: reduce)').matches ? 50 : 1600));
      const w = r.result;
      out.replaceChildren(h('div', { class: 'card result' },
        w.win ? [h('div', { class: 'result__big win' }, 'Выигрыш ', dia(w.diamonds)), h('p', null, 'Вы угадали. Ставка ' + rub(w.bet) + ' сыграла.'),
          h('button', { class: 'btn', onclick: P.claimSheet }, 'Указать Game ID')]
          : [h('div', { class: 'result__big' }, 'Не угадали'), h('p', { class: 'muted' }, 'Ставка ' + rub(w.bet) + ' не сыграла. Выпало: ' + (w.result === 'h' ? 'орёл' : 'решка') + '.')],
        h('p', { class: 'muted small' }, 'На балансе: ' + rub(w.balance))));
      P.haptic(w.win ? 'ok' : 'error');
    });
    P.mount(h('div', { class: 'stack' }, P.head('Орёл и решка', 'Выигрыш ×' + c.coin.mult + ' в алмазах'), nav('#/casino/coin'), balanceStrip(c), claimBanner(c), stage,
      h('div', { class: 'card stack' }, bp.el, hintEl, h('div', { class: 'btns--row' }, h('button', { class: 'btn', onclick: play('h') }, 'Орёл'), h('button', { class: 'btn btn--soft', onclick: play('t') }, 'Решка'))), out, rule()));
  }

  // ───── минёр ─────
  async function mines() {
    const c = await load();
    if (!c.mines.enabled && !c.mines.active) { P.mount(h('div', { class: 'stack' }, P.head('Минёр'), nav('#/casino/mines'), P.empty('Игра на паузе', 'Загляните позже.'))); return; }
    const root = h('div', { class: 'stack' });
    let game = c.mines.active;
    const ladder = () => h('div', { class: 'ladder', 'aria-label': 'Множители' }, c.mines.ladder.map(([n, m]) => h('span', null, h('small', null, n + ' кл.'), '×' + m)));
    const board = () => {
      const done = game.status !== 'active';
      const cells = Array.from({ length: 25 }, (_, i) => {
        const open = game.open.includes(i), mine = done && (game.mines || []).includes(i), boom = done && game.boom === i;
        return h('button', { class: 'cell' + (open ? ' safe' : '') + (mine ? ' mine' : '') + (boom ? ' boom' : '') + (done && !open && !mine ? ' ghost' : ''), disabled: done || open, 'aria-label': 'Клетка ' + (i + 1) + (open ? ', безопасна' : boom ? ', мина, взрыв' : mine ? ', мина' : ''),
          onclick: (e) => P.act(e.currentTarget, async () => { const r = keep(await P.post('/api/casino/mines/open', { id: game.id, cell: i })); game = r.game; draw(); P.haptic(game.status === 'lost' ? 'error' : 'ok'); }) }, open ? gem() : mine ? ic(boom ? 'bomb' : 'bomb') : null);
      });
      return h('div', { class: 'mines' }, cells);
    };
    const draw = () => {
      if (!game) {
        const bp = betPicker(c);
        root.replaceChildren(...[P.head('Минёр', 'Мин на поле: ' + c.mines.count), nav('#/casino/mines'), balanceStrip(c), claimBanner(c),
          h('div', { class: 'card stack' }, h('p', { class: 'small' }, 'Открывайте клетки: с каждой безопасной растёт множитель. Забрать выигрыш можно в любой момент, мина сжигает ставку.'), ladder(), bp.el,
            h('button', { class: 'btn btn--block', onclick: (e) => P.act(e.currentTarget, async () => { const r = keep(await P.post('/api/casino/mines/start', { bet: bp.value() })); game = r.casino.mines.active; draw(); }) }, 'Начать игру'),
            h('p', { class: 'rule' }, 'Максимальный выигрыш за игру: ' + num(c.max_win_diamonds) + ' алмазов.')), rule()].filter(Boolean));
        return;
      }
      const done = game.status !== 'active', n = game.open.length;
      root.replaceChildren(...[P.head('Минёр', 'Ставка ' + rub(game.bet) + ' · мин: ' + game.m), nav('#/casino/mines'),
        h('div', { class: 'game-stats' }, h('div', null, h('small', null, 'Открыто'), h('b', null, n)), h('div', null, h('small', null, 'Множитель'), h('b', null, '×' + (game.mult || 0))), h('div', null, h('small', null, 'Сейчас можно забрать'), h('b', null, dia(game.diamonds || 0)))),
        board(),
        done ? h('div', { class: 'card result' }, game.status === 'cashed' ? [h('div', { class: 'result__big win' }, 'Забрали ', dia(game.diamonds)), h('p', null, 'Множитель ×' + game.mult + '. Укажите Game ID, чтобы получить алмазы.'), h('button', { class: 'btn', onclick: P.claimSheet }, 'Указать Game ID')] : [h('div', { class: 'result__big' }, 'Мина'), h('p', { class: 'muted' }, 'Ставка ' + rub(game.bet) + ' сгорела.')],
          h('button', { class: 'btn btn--soft', onclick: () => { game = null; load().then((x) => { Object.assign(c, x); draw(); }); } }, 'Играть ещё'))
          : h('div', { class: 'card stack--s' }, n ? h('button', { class: 'btn btn--ok btn--block', onclick: (e) => P.act(e.currentTarget, async () => { const r = keep(await P.post('/api/casino/mines/cashout', { id: game.id })); game = r.game; draw(); P.haptic('ok'); }) }, 'Забрать ' + num(game.diamonds) + ' алмазов') : h('p', { class: 'muted small center' }, 'Откройте первую клетку' + (game.next ? ': она даст ×' + game.next : '')), game.next && n ? h('p', { class: 'muted small center' }, 'Следующая клетка: ×' + game.next) : null),
        rule()].filter(Boolean));
    };
    P.mount(root);
    draw();
  }

  // ───── рулетка ─────
  function reel(prizes, resultDia) {
    const pool = prizes.length ? prizes : [5];
    const tiles = [];
    for (let i = 0; i < 32; i++) { const miss = Math.random() < 0.4; tiles.push(miss ? 0 : pool[Math.floor(Math.random() * pool.length)]); }
    const stop = 26; tiles[stop] = resultDia;
    const tile = (d, i) => h('div', { class: 'reel__tile' + (d ? '' : ' miss') + (i === stop ? ' hit' : '') }, d ? [gem(), String(d)] : 'Пусто');
    const track = h('div', { class: 'reel__track' }, tiles.map(tile));
    const el = h('div', { class: 'reel', 'aria-hidden': 'true' }, h('span', { class: 'reel__mark' }), h('span', { class: 'reel__mark b' }), track);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const w = el.clientWidth || 360, x = stop * 100 + 46 - w / 2;
      const quick = matchMedia('(prefers-reduced-motion: reduce)').matches;
      track.style.transition = quick ? 'none' : 'transform 2.8s cubic-bezier(.12,.7,.15,1)';
      track.style.transform = 'translateX(' + (-x) + 'px)';
    }));
    return el;
  }

  async function roulette() {
    const c = await load();
    const R = () => P.S.casino.roulette;
    const stage = h('div', { class: 'stack' });
    const outEl = h('div', { class: 'stack' });
    const summarize = (s) => {
      const wins = Object.entries(s.wins || {});
      return h('div', { class: 'card result' }, s.total > 0 ? [h('div', { class: 'result__big win' }, 'Выпало ', dia(s.total)),
        s.n > 1 ? h('p', { class: 'muted small' }, 'Прокруток: ' + s.n + ' · с призом: ' + (s.n - s.misses) + (wins.length ? ' · ' + wins.map(([d, k]) => d + '×' + k).join(', ') : '')) : null,
        h('button', { class: 'btn', onclick: P.claimSheet }, 'Указать Game ID')] : [h('div', { class: 'result__big' }, 'Без приза'), h('p', { class: 'muted' }, s.n > 1 ? 'Все ' + s.n + ' прокруток без приза.' : 'В этот раз не повезло.')]);
    };
    const run = (call, resultDia) => (e) => P.act(e.currentTarget, async () => {
      const r = keep(await call());
      const first = r.spins[0];
      stage.replaceChildren(reel(R().prizes, r.spins.length === 1 ? first.diamonds : (r.summary.total > 0 ? Math.max(...r.spins.map((s) => s.diamonds)) : 0)));
      await new Promise((ok) => setTimeout(ok, matchMedia('(prefers-reduced-motion: reduce)').matches ? 50 : 3000));
      outEl.replaceChildren(summarize(r.summary));
      P.haptic(r.summary.total > 0 ? 'ok' : 'error');
      setTimeout(() => draw(true), 400);
    });
    const buy = (pk) => async (e) => {
      const btn = e.currentTarget;
      if (pk.n > 1 && !(await P.confirmSheet('Крутить ×' + pk.n + '?', 'С баланса спишется ' + rub(pk.price) + '. Результаты придут сразу все.', 'Крутить ×' + pk.n))) return;
      run(() => P.post('/api/roulette/buy', { n: pk.n }))({ currentTarget: btn });
    };
    const myDays = () => P.sheet('Мои прокрутки', () => {
      const body = h('div', { class: 'stack--s' }, P.skeleton());
      P.api('/api/roulette/my').then((r) => body.replaceChildren(...(r.days.length ? r.days.map((d) => h('div', { class: 'item', style: 'padding:10px 0' }, h('span', { class: 'item__main' }, h('span', { class: 'item__t' }, d.day), h('span', { class: 'item__s' }, (d.n ? d.n + ' прокр.' + (d.paid ? ' (платных ' + d.paid + ')' : '') : '') + (d.casino ? (d.n ? ' + ' : '') + 'казино: ' + d.casino + ' выигр.' : ''))), d.total ? dia(d.total) : h('span', { class: 'muted' }, 'без призов'))) : [P.empty('Прокруток пока нет', 'Крутите бесплатно раз в сутки.')])));
      return body;
    });
    const draw = (keepOut) => {
      const r = R();
      const kids = [P.head('Рулетка', 'Одна бесплатная прокрутка в сутки'), nav('#/casino/roulette'), balanceStrip(P.S.casino), claimBanner(P.S.casino)];
      if (!r.enabled) kids.push(P.empty('Рулетка на паузе', 'Мы сообщим в боте, когда она вернётся.'));
      else {
        kids.push(stage);
        const act = h('div', { class: 'card stack' });
        if (r.free_available) act.append(h('button', { class: 'btn btn--block', onclick: run(() => P.post('/api/roulette/spin')) }, 'Крутить бесплатно'));
        else act.append(h('p', { class: 'small' }, r.fund_exhausted ? 'Призовой фонд на сегодня закончился. Новая прокрутка через ' + r.left_text + '.' : 'Бесплатная прокрутка использована' + (r.today ? (r.today.diamonds ? ': выпало ' + r.today.diamonds + ' алмазов' : ': без приза') : '') + '. Новая через ' + r.left_text + '.'));
        if (r.can_buy) act.append(h('div', { class: 'stack--s' }, h('b', null, 'Докрутить за баланс'), h('div', { class: 'btns--row' }, r.packs.map((pk) => h('button', { class: 'btn btn--soft btn--s', onclick: buy(pk) }, '×' + pk.n + ' · ' + rub(pk.price))))));
        else act.append(h('p', { class: 'muted small' }, 'После бесплатной прокрутки можно докручивать: ' + r.packs.map((pk) => '×' + pk.n + ' — ' + rub(pk.price)).join(', ') + '.'));
        kids.push(act);
        kids.push(h('div', { class: 'card stack--s' }, h('b', null, 'Можно выиграть'), h('div', { class: 'prize-list' }, r.prizes.map((d) => h('span', { class: 'prize-pill' }, num(d), gem()))), h('p', { class: 'rule' }, 'Вывод алмазов проводится от ' + r.min_payout + ' алмазов. Приз приходит после указания Game ID.')));
        kids.push(h('button', { class: 'btn btn--ghost btn--block', onclick: myDays }, 'Мои прокрутки'));
      }
      kids.push(outEl);
      if (!keepOut) outEl.replaceChildren();
      root.replaceChildren(...kids.filter(Boolean));
    };
    const root = h('div', { class: 'stack' });
    P.mount(root);
    draw();
  }

  P.route(/^\/casino$/, hub, 'casino');
  P.route(/^\/casino\/coin$/, coin, 'casino');
  P.route(/^\/casino\/mines$/, mines, 'casino');
  P.route(/^\/casino\/roulette$/, roulette, 'casino');
})();
