"""Ежедневная рулетка: экран игрока, прокрутка с анимацией, ввод игрового ID и раздел админ-панели."""
from __future__ import annotations

import asyncio
import random
import re

from .. import config, roulette, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import dt, esc, money, user_label
from . import admin as adm
from .admin import ADM_HOME, PER, cancel

SPIN_DELAY = 0.8          # пауза между кадрами анимации (в тестах обнуляется)
SPIN_FRAMES = 3
SYMBOLS = ["💎", "🔥", "⭐", "🎁", "💰", "🎯"]

STATUS_ICON = {"miss": "minus", "need_id": "warn", "pending": "clock", "issued": "ok", "declined": "no"}


def _prizes_line() -> str:
    """Игрок видит только размеры возможных призов — без шансов."""
    amounts = [d for d in roulette.prize_amounts() if d > 0]
    return " · ".join(f"<b>{d}</b>" for d in amounts) + " 💎"


def _claim_rows(uid: int) -> list:
    return [[ui.B(f"Получить {s['diamonds']} 💎 · указать ID", f"rl:claim:{s['id']}", icon="gift", style="success")]
            for s in roulette.unclaimed(uid)[:3]]


# ───────────────────────── экран игрока ─────────────────────────

def _payout_note() -> str:
    return f"{E('warn')} Вывод алмазов проводится <b>от {config.ROULETTE_MIN_PAYOUT} 💎</b>."


def _claim_rows(uid: int) -> list:
    n, total = roulette.unclaimed_total(uid)
    if not n:
        return []
    return [[ui.B(f"Получить {total} 💎 · указать ID", "rl:claim", icon="gift", style="success")]]


def _pack_label(n: int) -> str:
    return f"×{n} · {money(roulette.pack_price(n))}"


async def _home(event) -> None:
    uid = event.from_user.id
    if not roulette.is_enabled():
        return await ui.show(event, (f"{ui.head('diamond', 'РУЛЕТКА · АЛМАЗЫ')}\n{E('lock')} Рулетка сейчас на паузе. "
                                     "Следите за анонсами — мы сообщим, когда она вернётся."), [[ui.home_btn()]])
    s = roulette.today_spin(uid)
    bal = services.get_user(uid)["balance"]
    rows: list = []
    if s is None:
        if roulette.fund_exhausted():
            status = (f"{E('lock')} Призовой фонд бесплатных прокруток на сегодня <b>закончился</b> — прокрутка не потрачена, "
                      f"новая будет через <b>{roulette.left_text()}</b>.")
        else:
            status = f"{E('fire')} Бесплатная прокрутка на сегодня <b>доступна</b>!"
            rows.append([ui.B("Крутить бесплатно", "rl:spin", icon="fire", style="success")])
    else:
        res = f"выпало <b>{s['diamonds']} 💎</b>" if s["diamonds"] else "без приза"
        status = (f"{E('clock')} Бесплатная прокрутка сегодня использована ({res}). Новая — через <b>{roulette.left_text()}</b> (00:00 МСК).")
    if roulette.can_buy(uid):
        status += (f"\n{E('card')} Докрутить за баланс: <b>{money(roulette.price())}</b> за прокрутку · на балансе <b>{money(bal)}</b>")
        rows.append([ui.B(_pack_label(n), f"rl:buy:{n}", icon="diamond", style="primary") for n in roulette.PACKS])
        if bal < roulette.price():
            rows.append([ui.B("Пополнить баланс", "b:topup", icon="download", style="success")])
    else:
        status += (f"\n{E('card')} После бесплатной прокрутки можно докручивать за баланс: "
                   + " · ".join(f"×{n} — {money(roulette.pack_price(n))}" for n in roulette.PACKS))
    rows += _claim_rows(uid)
    rows.append([ui.B("Мои прокрутки", "rl:my", icon="history", style="primary"), ui.B("Баланс", "b:home", icon="card")])
    rows.append([ui.back_btn("cs:home", "Казино"), ui.home_btn("Меню")])
    await ui.show(event, (
        f"{ui.head('diamond', 'РУЛЕТКА · АЛМАЗЫ', 'Mobile Legends')}\n"
        f"{E('gift')} Одна бесплатная прокрутка в сутки, дальше — докрутка пакетами ×1, ×5 и ×10. Алмазы приходят прямо в игру.\n\n"
        f"{status}\n\n"
        f"{E('chart')} <b>Можно выиграть алмазов</b>\n{_prizes_line()}\n\n"
        f"{E('info')} <b>Как получить приз</b>\n"
        "1. Выиграли — пришлите Game ID и Server ID из профиля Mobile Legends один раз: он применится ко всем вашим призам.\n"
        "2. Администратор пополнит аккаунт и отметит приз выданным — вам придёт уведомление.\n"
        "3. Один игровой аккаунт нельзя оформить на двух разных игроков в течение суток.\n\n"
        f"{_payout_note()}"), rows)


