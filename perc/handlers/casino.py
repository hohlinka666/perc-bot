"""Казино: хаб игр, «Орёл и решка», «Минёр» и админ-раздел (шансы, множители, лимиты, курс алмаза, личные подкрутки).

Ставка — с рублёвого баланса, выигрыш — алмазы Mobile Legends (приз получается так же, как в рулетке: Game ID + Server ID)."""
from __future__ import annotations

import asyncio
import random
import re

from .. import casino, config, roulette, services, ui
from ..casino import fmt
from ..emoji import E
from ..routing import cb, msg
from ..util import esc, money, user_label
from .admin import ADM_HOME, cancel

FLIP_DELAY = 0.8          # пауза анимации монеты (в тестах обнуляется)


def _bal(uid: int) -> float:
    return services.get_user(uid)["balance"]


def _claim_rows(uid: int) -> list:
    """Кнопка «Получить алмазы · указать ID», если у игрока есть невостребованные выигрыши (рулетка и казино — общая очередь)."""
    n, total = roulette.unclaimed_total(uid)
    return [[ui.B(f"Получить {total} 💎 · указать ID", "rl:claim", icon="gift", style="success")]] if n else []


def _rate_note() -> str:
    return f"{E('diamond')} Выигрыш выдаётся <b>алмазами</b> Mobile Legends, а не рублями: <b>1 💎 = {fmt(casino.diamond_rate())} ₽</b> от суммы выигрыша."


def _prize_hint() -> str:
    return (f"{E('info')} Чтобы получить алмазы, пришлите <b>Game ID</b> и <b>Server ID</b> из профиля игры — кнопка ниже. "
            f"Вывод алмазов проводится от <b>{config.ROULETTE_MIN_PAYOUT} 💎</b>.")


def _bet_rows(prefix: str, uid: int) -> list:
    bal = _bal(uid)
    row = [ui.B(f"{fmt(b)} ₽", f"{prefix}:b:{fmt(b)}", style="primary") for b in casino.presets()]
    rows = [row[i:i + 3] for i in range(0, len(row), 3)]
    rows.append([ui.B("Своя сумма", f"{prefix}:cb", icon="edit")])
    if bal < casino.bet_limits()[0]:
        rows.append([ui.B("Пополнить баланс", "b:topup", icon="download", style="success")])
    return rows


# ═════════════════════════ игрок: хаб ═════════════════════════

@cb(r"^cs:home$")
async def hub(call, state):
    uid = call.from_user.id
    lo, hi = casino.bet_limits()
    paused = lambda ok: "" if ok else " · на паузе"  # noqa: E731
    mn = casino.active_mines(uid)
    await ui.show(call, (
        f"{ui.head('diamond', 'КАЗИНО', 'Игры на удачу')}\n"
        f"{E('card')} На балансе: <b>{money(_bal(uid))}</b>\n\n"
        f"{E('diamond')} <b>Рулетка</b> — бесплатная прокрутка раз в сутки и докрутки, призы в алмазах Mobile Legends{paused(roulette.is_enabled())}\n"
        f"{E('money')} <b>Орёл и решка</b> — угадайте сторону монеты, выигрыш ×{fmt(casino.coin_mult())} в алмазах{paused(casino.is_enabled('coin'))}\n"
        f"{E('fire')} <b>Минёр</b> — открывайте клетки и вовремя забирайте выигрыш{paused(casino.is_enabled('mines'))}"
        + (f"\n{E('warn')} У вас есть незавершённая игра в «Минёр»" if mn else "") +
        f"\n\n{E('info')} Ставки в «Орле и решке» и «Минёре» — с баланса бота, от {fmt(lo)} до {fmt(hi)} ₽, а выигрыш приходит <b>алмазами 💎</b>, не рублями. Играйте ответственно."),
        _claim_rows(uid) + [[ui.B("Рулетка · алмазы", "rl:home", icon="diamond", style="success")],
         [ui.B("Кейсы", "ks:home", icon="gift", style="success")],
         [ui.B("Орёл и решка", "cf:home", icon="money", style="primary"), ui.B("Минёр" + (" ▶" if mn else ""), "mn:home", icon="fire", style="primary")],
         [ui.B("Баланс", "b:home", icon="card"), ui.home_btn("Меню")]])


