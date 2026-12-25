"""Дуэль на деньги: лобби вызовов для игроков и карточка матча для админа-судьи (см. ``perc.wagers``)."""
from __future__ import annotations

from .. import owner, services, ui, wagers as wg
from ..emoji import E
from ..routing import cb, msg
from ..util import esc, money, user_label
from .admin import ADM_HOME, cancel, notify_admins, sync_admin_cards

FEE_NOTE = lambda: f"комиссия {wg.fmt(wg.fee_pct())}%"  # noqa: E731


def _who(uid: int | None, nick: str | None = None) -> str:
    u = services.get_user(uid) if uid else None
    label = user_label(u) if u else str(uid)
    return f"<b>{esc(nick)}</b> ({label})" if nick else label


def _nick_of(w, uid: int) -> str:
    return w["creator_nick"] if uid == w["creator_id"] else w["opp_nick"]


def _other(w, uid: int) -> int:
    return w["opp_id"] if uid == w["creator_id"] else w["creator_id"]


STATUS = {"open": "ждёт соперника", "matched": "ждёт судью", "ready": "судья назначен", "done": "завершена", "cancelled": "отменена"}


def _terms(stake: float, fee: float | None = None) -> str:
    fee = wg.fee_pct() if fee is None else fee
    return (f"{E('money')} Ставка каждого: <b>{money(stake)}</b> · победитель получает <b>{money(wg.prize(stake, fee))}</b> "
            f"({wg.fmt(fee)}% — комиссия)")


# ═════════════════════════ игрок ═════════════════════════

@cb(r"^wg:home$")
async def home(call, state):
    await state.clear()
    uid = call.from_user.id
    if not wg.is_enabled():
        return await ui.show(call, f"{ui.head('sword', 'ДУЭЛЬ НА ДЕНЬГИ')}\n{E('lock')} Дуэли на деньги сейчас на паузе.", [[ui.home_btn("Меню")]])
    lo, hi = wg.limits()
    mine = wg.active_of(uid)
    rows = []
    if mine:
        rows.append([ui.B(f"Мой матч #{mine['id']} · {STATUS[mine['status']]}", f"wg:v:{mine['id']}", icon="sword", style="success")])
    else:
        rows.append([ui.B("Создать вызов", "wg:new", icon="fire", style="success")])
        for w in wg.open_list(uid, 8):
            rows.append([ui.B(f"{w['creator_nick']} · {wg.fmt(w['stake'])} ₽", f"wg:j:{w['id']}", icon="sword", style="primary")])
    rows.append([ui.B("Баланс", "b:home", icon="card"), ui.home_btn("Меню")])
    past = wg.history(uid, 3)
    hist = ""
    if past:
        lines = []
        for w in past:
            res = ("отменена, ставка возвращена" if w["status"] == "cancelled" else
                   f"победа +{wg.fmt(w['payout'])} ₽" if w["winner_id"] == uid else f"поражение −{wg.fmt(w['stake'])} ₽")
            lines.append(f"• #{w['id']} · {res}")
        hist = f"\n\n{E('history')} <b>Ваши последние матчи</b>\n" + "\n".join(lines)
    await ui.show(call, (
        f"{ui.head('sword', 'ДУЭЛЬ НА ДЕНЬГИ', 'Матч 1×1 в Mobile Legends')}\n"
        f"{E('card')} На балансе: <b>{money(services.get_user(uid)['balance'])}</b>\n\n"
        f"{E('info')} <b>Как это работает</b>\n"
        f"1. Один игрок создаёт вызов со ставкой от {wg.fmt(lo)} до {wg.fmt(hi)} ₽, другой принимает его. Обе ставки удерживаются с баланса.\n"
        "2. Матч ведёт админ PERC как судья: он пришлёт комнату, проследит за игрой и сам внесёт результат.\n"
        f"3. Победитель получает банк за вычетом комиссии ({wg.fmt(wg.fee_pct())}%).\n"
        f"4. Если соперника нет {wg.OPEN_TTL // 60} минут или судья не пришёл за {wg.JUDGE_TTL // 60} минут — ставки возвращаются полностью." + hist), rows)