@cb(r"^rl:home$")
async def rl_home(call, state):
    await _home(call)


@cb(r"^rl:my$")
async def rl_my(call, state):
    uid = call.from_user.id
    items = roulette.user_day_summary(uid, 7)
    if items:
        lines = []
        for d in items:
            kinds = (f"{d['n']} прокр." + (f" (платных {d['paid']})" if d["paid"] else "")) if d["n"] else ""
            if d["casino"]:
                kinds += (" + " if kinds else "") + f"казино: {d['casino']} выигр."
            res = f"<b>{d['total']} 💎</b>" if d["total"] else "без призов"
            lines.append(f"{E('diamond' if d['total'] else 'minus')} {d['day']} — {kinds} · {res}")
        body = "\n".join(lines)
    else:
        body = f"{E('info')} Вы ещё не крутили рулетку и не выигрывали алмазы в казино."
    n, total = roulette.unclaimed_total(uid)
    extra = f"\n\n{E('warn')} Ждут вашего игрового ID: <b>{total} 💎</b> ({n} выигр.)" if n else ""
    rows = _claim_rows(uid) + [[ui.back_btn("rl:home", "Рулетка"), ui.home_btn("Меню")]]
    await ui.show(call, f"{ui.head('history', 'МОИ ПРОКРУТКИ', 'Последние 7 дней с прокрутками')}\n\n{body}{extra}", rows)


# ───────────────────────── прокрутка ─────────────────────────

async def _animate(call) -> None:
    """Короткая «барабанная» анимация редактированием одного сообщения. Ошибки анимации не критичны."""
    try:
        for _ in range(SPIN_FRAMES):
            reel = "  ".join(random.choice(SYMBOLS) for _ in range(3))
            await ui.show(call, f"{ui.head('diamond', 'РУЛЕТКА · АЛМАЗЫ')}\n\n<b>{reel}</b>\n\n{E('fire')} Крутим…")
            await asyncio.sleep(SPIN_DELAY)
    except Exception:  # noqa: BLE001
        pass


def _after_rows() -> list:
    return [[ui.B("Крутить ещё / к рулетке", "rl:home", icon="diamond", style="primary")], [ui.back_btn("cs:home", "Казино"), ui.home_btn("Меню")]]


async def _show_result(call, spins, header: str) -> None:
    sm = roulette.summarize(spins)
    if sm["total"] <= 0:
        text = (f"{ui.head('diamond', header)}\n\n<b>💨  💨  💨</b>\n\n{E('minus')} "
                + ("В этот раз без приза." if sm["n"] == 1 else f"Все {sm['n']} прокруток без приза.") + " Удача любит настойчивых!")
        return await ui.show(call, text, _after_rows())
    if sm["n"] == 1:
        won = f"{E('trophy')} Вам выпало <b>{sm['total']} алмазов</b> Mobile Legends!"
    else:
        lines = "\n".join(f"{E('diamond')} {d} 💎 × {k}" for d, k in sm["wins"].items())
        won = (f"{E('trophy')} Прокруток: <b>{sm['n']}</b> · с призом: <b>{sm['n'] - sm['misses']}</b> · пусто: <b>{sm['misses']}</b>\n"
               f"{lines}\n{E('crown')} Итого: <b>{sm['total']} алмазов</b>!")
    n, total = roulette.unclaimed_total(call.from_user.id)
    rows = [[ui.B(f"Получить {total} 💎 · указать ID", "rl:claim", icon="gift", style="success")]] + _after_rows()
    await ui.show(call, (f"{ui.head('diamond', 'ВЫИГРЫШ!')}\n\n<b>💎  💎  💎</b>\n\n{won}\n\n"
                         f"{E('info')} Чтобы получить приз, пришлите <b>Game ID</b> и <b>Server ID</b> из профиля игры "
                         "(аватар → профиль, рядом с ником).\nПример: <code>123456789 (1234)</code>\n\n"
                         f"{_payout_note()}"), rows)