# ═════════════════════════ игрок: орёл и решка ═════════════════════════

@cb(r"^cf:home$")
async def cf_home(call, state):
    uid = call.from_user.id
    if not casino.is_enabled("coin"):
        return await ui.show(call, f"{ui.head('money', 'ОРЁЛ И РЕШКА')}\n{E('lock')} Игра сейчас на паузе. Загляните позже.",
                             [[ui.back_btn("cs:home", "Казино")]])
    lo, hi = casino.bet_limits()
    await ui.show(call, (f"{ui.head('money', 'ОРЁЛ И РЕШКА', 'Угадайте сторону монеты')}\n"
                         f"{E('card')} На балансе: <b>{money(_bal(uid))}</b>\n"
                         f"{E('trophy')} Угадали — выигрыш <b>×{fmt(casino.coin_mult())}</b> от ставки, выдаётся алмазами. Не угадали — ставка уходит.\n"
                         f"{_rate_note()}\n"
                         f"{E('info')} Ставка от {fmt(lo)} до {fmt(hi)} ₽.\n\n{E('note')} Выберите ставку:"),
                  _bet_rows("cf", uid) + [[ui.back_btn("cs:home", "Казино")]])


async def _cf_sides(event, uid: int, bet: float) -> None:
    bal = _bal(uid)
    rows = []
    if bal >= bet:
        rows.append([ui.B("Орёл", f"cf:go:{fmt(bet)}:h", icon="crown", style="success"),
                     ui.B("Решка", f"cf:go:{fmt(bet)}:t", icon="shield", style="success")])
    else:
        rows.append([ui.B("Пополнить баланс", "b:topup", icon="download", style="success")])
    rows.append([ui.B("Другая ставка", "cf:home", icon="refresh"), ui.back_btn("cs:home", "Казино")])
    note = "" if bal >= bet else f"\n{E('warn')} Не хватает <b>{money(bet - bal)}</b> — пополните баланс."
    await ui.show(event, (f"{ui.head('money', 'ОРЁЛ И РЕШКА')}\n{E('card')} Ставка: <b>{money(bet)}</b> · на балансе: <b>{money(bal)}</b>\n"
                          f"{E('trophy')} Выигрыш при победе: <b>{casino.to_diamonds(min(bet * casino.coin_mult(), casino.max_win()))} 💎</b>{note}\n\n"
                          f"{E('note')} Выберите сторону:"), rows)


@cb(r"^cf:b:(\d+(?:\.\d+)?)$")
async def cf_bet(call, state):
    if not casino.is_enabled("coin"):
        return await ui.alert(call, "Орёл и решка сейчас на паузе.")
    await _cf_sides(call, call.from_user.id, casino.parse_bet(call.data.split(":")[2]))


@cb(r"^cf:go:(\d+(?:\.\d+)?):(h|t)$")
async def cf_go(call, state):
    uid = call.from_user.id
    _, _, bet, side = call.data.split(":")
    res = casino.coin_flip(uid, float(bet), side)            # результат записан до анимации
    try:
        for frame in ("🪙", "🌀", "🪙"):
            await ui.show(call, f"{ui.head('money', 'ОРЁЛ И РЕШКА')}\n\n<b>{frame}</b>\n\n{E('fire')} Монета в воздухе…")
            await asyncio.sleep(FLIP_DELAY)
    except Exception:  # noqa: BLE001
        pass
    name = casino.SIDES[res["result"]]
    if res["win"]:
        text = (f"{ui.head('trophy', 'ВЫИГРЫШ!')}\n\n<b>🪙 {name}</b>\n\n{E('trophy')} Вы угадали! Выигрыш: <b>{res['diamonds']} 💎</b> "
                f"(ставка {money(res['bet'])}).\n{E('card')} На балансе: <b>{money(res['balance'])}</b>\n\n{_prize_hint()}")
    else:
        text = (f"{ui.head('minus', 'НЕ УГАДАЛИ')}\n\n<b>🪙 {name}</b>\n\n{E('minus')} Ставка <b>{money(res['bet'])}</b> не сыграла. "
                f"Удача любит настойчивых!\n{E('card')} На балансе: <b>{money(res['balance'])}</b>")
    rows = _claim_rows(uid)
    if res["balance"] >= res["bet"]:
        rows.append([ui.B("Орёл", f"cf:go:{fmt(res['bet'])}:h", icon="crown", style="success"),
                     ui.B("Решка", f"cf:go:{fmt(res['bet'])}:t", icon="shield", style="success")])
    rows.append([ui.B("Другая ставка", "cf:home", icon="refresh"), ui.back_btn("cs:home", "Казино")])
    await ui.show(call, text, rows)