async def _ask_nick(event, state, **data) -> None:
    await state.set_state("wg:nick")
    await state.update_data(**data)
    await ui.show(event, (f"{ui.head('game', 'ИГРОВОЙ НИК')}\n{E('note')} Отправьте ваш <b>ник в Mobile Legends</b> (2–24 символа) — "
                          "по нему судья найдёт вас в игре."), [[ui.cancel_btn("wg:home")]])


async def _nick(uid: int, state) -> str | None:
    d = await state.get_data()
    if d.get("nick"):
        return d["nick"]
    prof = services.get_profile(uid)
    return prof["game_nick"] if prof and prof["game_nick"] else None


@cb(r"^wg:new$")
async def new_pick(call, state):
    lo, hi = wg.limits()
    row = [ui.B(f"{wg.fmt(x)} ₽", f"wg:n:{wg.fmt(x)}", style="primary") for x in wg.presets()]
    rows = [row[i:i + 3] for i in range(0, len(row), 3)] + [[ui.B("Своя сумма", "wg:cb", icon="edit")], [ui.back_btn("wg:home", "Дуэли")]]
    await ui.show(call, f"{ui.head('sword', 'СТАВКА')}\n{E('money')} Выберите ставку: от {wg.fmt(lo)} до {wg.fmt(hi)} ₽.\n"
                        f"{E('card')} На балансе: <b>{money(services.get_user(call.from_user.id)['balance'])}</b>", rows)


@cb(r"^wg:cb$")
async def custom_stake(call, state):
    await state.set_state("wg:stake")
    await ui.show(call, f"{ui.head('sword', 'СВОЯ СТАВКА')}\n{E('note')} Пришлите сумму ставки в рублях.", [[ui.cancel_btn("wg:new")]])


@msg("wg:stake")
async def custom_stake_apply(message, state):
    try:
        v = wg.parse_stake(message.text)
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}", [[ui.cancel_btn("wg:new")]])
    await state.clear()
    await _confirm_new(message, state, v)


async def _confirm_new(event, state, stake: float) -> None:
    uid = event.from_user.id
    nick = await _nick(uid, state)
    if not nick:
        return await _ask_nick(event, state, act="new", amount=stake)
    await ui.show(event, (f"{ui.head('sword', 'СОЗДАТЬ ВЫЗОВ')}\n{E('game')} Ник в игре: <b>{esc(nick)}</b>\n{_terms(stake)}\n\n"
                          f"{E('info')} Ставка спишется сейчас и вернётся, если вызов отменят или никто не примет его за {wg.OPEN_TTL // 60} минут."),
                  [[ui.B("Создать вызов", f"wg:c:{wg.fmt(stake)}", icon="ok", style="success")],
                   [ui.B("Изменить ник", "wg:nk", icon="edit"), ui.cancel_btn("wg:home")]])


@cb(r"^wg:n:([\d.]+)$", keep=True)  # ник из FSM нужен на следующем шаге
async def new_amount(call, state):
    await _confirm_new(call, state, wg.parse_stake(call.data.split(":")[2]))


@cb(r"^wg:nk$", keep=True)  # ник из FSM нужен на следующем шаге
async def change_nick(call, state):
    await state.update_data(nick=None)
    await _ask_nick(call, state, act="home")


@msg("wg:nick")
async def nick_apply(message, state):
    try:
        nick = wg._check_nick(message.text)
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}", [[ui.cancel_btn("wg:home")]])
    d = await state.get_data()
    await state.clear()
    await state.update_data(nick=nick)
    if d.get("act") == "new":
        return await _confirm_new(message, state, float(d["amount"]))
    if d.get("act") == "join":
        return await _confirm_join(message, state, int(d["wid"]))
    await ui.show(message, f"{ui.head('ok', 'НИК СОХРАНЁН')}\n{E('game')} {esc(nick)}", [[ui.B("К дуэлям", "wg:home", icon="sword", style="primary")]])