@cb(r"^rl:spin$")
async def rl_spin(call, state):
    s = roulette.spin(call.from_user.id)          # результат фиксируется ДО анимации; повторное нажатие даст ошибку
    await _animate(call)
    await _show_result(call, [s], "РУЛЕТКА · АЛМАЗЫ")


@cb(r"^rl:buy:(1|5|10)$")
async def rl_buy(call, state):
    uid, n = call.from_user.id, int(call.data.split(":")[2])
    if not roulette.can_buy(uid):
        return await ui.alert(call, "Докрутка откроется после бесплатной прокрутки." if roulette.is_enabled() else "Рулетка сейчас на паузе.")
    if n == 1:
        return await _go(call, n)
    cost, bal = roulette.pack_price(n), services.get_user(uid)["balance"]
    rows = []
    if bal >= cost:
        rows.append([ui.B(f"Крутить ×{n} · {money(cost)}", f"rl:go:{n}", icon="fire", style="success")])
    else:
        rows.append([ui.B("Пополнить баланс", "b:topup", icon="download", style="success")])
    rows.append([ui.cancel_btn("rl:home")])
    note = "" if bal >= cost else f"\n{E('warn')} Не хватает <b>{money(cost - bal)}</b> — пополните баланс."
    await ui.show(call, (f"{ui.head('diamond', f'ПОДТВЕРДИТЕ: ×{n}')}\n"
                         f"{E('game')} Прокруток: <b>{n}</b> по {money(roulette.price())}\n"
                         f"{E('money')} К оплате: <b>{money(cost)}</b> · на балансе: <b>{money(bal)}</b>{note}"), rows)


@cb(r"^rl:go:(5|10)$")
async def rl_go(call, state):
    await _go(call, int(call.data.split(":")[2]))


async def _go(call, n: int) -> None:
    spins = roulette.buy_spins(call.from_user.id, n)     # списание и результаты — одной транзакцией
    await _animate(call)
    await _show_result(call, spins, f"РУЛЕТКА · ×{n}")


# ───────────────────────── ввод ID и заявка администратору ─────────────────────────

@cb(r"^rl:claim$")
async def rl_claim(call, state):
    uid = call.from_user.id
    n, total = roulette.unclaimed_total(uid)
    if not n:
        return await ui.alert(call, "Невостребованных призов нет.")
    last = roulette.unclaimed(uid)[-1]
    await state.set_state("rl:gid")
    note = f"\n{E('warn')} Администратор попросил уточнить ID: {esc(last['note'])}" if last["note"] else ""
    title = f"ПРИЗ: {total} 💎"
    await ui.show(call, (f"{ui.head('gift', title)}\n"
                         f"{E('note')} Пришлите <b>Game ID</b> и <b>Server ID</b> одним сообщением — они применятся ко всем вашим призам ({n} шт.).\n"
                         f"Пример: <code>123456789 (1234)</code>{note}\n\n"
                         f"{E('info')} Проверьте цифры внимательно — по ним администратор пополнит ваш аккаунт.\n{_payout_note()}"),
                  [[ui.cancel_btn("rl:home")]])


STATUS_LABEL = {"pending": "ждёт выдачи", "issued": "выдано", "declined": "отклонено"}


