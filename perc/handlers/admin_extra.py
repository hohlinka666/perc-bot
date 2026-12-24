"""Админ-панель, часть 2: турнир 1v1, пул реквизитов и отправка реквизитов, объявления о наборе, отзывы."""
from __future__ import annotations

import logging

from .. import app, config, duels, lfg, reviews, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import dt, esc, money, user_label
from . import admin as adm
from .admin import ADM_HOME, PER, cancel

log = logging.getLogger("perc.admin2")


def _arg(call, idx: int = 2) -> int:
    return int(call.data.split(":")[idx])


# ═════════════════════════ реквизиты: ответ на заявку ═════════════════════════

async def deliver_requisites(pid: int, text: str, by: str, admin_id: int | None = None):
    """Сохраняет реквизиты (срабатывает один раз) и отправляет их пользователю. Общая точка для админа и таймера."""
    from .balance import send_requisites_to_user
    p = services.send_requisites(pid, text, by, admin_id)
    who = "администратор" if by == "admin" else "бот из пула реквизитов"
    services.log_event(p["user_id"], "payment", f"Реквизиты по заявке #{pid}", f"Отправил {who}.")
    await send_requisites_to_user(pid)
    await adm.refresh_pay_cards(pid)
    return p


@cb(r"^a:rsend:(\d+)$", admin=True)
async def req_send_start(call, state):
    pid = _arg(call)
    p = adm._payment(pid, call.from_user.id)
    if not p or p["kind"] != "topup" or p["status"] != "pending":
        return await ui.alert(call, adm._closed_text(p, "Реквизиты по этой заявке уже отправлены или заявка закрыта."))
    pool = services.list_requisites(True)
    rows = [[ui.B(f"{r['title']}"[:40], f"a:rpick:{pid}:{r['id']}", icon="card", style="primary")] for r in pool[:6]]
    if pool:
        rows.append([ui.B("Случайные из пула", f"a:rrand:{pid}", icon="refresh", style="success")])
    rows.append([cancel(f"a:pr:{pid}")])
    await state.set_state("adm:req_text")
    await state.update_data(pid=pid)
    hint = (f"{E('note')} Отправьте реквизиты <b>одним сообщением</b> (номер карты/счёта, получатель, банк) "
            "— бот перешлёт их пользователю дословно." + (" Либо выберите готовые из пула кнопкой ниже." if pool else
                                                       " Пул реквизитов пуст — добавьте их в разделе «Реквизиты»."))
    await ui.show(call, f"{adm.pay_card(p)}\n\n{ui.head('card', 'РЕКВИЗИТЫ ДЛЯ ОПЛАТЫ')}\n{hint}", rows)


@msg("adm:req_text", admin=True)
async def req_send_text(message, state):
    pid = (await state.get_data()).get("pid")
    if not pid:
        await state.clear()
        raise services.ServiceError("Сценарий устарел. Откройте заявку заново.")
    await deliver_requisites(pid, message.text or "", "admin", message.from_user.id)
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'РЕКВИЗИТЫ ОТПРАВЛЕНЫ')}\nПользователь получил реквизиты по заявке <b>#{pid}</b>.",
                  [[ui.B("К заявке", f"a:pr:{pid}", icon="card", style="primary"), ui.B("Платежи", "a:pay:0", icon="card")]])


@cb(r"^a:rpick:(\d+):(\d+)$", admin=True)
async def req_send_pick(call, state):
    pid, rid = _arg(call), _arg(call, 3)
    r = services.get_requisite(rid)
    if not r:
        return await ui.alert(call, "Реквизиты не найдены.")
    await deliver_requisites(pid, r["text"], "admin", call.from_user.id)
    services.execute("UPDATE requisites SET used=used+1 WHERE id=?", (rid,))
    await state.clear()
    await ui.show(call, f"{ui.head('ok', 'РЕКВИЗИТЫ ОТПРАВЛЕНЫ')}\nПользователь получил реквизиты «{esc(r['title'])}» по заявке <b>#{pid}</b>.",
                  [[ui.B("К заявке", f"a:pr:{pid}", icon="card", style="primary"), ui.B("Платежи", "a:pay:0", icon="card")]])


