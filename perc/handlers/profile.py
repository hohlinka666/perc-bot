"""Старт, проверка подписок, главное меню (профиль), помощь."""
from __future__ import annotations

import asyncio
import logging

from .. import app, card, config, services, subs, ui
from ..emoji import E
from ..routing import cb, cmd, is_admin, show_gate
from ..util import d, esc, money, uname

log = logging.getLogger("perc.profile")

# ссылка на команду, открытая до прохождения проверки подписок: uid -> team_id
_pending_team: dict[int, int] = {}
# объявление о наборе, открытое по ссылке из чата до проверки подписок: uid -> post_id
_pending_lfg: dict[int, int] = {}
# игрок пришёл из игрового чата (ссылка «Забрать приз»/«Открыть казино»): после проверки подписок открываем казино
_pending_casino: set[int] = set()
# пришёл из магазина пополнить баланс
_pending_topup: set[int] = set()


def menu_rows(uid: int):
    rows = []
    if config.WEBAPP_URL:
        rows.append([ui.B("Открыть приложение", icon="diamond", style="success", web_app=config.WEBAPP_URL)])
    rows += [
        [ui.B("Турниры", "t:list:0", icon="trophy", style="primary"), ui.B("Команды", "tm:home", icon="team", style="primary")],
        [ui.B("Рейтинг", "r:home", icon="rating", style="primary"), ui.B("Баланс", "b:home", icon="card", style="primary")],
        [ui.B("Рефералы", "ref:home", icon="link", style="primary"), ui.B("История", "h:home:0", icon="history", style="primary")],
    ]
    rows.append([ui.B("Поддержка", "s:home", icon="support", style="primary"), ui.B("Отзывы", "rv:home", icon="star", style="primary")])
    rows.append([ui.B("Казино", "cs:home", icon="diamond", style="success"), ui.B("Дуэль на деньги", "wg:home", icon="sword", style="success")])
    if is_admin(uid):
        rows.append([ui.B("Админ-панель", "a:home", icon="admin", style="success")])
    return rows


def profile_text(uid: int) -> str:
    u = services.get_user(uid)
    rank = services.refresh_rank(uid)
    u = services.get_user(uid)
    team = services.user_team(uid)
    nxt = services.next_rank(u["tournaments"], u["wins"])
    if nxt:
        name, need_t, need_w = nxt
        progress = (f"\n{E('chart')} До <b>{name}</b>: турниры {u['tournaments']}/{need_t} · победы {u['wins']}/{need_w}")
    else:
        progress = f"\n{E('crown')} Вы достигли максимального ранга"
    team_line = (f"{E('team')} Команда: <b>{esc(team['name'])}</b>" + (f" [{esc(team['tag'])}]" if team["tag"] else "") +
                 (" · капитан" if team["my_role"] == "captain" else " · игрок")) if team else f"{E('team')} Команда: <b>не состою</b>"
    return (
        f"{ui.head('profile', 'МОЙ ПРОФИЛЬ')}\n"
        f"{E('profile')} <b>{esc(u['full_name'])}</b> · {uname(u['username'])}\n"
        f"{E('id')} PERC ID: <code>{uid}</code>\n"
        f"{E('rank')} Ранг: <b>{rank}</b>{progress}\n"
        f"{team_line}\n"
        f"{E('calendar')} В PERC с: <b>{d(u['created_at'])}</b>\n\n"
        f"{E('game')} Турниров: <b>{u['tournaments']}</b>  ·  {E('trophy')} Побед: <b>{u['wins']}</b>\n"
        f"{E('star')} Призовых мест: <b>{u['prizes']}</b>  ·  {E('money')} Заработано: <b>{money(u['prize_total'])}</b>\n"
        f"{E('card')} Баланс: <b>{money(u['balance'])}</b>  ·  {E('link')} Рефералов: <b>{u['referrals']}</b>"
    )


async def open_home(event, adopt: bool = False) -> None:
    """Главный экран: карточка профиля + меню."""
    uid = event.from_user.id
    text = profile_text(uid)
    path = None
    try:
        u = services.get_user(uid)
        avatar = await card.fetch_avatar(app.bot, uid)
        path = await asyncio.to_thread(card.render_card, u, u["rank"], avatar)
    except Exception:  # noqa: BLE001
        log.exception("Не удалось нарисовать карточку профиля — показываю текстовый профиль")
    await ui.show(event, text, menu_rows(uid), photo=path, adopt=adopt)