def prize_card(cl) -> str:
    u = services.get_user(cl["user_id"])
    days = cl["day_from"] if cl["day_from"] == cl["day_to"] else f"{cl['day_from']} … {cl['day_to']}"
    return (f"{ui.head('diamond', 'ПРИЗ #' + str(cl['batch']))}\n"
            f"{E('profile')} Игрок: {user_label(u)}\n"
            f"{E('diamond')} Выдать: <b>{cl['total']} алмазов</b> ({cl['n']} выигр.) · {days}\n"
            f"{E('id')} Game ID: <code>{esc(cl['game_id'] or '—')}</code> · Server: <code>{esc(cl['server_id'] or '—')}</code>\n"
            f"{E('clock')} Заявка: {dt(cl['claimed_at'])}\n"
            f"{E('pin')} Статус: {E(STATUS_ICON[cl['status']])} {STATUS_LABEL[cl['status']]}"
            + (f"\n{E('info')} Комментарий: {esc(cl['note'])}" if cl["note"] else ""))


def prize_rows(cl) -> list:
    rows = []
    if cl["status"] == "pending":
        rows.append([ui.B("Выдано", f"a:rly:{cl['batch']}", icon="ok", style="success"),
                     ui.B("Отклонить", f"a:rln:{cl['batch']}", icon="no", style="danger")])
        rows.append([ui.B("Неверный ID — запросить заново", f"a:rlr:{cl['batch']}", icon="refresh", style="primary")])
    rows.append([ui.B("Написать игроку", f"a:msg:{cl['user_id']}", icon="mail")])
    return rows


@msg("rl:gid")
async def rl_gid(message, state):
    try:
        cl = roulette.submit_id(message.from_user.id, message.text or "")
    except services.ServiceError as exc:
        # остаёмся в состоянии: лишний текст удаляется, понятная подсказка — на экране
        return await ui.show(message, (f"{ui.head('warn', 'ПРОВЕРЬТЕ ID')}\n{E('no')} {esc(str(exc))}\n\n"
                                       f"Пример: <code>123456789 (1234)</code>"), [[ui.cancel_btn("rl:home")]])
    await state.clear()
    await adm.notify_admins("rlprize", cl["batch"], prize_card(cl), prize_rows(cl))
    await ui.show(message, (f"{ui.head('ok', 'ЗАЯВКА ОТПРАВЛЕНА')}\n"
                            f"{E('diamond')} К выдаче: <b>{cl['total']} 💎</b>\n"
                            f"{E('id')} ID: <code>{esc(cl['game_id'])}</code> · сервер <code>{esc(cl['server_id'])}</code>\n\n"
                            f"{E('clock')} Администратор пополнит аккаунт и отметит приз выданным — вам придёт уведомление."),
                  [[ui.B("К рулетке", "rl:home", icon="diamond", style="primary")], [ui.home_btn()]])


# ═════════════════════════ админ-панель ═════════════════════════