# ═════════════════════════ игрок: минёр ═════════════════════════

def _ladder() -> str:
    return " · ".join(f"{n} — ×{fmt(k)}" for n, k in casino.mult_ladder(6))


@cb(r"^mn:home$")
async def mn_home(call, state):
    uid = call.from_user.id
    g = casino.active_mines(uid)
    if g:
        return await _board(call, g)
    if not casino.is_enabled("mines"):
        return await ui.show(call, f"{ui.head('fire', 'МИНЁР')}\n{E('lock')} Игра сейчас на паузе. Загляните позже.", [[ui.back_btn("cs:home", "Казино")]])
    lo, hi = casino.bet_limits()
    await ui.show(call, (f"{ui.head('fire', 'МИНЁР', 'Поле 5×5')}\n"
                         f"{E('card')} На балансе: <b>{money(_bal(uid))}</b>\n"
                         f"{E('game')} На поле спрятано мин: <b>{casino.mines_count()}</b>. Открывайте клетки — с каждой безопасной растёт множитель. "
                         "Попали на мину — ставка сгорает. Можно забрать выигрыш в любой момент.\n"
                         f"{_rate_note()}\n"
                         f"{E('trophy')} Множитель по числу открытых клеток: {_ladder()} …\n"
                         f"{E('info')} Ставка от {fmt(lo)} до {fmt(hi)} ₽. Максимальный выигрыш за игру — {casino.to_diamonds(casino.max_win())} 💎.\n\n"
                         f"{E('note')} Выберите ставку:"),
                  _bet_rows("mn", uid) + [[ui.back_btn("cs:home", "Казино")]])


async def _mn_confirm(event, uid: int, bet: float) -> None:
    bal = _bal(uid)
    rows = ([[ui.B(f"Начать · {money(bet)}", f"mn:s:{fmt(bet)}", icon="fire", style="success")]] if bal >= bet
            else [[ui.B("Пополнить баланс", "b:topup", icon="download", style="success")]])
    rows.append([ui.B("Другая ставка", "mn:home", icon="refresh"), ui.back_btn("cs:home", "Казино")])
    note = "" if bal >= bet else f"\n{E('warn')} Не хватает <b>{money(bet - bal)}</b> — пополните баланс."
    await ui.show(event, (f"{ui.head('fire', 'МИНЁР')}\n{E('card')} Ставка: <b>{money(bet)}</b> · на балансе: <b>{money(bal)}</b>\n"
                          f"{E('game')} Мин на поле: <b>{casino.mines_count()}</b> · {_ladder()}{note}"), rows)


@cb(r"^mn:b:(\d+(?:\.\d+)?)$")
async def mn_bet(call, state):
    if not casino.is_enabled("mines"):
        return await ui.alert(call, "Минёр сейчас на паузе.")
    await _mn_confirm(call, call.from_user.id, casino.parse_bet(call.data.split(":")[2]))


@cb(r"^mn:s:(\d+(?:\.\d+)?)$")
async def mn_start(call, state):
    g = casino.mines_start(call.from_user.id, float(call.data.split(":")[2]))
    await _board(call, g)


