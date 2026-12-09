"""Турниры: список, правила, регистрация команд и соло-игроков, мои заявки и матчи."""
from __future__ import annotations

from .. import config, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import clip, d, dt, esc, money, uname

PER = config.PAGE_SIZE


def _slots_line(t) -> str:
    c = services.tournament_counts(t["id"])
    lim = services.slot_limit(t)
    base = esc(t["slots"] or "не указано")
    tail = f"одобрено {c['approved']}" + (f" из {lim}" if lim else "") + (f", ждут решения {c['pending']}" if c["pending"] else "")
    return f"{base} <i>({tail})</i>"


def _reg_state(t) -> tuple[bool, str]:
    """(можно ли подать заявку, пояснение)."""
    if t["finished"]:
        return False, f"{E('medal')} Турнир завершён"
    if not t["reg_open"]:
        return False, f"{E('lock')} Регистрация закрыта"
    lim = services.slot_limit(t)
    if lim is not None and services.tournament_counts(t["id"])["approved"] >= lim:
        return False, f"{E('lock')} Все места заняты"
    return True, f"{E('ok')} Регистрация открыта"


# ───────────────────────── список ─────────────────────────

@cb(r"^t:list:(\d+)$")
async def tournaments_list(call, state):
    page = int(call.data.split(":")[2])
    total = services.count_tournaments(True)
    page = max(0, min(page, max(0, (total - 1) // PER)))
    rows_ = services.list_tournaments(True, PER, page * PER)
    nav = [[ui.B("Мои матчи", "t:matches", icon="sword"), ui.B("Мои заявки", "h:apps", icon="note")],
           [ui.home_btn()]]
    if not rows_:
        return await ui.show(call, (
            f"{ui.head('trophy', 'ТУРНИРЫ')}\n"
            "Сейчас нет активных турниров.\n\n"
            f"{E('bell')} <b>Что дальше?</b>\n"
            "• Новые турниры появляются в этом разделе сразу после анонса.\n"
            f"• Следите за анонсами в канале {esc(config.CHANNEL)} и обсуждайте с игроками в чате {esc(config.CHAT)}.\n"
            "• Пока можно создать команду или найти её — это понадобится для регистрации."),
            [[ui.B("Команды", "tm:home", icon="team", style="primary")]] + nav)
    lines = []
    buttons = []
    for t in rows_:
        can, _ = _reg_state(t)
        mark = E("ok") if can else E("lock")
        lines.append(f"{mark} <b>{esc(t['title'])}</b>\n     {E('calendar')} {esc(t['date_text'])}  ·  {E('money')} {esc(t['prize'])}")
        buttons.append([ui.B(f"{t['title']} · {t['date_text']}"[:60], f"t:view:{t['id']}", icon="trophy", style="primary")])
    pg = ui.pager("t:list", page, total, PER)
    if pg:
        buttons.append(pg)
    text = (f"{ui.head('trophy', 'ТУРНИРЫ', f'Активных турниров: {total}')}\n\n" + "\n\n".join(lines) +
            f"\n\n{E('info')} Выберите турнир, чтобы увидеть правила, призы и подать заявку.")
    await ui.show(call, text, buttons + nav)


# ───────────────────────── карточка ─────────────────────────

@cb(r"^t:view:(\d+)$")
async def tournament_view(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_tournament(tid)
    if not t or not t["active"]:
        await ui.alert(call, "Этот турнир недоступен или скрыт организаторами.")
        return await tournaments_list_fallback(call)
    uid = call.from_user.id
    can, state_line = _reg_state(t)
    mine = services.user_active_app(tid, uid)
    desc = t["description"] or ""
    short = (desc[:260] + "…") if len(desc) > 260 else desc
    text = (
        f"{ui.head('trophy', esc(t['title']))}\n"
        f"{E('calendar')} Дата: <b>{esc(t['date_text'])}</b>\n"
        f"{E('game')} Формат: <b>{esc(t['format'])}</b>\n"
        f"{E('team')} Участники: {_slots_line(t)}\n"
        f"{E('money')} Призовой фонд: <b>{esc(t['prize'])}</b>\n"
        f"{state_line}\n\n{esc(short)}"
    )
    rows = []
    if mine:
        text += (f"\n\n{E('pin')} <b>Ваша заявка #{mine['id']}</b>: {ui.status(mine['status'])}")
        rows.append([ui.B("Открыть мою заявку", f"t:app:{mine['id']}", icon="note", style="success")])
    elif can:
        rows.append([ui.B("Участвовать", f"t:join:{tid}", icon="fire", style="success")])
    rows.append([ui.B("Правила и описание", f"t:rules:{tid}", icon="rules")])
    rows.append([ui.back_btn("t:list:0", "К турнирам"), ui.home_btn("Меню")])
    await ui.show(call, text, rows, photo=t["photo_id"] or None)


async def tournaments_list_fallback(call):
    call.data = "t:list:0"
    await tournaments_list(call, None)


@cb(r"^t:rules:(\d+)$")
async def tournament_rules(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_tournament(tid)
    if not t or not t["active"]:
        return await ui.alert(call, "Этот турнир недоступен.")
    text = (f"{ui.head('rules', 'ПРАВИЛА ТУРНИРА')}\n<b>{esc(t['title'])}</b>\n\n"
            f"{E('note')} <b>Описание</b>\n{esc(t['description'])}\n\n"
            f"{E('rules')} <b>Правила</b>\n{esc(t['rules'])}\n\n"
            f"{E('calendar')} {esc(t['date_text'])}  ·  {E('game')} {esc(t['format'])}  ·  {E('money')} {esc(t['prize'])}")
    await ui.show(call, clip(text, 3900), [[ui.B("К турниру", f"t:view:{tid}", icon="back")], [ui.home_btn()]])


# ───────────────────────── выбор способа участия ─────────────────────────

def _check_can_join(uid: int, tid: int):
    t = services.get_tournament(tid)
    if not t or not t["active"]:
        raise services.ServiceError("Этот турнир недоступен.")
    can, line = _reg_state(t)
    if not can:
        raise services.ServiceError(ui_plain(line))
    mine = services.user_active_app(tid, uid)
    if mine:
        raise services.ServiceError(f"Вы уже участвуете в заявке #{mine['id']} на этот турнир — повторная заявка не нужна.")
    return t


def ui_plain(s: str) -> str:
    from ..emoji import strip_custom
    import re
    return re.sub(r"<[^>]+>", "", strip_custom(s)).strip()


@cb(r"^t:join:(\d+)$")
async def join_choose(call, state):
    tid = int(call.data.split(":")[2])
    t = _check_can_join(call.from_user.id, tid)
    team = services.user_team(call.from_user.id)
    team_hint = (f"Ваша команда: <b>{esc(team['name'])}</b> — {'вы капитан, можно подать заявку' if team['my_role'] == 'captain' else 'заявку подаёт капитан'}."
                 if team else "У вас пока нет команды.")
    await ui.show(call, (
        f"{ui.head('fire', 'УЧАСТИЕ В ТУРНИРЕ')}\n<b>{esc(t['title'])}</b>\n\n"
        "Выберите, как вы хотите участвовать:\n\n"
        f"{E('team')} <b>Командой</b> — заявку подаёт капитан. Нужно указать состав: ник и игровую линию каждого игрока "
        f"(минимум {config.TEAM_MIN_ROSTER}, максимум {config.TEAM_MAX_MEMBERS}). {team_hint}\n\n"
        f"{E('profile')} <b>Одиночно</b> — укажете игровой ник и линию. Администратор поможет собрать вас в состав.\n\n"
        f"{E('info')} После отправки заявка уйдёт администратору. Решение и ссылка на чат команды придут сюда."),
        [[ui.B("Подать заявку командой", f"t:jteam:{tid}", icon="team", style="success")],
         [ui.B("Участвовать одному", f"t:jsolo:{tid}", icon="profile", style="primary")],
         [ui.back_btn(f"t:view:{tid}", "К турниру")]])


# ───────────────────────── заявка командой ─────────────────────────

def roster_prompt(t, team, members, error: str | None = None) -> str:
    sample = []
    for m in members:
        nick = m["game_nick"] or (m["full_name"] or "Ник")
        lane = (m["lanes"] or "Золото").split(",")[0].strip() or "Золото"
        sample.append(f"{nick} — {lane}")
    while len(sample) < config.TEAM_MIN_ROSTER:
        sample.append(f"Ник{len(sample) + 1} — {services.LANES[len(sample) % 5]}")
    sample_txt = "\n".join(esc(s) for s in sample[:config.TEAM_MAX_MEMBERS])
    err = f"\n\n{E('warn')} <b>Не получилось принять состав</b>\n{esc(error)}" if error else ""
    return (
        f"{ui.head('team', 'СОСТАВ КОМАНДЫ')}\n"
        f"Турнир: <b>{esc(t['title'])}</b>\nКоманда: <b>{esc(team['name'])}</b>{err}\n\n"
        f"{E('note')} Отправьте <b>одним сообщением</b> всех игроков — каждого с новой строки в формате "
        f"<code>Игровой ник — линия</code>.\n"
        f"Линии: {', '.join(services.LANES)}.\n"
        f"Игроков: от {config.TEAM_MIN_ROSTER} до {config.TEAM_MAX_MEMBERS} (основа и запасные).\n\n"
        f"{E('pin')} <b>Пример:</b>\n<code>{sample_txt}</code>"
    )


@cb(r"^t:jteam:(\d+)$")
async def join_team(call, state):
    uid = call.from_user.id
    tid = int(call.data.split(":")[2])
    t = _check_can_join(uid, tid)
    team = services.user_team(uid)
    if not team:
        return await ui.show(call, (
            f"{ui.head('team', 'НУЖНА КОМАНДА')}\n"
            "Чтобы подать командную заявку, нужно быть капитаном одобренной команды. У вас пока нет команды.\n\n"
            f"{E('info')} Вы можете:\n• найти команду и отправить заявку капитану;\n• создать свою — администратор одобрит её и пришлёт ссылку на чат;\n"
            "• или участвовать одному — администратор подберёт вас в состав."),
            [[ui.B("Найти команду", "tm:search:0", icon="search", style="primary"), ui.B("Создать команду", "tm:create", icon="plus", style="primary")],
             [ui.B("Участвовать одному", f"t:jsolo:{tid}", icon="profile")],
             [ui.back_btn(f"t:join:{tid}")]])
    if team["my_role"] != "captain":
        return await ui.show(call, (
            f"{ui.head('team', 'ЗАЯВКУ ПОДАЁТ КАПИТАН')}\n"
            f"Вы состоите в команде <b>{esc(team['name'])}</b>, но командную заявку на турнир подаёт только её капитан. "
            "Попросите капитана зарегистрировать состав, либо подайте личную заявку."),
            [[ui.B("Участвовать одному", f"t:jsolo:{tid}", icon="profile")], [ui.back_btn(f"t:join:{tid}")]])
    await state.set_state("t:roster")
    await state.update_data(tid=tid)
    await ui.show(call, roster_prompt(t, team, services.team_members(team["id"])),
                  [[ui.cancel_btn(f"t:view:{tid}")]])


@msg("t:roster")
async def roster_input(message, state):
    data = await state.get_data()
    tid = data.get("tid")
    t = services.get_tournament(tid) if tid else None
    team = services.user_team(message.from_user.id)
    if not t or not team:
        await state.clear()
        raise services.ServiceError("Сценарий регистрации устарел. Откройте турнир заново.")
    text = message.text or ""
    try:
        roster = services.parse_roster(text)
    except services.ServiceError as exc:
        return await ui.show(message, roster_prompt(t, team, services.team_members(team["id"]), str(exc)),
                             [[ui.cancel_btn(f"t:view:{tid}")]])
    await state.update_data(roster=text)
    lines = "\n".join(f"{i}. <b>{esc(n)}</b> — {esc(l)}" for i, (n, l) in enumerate(roster, 1))
    await ui.show(message, (
        f"{ui.head('ok', 'ПРОВЕРЬТЕ ЗАЯВКУ')}\n"
        f"Турнир: <b>{esc(t['title'])}</b>\nДата: <b>{esc(t['date_text'])}</b>\n"
        f"Команда: <b>{esc(team['name'])}</b> · капитан {uname(message.from_user.username)}\n\n"
        f"{E('team')} <b>Состав ({len(roster)}):</b>\n{lines}\n\n"
        f"{E('info')} Если всё верно — отправьте заявку администратору. Изменить состав потом нельзя, "
        "но заявку можно отозвать, пока она на рассмотрении."),
        [[ui.B("Отправить заявку", "t:cfm:team", icon="ok", style="success")],
         [ui.B("Ввести заново", f"t:jteam:{tid}", icon="edit"), ui.cancel_btn(f"t:view:{tid}")]])


@cb(r"^t:cfm:team$", keep=True)
async def confirm_team(call, state):
    data = await state.get_data()
    tid, roster = data.get("tid"), data.get("roster")
    if not tid or not roster:
        return await ui.alert(call, "Данные заявки устарели. Откройте турнир и начните регистрацию заново.")
    aid = services.register_team(tid, call.from_user.id, roster)
    await state.clear()
    await _after_submit(call, aid)


# ───────────────────────── одиночная заявка ─────────────────────────

def solo_nick_prompt(t, prof, error: str | None = None) -> str:
    err = f"\n\n{E('warn')} {esc(error)}" if error else ""
    hint = (f"\n\n{E('pin')} В вашей анкете указан ник <b>{esc(prof['game_nick'])}</b> — можно использовать его кнопкой ниже."
            if prof and prof["game_nick"] else "")
    return (f"{ui.head('profile', 'ОДИНОЧНАЯ ЗАЯВКА')}\nТурнир: <b>{esc(t['title'])}</b>{err}\n\n"
            f"{E('note')} Отправьте ваш <b>игровой ник</b> в Mobile Legends (от 2 до 24 символов).{hint}")


@cb(r"^t:jsolo:(\d+)$")
async def join_solo(call, state):
    uid = call.from_user.id
    tid = int(call.data.split(":")[2])
    t = _check_can_join(uid, tid)
    prof = services.get_profile(uid)
    await state.set_state("t:solo_nick")
    await state.update_data(tid=tid)
    rows = []
    if prof and prof["game_nick"]:
        rows.append([ui.B(f"Ник: {prof['game_nick']}"[:40], "t:usenick", icon="ok", style="success")])
    rows.append([ui.cancel_btn(f"t:view:{tid}")])
    await ui.show(call, solo_nick_prompt(t, prof), rows)


async def _ask_lane(event, state, nick: str):
    data = await state.get_data()
    t = services.get_tournament(data["tid"])
    await state.update_data(nick=nick)
    await state.set_state("t:solo_lane")
    rows = [[ui.B(l, f"t:lane:{i}", icon="sword", style="primary") for i, l in enumerate(services.LANES[:3])],
            [ui.B(l, f"t:lane:{i + 3}", icon="sword", style="primary") for i, l in enumerate(services.LANES[3:])],
            [ui.cancel_btn(f"t:view:{t['id']}")]]
    await ui.show(event, (f"{ui.head('sword', 'ИГРОВАЯ ЛИНИЯ')}\nТурнир: <b>{esc(t['title'])}</b>\nНик: <b>{esc(nick)}</b>\n\n"
                          f"{E('note')} На какой линии вы играете? Выберите основную."), rows)


@msg("t:solo_nick")
async def solo_nick_input(message, state):
    nick = (message.text or "").strip()
    data = await state.get_data()
    t = services.get_tournament(data.get("tid") or 0)
    if not t:
        await state.clear()
        raise services.ServiceError("Сценарий регистрации устарел. Откройте турнир заново.")
    if not 2 <= len(nick) <= 24:
        return await ui.show(message, solo_nick_prompt(t, services.get_profile(message.from_user.id),
                                                       "Ник должен быть текстом от 2 до 24 символов."),
                             [[ui.cancel_btn(f"t:view:{t['id']}")]])
    await _ask_lane(message, state, nick)


@cb(r"^t:usenick$", keep=True)
async def use_profile_nick(call, state):
    prof = services.get_profile(call.from_user.id)
    if not prof or not prof["game_nick"]:
        return await ui.alert(call, "В анкете нет ника. Введите его сообщением.")
    await _ask_lane(call, state, prof["game_nick"])


@cb(r"^t:lane:(\d)$", keep=True)
async def solo_lane(call, state):
    idx = int(call.data.split(":")[2])
    data = await state.get_data()
    if not data.get("tid") or not data.get("nick") or idx >= len(services.LANES):
        return await ui.alert(call, "Данные устарели. Начните регистрацию заново.")
    lane = services.LANES[idx]
    await state.update_data(lane=lane)
    t = services.get_tournament(data["tid"])
    prof = services.get_profile(call.from_user.id)
    rank = (prof["current_rank"] if prof and prof["current_rank"] else "не указан")
    await ui.show(call, (
        f"{ui.head('ok', 'ПРОВЕРЬТЕ ЗАЯВКУ')}\n"
        f"Турнир: <b>{esc(t['title'])}</b>\nДата: <b>{esc(t['date_text'])}</b>\n\n"
        f"{E('profile')} Игрок: <b>{esc(call.from_user.full_name)}</b> {uname(call.from_user.username)}\n"
        f"{E('game')} Ник: <b>{esc(data['nick'])}</b>\n{E('sword')} Линия: <b>{lane}</b>\n{E('rank')} Ранг в игре: <b>{esc(rank)}</b>\n\n"
        f"{E('info')} Отправить заявку администратору?"),
        [[ui.B("Отправить заявку", "t:cfm:solo", icon="ok", style="success")],
         [ui.B("Сменить линию", "t:usenick", icon="edit"), ui.cancel_btn(f"t:view:{t['id']}")]])


@cb(r"^t:cfm:solo$", keep=True)
async def confirm_solo(call, state):
    data = await state.get_data()
    if not data.get("tid") or not data.get("nick") or not data.get("lane"):
        return await ui.alert(call, "Данные заявки устарели. Откройте турнир и начните заново.")
    prof = services.get_profile(call.from_user.id)
    rank = prof["current_rank"] if prof and prof["current_rank"] else "не указан"
    aid = services.register_solo(data["tid"], call.from_user.id, data["nick"], data["lane"], rank)
    await state.clear()
    await _after_submit(call, aid)


async def _after_submit(call, aid: int) -> None:
    from .admin import notify_new_application
    a = services.get_application(aid)
    services.log_event(call.from_user.id, "application", f"Заявка #{aid} на турнир «{a['tour_title']}»",
                       f"{a['team_name']}. Статус: на рассмотрении.")
    await notify_new_application(aid)
    await ui.show(call, (
        f"{ui.head('ok', 'ЗАЯВКА ОТПРАВЛЕНА')}\n"
        f"{E('pin')} Заявка: <b>#{aid}</b>\n"
        f"{E('trophy')} Турнир: <b>{esc(a['tour_title'])}</b> · {esc(a['tour_date'])}\n"
        f"{E('team')} Участник: <b>{esc(a['team_name'])}</b>\n"
        f"{E('clock')} Статус: <b>на рассмотрении</b>\n\n"
        f"{E('info')} <b>Что дальше:</b>\n"
        "1. Администратор проверит данные и состав.\n"
        "2. При одобрении бот пришлёт вам сообщение со ссылкой на чат команды турнира.\n"
        "3. При отклонении вы получите причину и сможете подать заявку заново.\n\n"
        "Следить за статусом можно в разделах «История» и «Мои заявки»."),
        [[ui.B("Моя заявка", f"t:app:{aid}", icon="note", style="primary")],
         [ui.back_btn("t:list:0", "К турнирам"), ui.home_btn("Меню")]])


# ───────────────────────── мои заявки ─────────────────────────

def app_text(a) -> str:
    extra = ""
    if a["status"] == "approved" and a["team_chat"]:
        extra += f"\n{E('link')} Чат команды: {esc(a['team_chat'])}"
    if a["status"] == "declined":
        extra += f"\n{E('warn')} Причина: {esc(a['decline_reason'] or 'не указана администратором')}"
    if a["result"] and a["result_applied"]:
        extra += f"\n{E('trophy')} Итог: <b>{ {'win': 'победа', 'prize': 'призовое место', 'participated': 'участие'}.get(a['result'], a['result']) }</b>"
        if a["prize_each"]:
            extra += f" · приз {money(a['prize_each'])} каждому"
    return (f"{ui.head('note', 'ЗАЯВКА #' + str(a['id']))}\n"
            f"{E('trophy')} Турнир: <b>{esc(a['tour_title'])}</b> · {esc(a['tour_date'])}\n"
            f"{E('team')} Участник: <b>{esc(a['team_name'])}</b>\n"
            f"{E('clock')} Подана: {dt(a['created_at'])}\n"
            f"{E('pin')} Статус: <b>{ui.status(a['status'])}</b>{extra}\n\n"
            f"{E('game')} <b>Состав:</b>\n{esc(a['roster'])}")


@cb(r"^t:app:(\d+)$")
async def app_view(call, state):
    aid = int(call.data.split(":")[2])
    a = services.get_application(aid)
    uid = call.from_user.id
    if not a or (a["user_id"] != uid and uid not in services.application_participants(aid)):
        return await ui.alert(call, "Заявка не найдена.")
    rows = []
    if a["status"] == "approved" and a["team_chat"]:
        rows.append([ui.B("Открыть чат команды", url=a["team_chat"], icon="chat", style="success")])
    if a["status"] == "pending" and a["user_id"] == uid:
        rows.append([ui.B("Отозвать заявку", f"t:cx:{aid}", icon="trash", style="danger")])
    rows.append([ui.B("К турниру", f"t:view:{a['tournament_id']}", icon="trophy"), ui.B("Все заявки", "h:apps", icon="note")])
    rows.append([ui.home_btn()])
    await ui.show(call, clip(app_text(a), 3900), rows)


@cb(r"^t:cx:(\d+)$")
async def app_cancel_ask(call, state):
    aid = int(call.data.split(":")[2])
    a = services.get_application(aid)
    if not a or a["user_id"] != call.from_user.id or a["status"] != "pending":
        return await ui.alert(call, "Отозвать можно только свою заявку, которая ещё на рассмотрении.")
    await ui.show(call, (f"{ui.head('warn', 'ОТЗЫВ ЗАЯВКИ')}\nВы уверены, что хотите отозвать заявку <b>#{aid}</b> "
                         f"на турнир «{esc(a['tour_title'])}» ({esc(a['team_name'])})?\n\n"
                         "После отзыва можно подать новую заявку, пока регистрация открыта."),
                  [[ui.B("Да, отозвать", f"t:cxok:{aid}", icon="trash", style="danger")],
                   [ui.back_btn(f"t:app:{aid}", "Нет, оставить")]])


@cb(r"^t:cxok:(\d+)$")
async def app_cancel(call, state):
    from .admin import sync_admin_cards
    aid = int(call.data.split(":")[2])
    a = services.cancel_application(aid, call.from_user.id)
    services.log_event(call.from_user.id, "application", f"Заявка #{aid} отозвана", f"Турнир «{a['tour_title']}».")
    await sync_admin_cards("app", aid, f"{E('minus')} Заявка #{aid} отозвана пользователем.")
    await ui.show(call, (f"{ui.head('ok', 'ЗАЯВКА ОТОЗВАНА')}\nЗаявка <b>#{aid}</b> на турнир «{esc(a['tour_title'])}» отозвана. "
                         "Администратор больше не увидит её в очереди."),
                  [[ui.B("К турнирам", "t:list:0", icon="trophy", style="primary")], [ui.home_btn()]])


# ───────────────────────── матчи ─────────────────────────

@cb(r"^t:matches$")
async def matches_view(call, state):
    ms = services.user_matches(call.from_user.id)
    if ms:
        body = "\n\n".join(f"{E('sword')} <b>{esc(m['title'])}</b>\n     Соперник: {esc(m['opponent'] or 'уточняется')}\n"
                           f"     {E('clock')} {esc(m['match_time'])}  ·  результат: <b>{esc(m['result'] or 'ожидается')}</b>" for m in ms)
    else:
        body = (f"{E('info')} Запланированных матчей пока нет.\n\nМатчи появляются здесь, когда организаторы назначают вам игру "
                "в рамках одобренной заявки на турнир. Вы получите отдельное уведомление.")
    await ui.show(call, f"{ui.head('sword', 'МОИ МАТЧИ')}\n{body}",
                  [[ui.B("К турнирам", "t:list:0", icon="trophy", style="primary")], [ui.home_btn()]])