@cb(r"^a:rl$", admin=True)
async def adm_home(call, state):
    st = roulette.stats()
    on = roulette.is_enabled()
    budget = roulette.daily_budget()
    ev = roulette.expected_diamonds()
    ev_p = roulette.expected_diamonds(kind="paid")
    left = roulette.fund_left()
    fund = "без ограничения" if left is None else f"осталось <b>{left}</b> из <b>{budget}</b> 💎"
    rows = [
        [ui.B("Заявки на выдачу" + (f" ({st['pending']})" if st["pending"] else ""), "a:rlq:pending:0", icon="gift", style="success")],
        [ui.B("Шанс победы", "a:rlw", icon="chart", style="primary"), ui.B("Призы", "a:rlp", icon="edit", style="primary")],
        [ui.B("Цена докрутки", "a:rlc", icon="card", style="primary"), ui.B("Шанс игроку", "a:cu", icon="profile", style="primary")],
        [ui.B("Дневной бюджет", "a:rlb", icon="money", style="primary"),
         ui.B("Ждут ID" + (f" ({st['need_id']})" if st["need_id"] else ""), "a:rlq:need_id:0", icon="clock")],
        [ui.B("Выдано", "a:rlq:issued:0", icon="ok"), ui.B("Отклонено", "a:rlq:declined:0", icon="no")],
        [ui.B("Выключить рулетку" if on else "Включить рулетку", "a:rlt", icon="lock" if on else "ok", style="danger" if on else "success")],
        [ui.back_btn("a:cs", "Казино")],
    ]
    await ui.show(call, (
        f"{ui.head('diamond', 'РУЛЕТКА · АДМИНКА')}\n"
        f"{E('pin')} Статус: <b>{'включена' if on else 'выключена'}</b>\n"
        f"{E('chart')} Сегодня: прокруток <b>{st['spins_today']}</b> (платных <b>{st['paid_today']}</b>), выигрышей <b>{st['wins_today']}</b>, "
        f"алмазов выпало <b>{st['diamonds_today']}</b>\n"
        f"{E('money')} Выручка с докруток: сегодня <b>{money(st['revenue_today'])}</b> · всего <b>{money(st['revenue_total'])}</b>\n"
        f"{E('chart')} Шанс победы: ежедневная <b>{roulette.pct(roulette.win_chance('free'))}</b> · платная <b>{roulette.pct(roulette.win_chance('paid'))}</b> (игрокам не показывается)\n"
        f"{E('card')} Цена докрутки: <b>{money(roulette.price())}</b> за прокрутку (пакеты ×1 / ×5 / ×10)\n"
        f"{E('gift')} Фонд бесплатных прокруток: {fund}\n"
        f"{E('info')} Среднее на прокрутку: ежедневная <b>{ev:.2f}</b> 💎 · платная <b>{ev_p:.2f}</b> 💎 — сравните со стоимостью этих алмазов в рублях: она должна быть ниже цены докрутки\n"
        f"{E('ok')} Выдано за всё время: <b>{st['issued_total']}</b> 💎 · прокруток всего: <b>{st['spins_total']}</b>"), rows)


@cb(r"^a:rlt$", admin=True)
async def adm_toggle(call, state):
    on = roulette.toggle_enabled()
    await ui.toast(call, "Рулетка включена" if on else "Рулетка выключена")
    await adm_home(call, state)


KIND_TITLE = {"free": "ЕЖЕДНЕВНАЯ РУЛЕТКА", "paid": "ПЛАТНАЯ РУЛЕТКА"}


@cb(r"^a:rlw$", admin=True)
async def adm_win_home(call, state):
    await state.clear()
    f, p = roulette.win_chance("free"), roulette.win_chance("paid")
    await ui.show(call, (f"{ui.head('chart', 'ШАНС ПОБЕДЫ')}\n"
                         f"Для игрока рулетка одна, а для вас — две части с разными шансами:\n"
                         f"{E('gift')} Ежедневная (бесплатная): <b>{roulette.pct(f)}</b> · среднее <b>{roulette.expected_diamonds(kind='free'):.2f}</b> 💎 за прокрутку\n"
                         f"{E('card')} Платная (докрутка): <b>{roulette.pct(p)}</b> · среднее <b>{roulette.expected_diamonds(kind='paid'):.2f}</b> 💎 за прокрутку\n\n"
                         f"{E('info')} Платная обычно щедрее бесплатной. Шанс конкретному игроку задаётся в «Казино → Шанс игроку»."),
                  [[ui.B("Ежедневная", "a:rlw:free", icon="gift", style="primary"), ui.B("Платная", "a:rlw:paid", icon="card", style="primary")],
                   [ui.back_btn("a:rl", "Рулетка")]])