def _cell_rows(v: dict) -> list:
    rows = []
    for r in range(5):
        row = []
        for c in range(5):
            i = r * 5 + c
            if v["status"] == "active":
                row.append(ui.B("💎", "mn:x") if i in v["open"] else ui.B("▫️", f"mn:o:{v['id']}:{i}"))
            else:
                if i == v["boom"]:
                    txt = "💥"
                elif i in v["mines"]:
                    txt = "💣"
                elif i in v["open"]:
                    txt = "💎"
                else:
                    txt = "▫️"
                row.append(ui.B(txt, "mn:x"))
        rows.append(row)
    return rows


async def _board(event, g) -> None:
    v = casino.mines_view(g)
    n = len(v["open"])
    rows = _cell_rows(v)
    head = f"{E('card')} Ставка: <b>{money(v['bet'])}</b> · мин: <b>{v['m']}</b> · открыто: <b>{n}</b>"
    if v["status"] == "active":
        if n:
            rows.append([ui.B(f"Забрать {v['diamonds']} 💎 · ×{fmt(v['mult'])}", f"mn:c:{v['id']}", icon="money", style="success")])
            nxt = f"\n{E('chart')} Следующая клетка: <b>×{fmt(v['next'])}</b>" if v["next"] else ""
            body = f"{E('trophy')} Сейчас можно забрать: <b>{v['diamonds']} 💎</b> (×{fmt(v['mult'])}){nxt}"
        else:
            body = f"{E('note')} Откройте первую клетку. Первая безопасная даст ×{fmt(v['next'])}."
        text = f"{ui.head('fire', 'МИНЁР')}\n{head}\n{body}"
    else:
        rows = rows + _claim_rows(g["user_id"]) + [[ui.B("Играть ещё", "mn:home", icon="fire", style="primary"), ui.back_btn("cs:home", "Казино")]]
        if v["status"] == "cashed":
            text = (f"{ui.head('trophy', 'ВЫИГРЫШ!')}\n{head}\n{E('trophy')} Вы забрали <b>{v['diamonds']} 💎</b> (×{fmt(v['mult'])}).\n"
                    f"{E('card')} На балансе: <b>{money(_bal(g['user_id']))}</b>\n\n{_prize_hint()}")
        else:
            text = (f"{ui.head('minus', 'МИНА!')}\n{head}\n{E('minus')} Вы подорвались — ставка <b>{money(v['bet'])}</b> сгорела.\n"
                    f"{E('card')} На балансе: <b>{money(_bal(g['user_id']))}</b>")
    if v["status"] == "active":
        rows.append([ui.back_btn("cs:home", "Казино")])
    await ui.show(event, text, rows)


@cb(r"^mn:x$")
async def mn_noop(call, state):
    await ui.alert(call, "Эта клетка уже открыта.", popup=False)


@cb(r"^mn:o:(\d+):(\d+)$")
async def mn_open(call, state):
    _, _, gid, cell = call.data.split(":")
    g = casino.mines_open(call.from_user.id, int(gid), int(cell))
    await _board(call, g)


@cb(r"^mn:c:(\d+)$")
async def mn_cash(call, state):
    g = casino.mines_cashout(call.from_user.id, int(call.data.split(":")[2]))
    await _board(call, g)


# ───── своя сумма ставки (общая для обеих игр) ─────

@cb(r"^(cf|mn):cb$")
async def custom_bet(call, state):
    game = call.data.split(":")[0]
    lo, hi = casino.bet_limits()
    await state.set_state("cs:bet")
    await state.update_data(game=game)
    await ui.show(call, (f"{ui.head('edit', 'СВОЯ СТАВКА')}\n{E('note')} Пришлите сумму ставки в рублях — от {fmt(lo)} до {fmt(hi)}.\n"
                         f"На балансе: <b>{money(_bal(call.from_user.id))}</b>"), [[ui.cancel_btn(f"{game}:home")]])