@cb(r"^wg:c:([\d.]+)$", keep=True)  # ник из FSM нужен на следующем шаге
async def create_wager(call, state):
    uid = call.from_user.id
    nick = await _nick(uid, state)
    if not nick:
        return await _ask_nick(call, state, act="new", amount=float(call.data.split(":")[2]))
    wid = wg.create(uid, float(call.data.split(":")[2]), nick)
    await state.clear()
    w = wg.get(wid)
    await ui.show(call, (f"{ui.head('ok', 'ВЫЗОВ СОЗДАН', f'#{wid}')}\n{_terms(w['stake'], w['fee_pct'])}\n\n"
                         f"{E('clock')} Ждём соперника до {wg.OPEN_TTL // 60} минут. Когда он найдётся, бот сообщит, а судья-админ пришлёт комнату."),
                  [[ui.B("Мой матч", f"wg:v:{wid}", icon="sword", style="primary")], [ui.back_btn("wg:home", "Дуэли")]])


async def _confirm_join(event, state, wid: int) -> None:
    uid = event.from_user.id
    w = wg.get(wid)
    if not w or w["status"] != "open":
        raise services.ServiceError("Этот вызов уже недоступен.")
    nick = await _nick(uid, state)
    if not nick:
        return await _ask_nick(event, state, act="join", wid=wid)
    await ui.show(event, (f"{ui.head('sword', 'ПРИНЯТЬ ВЫЗОВ', f'#{wid}')}\n{E('team')} Соперник: <b>{esc(w['creator_nick'])}</b>\n"
                          f"{E('game')} Ваш ник: <b>{esc(nick)}</b>\n{_terms(w['stake'], w['fee_pct'])}\n\n"
                          f"{E('info')} Ставка спишется сразу. Матч ведёт судья-админ; если он не придёт за {wg.JUDGE_TTL // 60} минут, ставки вернутся."),
                  [[ui.B(f"Принять · {wg.fmt(w['stake'])} ₽", f"wg:y:{wid}", icon="ok", style="success")],
                   [ui.B("Изменить ник", "wg:nk", icon="edit"), ui.cancel_btn("wg:home")]])


@cb(r"^wg:j:(\d+)$", keep=True)  # ник из FSM нужен на следующем шаге
async def join_view(call, state):
    await _confirm_join(call, state, int(call.data.split(":")[2]))


def _admin_card(w) -> str:
    st = STATUS[w["status"]]
    ready = ""
    if w["status"] == "ready":
        ready = (f"\n{E('ok') if w['creator_ready'] else E('clock')} {esc(w['creator_nick'])}: {'готов' if w['creator_ready'] else 'не отметился'}"
                 f"\n{E('ok') if w['opp_ready'] else E('clock')} {esc(w['opp_nick'])}: {'готов' if w['opp_ready'] else 'не отметился'}")
    judge = f"\n{E('admin')} Судья: {_who(w['judge_id'])}" if w["judge_id"] else ""
    return (f"{ui.head('sword', 'ДУЭЛЬ НА ДЕНЬГИ #' + str(w['id']), st)}\n"
            f"{E('team')} {_who(w['creator_id'], w['creator_nick'])}\n{E('team')} {_who(w['opp_id'], w['opp_nick'])}\n"
            f"{_terms(w['stake'], w['fee_pct'])}{judge}{ready}")