@cb(r"^a:rlw:(free|paid)$", admin=True)
async def adm_win(call, state):
    kind = call.data.split(":")[2]
    await state.set_state("adm:rl_win")
    await state.update_data(kind=kind)
    ev = roulette.expected_diamonds(kind=kind)
    await ui.show(call, (f"{ui.head('chart', 'ШАНС: ' + KIND_TITLE[kind])}\n"
                         f"Сейчас: <b>{roulette.pct(roulette.win_chance(kind))}</b> — вероятность выиграть хоть какой-то приз за одну прокрутку "
                         f"(в остальных случаях «не повезло»).\n"
                         f"{E('money')} Среднее на прокрутку: <b>{ev:.2f}</b> 💎\n\n"
                         f"{E('note')} Пришлите новый шанс победы в процентах, например <code>40</code> или <code>12,5</code> "
                         f"(от {roulette.MIN_WIN_CHANCE:g} до 100). Распределение между призами не меняется — меняется только шанс выиграть вообще.\n"
                         f"{E('info')} Действует сразу. Игроки шансы не видят."),
                  [[cancel("a:rlw")]])


@msg("adm:rl_win", admin=True)
async def adm_win_apply(message, state):
    kind = (await state.get_data()).get("kind", "free")
    try:
        v = roulette.set_win_chance(message.text or "", kind)
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}", [[cancel("a:rlw")]])
    await state.clear()
    await ui.show(message, (f"{ui.head('ok', 'СОХРАНЕНО')}\n{KIND_TITLE[kind].capitalize()}: шанс победы <b>{roulette.pct(v)}</b>.\n"
                            f"{E('money')} Среднее на прокрутку: <b>{roulette.expected_diamonds(kind=kind):.2f}</b> 💎"),
                  [[ui.B("Шансы рулетки", "a:rlw", icon="chart", style="primary")], [ui.B("Рулетка", "a:rl", icon="diamond", style="primary")]])


@cb(r"^a:rlp$", admin=True)
async def adm_prizes(call, state):
    items = [p for p in roulette.with_chances() if p["diamonds"] > 0]     # проценты — для ежедневной рулетки
    wsum = sum(p["weight"] for p in items) or 1.0
    await state.set_state("adm:rl_prizes")
    body = "\n".join(f"{E('diamond')} {esc(p['label'])}: вес {p['weight']:g} → <b>{roulette.pct(p['chance'])}</b> от всех прокруток "
                     f"({roulette.pct(p['weight'] * 100.0 / wsum)} среди выигрышей)"
                     for p in sorted(items, key=lambda x: -x["diamonds"]))
    sample = "\n".join(f"{p['diamonds']} | {p['weight']:g}" for p in sorted(items, key=lambda x: x["diamonds"]))
    await ui.show(call, (
        f"{ui.head('edit', 'ПРИЗЫ')}\n"
        f"{E('chart')} Шанс победы: ежедневная <b>{roulette.pct(roulette.win_chance('free'))}</b> · платная <b>{roulette.pct(roulette.win_chance('paid'))}</b> (меняется кнопкой «Шанс победы»)\n{body}\n\n"
        f"{E('money')} Среднее на прокрутку: <b>{roulette.expected_diamonds():.2f}</b> 💎\n\n"
        f"{E('note')} Пришлите новую таблицу призов целиком — по строке на приз: <code>алмазы | вес</code>. "
        "Вес — любое число, доли считаются относительно друг друга: чем больше вес, тем чаще выпадает приз при выигрыше. "
        "Строка <code>0 | вес</code> необязательна: она задаст шанс победы так же, как кнопка «Шанс победы».\n"
        f"Сейчас:\n<code>{sample}</code>"), [[cancel("a:rl")]])


@msg("adm:rl_prizes", admin=True)
async def adm_prizes_apply(message, state):
    try:
        items = roulette.save_prizes(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}\n\nПопробуйте ещё раз.", [[cancel("a:rl")]])
    await state.clear()
    lines = "\n".join(f"• {esc(p['label'])} — {roulette.pct(p['chance'])}" for p in roulette.with_chances(items))
    await ui.show(message, (f"{ui.head('ok', 'ТАБЛИЦА СОХРАНЕНА')}\n{lines}\n\n"
                            f"{E('money')} Среднее на прокрутку: <b>{roulette.expected_diamonds(items):.2f}</b> 💎"),
                  [[ui.B("Рулетка", "a:rl", icon="diamond", style="primary")]])


