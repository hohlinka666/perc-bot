"""Команды: поиск, карточка, состав, создание (с одобрением админа), заявки игроков, управление составом."""
from __future__ import annotations

from .. import app, config, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import d, esc, money, uname, user_label

PER = config.PAGE_SIZE


def team_title(t) -> str:
    return f"{esc(t['name'])}" + (f" [{esc(t['tag'])}]" if t["tag"] else "")


def invite_link(tid: int) -> str:
    return f"https://t.me/{app.bot_username}?start=team{tid}"


def player_line(m) -> str:
    role = E("crown") if m["role"] == "captain" else E("profile")
    nick = m["game_nick"] or m["full_name"] or "Игрок"
    bits = []
    if m["current_rank"]:
        bits.append(esc(m["current_rank"]))
    if m["lanes"]:
        bits.append(esc(m["lanes"]))
    tg = f" · {uname(m['username'])}" if m["username"] else ""
    return f"{role} <b>{esc(nick)}</b>{tg}" + (f"\n     {E('sword')} {' · '.join(bits)}" if bits else "")


# ───────────────────────── раздел «Команды» ─────────────────────────

@cb(r"^tm:home$")
async def teams_home(call, state):
    uid = call.from_user.id
    team = services.user_team(uid)
    pending = services.pending_team_of(uid)
    prof = services.get_profile(uid)
    rows = []
    if team:
        status = (f"{E('team')} Вы состоите в команде <b>{team_title(team)}</b> ({'капитан' if team['my_role'] == 'captain' else 'игрок'}).")
        rows.append([ui.B("Моя команда", "tm:mine", icon="team", style="success")])
    elif pending:
        status = (f"{E('clock')} Заявка на создание команды <b>{team_title(pending)}</b> (#{pending['id']}) "
                  "ожидает решения администратора. Мы пришлём уведомление сразу после проверки.")
    else:
        status = f"{E('info')} Вы пока не состоите в команде. Найдите подходящую или создайте свою."
    rows.append([ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")])
    if not team and not pending:
        rows.append([ui.B("Создать команду", "tm:create", icon="plus", style="primary")])
    rows.append([ui.B("Анкета игрока" + ("" if prof else " (не заполнена)"), "pp:view", icon="profile")])
    rows.append([ui.home_btn()])
    await ui.show(call, (
        f"{ui.head('team', 'КОМАНДЫ')}\n{status}\n\n"
        f"{E('violet')} <b>Поиск</b> — каталог команд с составом, капитаном и статусом набора.\n"
        f"{E('violet')} <b>Создание</b> — заявка администратору: название, тег, описание. После одобрения вы получите "
        "ссылку на чат команды и личную пригласительную ссылку.\n"
        f"{E('violet')} <b>Анкета игрока</b> — ник, ранг и линии; её увидит капитан при подаче заявки."), rows)


@cb(r"^tm:search:(\d+)$")
async def teams_search(call, state):
    page = int(call.data.split(":")[2])
    total = services.count_teams()
    page = max(0, min(page, max(0, (total - 1) // PER)))
    teams = services.search_teams(PER, page * PER)
    if not teams:
        return await ui.show(call, (
            f"{ui.head('search', 'ПОИСК КОМАНД')}\nВ каталоге пока нет одобренных команд.\n\n"
            f"{E('info')} Станьте первым — создайте команду, и она появится здесь после одобрения администратором."),
            [[ui.B("Создать команду", "tm:create", icon="plus", style="primary")], [ui.back_btn("tm:home", "Команды")]])
    lines, buttons = [], []
    for t in teams:
        opened = E("ok") if t["recruitment"] else E("lock")
        lines.append(f"{opened} <b>{team_title(t)}</b> · игроков {t['members']}/{config.TEAM_MAX_MEMBERS}\n     "
                     f"{E('trophy')} побед {t['wins']} · турниров {t['tournaments']} · набор {'открыт' if t['recruitment'] else 'закрыт'}")
        buttons.append([ui.B(f"{t['name']}" + (f" [{t['tag']}]" if t["tag"] else ""), f"tm:view:{t['id']}", icon="team", style="primary")])
    pg = ui.pager("tm:search", page, total, PER)
    if pg:
        buttons.append(pg)
    buttons.append([ui.back_btn("tm:home", "Команды"), ui.home_btn("Меню")])
    await ui.show(call, f"{ui.head('search', 'ПОИСК КОМАНД', f'Команд в каталоге: {total}')}\n\n" + "\n\n".join(lines) +
                  f"\n\n{E('info')} Откройте команду, чтобы увидеть состав, капитана и подать заявку.", buttons)


async def show_team_card(event, tid: int, adopt: bool = False, via_link: bool = False) -> bool:
    t = services.get_team(tid)
    if not t or t["status"] != "approved":
        return False
    uid = event.from_user.id
    cap = services.team_captain(tid)
    cap_user = services.get_user(cap["user_id"]) if cap else None
    count = services.team_member_count(tid)
    mine = services.user_team(uid)
    rows = []
    if mine and mine["id"] == tid:
        rows.append([ui.B("Управление моей командой", "tm:mine", icon="team", style="success")])
        state_line = f"{E('ok')} Вы в этой команде"
    elif mine:
        state_line = f"{E('info')} Вы уже состоите в другой команде — заявки в чужие команды недоступны."
    elif not t["recruitment"]:
        state_line = f"{E('lock')} Набор закрыт капитаном"
    elif count >= config.TEAM_MAX_MEMBERS:
        state_line = f"{E('lock')} Состав заполнен"
    else:
        state_line = f"{E('ok')} Идёт набор игроков"
        rows.append([ui.B("Подать заявку в команду", f"tm:apply:{tid}", icon="fire", style="success")])
    rows.append([ui.B("Состав и профили", f"tm:roster:{tid}", icon="profile")])
    rows.append([ui.back_btn("tm:search:0", "Поиск команд"), ui.home_btn("Меню")])
    intro = f"{E('link')} Вы открыли команду по её пригласительной ссылке.\n\n" if via_link else ""
    await ui.show(event, (
        f"{ui.head('team', team_title(t))}\n{intro}"
        f"{E('note')} {esc(t['description'])}\n\n"
        f"{E('crown')} Капитан: <b>{esc(cap_user['full_name']) if cap_user else '—'}</b> {uname(cap_user['username']) if cap_user else ''}\n"
        f"{E('team')} Игроков: <b>{count}/{config.TEAM_MAX_MEMBERS}</b>\n"
        f"{E('trophy')} Турниров: <b>{t['tournaments']}</b> · побед: <b>{t['wins']}</b> · призовые: <b>{money(t['prize_total'])}</b>\n"
        f"{E('calendar')} Создана: {d(t['decided_at'] or t['created_at'])}\n"
        f"{state_line}"), rows, adopt=adopt)
    return True


@cb(r"^tm:view:(\d+)$")
async def team_view(call, state):
    if not await show_team_card(call, int(call.data.split(":")[2])):
        await ui.alert(call, "Эта команда недоступна: её могли распустить.")


@cb(r"^tm:roster:(\d+)$")
async def team_roster(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_team(tid)
    if not t or t["status"] != "approved":
        return await ui.alert(call, "Эта команда недоступна.")
    members = services.team_members(tid)
    uid = call.from_user.id
    is_cap = any(m["user_id"] == uid and m["role"] == "captain" for m in members)
    lines = "\n".join(f"{i}. {player_line(m)}" for i, m in enumerate(members, 1))
    rows = []
    for i in range(0, len(members), 2):
        rows.append([ui.B((m["game_nick"] or m["full_name"] or "Игрок")[:24], f"tm:pl:{tid}:{m['user_id']}", icon="profile")
                     for m in members[i:i + 2]])
    back = "tm:mine" if any(m["user_id"] == uid for m in members) else f"tm:view:{tid}"
    rows.append([ui.back_btn(back, "К команде"), ui.home_btn("Меню")])
    manage = (f"\n\n{E('settings')} Нажмите на игрока, чтобы открыть профиль или исключить его из состава.") if is_cap else \
             f"\n\n{E('info')} Нажмите на игрока, чтобы открыть его профиль."
    await ui.show(call, f"{ui.head('team', f'СОСТАВ · {team_title(t)}', f'Игроков: {len(members)}/{config.TEAM_MAX_MEMBERS}')}\n\n{lines}{manage}", rows)


@cb(r"^tm:pl:(\d+):(\d+)$")
async def player_card(call, state):
    _, _, tid_s, puid_s = call.data.split(":")
    tid, puid = int(tid_s), int(puid_s)
    members = {m["user_id"]: m for m in services.team_members(tid)}
    m = members.get(puid)
    u = services.get_user(puid)
    if not m or not u:
        return await ui.alert(call, "Игрок уже не состоит в этой команде.")
    viewer = members.get(call.from_user.id)
    rows = []
    if viewer and viewer["role"] == "captain" and m["role"] != "captain":
        rows.append([ui.B("Исключить из команды", f"tm:kick:{tid}:{puid}", icon="trash", style="danger")])
    rows.append([ui.back_btn(f"tm:roster:{tid}", "К составу")])
    await ui.show(call, (
        f"{ui.head('profile', 'ПРОФИЛЬ ИГРОКА')}\n"
        f"{E('profile')} <b>{esc(u['full_name'])}</b> · {uname(u['username'])}\n"
        f"{E('id')} PERC ID: <code>{puid}</code>\n"
        f"{E('game')} Игровой ник: <b>{esc(m['game_nick'] or 'не указан')}</b>\n"
        f"{E('rank')} Ранг PERC: <b>{esc(u['rank'])}</b>\n"
        f"{E('sword')} Ранг в игре: <b>{esc(m['current_rank'] or 'не указан')}</b> (максимум: {esc(m['highest_rank'] or '—')})\n"
        f"{E('pin')} Линии: <b>{esc(m['lanes'] or 'не указаны')}</b>\n"
        f"{E('crown')} Роль: <b>{'капитан' if m['role'] == 'captain' else 'игрок'}</b> · в команде с {d(m['joined_at'])}\n\n"
        f"{E('trophy')} Турниров: <b>{u['tournaments']}</b> · побед: <b>{u['wins']}</b> · призовых мест: <b>{u['prizes']}</b>"), rows)


# ───────────────────────── анкета игрока ─────────────────────────

def profile_text(prof) -> str:
    if not prof or not prof["game_nick"]:
        return (f"{E('info')} Анкета ещё не заполнена. Она нужна капитанам, чтобы оценить вас при подаче заявки в команду: "
                "ник, ранг и игровые линии.")
    return (f"{E('game')} Игровой ник: <b>{esc(prof['game_nick'])}</b>\n"
            f"{E('rank')} Текущий ранг: <b>{esc(prof['current_rank'] or '—')}</b>\n"
            f"{E('crown')} Максимальный ранг: <b>{esc(prof['highest_rank'] or '—')}</b>\n"
            f"{E('sword')} Линии: <b>{esc(prof['lanes'] or '—')}</b>\n"
            f"{E('clock')} Обновлена: {d(prof['updated_at'])}")


@cb(r"^pp:view$")
async def pp_view(call, state):
    prof = services.get_profile(call.from_user.id)
    await ui.show(call, f"{ui.head('profile', 'АНКЕТА ИГРОКА')}\n{profile_text(prof)}",
                  [[ui.B("Заполнить анкету" if not prof else "Изменить анкету", "pp:edit", icon="edit", style="primary")],
                   [ui.back_btn("tm:home", "Команды"), ui.home_btn("Меню")]])


async def _pp_nick_screen(event, state, after: str | None):
    prof = services.get_profile(event.from_user.id)
    await state.set_state("pp:nick")
    await state.update_data(after=after)
    rows = []
    if prof and prof["game_nick"]:
        rows.append([ui.B(f"Оставить: {prof['game_nick']}"[:40], "pp:keepnick", icon="ok", style="success")])
    rows.append([ui.cancel_btn("tm:home")])
    await ui.show(event, f"{ui.head('profile', 'АНКЕТА · ШАГ 1 ИЗ 4', 'Игровой ник')}\n"
                         f"{E('note')} Отправьте ваш <b>игровой ник</b> в Mobile Legends (2–24 символа). "
                         "Капитан увидит его в вашей заявке.", rows)


@cb(r"^pp:edit$")
async def pp_edit(call, state):
    await _pp_nick_screen(call, state, None)


async def _pp_rank_screen(event, state, step: str):
    """step: cur — текущий ранг, high — максимальный."""
    data = await state.get_data()
    await state.set_state("pp:rank_" + step)
    title = "АНКЕТА · ШАГ 2 ИЗ 4" if step == "cur" else "АНКЕТА · ШАГ 3 ИЗ 4"
    sub = "Текущий ранг" if step == "cur" else "Максимальный ранг"
    pre = "pp:rk" if step == "cur" else "pp:hr"
    ranks = services.GAME_RANKS
    rows = [[ui.B(r, f"{pre}:{i}", style="primary") for i, r in list(enumerate(ranks))[j:j + 2]] for j in range(0, len(ranks), 2)]
    rows.append([ui.cancel_btn("tm:home")])
    cur = f"\nТекущий ранг: <b>{esc(data.get('cur'))}</b>" if step == "high" and data.get("cur") else ""
    await ui.show(event, f"{ui.head('rank', title, sub)}\nНик: <b>{esc(data.get('nick'))}</b>{cur}\n\n"
                         f"{E('note')} Выберите {'ваш текущий ранг' if step == 'cur' else 'максимальный ранг, которого вы достигали'}.", rows)


async def _pp_nick_done(event, state, nick: str):
    await state.update_data(nick=nick)
    await _pp_rank_screen(event, state, "cur")


@msg("pp:nick")
async def pp_nick_input(message, state):
    nick = (message.text or "").strip()
    if not 2 <= len(nick) <= 24:
        data = await state.get_data()
        return await ui.show(message, f"{ui.head('profile', 'АНКЕТА · ШАГ 1 ИЗ 4', 'Игровой ник')}\n"
                                      f"{E('warn')} Ник должен быть текстом от 2 до 24 символов. Отправьте его ещё раз.",
                             [[ui.cancel_btn("tm:home")]])
    await _pp_nick_done(message, state, nick)


@cb(r"^pp:keepnick$", keep=True)
async def pp_keep_nick(call, state):
    prof = services.get_profile(call.from_user.id)
    if not prof or not prof["game_nick"]:
        return await ui.alert(call, "Ник не найден — отправьте его сообщением.")
    await _pp_nick_done(call, state, prof["game_nick"])


@cb(r"^pp:rk:(\d+)$", keep=True)
async def pp_cur_rank(call, state):
    i = int(call.data.split(":")[2])
    if i >= len(services.GAME_RANKS) or not (await state.get_data()).get("nick"):
        return await ui.alert(call, "Данные анкеты устарели. Начните заново.")
    await state.update_data(cur=services.GAME_RANKS[i])
    await _pp_rank_screen(call, state, "high")


@cb(r"^pp:hr:(\d+)$", keep=True)
async def pp_high_rank(call, state):
    i = int(call.data.split(":")[2])
    data = await state.get_data()
    if i >= len(services.GAME_RANKS) or not data.get("nick"):
        return await ui.alert(call, "Данные анкеты устарели. Начните заново.")
    await state.update_data(high=services.GAME_RANKS[i], lanes=[])
    await _pp_lanes_screen(call, state)


async def _pp_lanes_screen(event, state):
    data = await state.get_data()
    chosen = data.get("lanes") or []
    await state.set_state("pp:lanes")
    rows = [[ui.B(("✓ " if l in chosen else "") + l, f"pp:ln:{i}", style="success" if l in chosen else "primary")
             for i, l in list(enumerate(services.LANES))[j:j + 3]] for j in range(0, 5, 3)]
    rows.append([ui.B("Готово — сохранить анкету", "pp:done", icon="ok", style="success")])
    rows.append([ui.cancel_btn("tm:home")])
    await ui.show(event, f"{ui.head('sword', 'АНКЕТА · ШАГ 4 ИЗ 4', 'Игровые линии')}\n"
                         f"Ник: <b>{esc(data.get('nick'))}</b> · ранг: <b>{esc(data.get('cur'))}</b> (макс. {esc(data.get('high'))})\n\n"
                         f"{E('note')} Отметьте линии, на которых вы играете (можно несколько), и нажмите «Готово».\n"
                         f"Выбрано: <b>{esc(', '.join(chosen)) if chosen else 'пока ничего'}</b>", rows)


@cb(r"^pp:ln:(\d)$", keep=True)
async def pp_lane_toggle(call, state):
    i = int(call.data.split(":")[2])
    data = await state.get_data()
    if i >= len(services.LANES) or not data.get("nick"):
        return await ui.alert(call, "Данные анкеты устарели. Начните заново.")
    chosen = list(data.get("lanes") or [])
    lane = services.LANES[i]
    chosen.remove(lane) if lane in chosen else chosen.append(lane)
    await state.update_data(lanes=[l for l in services.LANES if l in chosen])
    await _pp_lanes_screen(call, state)


@cb(r"^pp:done$", keep=True)
async def pp_done(call, state):
    data = await state.get_data()
    if not data.get("nick") or not data.get("cur"):
        return await ui.alert(call, "Данные анкеты устарели. Начните заново.")
    if not data.get("lanes"):
        return await ui.alert(call, "Выберите хотя бы одну линию.")
    uid = call.from_user.id
    services.save_profile(uid, data["nick"], data["cur"], data.get("high") or data["cur"], data["lanes"])
    services.log_event(uid, "profile", "Анкета игрока обновлена", f"Ник {data['nick']}, ранг {data['cur']}.")
    after = data.get("after")
    await state.clear()
    if after and after.startswith("tm:apply:"):
        return await _apply_confirm(call, int(after.split(":")[2]), saved=True)
    prof = services.get_profile(uid)
    await ui.show(call, f"{ui.head('ok', 'АНКЕТА СОХРАНЕНА')}\n{profile_text(prof)}\n\n"
                        f"{E('info')} Теперь вы можете подавать заявки в команды — капитан увидит эти данные.",
                  [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")], [ui.back_btn("tm:home", "Команды")]])


# ───────────────────────── заявка в команду ─────────────────────────

async def _apply_confirm(event, tid: int, saved: bool = False):
    t = services.get_team(tid)
    uid = event.from_user.id
    prof = services.get_profile(uid)
    cap = services.team_captain(tid)
    cap_user = services.get_user(cap["user_id"]) if cap else None
    note = f"{E('ok')} Анкета сохранена.\n\n" if saved else ""
    await ui.show(event, (
        f"{ui.head('fire', 'ЗАЯВКА В КОМАНДУ')}\n{note}"
        f"Команда: <b>{team_title(t)}</b>\nКапитан: <b>{esc(cap_user['full_name']) if cap_user else '—'}</b>\n\n"
        f"{E('profile')} <b>Ваша анкета, которую увидит капитан:</b>\n{profile_text(prof)}\n\n"
        f"{E('info')} Капитан получит заявку и примет решение. После одобрения вы получите ссылку на чат команды."),
        [[ui.B("Отправить заявку", f"tm:send:{tid}", icon="ok", style="success")],
         [ui.B("Изменить анкету", f"pp:edit_for:{tid}", icon="edit"), ui.back_btn(f"tm:view:{tid}", "Назад")]])


@cb(r"^tm:apply:(\d+)$")
async def team_apply(call, state):
    tid = int(call.data.split(":")[2])
    uid = call.from_user.id
    t = services.get_team(tid)
    if not t or t["status"] != "approved":
        return await ui.alert(call, "Эта команда недоступна.")
    if services.user_team(uid):
        return await ui.alert(call, "Вы уже состоите в команде. Чтобы вступить в другую, сначала покиньте текущую.")
    if not t["recruitment"]:
        return await ui.alert(call, "Набор в эту команду закрыт капитаном.")
    prof = services.get_profile(uid)
    if not prof or not prof["game_nick"]:
        await state.update_data(after=f"tm:apply:{tid}")
        return await _pp_nick_screen(call, state, f"tm:apply:{tid}")
    await _apply_confirm(call, tid)


@cb(r"^pp:edit_for:(\d+)$")
async def pp_edit_for(call, state):
    tid = int(call.data.split(":")[2])
    await _pp_nick_screen(call, state, f"tm:apply:{tid}")


@cb(r"^tm:send:(\d+)$")
async def team_send_request(call, state):
    tid = int(call.data.split(":")[2])
    uid = call.from_user.id
    rid = services.request_join(tid, uid)
    t = services.get_team(tid)
    services.log_event(uid, "team_request", f"Заявка в команду «{t['name']}»", f"Заявка #{rid} отправлена капитану.")
    await _notify_captain(rid)
    await ui.show(call, (
        f"{ui.head('ok', 'ЗАЯВКА ОТПРАВЛЕНА КАПИТАНУ')}\n"
        f"{E('team')} Команда: <b>{team_title(t)}</b>\n{E('pin')} Заявка: <b>#{rid}</b>\n{E('clock')} Статус: <b>на рассмотрении</b>\n\n"
        f"{E('info')} <b>Что дальше:</b>\n"
        "• Капитан получил вашу анкету и скоро ответит.\n"
        "• При принятии бот пришлёт вам сообщение со ссылкой на чат команды.\n"
        "• Пока заявка рассматривается, вы можете искать другие команды — при принятии остальные заявки аннулируются."),
        [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")], [ui.home_btn()]])


def _request_card(req, applicant, team, prof_text: str) -> str:
    return (f"{ui.head('fire', 'ЗАЯВКА В КОМАНДУ', '#' + str(req['id']))}\n"
            f"{E('team')} Команда: <b>{team_title(team)}</b> · игроков {services.team_member_count(team['id'])}/{config.TEAM_MAX_MEMBERS}\n"
            f"{E('profile')} Игрок: {user_label(applicant)}\n"
            f"{E('rank')} Ранг PERC: <b>{esc(applicant['rank'])}</b> · турниров {applicant['tournaments']} · побед {applicant['wins']}\n\n"
            f"{E('note')} <b>Анкета:</b>\n{esc(req['profile'])}")


async def _notify_captain(rid: int) -> None:
    req = services.get_join_request(rid)
    team = services.get_team(req["team_id"])
    applicant = services.get_user(req["user_id"])
    await ui.notify(req["owner_id"], _request_card(req, applicant, team, req["profile"]) +
                    f"\n\n{E('info')} Примите или отклоните игрока — он получит уведомление.",
                    [[ui.B("Принять", f"tm:rqy:{rid}", icon="ok", style="success"), ui.B("Отклонить", f"tm:rqn:{rid}", icon="no", style="danger")],
                     [ui.B("Мои заявки в команду", f"tm:rqs:{team['id']}", icon="note")]])


@cb(r"^tm:rqs:(\d+)$")
async def requests_list(call, state):
    tid = int(call.data.split(":")[2])
    team = services.get_team(tid)
    cap = services.team_captain(tid)
    if not team or not cap or cap["user_id"] != call.from_user.id:
        return await ui.alert(call, "Заявки видит только капитан команды.")
    reqs = services.pending_join_requests(tid)
    if not reqs:
        return await ui.show(call, f"{ui.head('note', 'ЗАЯВКИ В КОМАНДУ')}\n{E('ok')} Новых заявок нет — все игроки обработаны.\n\n"
                                   f"Включите набор и поделитесь пригласительной ссылкой, чтобы получать новых игроков.",
                             [[ui.B("Пригласительная ссылка", f"tm:link:{tid}", icon="link", style="primary")], [ui.back_btn("tm:mine", "Моя команда")]])
    lines = [f"{E('profile')} <b>{esc(r['full_name'])}</b> {uname(r['username'])} · заявка #{r['id']}" for r in reqs]
    rows = [[ui.B(f"{r['full_name']}"[:28] + f" · #{r['id']}", f"tm:rq:{r['id']}", icon="profile", style="primary")] for r in reqs[:8]]
    rows.append([ui.back_btn("tm:mine", "Моя команда")])
    await ui.show(call, f"{ui.head('note', 'ЗАЯВКИ В КОМАНДУ', f'Ожидают решения: {len(reqs)}')}\n\n" + "\n".join(lines), rows)


@cb(r"^tm:rq:(\d+)$")
async def request_view(call, state):
    rid = int(call.data.split(":")[2])
    req = services.get_join_request(rid)
    cap = services.team_captain(req["team_id"]) if req else None
    if not req or not cap or cap["user_id"] != call.from_user.id:
        return await ui.alert(call, "Заявка не найдена или вам недоступна.")
    team = services.get_team(req["team_id"])
    applicant = services.get_user(req["user_id"])
    rows = []
    if req["status"] == "pending":
        rows.append([ui.B("Принять", f"tm:rqy:{rid}", icon="ok", style="success"), ui.B("Отклонить", f"tm:rqn:{rid}", icon="no", style="danger")])
    rows.append([ui.back_btn(f"tm:rqs:{team['id']}", "К списку")])
    await ui.show(call, _request_card(req, applicant, team, req["profile"]) + f"\n\nСтатус: {ui.status(req['status'])}", rows)


@cb(r"^tm:rqy:(\d+)$")
async def request_accept(call, state):
    rid = int(call.data.split(":")[2])
    req, team = services.resolve_join(rid, call.from_user.id, True)
    applicant = services.get_user(req["user_id"])
    link = team["chat_link"]
    services.log_event(req["user_id"], "team_request", f"Вы приняты в команду «{team['name']}»", f"Капитан одобрил заявку #{rid}.")
    cap_user = services.get_user(call.from_user.id)
    rows = []
    if link:
        rows.append([ui.B("Открыть чат команды", url=link, icon="chat", style="success")])
    rows.append([ui.B("Моя команда", "tm:mine", icon="team", style="primary"), ui.home_btn("Меню")])
    await ui.notify(req["user_id"], (
        f"{ui.head('ok', 'ВЫ ПРИНЯТЫ В КОМАНДУ')}\n"
        f"{E('team')} Команда: <b>{team_title(team)}</b>\n"
        f"{E('crown')} Капитан: <b>{esc(cap_user['full_name'])}</b> {uname(cap_user['username'])}\n"
        f"{E('ok')} Статус заявки #{rid}: <b>одобрена</b>\n"
        f"{E('link')} Чат команды: {esc(link) if link else 'ссылку пришлёт капитан'}\n\n"
        f"{E('info')} <b>Что делать дальше:</b>\n"
        "1. Вступите в чат команды по кнопке ниже и представьтесь капитану.\n"
        "2. Договоритесь о тренировках и составе на ближайший турнир.\n"
        "3. Следите за турнирами в разделе «Турниры» — заявку на участие подаёт капитан."), rows)
    await ui.show(call, (
        f"{ui.head('ok', 'ИГРОК ПРИНЯТ')}\n"
        f"{E('profile')} {user_label(applicant)} теперь в команде <b>{team_title(team)}</b>.\n"
        f"{E('team')} Игроков: {services.team_member_count(team['id'])}/{config.TEAM_MAX_MEMBERS}\n\n"
        "Мы отправили игроку сообщение со ссылкой на чат команды."),
        [[ui.B("Состав", f"tm:roster:{team['id']}", icon="team", style="primary")], [ui.B("Другие заявки", f"tm:rqs:{team['id']}", icon="note")]])


@cb(r"^tm:rqn:(\d+)$")
async def request_decline(call, state):
    rid = int(call.data.split(":")[2])
    req, _ = services.resolve_join(rid, call.from_user.id, False)
    applicant = services.get_user(req["user_id"])
    services.log_event(req["user_id"], "team_request", f"Заявка в «{req['team_name']}» отклонена", f"Капитан отклонил заявку #{rid}.")
    await ui.notify(req["user_id"], (
        f"{ui.head('no', 'ЗАЯВКА ОТКЛОНЕНА')}\n"
        f"{E('team')} Команда: <b>{esc(req['team_name'])}</b>\n{E('pin')} Заявка: <b>#{rid}</b> — капитан отклонил её.\n\n"
        f"{E('info')} Это не повод расстраиваться: в каталоге есть другие команды, а свою можно создать самостоятельно."),
        [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")], [ui.home_btn()]])
    await ui.show(call, (f"{ui.head('no', 'ЗАЯВКА ОТКЛОНЕНА')}\nЗаявка #{rid} от {user_label(applicant)} отклонена. "
                         "Игрок получил уведомление."),
                  [[ui.B("Другие заявки", f"tm:rqs:{req['team_id']}", icon="note")], [ui.home_btn()]])


# ───────────────────────── моя команда ─────────────────────────

@cb(r"^tm:mine$")
async def my_team(call, state):
    uid = call.from_user.id
    team = services.user_team(uid)
    if not team:
        pend = services.pending_team_of(uid)
        if pend:
            return await ui.show(call, (f"{ui.head('clock', 'ЗАЯВКА НА СОЗДАНИЕ')}\nКоманда <b>{team_title(pend)}</b> (#{pend['id']}) ожидает решения "
                                        "администратора. Мы пришлём уведомление сразу после проверки."), [[ui.back_btn("tm:home", "Команды")]])
        return await ui.show(call, (f"{ui.head('team', 'МОЯ КОМАНДА')}\nВы пока не состоите в команде."),
                             [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary"), ui.B("Создать", "tm:create", icon="plus", style="primary")],
                              [ui.back_btn("tm:home", "Команды")]])
    tid = team["id"]
    is_cap = team["my_role"] == "captain"
    count = services.team_member_count(tid)
    rows = []
    if team["chat_link"]:
        rows.append([ui.B("Чат команды", url=team["chat_link"], icon="chat", style="success")])
    rows.append([ui.B("Состав и профили", f"tm:roster:{tid}", icon="team", style="primary")])
    if is_cap:
        pending = len(services.pending_join_requests(tid))
        rows.append([ui.B(f"Заявки игроков ({pending})", f"tm:rqs:{tid}", icon="note", style="primary")])
        rows.append([ui.B("Набор: закрыть" if team["recruitment"] else "Набор: открыть", f"tm:recruit:{tid}", icon="lock" if team["recruitment"] else "ok"),
                     ui.B("Пригласительная ссылка", f"tm:link:{tid}", icon="link")])
        rows.append([ui.B("Поиск игроков", "lfg:home", icon="megaphone", style="primary"), ui.B("Заявка на турнир", "t:list:0", icon="trophy", style="primary")])
        rows.append([ui.B("Распустить команду", f"tm:dis:{tid}", icon="trash", style="danger")])
    else:
        rows.append([ui.B("Покинуть команду", f"tm:lv:{tid}", icon="door", style="danger")])
    rows.append([ui.back_btn("tm:home", "Команды"), ui.home_btn("Меню")])
    cap = services.team_captain(tid)
    cap_user = services.get_user(cap["user_id"]) if cap else None
    await ui.show(call, (
        f"{ui.head('team', team_title(team), 'Ваша команда')}\n"
        f"{E('note')} {esc(team['description'])}\n\n"
        f"{E('crown')} Капитан: <b>{esc(cap_user['full_name']) if cap_user else '—'}</b> {uname(cap_user['username']) if cap_user else ''}\n"
        f"{E('profile')} Ваша роль: <b>{'капитан' if is_cap else 'игрок'}</b>\n"
        f"{E('team')} Игроков: <b>{count}/{config.TEAM_MAX_MEMBERS}</b> · набор <b>{'открыт' if team['recruitment'] else 'закрыт'}</b>\n"
        f"{E('trophy')} Турниров: <b>{team['tournaments']}</b> · побед: <b>{team['wins']}</b> · призовые: <b>{money(team['prize_total'])}</b>\n"
        f"{E('link')} Чат команды: {esc(team['chat_link']) if team['chat_link'] else 'не задан'}"), rows)


@cb(r"^tm:link:(\d+)$")
async def team_link(call, state):
    tid = int(call.data.split(":")[2])
    cap = services.team_captain(tid)
    team = services.get_team(tid)
    if not team or not cap or cap["user_id"] != call.from_user.id:
        return await ui.alert(call, "Ссылку команды видит только капитан.")
    await ui.show(call, (
        f"{ui.head('link', 'ССЫЛКА КОМАНДЫ')}\n"
        f"Команда: <b>{team_title(team)}</b>\n\n"
        f"{E('link')} Пригласительная ссылка для вступления:\n<code>{invite_link(tid)}</code>\n\n"
        f"{E('info')} <b>Как это работает:</b>\n"
        "• Игрок открывает ссылку, проходит проверку подписок и видит карточку вашей команды.\n"
        "• Он отправляет заявку — вы получаете её с анкетой и принимаете или отклоняете.\n"
        "• Это <b>командная</b> ссылка. Она не связана с вашей личной реферальной ссылкой из раздела «Рефералы» и не приносит наград.\n\n"
        f"Набор сейчас: <b>{'открыт' if team['recruitment'] else 'закрыт'}</b>."),
        [[ui.back_btn("tm:mine", "Моя команда")]])


@cb(r"^tm:recruit:(\d+)$")
async def recruit_toggle(call, state):
    tid = int(call.data.split(":")[2])
    new = services.toggle_recruitment(tid, call.from_user.id)
    await ui.toast(call, "Набор открыт" if new else "Набор закрыт")
    await my_team(call, state)


# ───────────────────────── исключение / выход / роспуск ─────────────────────────

@cb(r"^tm:kick:(\d+):(\d+)$")
async def kick_ask(call, state):
    _, _, tid_s, uid_s = call.data.split(":")
    tid, puid = int(tid_s), int(uid_s)
    cap = services.team_captain(tid)
    if not cap or cap["user_id"] != call.from_user.id:
        return await ui.alert(call, "Управлять составом может только капитан.")
    u = services.get_user(puid)
    await ui.show(call, (f"{ui.head('warn', 'ИСКЛЮЧЕНИЕ ИЗ КОМАНДЫ')}\nИсключить игрока {user_label(u)} из команды?\n\n"
                         "Игрок получит уведомление и сможет вступить в другую команду."),
                  [[ui.B("Да, исключить", f"tm:kickok:{tid}:{puid}", icon="trash", style="danger")],
                   [ui.back_btn(f"tm:pl:{tid}:{puid}", "Отмена")]])


@cb(r"^tm:kickok:(\d+):(\d+)$")
async def kick_do(call, state):
    _, _, tid_s, uid_s = call.data.split(":")
    tid, puid = int(tid_s), int(uid_s)
    team = services.kick_member(tid, call.from_user.id, puid)
    services.log_event(puid, "team", f"Вас исключили из команды «{team['name']}»", "Решение капитана.")
    await ui.notify(puid, (f"{ui.head('no', 'ВЫ ИСКЛЮЧЕНЫ ИЗ КОМАНДЫ')}\nКапитан исключил вас из команды <b>{team_title(team)}</b>.\n\n"
                           f"{E('info')} Вы можете найти другую команду или создать свою."),
                    [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")], [ui.home_btn()]])
    await ui.show(call, f"{ui.head('ok', 'ИГРОК ИСКЛЮЧЁН')}\nИгрок удалён из состава <b>{team_title(team)}</b> и уведомлён.",
                  [[ui.B("Состав", f"tm:roster:{tid}", icon="team", style="primary")]])


@cb(r"^tm:lv:(\d+)$")
async def leave_ask(call, state):
    tid = int(call.data.split(":")[2])
    team = services.user_team(call.from_user.id)
    if not team or team["id"] != tid:
        return await ui.alert(call, "Вы не состоите в этой команде.")
    if team["my_role"] == "captain":
        return await ui.alert(call, "Капитан не может покинуть команду — распустите её или обратитесь в поддержку для передачи капитанства.")
    await ui.show(call, (f"{ui.head('warn', 'ВЫХОД ИЗ КОМАНДЫ')}\nВы уверены, что хотите покинуть команду <b>{team_title(team)}</b>?\n\n"
                         "Капитан получит уведомление. Чтобы вернуться, понадобится новая заявка."),
                  [[ui.B("Да, покинуть", f"tm:lvok:{tid}", icon="door", style="danger")], [ui.back_btn("tm:mine", "Остаться")]])


@cb(r"^tm:lvok:(\d+)$")
async def leave_do(call, state):
    tid = int(call.data.split(":")[2])
    uid = call.from_user.id
    team = services.leave_team(tid, uid)
    services.log_event(uid, "team", f"Вы покинули команду «{team['name']}»", "")
    cap = services.team_captain(tid)
    if cap:
        await ui.notify(cap["user_id"], f"{ui.head('door', 'ИГРОК ПОКИНУЛ КОМАНДУ')}\n{user_label(services.get_user(uid))} вышел из команды "
                                        f"<b>{team_title(team)}</b>. В составе осталось {services.team_member_count(tid)}/{config.TEAM_MAX_MEMBERS}.",
                        [[ui.B("Состав", f"tm:roster:{tid}", icon="team", style="primary")]])
    await ui.show(call, f"{ui.head('ok', 'ВЫ ПОКИНУЛИ КОМАНДУ')}\nВы больше не состоите в <b>{team_title(team)}</b>. Можно искать новую команду.",
                  [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")], [ui.home_btn()]])


@cb(r"^tm:dis:(\d+)$")
async def disband_ask(call, state):
    tid = int(call.data.split(":")[2])
    team = services.user_team(call.from_user.id)
    if not team or team["id"] != tid or team["my_role"] != "captain":
        return await ui.alert(call, "Распустить команду может только её капитан.")
    await ui.show(call, (f"{ui.head('warn', 'РОСПУСК КОМАНДЫ')}\nВы собираетесь распустить <b>{team_title(team)}</b>.\n\n"
                         f"{E('warn')} Все {services.team_member_count(tid)} игроков будут исключены, команда пропадёт из каталога, "
                         "ожидающие заявки аннулируются. Действие необратимо."),
                  [[ui.B("Да, распустить", f"tm:disok:{tid}", icon="trash", style="danger")], [ui.back_btn("tm:mine", "Отмена")]])


@cb(r"^tm:disok:(\d+)$")
async def disband_do(call, state):
    tid = int(call.data.split(":")[2])
    team, ids = services.disband_team(tid, call.from_user.id)
    for uid in ids:
        services.log_event(uid, "team", f"Команда «{team['name']}» распущена", "")
        if uid != call.from_user.id:
            await ui.notify(uid, f"{ui.head('trash', 'КОМАНДА РАСПУЩЕНА')}\nКапитан распустил команду <b>{team_title(team)}</b>. "
                                 "Вы можете найти новую команду или создать свою.",
                            [[ui.B("Поиск команд", "tm:search:0", icon="search", style="primary")]])
    await ui.show(call, f"{ui.head('ok', 'КОМАНДА РАСПУЩЕНА')}\n<b>{team_title(team)}</b> закрыта, игроки ({len(ids) - 1}) уведомлены.",
                  [[ui.B("Команды", "tm:home", icon="team", style="primary")], [ui.home_btn()]])


# ───────────────────────── создание команды ─────────────────────────

def _create_head(step: int, sub: str) -> str:
    return ui.head("plus", f"СОЗДАНИЕ КОМАНДЫ · ШАГ {step} ИЗ 3", sub)


@cb(r"^tm:create$")
async def create_start(call, state):
    uid = call.from_user.id
    if services.user_team(uid):
        return await ui.alert(call, "Вы уже состоите в команде. Чтобы создать новую, сначала покиньте или распустите текущую.")
    if services.pending_team_of(uid):
        return await ui.alert(call, "У вас уже есть заявка на создание команды — дождитесь решения администратора.")
    await state.set_state("team:name")
    await ui.show(call, (f"{_create_head(1, 'Название')}\n{E('note')} Отправьте <b>название команды</b> (3–32 символа).\n\n"
                         f"{E('info')} Заявка уйдёт администратору. После одобрения вы получите ссылку на чат команды и личную "
                         "пригласительную ссылку для игроков."), [[ui.cancel_btn("tm:home")]])


@msg("team:name")
async def create_name(message, state):
    try:
        name = services.check_team_name(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{_create_head(1, 'Название')}\n{E('warn')} {esc(exc)}\n\nОтправьте другое название.", [[ui.cancel_btn("tm:home")]])
    await state.update_data(name=name)
    await state.set_state("team:tag")
    await ui.show(message, (f"{_create_head(2, 'Тег')}\nНазвание: <b>{esc(name)}</b>\n\n{E('note')} Отправьте <b>тег</b> команды: 2–5 символов, "
                            "буквы и цифры (например, <code>PERC</code>). Он показывается в квадратных скобках рядом с названием."),
                  [[ui.cancel_btn("tm:home")]])


@msg("team:tag")
async def create_tag(message, state):
    data = await state.get_data()
    try:
        tag = services.check_team_tag(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{_create_head(2, 'Тег')}\nНазвание: <b>{esc(data.get('name'))}</b>\n\n{E('warn')} {esc(exc)}\n\nОтправьте другой тег.",
                             [[ui.cancel_btn("tm:home")]])
    await state.update_data(tag=tag)
    await state.set_state("team:desc")
    await ui.show(message, (f"{_create_head(3, 'Описание')}\nНазвание: <b>{esc(data.get('name'))}</b> [{esc(tag)}]\n\n"
                            f"{E('note')} Отправьте <b>описание</b> команды (10–500 символов): цели, уровень игры, каких игроков ищете."),
                  [[ui.cancel_btn("tm:home")]])


@msg("team:desc")
async def create_desc(message, state):
    data = await state.get_data()
    desc = (message.text or "").strip()
    if not 10 <= len(desc) <= 500:
        return await ui.show(message, (f"{_create_head(3, 'Описание')}\n{E('warn')} Описание должно быть от 10 до 500 символов "
                                       f"(сейчас {len(desc)}). Отправьте текст ещё раз."), [[ui.cancel_btn("tm:home")]])
    await state.update_data(desc=desc)
    await ui.show(message, (
        f"{ui.head('ok', 'ПРОВЕРЬТЕ ЗАЯВКУ НА КОМАНДУ')}\n"
        f"{E('team')} Название: <b>{esc(data['name'])}</b>\n{E('pin')} Тег: <b>{esc(data['tag'])}</b>\n"
        f"{E('crown')} Капитан: {user_label(services.get_user(message.from_user.id))}\n\n{E('note')} {esc(desc)}\n\n"
        f"{E('info')} Заявка будет отправлена администратору. Одобрение — после проверки, вы получите уведомление."),
        [[ui.B("Отправить администратору", "tm:cfm", icon="ok", style="success")],
         [ui.B("Начать заново", "tm:create", icon="edit"), ui.cancel_btn("tm:home")]])


@cb(r"^tm:cfm$", keep=True)
async def create_confirm(call, state):
    from .admin import notify_new_team
    data = await state.get_data()
    if not all(data.get(k) for k in ("name", "tag", "desc")):
        return await ui.alert(call, "Данные заявки устарели. Начните создание команды заново.")
    tid = services.create_team_request(call.from_user.id, data["name"], data["tag"], data["desc"])
    await state.clear()
    services.log_event(call.from_user.id, "team", f"Заявка на создание команды «{data['name']}»", f"Заявка #{tid} отправлена администратору.")
    await notify_new_team(tid)
    await ui.show(call, (
        f"{ui.head('ok', 'ЗАЯВКА ОТПРАВЛЕНА')}\n"
        f"{E('team')} Команда: <b>{esc(data['name'])}</b> [{esc(data['tag'])}]\n{E('pin')} Заявка: <b>#{tid}</b>\n"
        f"{E('clock')} Статус: <b>на рассмотрении</b>\n\n"
        f"{E('info')} <b>Что дальше:</b>\n"
        "1. Администратор проверит заявку.\n"
        "2. При одобрении он укажет ссылку на чат команды — вы получите её в этом боте вместе с пригласительной ссылкой для игроков.\n"
        "3. При отклонении вы увидите причину и сможете подать заявку заново."),
        [[ui.B("Команды", "tm:home", icon="team", style="primary")], [ui.home_btn()]])