@msg("cs:bet")
async def custom_bet_apply(message, state):
    game = (await state.get_data()).get("game", "cf")
    try:
        bet = casino.parse_bet(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ПРОВЕРЬТЕ СТАВКУ')}\n{E('no')} {esc(str(exc))}", [[ui.cancel_btn(f"{game}:home")]])
    await state.clear()
    await (_cf_sides if game == "cf" else _mn_confirm)(message, message.from_user.id, bet)


# ═════════════════════════ админка ═════════════════════════

def _stat_line(game: str, title: str, icon: str) -> str:
    s = casino.stats(game)
    return (f"{E(icon)} <b>{title}</b>: игр сегодня <b>{s['n_today']}</b> · ставки {money(s['bets_today'])} · выпало <b>{s['diamonds_today']}</b> 💎 "
            f"(≈ {money(s['paid_today'])}) · доход казино <b>{money(s['profit_today'])}</b> (всего {money(s['profit_total'])})")


@cb(r"^a:cs:t:(cases|minigames)$", admin=True)
async def adm_toggle_extra(call, state):
    casino.toggle(call.data.split(":")[3])
    await adm_hub(call, state)


@cb(r"^a:cs$", admin=True)
async def adm_hub(call, state):
    await state.clear()
    pend = roulette.count("pending")
    lo, hi = casino.bet_limits()
    await ui.show(call, (
        f"{ui.head('diamond', 'КАЗИНО · АДМИНКА')}\n"
        f"{E('diamond')} Рулетка: {'включена' if roulette.is_enabled() else 'выключена'} · шанс: ежедневная <b>{roulette.pct(roulette.win_chance('free'))}</b> / платная <b>{roulette.pct(roulette.win_chance('paid'))}</b>\n"
        f"{_stat_line('coin', 'Орёл и решка', 'money')}\n{_stat_line('mines', 'Минёр', 'fire')}\n"
        f"{E('card')} Ставки: от {fmt(lo)} до {fmt(hi)} ₽ · макс. выигрыш {money(casino.max_win())} (= {casino.to_diamonds(casino.max_win())} 💎)\n"
        f"{E('diamond')} Курс алмаза: <b>1 💎 = {fmt(casino.diamond_rate())} ₽</b> — по нему выигрыш орла/решки и минёра переводится в алмазы\n"
        f"{E('profile')} Личных подкруток шанса: <b>{sum(len(d) for d in casino.user_overrides().values())}</b> "
        f"(игроков: {len(casino.user_overrides())})"),
        [[ui.B("Рулетка" + (f" ({pend})" if pend else ""), "a:rl", icon="diamond", style="primary")],
         [ui.B("Орёл и решка", "a:cf", icon="money", style="primary"), ui.B("Минёр", "a:mn", icon="fire", style="primary")],
         [ui.B("Шанс игроку", "a:cu", icon="profile", style="primary"), ui.B("Лимиты ставок", "a:cl", icon="card", style="primary")],
         [ui.B("Курс алмаза", "a:cr", icon="diamond", style="primary")],
         [ui.B(f"Кейсы: {'вкл' if casino.is_enabled('cases') else 'выкл'}", "a:cs:t:cases", icon="gift"),
          ui.B(f"Игры чата: {'вкл' if casino.is_enabled('minigames') else 'выкл'}", "a:cs:t:minigames", icon="diamond")],
         [ui.back_btn(ADM_HOME, "Админ-панель")]])


def _editor(code: str, st: str, title: str, prompt, apply, ok, back: str, again: tuple[str, str] | None = None) -> None:
    """Регистрирует пару «кнопка → ввод значения → сохранение» для одной настройки."""
    @cb(rf"^{code}$", admin=True)
    async def _open(call, state):
        await state.set_state(st)
        await ui.show(call, f"{ui.head('edit', title)}\n{prompt()}", [[cancel(back)]])

    @msg(st, admin=True)
    async def _apply(message, state):
        try:
            value = apply(message.text or "")
        except services.ServiceError as exc:
            return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}\n\nПопробуйте ещё раз.", [[cancel(back)]])
        await state.clear()
        await ui.show(message, f"{ui.head('ok', 'СОХРАНЕНО')}\n{ok(value)}", [[ui.B("Назад", back, icon="back", style="primary")]])