@cb(r"^a:rrand:(\d+)$", admin=True)
async def req_send_random(call, state):
    pid = _arg(call)
    pick = services.pick_requisite()
    if pick is None:
        return await ui.alert(call, "Пул реквизитов пуст. Добавьте реквизиты в разделе «Реквизиты».")
    await deliver_requisites(pid, pick[0], "admin", call.from_user.id)
    await state.clear()
    await ui.show(call, f"{ui.head('ok', 'РЕКВИЗИТЫ ОТПРАВЛЕНЫ')}\nПользователю отправлены случайные реквизиты из пула по заявке <b>#{pid}</b>.",
                  [[ui.B("К заявке", f"a:pr:{pid}", icon="card", style="primary"), ui.B("Платежи", "a:pay:0", icon="card")]])


# ═════════════════════════ реквизиты: пул ═════════════════════════

@cb(r"^a:req$", admin=True)
async def req_home(call, state):
    items = services.list_requisites()
    active = sum(1 for r in items if r["active"])
    mins = max(1, round(config.REQUISITES_WAIT / 60))
    fallback = (f"\n{E('info')} Запасной вариант из .env (PAYMENT_INFO) используется, если пул пуст." if config.PAYMENT_INFO else "")
    lines = [f"{E('ok') if r['active'] else E('no')} <b>#{r['id']} {esc(r['title'])}</b> · выдано {r['used'] or 0} раз" for r in items]
    body = "\n".join(lines) if lines else f"{E('warn')} Пул пуст: добавьте хотя бы одни реквизиты, иначе бот не сможет выдать их сам."
    rows = [[ui.B("Добавить реквизиты", "a:radd", icon="plus", style="success")]]
    for r in items[:20]:
        rows.append([ui.B(f"#{r['id']} {r['title']} · {'вкл' if r['active'] else 'выкл'}"[:56], f"a:rv:{r['id']}", icon="card", style="primary")])
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    await ui.show(call, (
        f"{ui.head('wallet', 'РЕКВИЗИТЫ ДЛЯ ПОПОЛНЕНИЯ', f'Активных: {active} из {len(items)}')}\n"
        f"{E('info')} На новую заявку администратор отправляет реквизиты вручную. Если за <b>{mins} мин.</b> он не ответил, "
        f"бот сам выдаёт <b>случайные активные</b> реквизиты из этого пула.{fallback}\n\n{body}"), rows)


@cb(r"^a:rv:(\d+)$", admin=True)
async def req_view(call, state):
    r = services.get_requisite(_arg(call))
    if not r:
        return await ui.alert(call, "Реквизиты не найдены.")
    rows = [[ui.B("Выключить" if r["active"] else "Включить", f"a:rtog:{r['id']}", icon="refresh", style="primary"),
             ui.B("Удалить", f"a:rdel:{r['id']}", icon="trash", style="danger")],
            [ui.back_btn("a:req", "К реквизитам")]]
    title = "РЕКВИЗИТЫ #" + str(r["id"])
    await ui.show(call, (f"{ui.head('wallet', title)}\n{E('pin')} Название: <b>{esc(r['title'])}</b>\n"
                         f"{E('ok') if r['active'] else E('no')} Статус: <b>{'активны' if r['active'] else 'выключены'}</b> · выдано {r['used'] or 0} раз\n\n"
                         f"<code>{esc(r['text'])}</code>"), rows)


@cb(r"^a:rtog:(\d+)$", admin=True)
async def req_toggle(call, state):
    services.toggle_requisite(_arg(call))
    await req_view(call, state)


@cb(r"^a:rdel:(\d+)$", admin=True)
async def req_delete_ask(call, state):
    r = services.get_requisite(_arg(call))
    if not r:
        return await ui.alert(call, "Реквизиты уже удалены.")
    await ui.show(call, f"{ui.head('warn', 'УДАЛИТЬ РЕКВИЗИТЫ?')}\n«{esc(r['title'])}» будут удалены из пула. Уже выданные пользователям реквизиты не изменятся.",
                  [[ui.B("Да, удалить", f"a:rdelok:{r['id']}", icon="trash", style="danger")], [ui.back_btn(f"a:rv:{r['id']}", "Отмена")]])