@cb(r"^wg:y:(\d+)$", keep=True)  # ник из FSM нужен на следующем шаге
async def join_apply(call, state):
    uid = call.from_user.id
    nick = await _nick(uid, state)
    if not nick:
        return await _ask_nick(call, state, act="join", wid=int(call.data.split(":")[2]))
    w = wg.join(int(call.data.split(":")[2]), uid, nick)
    await state.clear()
    await ui.show(call, (f"{ui.head('ok', 'ВЫЗОВ ПРИНЯТ', '#' + str(w['id']))}\n{E('team')} Соперник: <b>{esc(w['creator_nick'])}</b>\n"
                         f"{_terms(w['stake'], w['fee_pct'])}\n\n{E('clock')} Зовём судью-админа. Как только он возьмёт матч, бот пришлёт сюда сообщение."),
                  [[ui.B("Мой матч", f"wg:v:{w['id']}", icon="sword", style="primary")]])
    await ui.notify(w["creator_id"], (f"{ui.head('sword', 'СОПЕРНИК НАЙДЕН', '#' + str(w['id']))}\n{E('team')} Против вас: <b>{esc(w['opp_nick'])}</b>\n"
                                      f"{E('clock')} Ждём судью-админа. Оставайтесь на связи."),
                    [[ui.B("Мой матч", f"wg:v:{w['id']}", icon="sword", style="primary")]])
    await notify_admins("wager", w["id"], f"{_admin_card(w)}\n\n{E('warn')} Нужен судья: возьмите матч в течение {wg.JUDGE_TTL // 60} минут, иначе ставки вернутся.",
                        [[ui.B("Взять матч", f"a:wgt:{w['id']}", icon="ok", style="success"), ui.B("Отменить", f"a:wgc:{w['id']}", icon="no", style="danger")]])


@cb(r"^wg:v:(\d+)$")
async def view(call, state):
    uid = call.from_user.id
    w = wg.get(int(call.data.split(":")[2]))
    if not w or uid not in (w["creator_id"], w["opp_id"]):
        raise services.ServiceError("Матч не найден.")
    me_ready = w["creator_ready"] if uid == w["creator_id"] else w["opp_ready"]
    opp = _other(w, uid)
    lines = [f"{ui.head('sword', 'МАТЧ #' + str(w['id']), STATUS[w['status']])}", _terms(w["stake"], w["fee_pct"])]
    if opp:
        lines.append(f"{E('team')} Соперник: <b>{esc(_nick_of(w, opp))}</b>")
    if w["judge_id"]:
        lines.append(f"{E('admin')} Судья: {_who(w['judge_id'])}")
    rows = []
    if w["status"] == "open":
        lines.append(f"{E('clock')} Ждём соперника.")
        rows.append([ui.B("Отменить вызов", f"wg:x:{w['id']}", icon="trash", style="danger")])
    elif w["status"] == "matched":
        lines.append(f"{E('clock')} Ждём, пока судья-админ возьмёт матч.")
    elif w["status"] == "ready":
        lines.append(f"{E('info')} Дождитесь от судьи комнаты, зайдите в Mobile Legends и нажмите «Я готов». Результат вносит судья.")
        if not me_ready:
            rows.append([ui.B("Я готов", f"wg:r:{w['id']}", icon="ok", style="success")])
        else:
            lines.append(f"{E('ok')} Вы отметили, что готовы.")
    elif w["status"] == "done":
        lines.append(f"{E('trophy')} " + (f"Вы победили: +{money(w['payout'])}" if w["winner_id"] == uid else "Победил соперник."))
    else:
        lines.append(f"{E('no')} Матч отменён, ставка возвращена." + (f" Причина: {esc(w['note'])}" if w["note"] else ""))
    rows.append([ui.B("Обновить", f"wg:v:{w['id']}", icon="refresh"), ui.back_btn("wg:home", "Дуэли")])
    await ui.show(call, "\n".join(lines), rows)


@cb(r"^wg:x:(\d+)$")
async def cancel_own(call, state):
    wg.cancel_open(int(call.data.split(":")[2]), call.from_user.id)
    await ui.show(call, f"{ui.head('ok', 'ВЫЗОВ ОТМЕНЁН')}\n{E('card')} Ставка вернулась на баланс.", [[ui.B("К дуэлям", "wg:home", icon="sword", style="primary")]])


@cb(r"^wg:r:(\d+)$")
async def ready(call, state):
    w = wg.set_ready(int(call.data.split(":")[2]), call.from_user.id)
    await ui.alert(call, "Отмечено — судья видит, что вы готовы.")
    if w["judge_id"]:
        await ui.notify(w["judge_id"], f"{E('ok')} Матч #{w['id']}: {esc(_nick_of(w, call.from_user.id))} готов "
                                       f"({int(w['creator_ready']) + int(w['opp_ready'])}/2).",
                        [[ui.B("Открыть матч", f"a:wgm:{w['id']}", icon="sword", style="primary")]])