@cb(r"^a:rlc$", admin=True)
async def adm_price(call, state):
    await state.set_state("adm:rl_price")
    await ui.show(call, (f"{ui.head('card', 'ЦЕНА ДОКРУТКИ')}\n"
                         f"Сейчас: <b>{money(roulette.price())}</b> за одну прокрутку (×5 = {money(roulette.pack_price(5))}, ×10 = {money(roulette.pack_price(10))}).\n\n"
                         f"{E('note')} Пришлите новую цену одной прокрутки в рублях, например <code>25</code>."), [[cancel("a:rl")]])


@msg("adm:rl_price", admin=True)
async def adm_price_apply(message, state):
    try:
        v = roulette.set_price(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}", [[cancel("a:rl")]])
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'СОХРАНЕНО')}\nЦена докрутки: <b>{money(v)}</b> за прокрутку.",
                  [[ui.B("Рулетка", "a:rl", icon="diamond", style="primary")]])


@cb(r"^a:rlb$", admin=True)
async def adm_budget(call, state):
    await state.set_state("adm:rl_budget")
    await ui.show(call, (f"{ui.head('money', 'ДНЕВНОЙ БЮДЖЕТ')}\n"
                         f"Сейчас: <b>{roulette.daily_budget() or 'без ограничения'}</b> 💎 в сутки (по МСК).\n\n"
                         f"{E('note')} Пришлите максимум алмазов, который могут выиграть на <b>бесплатных</b> прокрутках за день. <code>0</code> — без ограничения.\n"
                         f"{E('info')} Призы, не помещающиеся в остаток, не выпадают; когда фонд закончился, бесплатная прокрутка игрокам не тратится. "
                         "Платные докрутки бюджет не расходуют — они окупаются ценой."),
                  [[cancel("a:rl")]])


@msg("adm:rl_budget", admin=True)
async def adm_budget_apply(message, state):
    try:
        v = roulette.set_budget(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}", [[cancel("a:rl")]])
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'СОХРАНЕНО')}\nДневной бюджет: <b>{v or 'без ограничения'}</b> 💎.",
                  [[ui.B("Рулетка", "a:rl", icon="diamond", style="primary")]])


@cb(r"^a:rlq:(pending|need_id|issued|declined):(\d+)$", admin=True)
async def adm_queue(call, state):
    _, _, status, p = call.data.split(":")
    page = int(p)
    total = roulette.count(status)
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = roulette.queue(status, PER, page * PER)
    titles = {"pending": "ЗАЯВКИ НА ВЫДАЧУ", "need_id": "ЖДУТ ID ОТ ИГРОКОВ", "issued": "ВЫДАНО", "declined": "ОТКЛОНЕНО"}
    rows = []
    for s in items:
        label = f"{s['full_name'] or s['user_id']} · {s['total']} 💎"
        if status == "need_id":
            rows.append([ui.B(label[:56], f"a:msg:{s['user_id']}", icon="mail", style="primary")])
        else:
            rows.append([ui.B(f"#{s['batch']} · {label}"[:56], f"a:rlv:{s['batch']}", icon="diamond", style="primary")])
    pg = ui.pager(f"a:rlq:{status}", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("a:rl", "Рулетка")])
    hint = f"{E('info')} Нажмите на игрока, чтобы написать ему." if status == "need_id" and items else ""
    await ui.show(call, f"{ui.head('diamond', titles[status], f'Всего: {total}')}\n\n" +
                  (hint if items else f"{E('info')} Здесь пока пусто."), rows)


@cb(r"^a:rlv:(\d+)$", admin=True)
async def adm_view(call, state):
    cl = roulette.get_claim(int(call.data.split(":")[2]))
    if not cl:
        return await ui.alert(call, "Запись не найдена.")
    rows = prize_rows(cl)
    rows.append([ui.back_btn("a:rl", "Рулетка")])
    await ui.show(call, prize_card(cl), rows)