@cb(r"^a:rdelok:(\d+)$", admin=True)
async def req_delete_do(call, state):
    services.delete_requisite(_arg(call))
    await req_home(call, state)


@cb(r"^a:radd$", admin=True)
async def req_add_start(call, state):
    await state.set_state("adm:req_title")
    await ui.show(call, (f"{ui.head('plus', 'НОВЫЕ РЕКВИЗИТЫ', 'Шаг 1 из 2')}\n{E('note')} Напишите короткое <b>название</b> для себя "
                         "(например, «Сбер Иван»). Пользователь его не увидит."), [[cancel("a:req")]])


@msg("adm:req_title", admin=True)
async def req_add_title(message, state):
    title = (message.text or "").strip()
    if not 2 <= len(title) <= 40:
        raise services.ServiceError("Название — от 2 до 40 символов.")
    await state.update_data(title=title)
    await state.set_state("adm:req_body")
    await ui.show(message, (f"{ui.head('plus', 'НОВЫЕ РЕКВИЗИТЫ', 'Шаг 2 из 2')}\n{E('card')} Название: <b>{esc(title)}</b>\n\n"
                            f"{E('note')} Теперь отправьте <b>текст реквизитов</b> — ровно так, как его увидит пользователь "
                            "(номер карты, получатель, банк)."), [[cancel("a:req")]])


@msg("adm:req_body", admin=True)
async def req_add_body(message, state):
    title = (await state.get_data()).get("title") or ""
    rid = services.add_requisite(title, message.text or "")
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'РЕКВИЗИТЫ ДОБАВЛЕНЫ')}\nРеквизиты <b>#{rid}</b> «{esc(title)}» добавлены в пул и активны.",
                  [[ui.B("К реквизитам", "a:req", icon="wallet", style="primary")]])


# ═════════════════════════ турнир 1v1 ═════════════════════════

def duel_card(d) -> str:
    taken = duels.seats_taken(d["id"])
    dq = scalar_dq(d["id"])
    winner = ""
    if d["winner_id"]:
        w = services.get_user(d["winner_id"])
        winner = f"\n{E('crown')} Победитель: <b>{esc(w['full_name']) if w else d['winner_id']}</b> · приз {money(d['prize'])}"
    override = ""
    if d["reg_override"]:
        override = f"\n{E('warn')} Регистрация переключена вручную: <b>{'открыта' if d['reg_override'] == 'open' else 'закрыта'}</b>"
    return (f"{ui.head('sword', 'ТУРНИР 1V1', d['day'])}\n"
            f"{E('pin')} Статус: <b>{duels.phase_label(d)}</b>{override}\n"
            f"{E('clock')} Окно записи: <b>{duels.window_text(d)}</b>\n"
            f"{E('money')} Взнос: <b>{money(d['fee'])}</b> · приз: <b>{money(d['prize'])}</b>\n"
            f"{E('team')} Мест занято: <b>{taken}/{d['slots']}</b>" + (f" · дисквалифицировано: {dq}" if dq else "") + "\n"
            f"{E('card')} Собрано взносов: <b>{money(taken * d['fee'])}</b>{winner}")


def scalar_dq(did: int) -> int:
    return services.scalar("SELECT COUNT(*) FROM duel_entries WHERE duel_id=? AND status='dq'", (did,))


def duel_rows(d) -> list:
    did = d["id"]
    rows = [[ui.B("Участники", f"a:dpl:{did}", icon="team", style="primary")]]
    if d["status"] == "active":
        ph = duels.phase(d)
        reg = [ui.B("Закрыть регистрацию", f"a:dreg:{did}:closed", icon="lock") if ph == "open"
               else ui.B("Открыть регистрацию", f"a:dreg:{did}:open", icon="ok", style="success")]
        if d["reg_override"]:
            reg.append(ui.B("По расписанию", f"a:dreg:{did}:auto", icon="refresh"))
        rows.append(reg)
        rows.append([ui.B("Победитель", f"a:dw:{did}", icon="trophy", style="success"), ui.B("Отменить турнир", f"a:dcx:{did}", icon="trash", style="danger")])
    rows.append([ui.B("Настройки", "a:dset", icon="settings"), ui.B("История", "a:duell:0", icon="history")])
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    return rows