async def _after_subscription(event) -> None:
    """Общий шаг после успешной проверки: награда рефереру, отложенная ссылка команды, главный экран."""
    uid = event.from_user.id
    reward = services.confirm_subscription(uid)
    if reward:
        who = f"{esc(reward['name'])}" + (f" (@{esc(reward['username'])})" if reward["username"] else "")
        bonus = (f"\n{E('money')} Вам начислено: <b>{money(reward['bonus'])}</b>" if reward["bonus"] > 0 else "")
        await ui.notify(reward["referrer"],
                        f"{ui.head('link', 'НОВЫЙ РЕФЕРАЛ')}\n"
                        f"{E('ok')} По вашей личной ссылке в PERC зарегистрировался и подтвердил подписки <b>{who}</b>.{bonus}\n\n"
                        f"Статистика и список приглашённых — в разделе «Рефералы».",
                        [[ui.B("Рефералы", "ref:home", icon="link", style="primary")]])
    pid = _pending_lfg.pop(uid, None)
    if pid:
        from .lfg import show_post
        if await show_post(event, pid, adopt=True):
            return
    if uid in _pending_topup:
        _pending_topup.discard(uid)
        await open_home(event, adopt=True)
        await ui.notify(uid, f"{ui.head('card', 'ПОПОЛНЕНИЕ')}\n{E('info')} Баланс общий с магазином алмазов.",
                        [[ui.B("Пополнить баланс", "b:home", icon="card", style="success")]])
        return
    if uid in _pending_casino:
        _pending_casino.discard(uid)
        from .casino import hub
        return await hub(event, None)
    tid = _pending_team.pop(uid, None)
    if tid:
        from .teams import show_team_card
        if await show_team_card(event, tid, adopt=True, via_link=True):
            return
    await open_home(event, adopt=True)


@cmd("start", public=True, upsert=False)
async def start(message, state):
    await state.clear()
    uid = message.from_user.id
    parts = (message.text or "").split(maxsplit=1)
    ref = team_id = None
    if len(parts) > 1:
        payload = parts[1].strip()
        if payload.startswith("ref") and payload[3:].isdigit():
            ref = int(payload[3:])
        elif payload.startswith("team") and payload[4:].isdigit():
            team_id = int(payload[4:])
        elif payload.startswith("lfg") and payload[3:].isdigit():
            _pending_lfg[uid] = int(payload[3:])
        elif payload == "topup":
            _pending_topup.add(uid)
        elif payload == "casino":
            _pending_casino.add(uid)
    _, is_new = services.upsert_user(uid, message.from_user.username, message.from_user.full_name, ref)
    if services.is_banned(uid):
        return await ui.show(message, f"{E('lock')} <b>Доступ ограничен</b>\n\nВаш аккаунт ограничен администрацией PERC. "
                                      "Если вы считаете это ошибкой — напишите в чат игроков.",
                             [[ui.B("Открыть чат", url=config.CHAT_URL, icon="chat")]])
    if team_id:
        _pending_team[uid] = team_id
    if not is_admin(uid):
        try:
            ok, missing = await subs.check(uid)
        except subs.SubCheckError:
            return await show_gate(message, [], error=True)
        if not ok:
            return await show_gate(message, missing)
    await _after_subscription(message)


@cb(r"^sub:check$", public=True)
async def check_sub(call, state):
    uid = call.from_user.id
    if services.is_banned(uid):
        return await ui.alert(call, "Ваш аккаунт ограничен администрацией PERC.")
    if is_admin(uid):
        ok, missing = True, []
    else:
        try:
            ok, missing = await subs.check(uid, force=True)
        except subs.SubCheckError:
            return await ui.alert(call, "Telegram не ответил при проверке. Подождите пару секунд и нажмите кнопку ещё раз.")
    if not ok:
        names = []
        if "channel" in missing:
            names.append(f"канал {config.CHANNEL}")
        if "chat" in missing:
            names.append(f"чат {config.CHAT}")
        await ui.alert(call, "Подписка пока не найдена: " + " и ".join(names) +
                       ". Выполните условие и нажмите «Проверить подписку» снова.")
        return await show_gate(call, missing)
    await ui.toast(call, "Подписка подтверждена — добро пожаловать в PERC!")
    await _after_subscription(call)


@cb(r"^home$")
async def home_cb(call, state):
    await open_home(call, adopt=True)


@cmd("menu", "profile")
async def menu_cmd(message, state):
    await state.clear()
    await open_home(message)


@cb(r"^noop$", public=True, keep=True)
async def noop(call, state):
    return None


@cmd("help", public=True)
async def help_cmd(message, state):
    admin_part = (f"\n\n{E('admin')} <b>Для администраторов</b>\n/admin — панель управления\n"
                  "/pay ID СУММА причина — начислить или списать баланс\n"
                  "/chatlink ID ссылка — изменить чат команды\n"
                  "/match ID | Название | Соперник | Время — добавить матч игроку\n"
                  "/emojis — состояние premium-эмодзи") if is_admin(message.from_user.id) else ""
    await ui.show(message,
        f"{ui.head('info', 'ПОМОЩЬ')}\n"
        "PERC — турниры по Mobile Legends: регистрация, команды, рейтинг и призовые в одном боте.\n\n"
        f"{E('violet')} /start — открыть профиль и главное меню\n"
        f"{E('violet')} /menu — вернуться в главное меню\n"
        f"{E('violet')} /help — эта справка\n\n"
        f"{E('info')} <b>Как это работает</b>\n"
        "• Все разделы открываются кнопками — бот редактирует одно сообщение и не засоряет чат.\n"
        "• Если вы начали вводить данные и передумали — просто нажмите любую кнопку меню.\n"
        "• Вопросы и проблемы — раздел «Поддержка»."
        + admin_part,
        [[ui.home_btn()]])
