"""Поиск игроков: капитан создаёт объявление, публикует его в чат PERC; игроки жмут «Вступить» и подают заявку капитану."""
from __future__ import annotations

import logging

from .. import app, config, lfg, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import esc, uname

log = logging.getLogger("perc.lfg")


def post_text(post, team, captain) -> str:
    """Текст объявления — одинаковый в предпросмотре и в чате."""
    tag = f" [{esc(team['tag'])}]" if team["tag"] else ""
    req = f"\n{E('note')} <b>Требования:</b> {esc(post['requirements'])}" if post["requirements"] else ""
    cap = f"{esc(captain['full_name'])} {uname(captain['username'])}" if captain else "—"
    return (f"{ui.head('megaphone', 'ИЩЕМ ИГРОКОВ')}\n"
            f"{E('fire')} <b>{esc(post['title'])}</b>\n"
            f"{E('team')} Команда: <b>{esc(team['name'])}</b>{tag} · игроков {services.team_member_count(team['id'])}/{config.TEAM_MAX_MEMBERS}\n"
            f"{E('sword')} <b>Позиции:</b> {esc(post['positions'])}{req}\n"
            f"{E('crown')} Капитан: {cap}")


def _captain_team(uid: int):
    team = services.user_team(uid)
    if not team or team["my_role"] != "captain":
        raise services.ServiceError("Объявление может создать только капитан одобренной команды.")
    return team


# ───────────────────────── главный экран ─────────────────────────

@cb(r"^lfg:home$")
async def lfg_home(call, state):
    team = _captain_team(call.from_user.id)
    cur = lfg.team_active_post(team["id"])
    if cur:
        text = (f"{ui.head('megaphone', 'ПОИСК ИГРОКОВ')}\n{E('ok')} У вас уже опубликовано объявление <b>#{cur['id']}</b>:\n\n"
                f"{post_text(cur, team, services.get_user(call.from_user.id))}\n\n"
                f"{E('info')} Заявки игроков приходят вам в бот — принимайте или отклоняйте их. Когда состав будет собран, закройте объявление.")
        rows = [[ui.B("Закрыть объявление", f"lfg:close:{cur['id']}", icon="lock", style="danger")],
                [ui.B("Заявки игроков", f"tm:rqs:{team['id']}", icon="note", style="primary")]]
    else:
        text = (f"{ui.head('megaphone', 'ПОИСК ИГРОКОВ')}\n"
                "Создайте объявление — бот опубликует его в чате игроков с кнопкой «Вступить».\n\n"
                f"{E('info')} <b>Как это работает</b>\n1. Укажите название, нужные позиции и требования.\n2. Проверьте предпросмотр.\n"
                f"3. Объявление появится в чате {esc(config.CHAT)}.\n4. Заявки от игроков придут вам сюда — вы решаете, кого принять.")
        rows = [[ui.B("Создать объявление", "lfg:new", icon="plus", style="success")]]
    rows.append([ui.back_btn("tm:mine", "Моя команда"), ui.home_btn("Меню")])
    await ui.show(call, text, rows)


@cb(r"^lfg:new$")
async def lfg_new(call, state):
    team = _captain_team(call.from_user.id)
    if lfg.team_active_post(team["id"]):
        raise services.ServiceError("У команды уже есть опубликованное объявление. Сначала закройте его.")
    await state.set_state("lfg:title")
    await ui.show(call, (f"{ui.head('megaphone', 'НОВОЕ ОБЪЯВЛЕНИЕ', 'Шаг 1 из 3')}\n{E('note')} Напишите <b>название объявления</b> "
                         "(3–60 символов), например «Ищем мидера в стак»."), [[ui.cancel_btn("lfg:home")]])


@msg("lfg:title")
async def lfg_title(message, state):
    try:
        title = lfg.check_title(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('megaphone', 'НОВОЕ ОБЪЯВЛЕНИЕ', 'Шаг 1 из 3')}\n{E('warn')} {esc(exc)}", [[ui.cancel_btn("lfg:home")]])
    await state.update_data(title=title, pos=[])
    await _positions_screen(message, state)