@cb(r"^a:duels$", admin=True)
async def duels_home(call, state):
    d = duels.ensure_today()
    if d is None:
        return await ui.show(call, (f"{ui.head('sword', 'ТУРНИР 1V1')}\n{E('lock')} Ежедневные турниры отключены. "
                                    "Включите их — турнир на сегодня создастся автоматически."),
                             [[ui.B("Включить", "a:dtog", icon="ok", style="success"), ui.B("Настройки", "a:dset", icon="settings")],
                              [ui.B("История", "a:duell:0", icon="history"), ui.back_btn(ADM_HOME, "Админ-панель")]])
    await ui.show(call, duel_card(d), duel_rows(d))


@cb(r"^a:duel:(\d+)$", admin=True)
async def duel_view(call, state):
    d = duels.get_duel(_arg(call))
    if not d:
        return await ui.alert(call, "Турнир не найден.")
    await ui.show(call, duel_card(d), duel_rows(d))


@cb(r"^a:duell:(\d+)$", admin=True)
async def duel_history(call, state):
    page = _arg(call)
    total = duels.count_duels()
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = duels.list_duels(PER, page * PER)
    label = {"active": "идёт", "finished": "завершён", "cancelled": "отменён"}
    rows = [[ui.B(f"{x['day']} · {label.get(x['status'], x['status'])} · {duels.seats_taken(x['id'])}/{x['slots']}", f"a:duel:{x['id']}", icon="sword", style="primary")]
            for x in items]
    pg = ui.pager("a:duell", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("a:duels", "Турнир 1v1")])
    await ui.show(call, f"{ui.head('history', 'ИСТОРИЯ 1V1', f'Всего: {total}')}\n" + ("Выберите день:" if items else "Турниров пока не было."), rows)


@cb(r"^a:dreg:(\d+):(open|closed|auto)$", admin=True)
async def duel_reg(call, state):
    did = _arg(call)
    mode = call.data.split(":")[3]
    duels.set_override(did, None if mode == "auto" else mode)
    d = duels.get_duel(did)
    await ui.show(call, duel_card(d), duel_rows(d))


# ── участники ──

@cb(r"^a:dpl:(\d+)$", admin=True)
async def duel_players(call, state):
    d = duels.get_duel(_arg(call))
    if not d:
        return await ui.alert(call, "Турнир не найден.")
    items = duels.entries(d["id"])
    lines, rows = [], []
    for i, e in enumerate(items, 1):
        mark = f" {E('no')} <i>дисквалифицирован</i>" if e["status"] == "dq" else ""
        who = esc(e["full_name"] or "—") + (f" @{esc(e['username'])}" if e["username"] else "")
        lines.append(f"{i}. <b>{esc(e['nick'])}</b> · {esc(e['lane'])} · {who} · <code>{e['user_id']}</code>{mark}")
        if e["status"] == "paid" and d["status"] == "active":
            rows.append([ui.B(f"Дисквалифицировать {e['nick']}"[:56], f"a:ddq:{d['id']}:{e['user_id']}", icon="no", style="danger")])
        rows.append([ui.B(f"Профиль {e['nick']}"[:56], f"a:user:{e['user_id']}", icon="profile")])
    rows.append([ui.back_btn(f"a:duel:{d['id']}", "К турниру")])
    body = "\n".join(lines) if lines else "Пока никто не записался."
    sub = d["day"] + " · " + str(duels.seats_taken(d["id"])) + "/" + str(d["slots"])
    await ui.show(call, f"{ui.head('team', 'УЧАСТНИКИ 1V1', sub)}\n\n{body}", rows)


@cb(r"^a:ddq:(\d+):(\d+)$", admin=True)
async def duel_dq_start(call, state):
    did, uid = _arg(call), _arg(call, 3)
    e = duels.entry_of(did, uid)
    if not e or e["status"] != "paid":
        return await ui.alert(call, "Игрок уже не участвует или дисквалифицирован.")
    await state.set_state("adm:duel_dq")
    await state.update_data(did=did, uid=uid)
    await ui.show(call, (f"{ui.head('no', 'ДИСКВАЛИФИКАЦИЯ')}\nИгрок: <b>{esc(e['nick'])}</b> (<code>{uid}</code>)\n"
                         f"{E('warn')} Взнос <b>не возвращается</b>. Напишите причину для игрока (или «-»)."), [[cancel(f"a:dpl:{did}")]])