# ═════════════════════════ админ-судья ═════════════════════════

def _control_rows(w) -> list:
    wid = w["id"]
    if w["status"] == "matched":
        return [[ui.B("Взять матч", f"a:wgt:{wid}", icon="ok", style="success")], [ui.B("Отменить, вернуть ставки", f"a:wgc:{wid}", icon="no", style="danger")]]
    if w["status"] == "ready":
        return [[ui.B("Написать игрокам", f"a:wgs:{wid}", icon="edit", style="primary"), ui.B("Обновить", f"a:wgm:{wid}", icon="refresh")],
                [ui.B(f"Победил {w['creator_nick']}", f"a:wgw:{wid}:{w['creator_id']}", icon="trophy", style="success")],
                [ui.B(f"Победил {w['opp_nick']}", f"a:wgw:{wid}:{w['opp_id']}", icon="trophy", style="success")],
                [ui.B("Отменить, вернуть ставки", f"a:wgc:{wid}", icon="no", style="danger")]]
    return []


@cb(r"^a:wg$", admin=True)
async def adm_hub(call, state):
    await state.clear()
    st = wg.stats()
    lo, hi = wg.limits()
    live = wg.admin_list(12)
    rows = [[ui.B(f"#{w['id']} · {w['creator_nick']} vs {w['opp_nick']} · {wg.fmt(w['stake'])} ₽ · {STATUS[w['status']]}", f"a:wgm:{w['id']}", icon="sword", style="primary")]
            for w in live]
    rows += [[ui.B("Комиссия", "a:wgf", icon="chart", style="primary"), ui.B("Лимиты ставок", "a:wgl", icon="card", style="primary")],
             [ui.B(f"Дуэли на деньги: {'вкл' if wg.is_enabled() else 'выкл'}", "a:wgo", icon="sword")],
             [ui.back_btn(ADM_HOME, "Админ-панель")]]
    await ui.show(call, (f"{ui.head('sword', 'ДУЭЛИ НА ДЕНЬГИ · АДМИНКА')}\n"
                         f"{E('sword')} Статус: <b>{'включены' if wg.is_enabled() else 'выключены'}</b> · в работе: <b>{st['active']}</b>\n"
                         f"{E('card')} Ставки: от {wg.fmt(lo)} до {wg.fmt(hi)} ₽ · {FEE_NOTE()}\n"
                         f"{E('chart')} Сыграно: <b>{st['done']}</b> · оборот {money(st['turnover'])} · комиссия {money(st['fees'])}\n\n"
                         f"{E('info')} Матчи, которым нужен судья или которые идут сейчас, — в списке ниже."), rows)


@cb(r"^a:wgo$", admin=True)
async def adm_toggle(call, state):
    wg.toggle_enabled()
    await adm_hub(call, state)


def _setting_editor(code: str, st: str, title: str, prompt: str, apply, done) -> None:
    @cb(rf"^{code}$", admin=True)
    async def ask(call, state):
        await state.set_state(st)
        await ui.show(call, f"{ui.head('edit', title)}\n{E('note')} {prompt() if callable(prompt) else prompt}", [[cancel("a:wg")]])

    @msg(st, admin=True)
    async def save(message, state):
        try:
            v = apply(message.text or "")
        except services.ServiceError as exc:
            return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} {esc(str(exc))}", [[cancel("a:wg")]])
        await state.clear()
        await ui.show(message, f"{ui.head('ok', 'СОХРАНЕНО')}\n{done(v)}", [[ui.B("Дуэли на деньги", "a:wg", icon="sword", style="primary")]])


