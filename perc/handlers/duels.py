"""Ежедневный турнир 1v1: запись с оплатой с баланса, выбор линии, отмена участия, список участников."""
from __future__ import annotations

from .. import duels, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import dt, esc, money

PHASE_ICON = {"open": "ok", "upcoming": "clock", "closed": "lock", "finished": "medal", "cancelled": "no"}


def _fee_line(d) -> str:
    return f"{E('money')} Взнос: <b>{money(d['fee'])}</b>  ·  {E('trophy')} Победителю: <b>{money(d['prize'])}</b>"


def duel_text(d, uid: int) -> str:
    ph = duels.phase(d)
    taken = duels.seats_taken(d["id"])
    e = duels.entry_of(d["id"], uid)
    mine = ""
    if e and e["status"] == "dq":
        mine = f"\n\n{E('no')} <b>Вы дисквалифицированы</b> с этого турнира" + (f": {esc(e['dq_reason'])}" if e["dq_reason"] else ".")
    elif e:
        mine = (f"\n\n{E('ok')} <b>Вы участвуете</b>: ник <b>{esc(e['nick'])}</b> · линия <b>{esc(e['lane'])}</b>\n"
                f"{E('info')} Взнос {money(e['fee'])} списан. Детали матча придут сюда от администрации.")
    elif ph == "open" and taken >= d["slots"]:
        mine = f"\n\n{E('lock')} Все места заняты — загляните завтра."
    elif ph == "upcoming":
        mine = f"\n\n{E('clock')} Запись откроется сегодня в <b>{d['open_time']} МСК</b>."
    elif ph == "closed":
        mine = f"\n\n{E('lock')} Регистрация на сегодня закрыта. Следующий турнир — завтра, запись с {d['open_time']} МСК."
    winner = ""
    if d["status"] == "finished" and d["winner_id"]:
        w = services.get_user(d["winner_id"])
        winner = f"\n{E('crown')} Победитель: <b>{esc(w['full_name']) if w else d['winner_id']}</b>"
    past = ""
    older = [x for x in duels.user_duels(uid, 4) if x["duel_id"] != d["id"]]
    if older:
        lines = []
        for x in older[:3]:
            if x["status"] == "dq":
                res = "дисквалификация"
            elif x["duel_status"] == "finished":
                res = "победа" if x["winner_id"] == uid else "участие"
            elif x["duel_status"] == "cancelled":
                res = "отменён, взнос возвращён"
            else:
                res = "ждём результат"
            lines.append(f"• {x['day']} — {res}")
        past = f"\n\n{E('history')} <b>Ваши прошлые турниры 1v1</b>\n" + "\n".join(lines)
    return (
        f"{ui.head('sword', 'ТУРНИР 1V1 · ЕЖЕДНЕВНЫЙ', d['day'])}\n"
        f"{E('game')} Формат: <b>1 на 1</b>, <b>{d['slots']}</b> игроков\n"
        f"{E('clock')} Запись: <b>{duels.window_text(d)}</b>\n"
        f"{_fee_line(d)}\n"
        f"{E('team')} Мест занято: <b>{taken}/{d['slots']}</b>\n"
        f"{E(PHASE_ICON[ph])} Статус: <b>{duels.phase_label(d)}</b>{winner}{mine}{past}\n\n"
        f"{E('info')} <b>Как это работает</b>\n"
        "1. Нажмите «Участвовать», проверьте ник и выберите линию.\n"
        "2. Взнос спишется с баланса — запись подтверждается сразу.\n"
        "3. До закрытия регистрации участие можно отменить — взнос вернётся.\n"
        "4. Организаторы пришлют детали матчей, победитель получит приз на баланс."
    )


async def _show_home(event) -> None:
    uid = event.from_user.id
    d = duels.ensure_today()
    if d is None:
        return await ui.show(event, (f"{ui.head('sword', 'ТУРНИР 1V1')}\n{E('lock')} Ежедневные турниры 1v1 сейчас приостановлены организаторами. "
                                     "Следите за анонсами — мы сообщим о возобновлении."),
                             [[ui.B("К турнирам", "t:list:0", icon="trophy")], [ui.home_btn()]])
    ph = duels.phase(d)
    e = duels.entry_of(d["id"], uid)
    rows = []
    if not e and ph == "open" and duels.seats_taken(d["id"]) < d["slots"]:
        rows.append([ui.B(f"Участвовать · {d['fee']:g} ₽", "d:join", icon="fire", style="success")])
    if e and e["status"] == "paid" and ph == "open":
        rows.append([ui.B("Отменить участие", "d:leave", icon="trash", style="danger")])
    rows.append([ui.B("Участники", f"d:list:{d['id']}", icon="team", style="primary"), ui.B("Баланс", "b:home", icon="card")])
    rows.append([ui.back_btn("t:list:0", "К турнирам"), ui.home_btn("Меню")])
    await ui.show(event, duel_text(d, uid), rows)