async def _positions_screen(event, state) -> None:
    data = await state.get_data()
    chosen = data.get("pos", [])
    await state.set_state("lfg:pos")
    rows = []
    for i in range(0, len(services.LANES), 3):
        rows.append([ui.B(("✅ " if l in chosen else "") + l, f"lfg:pos:{services.LANES.index(l)}", icon="sword", style="primary" if l in chosen else None)
                     for l in services.LANES[i:i + 3]])
    rows.append([ui.B("Готово", "lfg:posdone", icon="ok", style="success")])
    rows.append([ui.cancel_btn("lfg:home")])
    await ui.show(event, (f"{ui.head('megaphone', 'НОВОЕ ОБЪЯВЛЕНИЕ', 'Шаг 2 из 3')}\n{E('game')} <b>{esc(data.get('title'))}</b>\n\n"
                          f"{E('sword')} Выберите <b>позиции</b>, которые нужны команде (можно несколько), и нажмите «Готово».\n"
                          f"Выбрано: <b>{', '.join(chosen) if chosen else 'пока ничего'}</b>"), rows)


@cb(r"^lfg:pos:(\d)$", keep=True)
async def lfg_pos_toggle(call, state):
    idx = int(call.data.split(":")[2])
    data = await state.get_data()
    if "title" not in data or idx >= len(services.LANES):
        return await ui.alert(call, "Сценарий устарел. Начните заново.")
    lane = services.LANES[idx]
    chosen = list(data.get("pos", []))
    chosen.remove(lane) if lane in chosen else chosen.append(lane)
    await state.update_data(pos=chosen)
    await _positions_screen(call, state)


@cb(r"^lfg:posdone$", keep=True)
async def lfg_pos_done(call, state):
    data = await state.get_data()
    if "title" not in data:
        return await ui.alert(call, "Сценарий устарел. Начните заново.")
    if not data.get("pos"):
        return await ui.alert(call, "Выберите хотя бы одну позицию.")
    await state.set_state("lfg:req")
    await ui.show(call, (f"{ui.head('megaphone', 'НОВОЕ ОБЪЯВЛЕНИЕ', 'Шаг 3 из 3')}\n{E('note')} Напишите <b>требования к игрокам</b> "
                         "(ранг, онлайн, возраст, микрофон…) — до 500 символов. Если требований нет, нажмите «Без требований»."),
                  [[ui.B("Без требований", "lfg:noreq", icon="ok", style="success")], [ui.cancel_btn("lfg:home")]])


async def _preview(event, state, requirements: str) -> None:
    data = await state.get_data()
    team = _captain_team(event.from_user.id)
    await state.update_data(req=requirements)
    post = {"title": data["title"], "positions": ", ".join(p for p in services.LANES if p in data["pos"]), "requirements": requirements}
    await ui.show(event, (f"{ui.head('ok', 'ПРЕДПРОСМОТР')}\nТак объявление увидят в чате {esc(config.CHAT)}:\n\n"
                          f"{post_text(post, team, services.get_user(event.from_user.id))}\n\n"
                          f"{E('info')} Под сообщением будет кнопка «Вступить»."),
                  [[ui.B("Опубликовать в чат", "lfg:pub", icon="megaphone", style="success")],
                   [ui.B("Изменить", "lfg:new", icon="edit"), ui.cancel_btn("lfg:home")]])


@msg("lfg:req")
async def lfg_req(message, state):
    try:
        req = lfg.check_requirements(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('megaphone', 'НОВОЕ ОБЪЯВЛЕНИЕ', 'Шаг 3 из 3')}\n{E('warn')} {esc(exc)}",
                             [[ui.B("Без требований", "lfg:noreq", icon="ok", style="success")], [ui.cancel_btn("lfg:home")]])
    await state.set_state("lfg:preview")
    await _preview(message, state, req)


@cb(r"^lfg:noreq$", keep=True)
async def lfg_noreq(call, state):
    if "title" not in await state.get_data():
        return await ui.alert(call, "Сценарий устарел. Начните заново.")
    await state.set_state("lfg:preview")
    await _preview(call, state, "")