_setting_editor("a:wgf", "adm:wg_fee", "КОМИССИЯ",
                lambda: f"Сейчас: <b>{wg.fmt(wg.fee_pct())}%</b>. Пришлите процент от 0 до {wg.fmt(wg.MAX_FEE)}, например <code>10</code>. Действует на новые вызовы.",
                wg.set_fee, lambda v: f"Комиссия: <b>{wg.fmt(v)}%</b> — победитель со ставки 100 ₽ получит {wg.fmt(wg.prize(100, v))} ₽.")
_setting_editor("a:wgl", "adm:wg_lim", "ЛИМИТЫ СТАВОК", "Пришлите <code>мин | макс</code> в рублях, например <code>50 | 5000</code>.",
                wg.set_limits, lambda v: f"Ставки: от <b>{wg.fmt(v[0])}</b> до <b>{wg.fmt(v[1])}</b> ₽.")


@cb(r"^a:wgm:(\d+)$", admin=True)
async def adm_match(call, state):
    w = wg.get(int(call.data.split(":")[2]))
    if not w:
        raise services.ServiceError("Матч не найден.")
    await ui.show(call, _admin_card(w), _control_rows(w) + [[ui.back_btn("a:wg", "Дуэли")]])


@cb(r"^a:wgt:(\d+)$", admin=True)
async def adm_take(call, state):
    w = wg.take(int(call.data.split(":")[2]), call.from_user.id)
    admin = services.get_user(call.from_user.id)
    await ui.show(call, f"{_admin_card(w)}\n\n{E('info')} Вы судья. Напишите игрокам комнату кнопкой ниже, дождитесь «готов» и внесите результат.",
                  _control_rows(w) + [[ui.back_btn("a:wg", "Дуэли")]])
    await sync_admin_cards("wager", w["id"], f"{E('ok')} Дуэль #{w['id']}: матч взял {user_label(admin) if admin else call.from_user.id}.",
                           skip=(call.message.chat.id, call.message.message_id) if call.message else None)
    for uid in (w["creator_id"], w["opp_id"]):
        await ui.notify(uid, (f"{ui.head('sword', 'СУДЬЯ НАЗНАЧЕН', '#' + str(w['id']))}\n{E('admin')} Матч ведёт админ PERC. Он пришлёт комнату в этот чат — "
                              f"зайдите в Mobile Legends и нажмите «Я готов».\n{_terms(w['stake'], w['fee_pct'])}"),
                        [[ui.B("Мой матч", f"wg:v:{w['id']}", icon="sword", style="primary")]])


@cb(r"^a:wgs:(\d+)$", admin=True)
async def adm_say(call, state):
    wid = int(call.data.split(":")[2])
    w = wg.get(wid)
    if not w or w["status"] != "ready":
        raise services.ServiceError("Писать игрокам можно, пока матч идёт под вашим судейством.")
    await state.set_state("adm:wg_say")
    await state.update_data(wid=wid)
    await ui.show(call, f"{ui.head('edit', 'СООБЩЕНИЕ ИГРОКАМ', f'#{wid}')}\n{E('note')} Пришлите текст — например, номер комнаты и пароль. Его получат оба игрока.",
                  [[cancel(f"a:wgm:{wid}")]])


@msg("adm:wg_say", admin=True)
async def adm_say_apply(message, state):
    wid = (await state.get_data()).get("wid")
    w = wg.get(wid) if wid else None
    text = (message.text or "").strip()
    if not w or w["status"] != "ready" or not text:
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} Нужен текст, а матч должен идти.", [[cancel("a:wg")]])
    if w["judge_id"] != message.from_user.id and not owner.is_owner(message.from_user.id):
        return await ui.show(message, f"{ui.head('warn', 'ОШИБКА')}\n{E('no')} Писать игрокам может только судья матча.", [[cancel("a:wg")]])
    await state.clear()
    for uid in (w["creator_id"], w["opp_id"]):
        await ui.notify(uid, f"{ui.head('sword', 'СООБЩЕНИЕ СУДЬИ', f'#{wid}')}\n{esc(text[:800])}",
                        [[ui.B("Я готов", f"wg:r:{wid}", icon="ok", style="success")]])
    await ui.show(message, f"{ui.head('ok', 'ОТПРАВЛЕНО')}\n{E('ok')} Оба игрока получили сообщение.", [[ui.B("К матчу", f"a:wgm:{wid}", icon="sword", style="primary")]])