@cb(r"^d:home$")
async def duel_home(call, state):
    await _show_home(call)


# ───────────────────────── запись ─────────────────────────

def _precheck(d, uid: int) -> None:
    ph = duels.phase(d)
    if ph == "upcoming":
        raise services.ServiceError(f"Регистрация ещё не началась: она идёт {duels.window_text(d)}.")
    if ph != "open":
        raise services.ServiceError("Регистрация на сегодняшний турнир закрыта.")
    e = duels.entry_of(d["id"], uid)
    if e:
        raise services.ServiceError("Вы дисквалифицированы с этого турнира." if e["status"] == "dq"
                                    else "Вы уже зарегистрированы на этот турнир — повторная запись не нужна.")
    if duels.seats_taken(d["id"]) >= d["slots"]:
        raise services.ServiceError("Все места заняты.")


async def _lane_screen(event, state, d, nick: str) -> None:
    await state.update_data(nick=nick, did=d["id"])
    await state.set_state("d:lane")
    lanes = services.LANES
    rows = [[ui.B(l, f"d:lane:{i}", icon="sword", style="primary") for i, l in enumerate(lanes[:3])],
            [ui.B(l, f"d:lane:{i + 3}", icon="sword", style="primary") for i, l in enumerate(lanes[3:])],
            [ui.cancel_btn("d:home")]]
    await ui.show(event, (f"{ui.head('sword', 'ВЫБОР ЛИНИИ', 'Шаг 2 из 3')}\n{E('game')} Ник: <b>{esc(nick)}</b>\n\n"
                          f"{E('note')} На какой линии вы будете играть? Выберите основную."), rows)


@cb(r"^d:join$")
async def duel_join(call, state):
    uid = call.from_user.id
    d = duels.ensure_today()
    if d is None:
        raise services.ServiceError("Ежедневные турниры сейчас приостановлены.")
    _precheck(d, uid)
    prof = services.get_profile(uid)
    if prof and prof["game_nick"]:
        return await _lane_screen(call, state, d, prof["game_nick"])
    await state.set_state("d:nick")
    await state.update_data(did=d["id"])
    await ui.show(call, (f"{ui.head('game', 'ИГРОВОЙ НИК', 'Шаг 1 из 3')}\n{E('note')} Отправьте ваш <b>игровой ник</b> в Mobile Legends "
                         "(2–24 символа) — по нему организаторы найдут вас в игре."), [[ui.cancel_btn("d:home")]])


@msg("d:nick")
async def duel_nick(message, state):
    nick = (message.text or "").strip()
    d = duels.get_duel((await state.get_data()).get("did") or 0)
    if not d:
        await state.clear()
        raise services.ServiceError("Сценарий устарел. Откройте турнир заново.")
    if not 2 <= len(nick) <= 24:
        return await ui.show(message, (f"{ui.head('game', 'ИГРОВОЙ НИК', 'Шаг 1 из 3')}\n{E('warn')} Ник должен быть от 2 до 24 символов. "
                                       "Отправьте его ещё раз."), [[ui.cancel_btn("d:home")]])
    await _lane_screen(message, state, d, nick)


@cb(r"^d:lane:(\d)$", keep=True)
async def duel_lane(call, state):
    idx = int(call.data.split(":")[2])
    data = await state.get_data()
    d = duels.get_duel(data.get("did") or 0)
    if not d or not data.get("nick") or idx >= len(services.LANES):
        return await ui.alert(call, "Данные устарели. Откройте турнир и начните заново.")
    uid = call.from_user.id
    _precheck(d, uid)
    lane = services.LANES[idx]
    await state.update_data(lane=lane)
    u = services.get_user(uid)
    enough = u["balance"] >= d["fee"]
    rows = []
    if enough:
        rows.append([ui.B(f"Оплатить {d['fee']:g} ₽ и участвовать", "d:pay", icon="ok", style="success")])
    else:
        rows.append([ui.B("Пополнить баланс", "b:topup", icon="download", style="success")])
    rows.append([ui.B("Сменить линию", "d:lanes", icon="edit"), ui.cancel_btn("d:home")])
    short = "" if enough else (f"\n\n{E('warn')} <b>Не хватает {money(d['fee'] - u['balance'])}.</b> Пополните баланс и вернитесь — "
                               "запись откроется снова с того же места, если регистрация ещё идёт.")
    await ui.show(call, (
        f"{ui.head('ok', 'ПОДТВЕРЖДЕНИЕ', 'Шаг 3 из 3')}\n"
        f"{E('sword')} Турнир 1v1 · {d['day']}\n{E('game')} Ник: <b>{esc(data['nick'])}</b>\n{E('pin')} Линия: <b>{lane}</b>\n"
        f"{_fee_line(d)}\n{E('card')} Ваш баланс: <b>{money(u['balance'])}</b>{short}"), rows)