@cb(r"^lfg:pub$", keep=True)
async def lfg_publish(call, state):
    data = await state.get_data()
    if "title" not in data or "req" not in data:
        return await ui.alert(call, "Сценарий устарел. Начните заново.")
    uid = call.from_user.id
    team = _captain_team(uid)
    pid = lfg.create_post(uid, data["title"], data["pos"], data["req"])
    post = lfg.get_post(pid)
    kb = [[ui.B("Вступить", url=f"https://t.me/{app.bot_username}?start=lfg{pid}", icon="fire", style="success")]]
    try:
        sent = await ui.send(config.CHAT, post_text(post, team, services.get_user(uid)), kb)
    except Exception as exc:  # noqa: BLE001
        lfg.discard_post(pid)
        log.warning("Не удалось опубликовать объявление в %s: %s", config.CHAT, exc)
        from .admin import notify_admins
        await notify_admins("lfgfail", pid, (f"{ui.head('warn', 'ОБЪЯВЛЕНИЕ НЕ ОПУБЛИКОВАНО')}\nБот не смог написать в чат {esc(config.CHAT)}: "
                                             f"<code>{esc(str(exc)[:200])}</code>\nДобавьте бота в чат и дайте право отправлять сообщения."), [])
        raise services.ServiceError(f"Бот не смог опубликовать объявление в чате {config.CHAT}. Администраторы уже уведомлены — "
                                    "попробуйте позже.")
    lfg.attach_message(pid, sent.message_id)
    await state.clear()
    services.log_event(uid, "lfg", f"Объявление о наборе #{pid}", f"Опубликовано в чате {config.CHAT}.")
    await ui.show(call, (f"{ui.head('ok', 'ОБЪЯВЛЕНИЕ ОПУБЛИКОВАНО')}\n{E('megaphone')} Объявление <b>#{pid}</b> появилось в чате {esc(config.CHAT)}.\n\n"
                         f"{E('info')} Заявки игроков придут вам в бот — принимайте или отклоняйте. Когда состав будет готов, закройте объявление."),
                  [[ui.B("Заявки игроков", f"tm:rqs:{team['id']}", icon="note", style="primary"), ui.B("Объявление", "lfg:home", icon="megaphone")],
                   [ui.home_btn()]])


# ───────────────────────── закрытие ─────────────────────────

async def close_in_chat(post, note: str = "набор закрыт") -> None:
    """Убирает кнопку «Вступить» из сообщения в чате и помечает набор закрытым."""
    if not post["chat_message_id"]:
        return
    team = services.get_team(post["team_id"])
    cap = services.get_user(post["author_id"])
    text = post_text(post, team, cap) + f"\n\n{E('lock')} <b>Набор закрыт</b>"
    try:
        await app.bot.edit_message_text(chat_id=config.CHAT, message_id=post["chat_message_id"], text=text, parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        try:
            await app.bot.edit_message_text(chat_id=config.CHAT, message_id=post["chat_message_id"],
                                            text=ui.emoji.strip_custom(text), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            log.info("Не удалось пометить объявление закрытым: %s", exc)


@cb(r"^lfg:close:(\d+)$")
async def lfg_close(call, state):
    pid = int(call.data.split(":")[2])
    post = lfg.close_post(pid, call.from_user.id)
    await close_in_chat(post)
    services.log_event(call.from_user.id, "lfg", f"Объявление #{pid} закрыто", "Набор закрыт капитаном.")
    await ui.show(call, f"{ui.head('ok', 'ОБЪЯВЛЕНИЕ ЗАКРЫТО')}\nОбъявление <b>#{pid}</b> закрыто, кнопка «Вступить» убрана из чата.",
                  [[ui.B("Создать новое", "lfg:new", icon="plus", style="primary")], [ui.back_btn("tm:mine", "Моя команда")]])


# ───────────────────────── просмотр игроком (кнопка «Вступить» из чата) ─────────────────────────

async def show_post(event, pid: int, adopt: bool = False) -> bool:
    post = lfg.get_post(pid)
    team = services.get_team(post["team_id"]) if post else None
    if not post or not team or team["status"] != "approved":
        return False
    uid = event.from_user.id
    cap = services.get_user(post["author_id"])
    mine = services.user_team(uid)
    rows = []
    if post["status"] != "published":
        state_line = f"{E('lock')} Набор по этому объявлению закрыт."
    elif mine and mine["id"] == team["id"]:
        state_line = f"{E('ok')} Вы уже в этой команде."
    elif mine:
        state_line = f"{E('info')} Вы уже состоите в другой команде — сначала покиньте её, чтобы вступить."
    elif not team["recruitment"] or services.team_member_count(team["id"]) >= config.TEAM_MAX_MEMBERS:
        state_line = f"{E('lock')} Набор в команду закрыт или состав заполнен."
    else:
        state_line = f"{E('ok')} Идёт набор. Подайте заявку — капитан примет решение, а вы получите уведомление."
        rows.append([ui.B("Подать заявку в команду", f"tm:apply:{team['id']}", icon="fire", style="success")])
    rows.append([ui.B("Профиль команды", f"tm:view:{team['id']}", icon="team"), ui.home_btn("Меню")])
    await ui.show(event, f"{post_text(post, team, cap)}\n\n{state_line}", rows, adopt=adopt)
    return True


@cb(r"^lfg:view:(\d+)$")
async def lfg_view(call, state):
    if not await show_post(call, int(call.data.split(":")[2])):
        await ui.alert(call, "Объявление недоступно: команду могли распустить.")