@cb(r"^a:wgw:(\d+):(\d+)$", admin=True)
async def adm_winner_ask(call, state):
    _, _, wid, uid = call.data.split(":")
    w = wg.get(int(wid))
    if not w or w["status"] != "ready":
        raise services.ServiceError("Матч уже завершён или судья не назначен.")
    nick = _nick_of(w, int(uid))
    await ui.show(call, (f"{ui.head('warn', 'ПОДТВЕРДИТЕ РЕЗУЛЬТАТ', f'#{wid}')}\nПобедитель: <b>{esc(nick)}</b>\n"
                         f"{E('money')} Ему на баланс уйдёт <b>{money(wg.prize(w['stake'], w['fee_pct']))}</b>. Это нельзя отменить."),
                  [[ui.B("Да, победил " + nick, f"a:wgy:{wid}:{uid}", icon="ok", style="success")], [cancel(f"a:wgm:{wid}")]])


@cb(r"^a:wgy:(\d+):(\d+)$", admin=True)
async def adm_winner_apply(call, state):
    _, _, wid, uid = call.data.split(":")
    w = wg.finish(int(wid), call.from_user.id, int(uid))
    loser = _other(w, w["winner_id"])
    await ui.show(call, f"{ui.head('ok', 'МАТЧ ЗАВЕРШЁН', f'#{wid}')}\n{E('trophy')} Победил <b>{esc(_nick_of(w, w['winner_id']))}</b>, выплата {money(w['payout'])}.",
                  [[ui.B("Дуэли", "a:wg", icon="sword", style="primary")]])
    await ui.notify(w["winner_id"], (f"{ui.head('trophy', 'ПОБЕДА', f'#{wid}')}\n{E('ok')} Судья засчитал вам победу. На баланс зачислено <b>{money(w['payout'])}</b>."),
                    [[ui.B("Баланс", "b:home", icon="card", style="primary"), ui.B("Ещё дуэль", "wg:home", icon="sword")]])
    await ui.notify(loser, (f"{ui.head('sword', 'МАТЧ ЗАВЕРШЁН', f'#{wid}')}\n{E('minus')} Победил соперник. Ставка {money(w['stake'])} не возвращается."),
                    [[ui.B("Дуэли", "wg:home", icon="sword", style="primary")]])


@cb(r"^a:wgc:(\d+)$", admin=True)
async def adm_cancel_ask(call, state):
    wid = int(call.data.split(":")[2])
    await ui.show(call, f"{ui.head('warn', 'ОТМЕНИТЬ МАТЧ', f'#{wid}')}\n{E('card')} Обе ставки вернутся игрокам полностью.",
                  [[ui.B("Да, отменить", f"a:wgz:{wid}", icon="no", style="danger")], [cancel(f"a:wgm:{wid}")]])


@cb(r"^a:wgz:(\d+)$", admin=True)
async def adm_cancel_apply(call, state):
    wid = int(call.data.split(":")[2])
    w = wg.cancel_by_admin(wid, call.from_user.id, "отменено судьёй")
    await ui.show(call, f"{ui.head('ok', 'МАТЧ ОТМЕНЁН', f'#{wid}')}\n{E('card')} Ставки возвращены обоим игрокам.", [[ui.B("Дуэли", "a:wg", icon="sword", style="primary")]])
    await sync_admin_cards("wager", wid, f"{E('no')} Дуэль #{wid} отменена админом, ставки возвращены.",
                           skip=(call.message.chat.id, call.message.message_id) if call.message else None)
    for uid in (w["creator_id"], w["opp_id"]):
        await ui.notify(uid, f"{ui.head('sword', 'МАТЧ ОТМЕНЁН', f'#{wid}')}\n{E('card')} Судья отменил матч. Ставка {money(w['stake'])} вернулась на баланс.",
                        [[ui.B("Дуэли", "wg:home", icon="sword", style="primary")]])