@cb(r"^d:lanes$", keep=True)
async def duel_lanes_again(call, state):
    data = await state.get_data()
    d = duels.get_duel(data.get("did") or 0)
    if not d or not data.get("nick"):
        return await ui.alert(call, "Данные устарели. Откройте турнир и начните заново.")
    await _lane_screen(call, state, d, data["nick"])


@cb(r"^d:pay$", keep=True)
async def duel_pay(call, state):
    data = await state.get_data()
    did, nick, lane = data.get("did"), data.get("nick"), data.get("lane")
    if not (did and nick and lane):
        return await ui.alert(call, "Данные устарели. Откройте турнир и начните заново.")
    uid = call.from_user.id
    e = duels.join(did, uid, nick, lane)
    await state.clear()
    d = duels.get_duel(did)
    services.log_event(uid, "duel", f"Запись на турнир 1v1 · {d['day']}", f"Ник {nick}, линия {lane}. Взнос {money(e['fee'])}.")
    u = services.get_user(uid)
    taken = duels.seats_taken(did)
    await ui.show(call, (
        f"{ui.head('ok', 'ВЫ ЗАПИСАНЫ')}\n"
        f"{E('sword')} Турнир 1v1 · {d['day']}\n{E('game')} Ник: <b>{esc(nick)}</b> · линия <b>{esc(lane)}</b>\n"
        f"{E('money')} Списано: <b>{money(e['fee'])}</b> · баланс: <b>{money(u['balance'])}</b>\n"
        f"{E('team')} Мест занято: <b>{taken}/{d['slots']}</b>\n\n"
        f"{E('info')} <b>Что дальше:</b>\n• Регистрация идёт до <b>{d['close_time']} МСК</b> — до этого времени участие можно отменить с возвратом взноса.\n"
        "• После закрытия организаторы пришлют детали матчей в этот бот.\n"
        f"• Победитель получит <b>{money(d['prize'])}</b> на баланс."),
        [[ui.B("К турниру", "d:home", icon="sword", style="primary"), ui.B("Баланс", "b:home", icon="card")], [ui.home_btn()]])
    if taken >= d["slots"]:
        from .admin import notify_admins
        await notify_admins("duelfull", did, (f"{ui.head('sword', 'ТУРНИР 1V1 · СОСТАВ НАБРАН')}\nНа турнир {d['day']} записались все "
                                              f"<b>{taken}/{d['slots']}</b> игроков."),
                            [[ui.B("Открыть турнир", f"a:duel:{did}", icon="sword", style="success")]])


# ───────────────────────── отмена и список ─────────────────────────

@cb(r"^d:leave$")
async def duel_leave_ask(call, state):
    d = duels.ensure_today()
    e = duels.entry_of(d["id"], call.from_user.id) if d else None
    if not d or not e or e["status"] != "paid" or duels.phase(d) != "open":
        return await ui.alert(call, "Отменить участие можно только пока идёт регистрация.")
    await ui.show(call, (f"{ui.head('warn', 'ОТМЕНА УЧАСТИЯ')}\nОтменить запись на турнир 1v1 · {d['day']}?\n"
                         f"{E('money')} Взнос <b>{money(e['fee'])}</b> вернётся на баланс. Позже можно записаться снова, если останутся места."),
                  [[ui.B("Да, отменить участие", "d:leaveok", icon="trash", style="danger")], [ui.back_btn("d:home", "Нет, остаться")]])


@cb(r"^d:leaveok$")
async def duel_leave_do(call, state):
    d = duels.ensure_today()
    if not d:
        return await ui.alert(call, "Турнир недоступен.")
    e = duels.leave(d["id"], call.from_user.id)
    services.log_event(call.from_user.id, "duel", f"Отмена участия в турнире 1v1 · {d['day']}", f"Взнос {money(e['fee'])} возвращён.")
    await ui.show(call, (f"{ui.head('ok', 'УЧАСТИЕ ОТМЕНЕНО')}\nЗапись снята, <b>{money(e['fee'])}</b> вернулись на баланс."),
                  [[ui.B("К турниру", "d:home", icon="sword", style="primary"), ui.B("Баланс", "b:home", icon="card")], [ui.home_btn()]])


@cb(r"^d:list:(\d+)$")
async def duel_list(call, state):
    d = duels.get_duel(int(call.data.split(":")[2]))
    if not d:
        return await ui.alert(call, "Турнир не найден.")
    items = duels.entries(d["id"])
    lines = [f"{i}. <b>{esc(e['nick'])}</b> — {esc(e['lane'])}" + (f"  {E('no')} дисквалифицирован" if e["status"] == "dq" else "")
             for i, e in enumerate(items, 1)]
    body = "\n".join(lines) if lines else "Пока никто не записался — будьте первым!"
    sub = d["day"] + " · " + str(duels.seats_taken(d["id"])) + "/" + str(d["slots"])
    await ui.show(call, (f"{ui.head('team', 'УЧАСТНИКИ 1V1', sub)}\n\n{body}"),
                  [[ui.back_btn("d:home", "К турниру"), ui.home_btn("Меню")]])