@msg("adm:duel_dq", admin=True)
async def duel_dq_apply(message, state):
    data = await state.get_data()
    did, uid = data.get("did"), data.get("uid")
    reason = (message.text or "").strip()
    reason = "" if reason == "-" else reason[:300]
    d, e = duels.disqualify(did, uid, message.from_user.id, reason)
    await state.clear()
    services.log_event(uid, "duel", f"Дисквалификация · турнир 1v1 {d['day']}", reason or "Причина не указана.")
    await ui.notify(uid, (f"{ui.head('no', 'ДИСКВАЛИФИКАЦИЯ')}\nВы дисквалифицированы с турнира 1v1 · {d['day']}.\n"
                          f"{E('warn')} Причина: {esc(reason or 'не указана')}\n\n{E('info')} Взнос не возвращается. Если это ошибка — напишите в поддержку."),
                    [[ui.B("Поддержка", "s:home", icon="support", style="primary")]])
    await ui.show(message, f"{ui.head('ok', 'ДИСКВАЛИФИЦИРОВАН')}\nИгрок <b>{esc(e['nick'])}</b> снят с турнира, ему отправлено уведомление.",
                  [[ui.B("К участникам", f"a:dpl:{did}", icon="team", style="primary")]])


# ── победитель ──

@cb(r"^a:dw:(\d+)$", admin=True)
async def duel_winner_pick(call, state):
    d = duels.get_duel(_arg(call))
    if not d or d["status"] != "active":
        return await ui.alert(call, "Результат уже внесён или турнир отменён.")
    if duels.phase(d) == "open":
        return await ui.alert(call, "Регистрация ещё идёт. Закройте её кнопкой «Закрыть регистрацию», затем вносите победителя.")
    players = duels.active_entries(d["id"])
    if not players:
        return await ui.alert(call, "На турнире нет участников — его можно только отменить.")
    rows = [[ui.B(f"{e['nick']} · {e['lane']}"[:56], f"a:dwin:{d['id']}:{e['user_id']}", icon="trophy", style="success")] for e in players]
    rows.append([ui.back_btn(f"a:duel:{d['id']}", "К турниру")])
    await ui.show(call, (f"{ui.head('trophy', 'ПОБЕДИТЕЛЬ ДНЯ', d['day'])}\nВыберите победителя — ему будет начислено <b>{money(d['prize'])}</b>, "
                         "у всех участников +1 турнир в статистике."), rows)


@cb(r"^a:dwin:(\d+):(\d+)$", admin=True)
async def duel_winner_ask(call, state):
    did, uid = _arg(call), _arg(call, 3)
    d = duels.get_duel(did)
    e = duels.entry_of(did, uid)
    if not d or not e or e["status"] != "paid":
        return await ui.alert(call, "Игрок не найден среди участников.")
    await ui.show(call, (f"{ui.head('warn', 'ПОДТВЕРДИТЕ ПОБЕДИТЕЛЯ')}\nПобедитель: <b>{esc(e['nick'])}</b> (<code>{uid}</code>)\n"
                         f"{E('money')} Приз <b>{money(d['prize'])}</b> зачислится на баланс сразу. Изменить результат потом нельзя."),
                  [[ui.B("Да, подтвердить", f"a:dwinok:{did}:{uid}", icon="ok", style="success")], [ui.back_btn(f"a:dw:{did}", "Отмена")]])