async def _finish(call, after, text_admin: str, user_text: str, user_rows=None) -> None:
    await adm.sync_admin_cards("rlprize", after["batch"], prize_card(after), skip=adm._me(call))
    services.log_event(after["user_id"], "roulette", f"Рулетка: {STATUS_LABEL[after['status']]}", plain_event(user_text))
    await ui.notify(after["user_id"], user_text, user_rows or [[ui.B("К рулетке", "rl:home", icon="diamond", style="primary")]])
    await ui.show(call, f"{prize_card(after)}\n\n{E('ok')} {text_admin}", [[ui.back_btn("a:rl", "Рулетка")]])


def plain_event(text: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", text).replace("\n", " ")[:200]


@cb(r"^a:rly:(\d+)$", admin=True)
async def adm_issue(call, state):
    before, after = roulette.mark_issued(int(call.data.split(":")[2]), call.from_user.id)
    await _finish(call, after, "Отмечено как выданное, игрок уведомлён.",
                  f"{ui.head('ok', 'АЛМАЗЫ ВЫДАНЫ')}\n{E('diamond')} <b>{after['total']} 💎</b> зачислены на аккаунт "
                  f"<code>{esc(after['game_id'])}</code> ({esc(after['server_id'])}). Приятной игры!")


@cb(r"^a:rlr:(\d+)$", admin=True)
async def adm_again(call, state):
    batch = int(call.data.split(":")[2])
    before, _ = roulette.request_id_again(batch, call.from_user.id, "проверьте Game ID и Server ID")
    # заявка вернулась к игроку; карточку у админов закрываем итоговым текстом
    await adm.sync_admin_cards("rlprize", batch,
                               f"{ui.head('refresh', 'ПРИЗ #' + str(batch))}\nУ игрока запрошен новый ID (прежний: <code>{esc(before['game_id'])}</code>).",
                               skip=adm._me(call))
    text = (f"{ui.head('warn', 'УТОЧНИТЕ ID')}\nАдминистратор не смог найти аккаунт <code>{esc(before['game_id'])}</code> "
            f"({esc(before['server_id'])}). Проверьте Game ID и Server ID и отправьте их ещё раз — приз <b>{before['total']} 💎</b> за вами.")
    services.log_event(before["user_id"], "roulette", "Рулетка: уточните ID", plain_event(text))
    await ui.notify(before["user_id"], text, [[ui.B("Указать ID заново", "rl:claim", icon="gift", style="success")]])
    await ui.show(call, f"{ui.head('ok', 'ЗАПРОШЕНО')}\nИгроку отправлена просьба прислать ID заново.", [[ui.back_btn("a:rl", "Рулетка")]])


@cb(r"^a:rln:(\d+)$", admin=True)
async def adm_decline_start(call, state):
    batch = int(call.data.split(":")[2])
    cl = roulette.get_claim(batch)
    if not cl or cl["status"] != "pending":
        return await ui.alert(call, "Заявка уже обработана.")
    await state.set_state("adm:rl_no")
    await state.update_data(batch=batch)
    await ui.show(call, f"{ui.head('no', 'ОТКЛОНИТЬ ПРИЗ #' + str(batch))}\n{E('note')} Напишите причину — её увидит игрок.",
                  [[cancel(f"a:rlv:{batch}")]])


@msg("adm:rl_no", admin=True)
async def adm_decline_apply(message, state):
    batch = (await state.get_data()).get("batch")
    reason = (message.text or "").strip()[:300] or "без указания причины"
    before, after = roulette.decline(batch, message.from_user.id, reason)
    await state.clear()
    await adm.sync_admin_cards("rlprize", batch, prize_card(after))
    text = (f"{ui.head('no', 'ПРИЗ ОТКЛОНЁН')}\nЗаявка на <b>{after['total']} 💎</b> отклонена.\n{E('info')} Причина: {esc(reason)}")
    services.log_event(after["user_id"], "roulette", "Рулетка: приз отклонён", reason)
    await ui.notify(after["user_id"], text, [[ui.B("Поддержка", "s:home", icon="support", style="primary")]])
    await ui.show(message, f"{ui.head('ok', 'ОТКЛОНЕНО')}\nПриз #{batch} отклонён, игрок уведомлён.",
                  [[ui.B("Рулетка", "a:rl", icon="diamond", style="primary")]])