def _rtp_coin() -> float:
    return casino.coin_chance() * casino.coin_mult()


@cb(r"^a:cf$", admin=True)
async def adm_coin(call, state):
    await state.clear()
    on = casino.is_enabled("coin")
    await ui.show(call, (
        f"{ui.head('money', 'ОРЁЛ И РЕШКА · АДМИНКА')}\n"
        f"{E('pin')} Статус: <b>{'включена' if on else 'выключена'}</b>\n"
        f"{E('chart')} Шанс выигрыша: <b>{roulette.pct(casino.coin_chance())}</b> (игроку не показывается)\n"
        f"{E('trophy')} Множитель выигрыша: <b>×{fmt(casino.coin_mult())}</b> (игрок видит), выигрыш выдаётся алмазами по курсу <b>{fmt(casino.diamond_rate())} ₽ за 💎</b>\n"
        f"{E('info')} Возврат игрокам в среднем: <b>{_rtp_coin():.1f}%</b> от ставок — ниже 100% казино в плюсе\n"
        f"{_stat_line('coin', 'Сегодня', 'money')}"),
        [[ui.B("Шанс выигрыша", "a:cfc", icon="chart", style="primary"), ui.B("Множитель", "a:cfm", icon="trophy", style="primary")],
         [ui.B("Выключить" if on else "Включить", "a:cft", icon="lock" if on else "ok", style="danger" if on else "success")],
         [ui.back_btn("a:cs", "Казино")]])


@cb(r"^a:cft$", admin=True)
async def adm_coin_toggle(call, state):
    await ui.toast(call, "Игра включена" if casino.toggle("coin") else "Игра выключена")
    await adm_coin(call, state)


_editor("a:cfc", "adm:cf_chance", "ШАНС: ОРЁЛ И РЕШКА",
        lambda: (f"Сейчас: <b>{roulette.pct(casino.coin_chance())}</b>.\n{E('note')} Пришлите новый шанс выигрыша в процентах, например <code>45</code>. "
                 "Он общий для всех, личный шанс игроку — в «Шанс игроку»."),
        casino.set_coin_chance, lambda v: f"Шанс выигрыша: <b>{roulette.pct(v)}</b> · возврат {_rtp_coin():.1f}%", "a:cf")
_editor("a:cfm", "adm:cf_mult", "МНОЖИТЕЛЬ: ОРЁЛ И РЕШКА",
        lambda: (f"Сейчас: <b>×{fmt(casino.coin_mult())}</b>.\n{E('note')} Пришлите множитель, например <code>1.9</code> "
                 f"(ставка 100 ₽ → выигрыш на 190 ₽ в алмазах = {casino.to_diamonds(190)} 💎 по курсу {fmt(casino.diamond_rate())} ₽). Игрок видит его на экране."),
        casino.set_coin_mult, lambda v: f"Множитель: <b>×{fmt(v)}</b> · возврат {_rtp_coin():.1f}%", "a:cf")


@cb(r"^a:mn$", admin=True)
async def adm_mines(call, state):
    await state.clear()
    on = casino.is_enabled("mines")
    await ui.show(call, (
        f"{ui.head('fire', 'МИНЁР · АДМИНКА')}\n"
        f"{E('pin')} Статус: <b>{'включена' if on else 'выключена'}</b>\n"
        f"{E('chart')} Удача: <b>{roulette.pct(casino.mines_luck())}</b> — 100% честно, меньше — безопасные клетки выпадают реже, больше — чаще (игроку не показывается)\n"
        f"{E('money')} Комиссия казино: <b>{roulette.pct(casino.mines_edge())}</b> (вычитается из множителя, игрок видит итоговые множители)\n"
        f"{E('game')} Мин на поле 5×5: <b>{casino.mines_count()}</b>\n"
        f"{E('trophy')} Множители: {_ladder()} …\n"
        f"{E('info')} При удаче 100% игрокам в среднем возвращается около <b>{100 - casino.mines_edge():.0f}%</b> ставок\n"
        f"{_stat_line('mines', 'Сегодня', 'fire')}"),
        [[ui.B("Удача", "a:mnl", icon="chart", style="primary"), ui.B("Комиссия", "a:mne", icon="money", style="primary")],
         [ui.B("Число мин", "a:mnc", icon="game", style="primary"), ui.B("Выключить" if on else "Включить", "a:mnt", icon="lock" if on else "ok", style="danger" if on else "success")],
         [ui.back_btn("a:cs", "Казино")]])