@cb(r"^a:dwinok:(\d+):(\d+)$", admin=True)
async def duel_winner_do(call, state):
    did, uid = _arg(call), _arg(call, 3)
    res = duels.set_winner(did, uid, call.from_user.id)
    d = res["duel"]
    services.log_event(uid, "duel", f"Победа · турнир 1v1 {d['day']}", f"Приз {money(d['prize'])} зачислен на баланс.")
    u = services.get_user(uid)
    await ui.notify(uid, (f"{ui.head('trophy', 'ВЫ ПОБЕДИЛИ!')}\nТурнир 1v1 · {d['day']}\n{E('money')} Приз <b>{money(d['prize'])}</b> зачислен на баланс.\n"
                          f"{E('card')} Баланс: <b>{money(u['balance'])}</b>"),
                    [[ui.B("Баланс", "b:home", icon="card", style="primary")]])
    others = [p for p in res["players"] if p != uid]
    for p in others:
        services.log_event(p, "duel", f"Итог · турнир 1v1 {d['day']}", "Участие засчитано.")
        await ui.notify(p, (f"{ui.head('medal', 'ИТОГИ ТУРНИРА 1V1')}\nТурнир {d['day']} завершён. Победитель определён, ваше участие засчитано в статистику.\n"
                            f"{E('info')} Ждём вас завтра — запись с {d['open_time']} МСК."),
                    [[ui.B("К турниру", "d:home", icon="sword", style="primary")]])
    d2 = duels.get_duel(did)
    await ui.show(call, f"{ui.head('ok', 'РЕЗУЛЬТАТ ВНЕСЁН')}\n{duel_card(d2)}\n\n{E('bell')} Уведомлено игроков: {len(res['players'])}.", duel_rows(d2))


# ── отмена ──

@cb(r"^a:dcx:(\d+)$", admin=True)
async def duel_cancel_ask(call, state):
    d = duels.get_duel(_arg(call))
    if not d or d["status"] != "active":
        return await ui.alert(call, "Турнир уже завершён или отменён.")
    n = duels.seats_taken(d["id"])
    await ui.show(call, (f"{ui.head('warn', 'ОТМЕНИТЬ ТУРНИР?')}\nТурнир {d['day']}: участников <b>{n}</b>.\n"
                         f"{E('money')} Всем будет возвращено по <b>{money(d['fee'])}</b>, игроки получат уведомление. Действие необратимо."),
                  [[ui.B("Да, отменить и вернуть взносы", f"a:dcxok:{d['id']}", icon="trash", style="danger")], [ui.back_btn(f"a:duel:{d['id']}", "Нет")]])


@cb(r"^a:dcxok:(\d+)$", admin=True)
async def duel_cancel_do(call, state):
    did = _arg(call)
    refunds = duels.cancel_duel(did, call.from_user.id)
    d = duels.get_duel(did)
    for uid, fee in refunds:
        services.log_event(uid, "duel", f"Турнир 1v1 {d['day']} отменён", f"Взнос {money(fee)} возвращён.")
        await ui.notify(uid, (f"{ui.head('info', 'ТУРНИР ОТМЕНЁН')}\nТурнир 1v1 · {d['day']} не состоится.\n"
                              f"{E('money')} Взнос <b>{money(fee)}</b> возвращён на баланс."),
                        [[ui.B("Баланс", "b:home", icon="card", style="primary")]])
    await ui.show(call, f"{ui.head('ok', 'ТУРНИР ОТМЕНЁН')}\nВзносы возвращены: {len(refunds)} игроков.",
                  [[ui.B("Турнир 1v1", "a:duels", icon="sword", style="primary")]])


# ── настройки ──

_SET_LABEL = {"fee": "Взнос", "prize": "Приз победителю", "slots": "Количество мест", "open": "Открытие записи (МСК)", "close": "Закрытие записи (МСК)"}


@cb(r"^a:dset$", admin=True)
async def duel_settings(call, state):
    st = duels.settings()
    rows = [[ui.B(f"{_SET_LABEL[k]}: {v}", f"a:dsk:{k}", icon="edit", style="primary")]
            for k, v in (("fee", f"{st['fee']:g} ₽"), ("prize", f"{st['prize']:g} ₽"), ("slots", st["slots"]), ("open", st["open"]), ("close", st["close"]))]
    rows.append([ui.B("Отключить турниры" if st["enabled"] else "Включить турниры", "a:dtog", icon="lock" if st["enabled"] else "ok",
                      style="danger" if st["enabled"] else "success")])
    rows.append([ui.back_btn("a:duels", "Турнир 1v1")])
    await ui.show(call, (f"{ui.head('settings', 'НАСТРОЙКИ 1V1')}\n{E('money')} Взнос: <b>{st['fee']:g} ₽</b> · приз: <b>{st['prize']:g} ₽</b>\n"
                         f"{E('team')} Мест: <b>{st['slots']}</b> · запись: <b>{st['open']}–{st['close']} МСК</b>\n"
                         f"{E('pin')} Ежедневные турниры: <b>{'включены' if st['enabled'] else 'отключены'}</b>\n\n"
                         f"{E('info')} Новые значения применяются к турниру на сегодня, пока на него никто не записался, и ко всем следующим дням. "
                         "У турниров с участниками условия не меняются."), rows)


@cb(r"^a:dsk:(fee|prize|slots|open|close)$", admin=True)
async def duel_setting_start(call, state):
    key = call.data.split(":")[2]
    await state.set_state("adm:duel_set")
    await state.update_data(key=key)
    hints = {"fee": "сумму в рублях, например <code>99</code>", "prize": "сумму приза в рублях, например <code>800</code>",
             "slots": "количество мест (2–64), например <code>8</code>", "open": "время ЧЧ:ММ по Москве, например <code>17:00</code>",
             "close": "время ЧЧ:ММ по Москве, например <code>19:00</code>"}
    await ui.show(call, f"{ui.head('edit', _SET_LABEL[key].upper())}\n{E('note')} Отправьте {hints[key]}.", [[cancel("a:dset")]])


@msg("adm:duel_set", admin=True)
async def duel_setting_apply(message, state):
    key = (await state.get_data()).get("key")
    duels.update_setting(key, message.text or "")
    await state.clear()
    duels.ensure_today()
    await ui.show(message, f"{ui.head('ok', 'СОХРАНЕНО')}\n{_SET_LABEL[key]} обновлён.", [[ui.B("Настройки", "a:dset", icon="settings", style="primary")]])


@cb(r"^a:dtog$", admin=True)
async def duel_toggle(call, state):
    on = duels.toggle_enabled()
    await ui.toast(call, "Ежедневные турниры включены" if on else "Ежедневные турниры отключены")
    await duel_settings(call, state)


# ═════════════════════════ объявления о наборе ═════════════════════════