@cb(r"^a:mnt$", admin=True)
async def adm_mines_toggle(call, state):
    await ui.toast(call, "Игра включена" if casino.toggle("mines") else "Игра выключена")
    await adm_mines(call, state)


_editor("a:mnl", "adm:mn_luck", "УДАЧА: МИНЁР",
        lambda: (f"Сейчас: <b>{roulette.pct(casino.mines_luck())}</b>.\n{E('note')} Пришлите процент от 1 до 300. 100 — честная игра; 80 — шанс безопасной "
                 "клетки ниже на пятую часть; 150 — выше. Личная удача игроку — в «Шанс игроку»."),
        casino.set_mines_luck, lambda v: f"Удача: <b>{roulette.pct(v)}</b>", "a:mn")
_editor("a:mne", "adm:mn_edge", "КОМИССИЯ: МИНЁР",
        lambda: f"Сейчас: <b>{roulette.pct(casino.mines_edge())}</b>.\n{E('note')} Пришлите процент от 0 до 50, например <code>5</code>. Новые игры используют новое значение.",
        casino.set_mines_edge, lambda v: f"Комиссия: <b>{roulette.pct(v)}</b>", "a:mn")
_editor("a:mnc", "adm:mn_count", "ЧИСЛО МИН",
        lambda: f"Сейчас: <b>{casino.mines_count()}</b>.\n{E('note')} Пришлите число мин на поле 5×5 — от 1 до 10. Новые игры используют новое значение.",
        casino.set_mines_count, lambda v: f"Мин на поле: <b>{v}</b> · множители: {_ladder()} …", "a:mn")
_editor("a:cl", "adm:cs_limits", "ЛИМИТЫ СТАВОК",
        lambda: (f"Сейчас: ставка от <b>{fmt(casino.bet_limits()[0])}</b> до <b>{fmt(casino.bet_limits()[1])}</b> ₽, максимальный выигрыш за игру <b>{fmt(casino.max_win())}</b> ₽.\n"
                 f"{E('note')} Пришлите <code>мин. ставка | макс. ставка | макс. выигрыш</code>, например <code>10 | 500 | 10000</code>. "
                 "Ставки — в рублях, максимальный выигрыш — рублёвый эквивалент (выдаётся алмазами по курсу)."),
        casino.set_limits, lambda v: f"Ставки: от <b>{fmt(v[0])}</b> до <b>{fmt(v[1])}</b> ₽ · максимальный выигрыш <b>{fmt(v[2])}</b> ₽ (= {casino.to_diamonds(v[2])} 💎)", "a:cs")
_editor("a:cr", "adm:cs_rate", "КУРС АЛМАЗА",
        lambda: (f"Сейчас: <b>1 💎 = {fmt(casino.diamond_rate())} ₽</b>.\n{E('note')} Пришлите, сколько рублей приходится на один алмаз, например <code>3</code>. "
                 "По этому курсу выигрыш «Орла и решки» и «Минёра» (ставка × множитель) переводится в алмазы с округлением вниз. "
                 f"Чем выше курс, тем меньше алмазов получит игрок. Пример: выигрыш на 190 ₽ → <b>{casino.to_diamonds(190)} 💎</b>.\n"
                 f"{E('info')} Подберите курс так, чтобы стоимость этих алмазов для вас была ниже ставок — иначе казино в минусе. Новые игры используют новый курс."),
        casino.set_diamond_rate, lambda v: f"Курс: <b>1 💎 = {fmt(v)} ₽</b> · выигрыш на 190 ₽ = <b>{casino.to_diamonds(190)} 💎</b>", "a:cs")