@cb(r"^a:lfg:(\d+)$", admin=True)
async def lfg_list(call, state):
    page = _arg(call)
    total = lfg.count_posts()
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = lfg.list_posts(None, PER, page * PER)
    rows = [[ui.B(f"#{p['id']} · {p['team_name'] or '—'} · {'открыто' if p['status'] == 'published' else 'закрыто'}"[:56], f"a:lfgv:{p['id']}", icon="megaphone", style="primary")]
            for p in items]
    pg = ui.pager("a:lfg", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    await ui.show(call, f"{ui.head('megaphone', 'ОБЪЯВЛЕНИЯ О НАБОРЕ', f'Всего: {total}')}\n" + ("Выберите объявление:" if items else "Объявлений пока нет."), rows)


@cb(r"^a:lfgv:(\d+)$", admin=True)
async def lfg_view_admin(call, state):
    p = lfg.get_post(_arg(call))
    if not p:
        return await ui.alert(call, "Объявление не найдено.")
    team = services.get_team(p["team_id"])
    author = services.get_user(p["author_id"])
    rows = []
    if p["status"] == "published":
        rows.append([ui.B("Закрыть набор", f"a:lfgx:{p['id']}", icon="lock", style="danger")])
    rows.append([ui.B("Профиль автора", f"a:user:{p['author_id']}", icon="profile")])
    rows.append([ui.back_btn("a:lfg:0", "К объявлениям")])
    req = f"\n{E('note')} Требования: {esc(p['requirements'])}" if p["requirements"] else ""
    title = "ОБЪЯВЛЕНИЕ #" + str(p["id"])
    await ui.show(call, (f"{ui.head('megaphone', title)}\n{E('fire')} <b>{esc(p['title'])}</b>\n"
                         f"{E('team')} Команда: <b>{esc(team['name']) if team else '—'}</b>\n{E('sword')} Позиции: {esc(p['positions'])}{req}\n"
                         f"{E('crown')} Автор: {user_label(author)}\n{E('clock')} Создано: {dt(p['created_at'])}\n"
                         f"{E('pin')} Статус: <b>{'опубликовано' if p['status'] == 'published' else 'закрыто'}</b>"), rows)


@cb(r"^a:lfgx:(\d+)$", admin=True)
async def lfg_close_admin(call, state):
    from .lfg import close_in_chat
    pid = _arg(call)
    p = lfg.close_post(pid, None)
    await close_in_chat(p)
    services.log_event(p["author_id"], "lfg", f"Объявление #{pid} закрыто", "Набор закрыт администратором.")
    await ui.notify(p["author_id"], f"{ui.head('info', 'ОБЪЯВЛЕНИЕ ЗАКРЫТО')}\nАдминистратор закрыл ваше объявление <b>#{pid}</b>.",
                    [[ui.B("Моя команда", "tm:mine", icon="team", style="primary")]])
    await ui.show(call, f"{ui.head('ok', 'НАБОР ЗАКРЫТ')}\nОбъявление <b>#{pid}</b> закрыто, автор уведомлён.", [[ui.back_btn("a:lfg:0", "К объявлениям")]])


# ═════════════════════════ отзывы ═════════════════════════

_RV_LABEL = {"sent": "опубликован", "pending": "отправляется", "failed": "не доставлен", "hidden": "скрыт"}


@cb(r"^a:rev:(\d+)$", admin=True)
async def rev_list(call, state):
    page = _arg(call)
    total = reviews.count_reviews()
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = reviews.list_reviews(None, PER, page * PER)
    rows = [[ui.B(f"#{r['id']} · {_RV_LABEL.get(r['status'], r['status'])} · {(r['text'] or '')[:24]}"[:56], f"a:revv:{r['id']}", icon="star", style="primary")] for r in items]
    pg = ui.pager("a:rev", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    await ui.show(call, f"{ui.head('star', 'ОТЗЫВЫ', f'Всего: {total}')}\n" + ("Выберите отзыв:" if items else "Отзывов пока нет."), rows)


@cb(r"^a:revv:(\d+)$", admin=True)
async def rev_view(call, state):
    r = reviews.get_review(_arg(call))
    if not r:
        return await ui.alert(call, "Отзыв не найден.")
    rows = []
    if r["status"] in ("failed", "pending"):
        rows.append([ui.B("Отправить в чат ещё раз", f"a:revr:{r['id']}", icon="refresh", style="success")])
    if r["status"] == "sent":
        rows.append([ui.B("Скрыть (удалить из чата)", f"a:revh:{r['id']}", icon="trash", style="danger")])
    rows.append([ui.B("Профиль автора", f"a:user:{r['user_id']}", icon="profile")])
    rows.append([ui.back_btn("a:rev:0", "К отзывам")])
    err = f"\n{E('warn')} Ошибка: <code>{esc(r['error'])}</code>" if r["error"] else ""
    title = "ОТЗЫВ #" + str(r["id"])
    await ui.show(call, (f"{ui.head('star', title)}\n{E('profile')} Автор: {user_label(services.get_user(r['user_id']))}"
                         f" · {'анонимно' if r['anonymous'] else 'публично'}\n{E('pin')} Статус: <b>{_RV_LABEL.get(r['status'], r['status'])}</b>{err}\n\n{esc(r['text'])}"), rows)


@cb(r"^a:revr:(\d+)$", admin=True)
async def rev_retry(call, state):
    from .reviews import publish
    rid = _arg(call)
    ok = await publish(rid)
    await ui.toast(call, "Отзыв отправлен в чат" if ok else "Не удалось отправить — проверьте, что бот есть в чате отзывов")
    await rev_view(call, state)


@cb(r"^a:revh:(\d+)$", admin=True)
async def rev_hide(call, state):
    rid = _arg(call)
    r = reviews.get_review(rid)
    if not r or r["status"] != "sent":
        return await ui.alert(call, "Отзыв не опубликован.")
    if r["chat_message_id"]:
        try:
            await app.bot.delete_message(chat_id=config.REVIEWS_CHAT, message_id=r["chat_message_id"])
        except Exception as exc:  # noqa: BLE001
            log.info("Не удалось удалить отзыв %s из чата: %s", rid, exc)
    reviews.mark_hidden(rid)
    await rev_view(call, state)