# ───── личная подкрутка шанса ─────

def _kind_global(kind: str) -> float:
    return {"free": lambda: roulette.win_chance("free"), "paid": lambda: roulette.win_chance("paid"),
            "coin": casino.coin_chance, "mines": casino.mines_luck, "case": lambda: 100.0}[kind]()


@cb(r"^a:cu$", admin=True)
async def adm_user_chance(call, state):
    await state.set_state("adm:cs_user")
    data = casino.user_overrides()
    lines = []
    for uid, d in data.items():
        u = services.get_user(uid)
        parts = " · ".join(f"{casino.KINDS[k]} <b>{roulette.pct(v)}</b>" for k, v in d.items())
        lines.append(f"• {user_label(u) if u else uid}\n   {parts}")
    glob = " · ".join(f"{casino.KINDS[k]} {roulette.pct(_kind_global(k))}" for k in casino.KINDS)
    await ui.show(call, (
        f"{ui.head('profile', 'ШАНС ИГРОКУ', 'Личная подкрутка')}\nОбщие шансы: {glob}\n\n" +
        ("\n".join(lines) if lines else "Личных шансов пока нет.") + "\n\n"
        f"{E('note')} Пришлите <code>ID или @username | игра | процент</code>:\n"
        "• <code>123456789 | ежедн | 100</code> — ежедневная рулетка\n"
        "• <code>123456789 | плат | 100</code> — платная рулетка\n"
        "• <code>123456789 | орёл | 100</code> — орёл и решка\n"
        "• <code>123456789 | минёр | 150</code> — минёр (удача, 1–300)\n"
        "• <code>123456789 | кейс | 200</code> — кейсы (удача, 1–1000: вес выигрышных выпадений ×2; в батлах не действует)\n"
        "• <code>123456789 | 100</code> — сразу на все игры, кроме минёра и кейсов\n"
        "• <code>123456789 | сброс</code> — убрать всё; <code>123456789 | плат | сброс</code> — убрать одну игру\n"
        f"{E('info')} Игрок подкрутку не видит. Для проверки выдачи поставьте админу 100 в нужной игре. "
        "Дневной бюджет бесплатной рулетки продолжает ограничивать размер призов."),
        [[cancel("a:cs")]])


@msg("adm:cs_user", admin=True)
async def adm_user_chance_apply(message, state):
    parts = [x.strip() for x in re.split(r"[|;]", message.text or "")]
    err = lambda t: ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(t)}", [[cancel("a:cs")]])  # noqa: E731
    if len(parts) not in (2, 3) or not parts[0]:
        return await err("Формат: ID или @username | игра | процент, например 123456789 | плат | 100")
    u = services.find_user(parts[0])
    if u is None:
        return await err("Игрок не найден — он должен хотя бы раз запустить бота.")
    try:
        if len(parts) == 3:
            kinds, value = casino.parse_kinds(parts[1]), parts[2]
        else:                                                   # «ID | 100» — рулетка и орёл/решка; «ID | сброс» — всё
            value = parts[1]
            reset = value.lower() in casino._RESET
            kinds = list(casino.KINDS) if reset else ["free", "paid", "coin"]
        v = casino.set_user_override(u["user_id"], kinds, value)
    except services.ServiceError as exc:
        return await err(str(exc))
    await state.clear()
    names = ", ".join(casino.KINDS[k] for k in kinds)
    res = (f"личный шанс: <b>{roulette.pct(v)}</b> — {names}" if v is not None else f"личный шанс сброшен, действует общий — {names}")
    await ui.show(message, f"{ui.head('ok', 'СОХРАНЕНО')}\n{user_label(u)}\n{E('chart')} {res}",
                  [[ui.B("Ещё игрок", "a:cu", icon="profile", style="primary")], [ui.B("Казино", "a:cs", icon="diamond", style="primary")]])
