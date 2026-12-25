"""Игровой чат (t.me/perclud777): текстовые команды казино и профиля прямо в группе.

Команды (регистр не важен, «/» и @имя_бота необязательны):
    мой профиль · баланс · топ · рейтинг · казино (список команд)
    рулетка [1|5|10]      — бесплатная прокрутка дня; «рулетка 1/5/10» — докрутка за баланс
    орел 50 · решка 50    — «Орёл и решка» на ставку в рублях (можно «все»)
    минер 50              — «Минёр»: поле 5×5 кнопками под сообщением, играть может только его владелец

Правила те же, что в личке и в веб-аппе: ставка — с рублёвого баланса, выигрыш — алмазы 💎, результат выбирает сервер
(``perc.casino`` / ``perc.roulette``). Здесь только разбор команд и оформление ответов в чате.

Обычные разговоры игрой не считаются: сообщение должно целиком быть командой, иначе бот молчит.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
import time

from .. import app, card, casino, config, roulette, services, subs, ui
from ..casino import fmt
from ..emoji import E
from ..routing import group_cb, group_msg, is_admin
from ..util import esc, money, uname

log = logging.getLogger("perc.chatgames")

ROLL_DELAY = 1.1          # пауза «анимации» перед результатом (в тестах обнуляется)
SYMBOLS = ("💎", "🍀", "⭐", "💨", "🔥")

_last_cmd: dict[int, float] = {}          # uid -> время последней игровой команды (антифлуд)


# ───────────────────────── какой чат считается игровым ─────────────────────────

def is_game_chat(chat) -> bool:
    if getattr(chat, "type", "") not in ("group", "supergroup"):
        return False
    if chat.id in config.GAME_CHAT_IDS:
        return True
    return (getattr(chat, "username", None) or "").lower() in config.GAME_CHAT_USERNAMES


# ───────────────────────── разбор команд ─────────────────────────

_PROFILE = {"мой профиль", "профиль", "моя карточка", "profile", "menu", "меню"}
_BALANCE = {"баланс", "мой баланс", "balance"}
_TOP = {"топ", "топ игроков", "топ выигрышей", "top"}
_RATING = {"рейтинг", "рейтинг игроков", "rating"}
_HELP = {"казино", "игры", "команды", "помощь", "help", "casino", "commands"}
_ROULETTE = {"рулетка", "рулетку", "рул", "крутить", "roulette"}
_HEADS = {"орел", "орла", "heads"}
_TAILS = {"решка", "решку", "tails"}
_COIN = {"монетка", "монету", "монета", "coin"}
_MINES = {"минер", "мины", "сапер", "mines"}
_CHATID = {"chatid"}


def _norm(text: str, bot_username: str = "") -> str:
    t = (text or "").strip().lower().replace("ё", "е")
    t = t.lstrip("/")
    t = re.sub(r"^(\S+?)@\w+", r"\1", t)              # «/profile@имя_бота» → «profile»
    t = re.sub(r"[!?.,;:]+$", "", t).strip()
    return re.sub(r"\s+", " ", t)


_ALL = ("все", "всё", "all", "allin", "олл-ин", "алл-ин")
_AMOUNT = re.compile(r"\d{1,6}(?:[.,]\d{1,2})?\s*(?:₽|р|руб\w*|rub)?")


def _is_amount(token: str) -> bool:
    return token.replace("ё", "е") in _ALL or bool(_AMOUNT.fullmatch(token))


def parse(text: str, bot_username: str = "") -> tuple[str, list[str]] | None:
    """Текст сообщения → (команда, аргументы) либо None, если это не команда игрового чата."""
    other = re.match(r"\s*/\w+@(\w+)", text or "")              # «/start@другой_бот» — не нам
    if other and bot_username and other.group(1).lower() != bot_username.lower():
        return None
    t = _norm(text, bot_username)
    if not t or len(t) > 40:
        return None
    if t in _PROFILE:
        return "profile", []
    if t in _BALANCE:
        return "balance", []
    if t in _TOP:
        return "top", []
    if t in _RATING:
        return "rating", []
    if t in _HELP:
        return "help", []
    if t in _CHATID:
        return "chatid", []
    words = t.split(" ")
    head, rest = words[0], words[1:]
    from . import minigames          # здесь, чтобы не было циклического импорта
    extra = minigames.parse(words)
    if extra:
        return extra
    if head in _ROULETTE and len(rest) <= 1:
        n = None
        if rest:
            m = re.fullmatch(r"[x×х]?(1|5|10)[x×х]?", rest[0])      # «5», «x5», «×5»
            if not m:
                return None
            n = m.group(1)
        return "roulette", [n] if n else []
    # «орел» / «решка» без ставки — обычное слово в разговоре, бот молчит; ставка должна быть числом или «все»
    if (head in _HEADS or head in _TAILS) and len(rest) == 1 and _is_amount(rest[0]):
        return "coin", ["h" if head in _HEADS else "t", rest[0]]
    if head in _COIN and len(rest) == 2 and (rest[0] in _HEADS or rest[0] in _TAILS) and _is_amount(rest[1]):
        return "coin", ["h" if rest[0] in _HEADS else "t", rest[1]]
    if head in _MINES and (not rest or (len(rest) == 1 and _is_amount(rest[0]))):
        return "mines", rest
    return None


_AMOUNT_TAIL = re.compile(r"(?:₽|руб\w*|р|rub)$")


def parse_amount(token: str, uid: int) -> float:
    """«50», «50р», «50₽», «все» → ставка в рублях (проверяется на лимиты в casino.parse_bet)."""
    t = (token or "").strip()
    if t.replace("ё", "е") in _ALL:
        bal = services.get_user(uid)["balance"]
        lo, hi = casino.bet_limits()
        return casino.parse_bet(min(hi, float(int(bal))) if bal >= lo else lo)       # «все» — но не больше макс. ставки
    t = _AMOUNT_TAIL.sub("", t).strip()
    return casino.parse_bet(t)


# ───────────────────────── отправка ─────────────────────────

def _reply_params(message_id: int):
    try:
        from aiogram.types import ReplyParameters
        return ReplyParameters(message_id=message_id, allow_sending_without_reply=True)
    except ImportError:    # тесты без aiogram
        return {"message_id": message_id, "allow_sending_without_reply": True}


async def reply(message, text: str, rows=None, *, photo=None):
    """Ответ на сообщение игрока (с premium-эмодзи и автоматическим откатом на обычные)."""
    chat_id, mid = message.chat.id, message.message_id

    async def go(plain: bool):
        markup = ui.render(rows, icons=not plain)
        if photo is not None:
            return await app.bot.send_photo(chat_id=chat_id, photo=ui._photo_input(photo), caption=ui._txt(text, plain),
                                            reply_markup=markup, parse_mode="HTML", reply_parameters=_reply_params(mid))
        return await app.bot.send_message(chat_id=chat_id, text=ui._txt(text, plain), reply_markup=markup,
                                          parse_mode="HTML", reply_parameters=_reply_params(mid))

    try:
        return await ui._try(go)
    except Exception as exc:  # noqa: BLE001
        log.warning("Не удалось ответить в игровом чате %s: %s", chat_id, exc)
        return None


async def _edit(sent, text: str, rows=None) -> bool:
    return sent is not None and await ui.edit_card(sent.chat.id, sent.message_id, text, rows)


def _bot_url(payload: str = "") -> str:
    return f"https://t.me/{app.bot_username}" + (f"?start={payload}" if payload else "")


def _name(u) -> str:
    return f"<b>{esc(u['full_name'] or 'Игрок')}</b>"


def _claim_note(uid: int) -> tuple[str, list]:
    """Подсказка «как получить алмазы» + кнопка в бота, если у игрока есть невостребованные выигрыши."""
    n, total = roulette.unclaimed_total(uid)
    if not n:
        return "", []
    return (f"\n{E('gift')} К выдаче <b>{total} 💎</b>: пришлите боту Game ID и Server ID "
            f"(вывод от {config.ROULETTE_MIN_PAYOUT} 💎)."), [[ui.B(f"Получить {total} 💎", url=_bot_url("casino"), icon="gift", style="success")]]


# ───────────────────────── допуск игрока ─────────────────────────

async def _admit(message) -> bool:
    """Бан и подписки — как в боте. В группе отвечаем коротко и с кнопками, а не «живым экраном»."""
    u = message.from_user
    services.upsert_user(u.id, u.username, u.full_name)
    if is_admin(u.id):
        return True
    if services.is_banned(u.id):
        await reply(message, f"{E('lock')} Ваш аккаунт ограничен администрацией PERC.")
        return False
    try:
        ok, missing = await subs.check(u.id)
    except subs.SubCheckError:
        await reply(message, f"{E('warn')} Не получилось проверить подписку — Telegram не ответил. Повторите команду через пару секунд.")
        return False
    if not ok:
        need = []
        if "channel" in missing:
            need.append(f"канал {esc(config.CHANNEL)}")
        if "chat" in missing:
            need.append(f"чат {esc(config.CHAT)}")
        await reply(message, f"{E('lock')} Чтобы играть, подпишитесь: <b>{' и '.join(need)}</b> — и один раз нажмите «Старт» в боте.",
                    [[ui.B("Канал", url=config.CHANNEL_URL, icon="megaphone"), ui.B("Чат", url=config.CHAT_URL, icon="chat")],
                     [ui.B("Открыть бота", url=_bot_url(), icon="profile", style="primary")]])
        return False
    return True


def _cooldown(uid: int) -> bool:
    """True — слишком часто (команду молча пропускаем)."""
    now = time.monotonic()
    if now - _last_cmd.get(uid, 0.0) < config.GAME_COOLDOWN:
        return True
    _last_cmd[uid] = now
    if len(_last_cmd) > 5000:
        for k in [k for k, v in _last_cmd.items() if now - v > 60]:
            _last_cmd.pop(k, None)
    return False


# ───────────────────────── точка входа ─────────────────────────

@group_msg
async def on_group_message(message, state=None) -> None:
    if not is_game_chat(message.chat):
        return
    u = message.from_user
    if u is None or getattr(u, "is_bot", False) or getattr(message, "sender_chat", None) or getattr(message, "is_automatic_forward", False):
        return
    cmd = parse(message.text or "", app.bot_username)
    if cmd is None:
        return
    name, args = cmd
    try:
        if name == "chatid":
            if is_admin(u.id):
                c = message.chat
                await reply(message, f"ID этого чата: <code>{c.id}</code>\nusername: {('@' + esc(c.username)) if c.username else '—'}\n"
                                     "Добавьте его в <code>GAME_CHAT</code> в .env, если чат без публичного username.")
            return
        if name in ("roulette", "coin", "mines", "case", "solo", "duel", "battle") and _cooldown(u.id):
            return
        if not await _admit(message):
            return
        from . import minigames
        handler = {**minigames.HANDLERS, "profile": _profile, "balance": _balance, "top": _top, "rating": _rating, "help": _help,
                   "roulette": _roulette, "coin": _coin, "mines": _mines}[name]
        await handler(message, args)
    except services.ServiceError as exc:
        await reply(message, f"{E('warn')} {_name_of(message)}, {esc(str(exc))}")
    except Exception:  # noqa: BLE001
        log.exception("Ошибка команды игрового чата: %s", message.text)
        await reply(message, f"{E('warn')} Не получилось выполнить команду из-за внутренней ошибки. Попробуйте ещё раз чуть позже.")


def _name_of(message) -> str:
    return _name(services.get_user(message.from_user.id) or {"full_name": message.from_user.full_name})


# ───────────────────────── профиль, баланс, топ ─────────────────────────

async def _profile(message, args) -> None:
    from .profile import profile_text
    uid = message.from_user.id
    text = profile_text(uid)
    st = casino.user_stats(uid)
    text += f"\n{E('diamond')} Казино: игр <b>{st['games']}</b> · выиграно алмазов <b>{st['diamonds']} 💎</b>"
    note, claim_rows = _claim_note(uid)
    text += note
    rows = claim_rows + [[ui.B("Открыть в боте", url=_bot_url(), icon="profile", style="primary")]]
    path = None
    try:
        u = services.get_user(uid)
        avatar = await card.fetch_avatar(app.bot, uid)
        path = await asyncio.to_thread(card.render_card, u, u["rank"], avatar)
    except Exception:  # noqa: BLE001
        log.info("Карточка профиля для чата не нарисована — отвечаю текстом")
    if path is not None and ui.visible_len(text) > 1024:
        path = None                                              # подпись к фото ограничена 1024 символами
    await reply(message, text, rows, photo=path)


async def _balance(message, args) -> None:
    uid = message.from_user.id
    u = services.get_user(uid)
    note, rows = _claim_note(uid)
    await reply(message, f"{E('card')} {_name(u)}, на балансе: <b>{money(u['balance'])}</b>{note}",
                rows + [[ui.B("Пополнить в боте", url=_bot_url(), icon="download")]])


def _who(r) -> str:
    return esc(r["full_name"] or "Игрок") + (f" ({uname(r['username'])})" if r["username"] else "")


async def _top(message, args) -> None:
    top = casino.top_winners(10)
    if not top:
        return await _send_plain(message, f"{E('info')} Победителей пока нет — станьте первым! Команды: «рулетка», «орел 50», «минер 50».")
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'<b>{i + 1}.</b>'} {_who(r)} — <b>{r['dia']} 💎</b>" for i, r in enumerate(top)]
    await reply(message, f"{ui.head('trophy', 'ТОП ВЫИГРЫШЕЙ', 'Алмазы из рулетки и казино за всё время')}\n\n" + "\n".join(lines))


async def _rating(message, args) -> None:
    top = services.top_players(10)
    if not top:
        return await _send_plain(message, f"{E('info')} Рейтинг турнирных игроков пока пуст — он формируется по итогам турниров.")
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'<b>{i + 1}.</b>'} {_who(r)} — {r['rank']} · побед <b>{r['wins']}</b>" for i, r in enumerate(top)]
    await reply(message, f"{ui.head('rating', 'РЕЙТИНГ ИГРОКОВ', 'По итогам турниров')}\n\n" + "\n".join(lines))


async def _send_plain(message, text: str) -> None:
    await reply(message, text)


async def _help(message, args) -> None:
    lo, hi = casino.bet_limits()
    await reply(message, (
        f"{ui.head('diamond', 'КАЗИНО PERC', 'Команды чата — просто напишите их сообщением')}\n"
        f"{E('profile')} <b>Мой профиль</b> — ваша карточка в боте\n"
        f"{E('card')} <b>Баланс</b> — сколько на счёте\n"
        f"{E('diamond')} <b>Рулетка</b> — бесплатная прокрутка раз в сутки; <b>рулетка 1</b> / <b>5</b> / <b>10</b> — докрутка за баланс\n"
        f"{E('money')} <b>Орел 50</b> или <b>Решка 50</b> — угадайте сторону монеты (ставка {fmt(lo)}–{fmt(hi)} ₽, можно «все»)\n"
        f"{E('fire')} <b>Минер 50</b> — поле 5×5 прямо в чате, открывайте клетки и вовремя забирайте выигрыш\n"
        f"{E('trophy')} <b>Топ</b> — кто выиграл больше всех алмазов · <b>Рейтинг</b> — турнирные игроки\n\n"
        f"{E('info')} Ставки — с баланса бота, выигрыш приходит <b>алмазами 💎</b> (<b>1 💎 = {fmt(casino.diamond_rate())} ₽</b> от выигрыша). "
        "Пополнение, вывод и получение призов — в боте. Играйте ответственно.\n\n"
        f"{E('gift')} <b>Кейсы</b> — список кейсов · <b>кейс 1</b> — открыть · <b>батл 1</b> — против игрока\n\n"
        "<b>Игры с кубиком</b> (50 — ставка в ₽):\n"
        "🎲 <b>кубик 50 чет</b> / нечет / больше / меньше — ×1.85\n"
        "🎲 <b>кубик 50 5</b> — угадать число, ×5.5\n"
        "🎲 <b>дуэль 50</b> — у кого больше, забирает банк минус 5%\n"
        "🏀 <b>баскет 50</b> — попадание ×2.3\n"
        "⚽ <b>футбол 50</b> — гол ×1.5\n"
        "🎯 <b>дартс 50</b> — центр ×4, рядом ×1, дальше ×0.5\n"
        "🎰 <b>слоты 50</b> — 777 ×28, три одинаковых ×10"),
        [[ui.B("Открыть бота", url=_bot_url(), icon="profile", style="primary")]])


# ───────────────────────── рулетка ─────────────────────────

def _reel() -> str:
    return "  ".join(random.choice(SYMBOLS) for _ in range(3))


async def _roulette(message, args) -> None:
    uid = message.from_user.id
    if not roulette.is_enabled():
        return await reply(message, f"{E('lock')} Рулетка сейчас на паузе. Загляните позже.")
    n = int(args[0]) if args else 0
    if not n:
        if roulette.today_spin(uid) is not None or roulette.fund_exhausted():
            p = roulette.pack_price
            hint = (f"\n{E('info')} Докрутка за баланс: <b>рулетка 1</b> — {money(p(1))}, <b>рулетка 5</b> — {money(p(5))}, <b>рулетка 10</b> — {money(p(10))}."
                    if roulette.can_buy(uid) else "")
            if roulette.today_spin(uid) is None:           # фонд бесплатных прокруток исчерпан
                head = f"{E('lock')} Призовой фонд бесплатных прокруток на сегодня закончился. Новая — через <b>{roulette.left_text()}</b>."
            else:
                head = f"{E('clock')} {_name_of(message)}, бесплатная прокрутка сегодня уже использована. Новая — через <b>{roulette.left_text()}</b> (00:00 МСК)."
            return await reply(message, head + hint)
        spins = [roulette.spin(uid)]                       # результат записан ДО «анимации»
    else:
        if not roulette.can_buy(uid):
            return await reply(message, f"{E('warn')} Докрутка откроется после бесплатной прокрутки — сначала напишите «рулетка».")
        spins = roulette.buy_spins(uid, n)
    sent = await reply(message, f"{E('diamond')} {_name_of(message)} крутит рулетку…\n\n<b>{_reel()}</b>")
    try:
        await asyncio.sleep(ROLL_DELAY)
    except Exception:  # noqa: BLE001
        pass
    sm = roulette.summarize(spins)
    note, rows = _claim_note(uid)
    if sm["total"] <= 0:
        body = ("В этот раз без приза. 💨" if sm["n"] == 1 else f"Все {sm['n']} прокруток без приза. 💨") + " Удача любит настойчивых!"
        text = f"{E('minus')} {_name_of(message)}: {body}"
    else:
        if sm["n"] == 1:
            body = f"выпало <b>{sm['total']} 💎</b>!"
        else:
            wins = ", ".join(f"{k} 💎 ×{v}" for k, v in sm["wins"].items())
            body = f"из {sm['n']} прокруток: {wins}. Итого <b>{sm['total']} 💎</b>!"
        text = f"{E('trophy')} {_name_of(message)}: {body}{note}"
    if not await _edit(sent, text, rows):                # не удалось отредактировать — результат нельзя потерять
        await reply(message, text, rows)


# ───────────────────────── орёл и решка ─────────────────────────

async def _coin(message, args) -> None:
    uid = message.from_user.id
    side = args[0]
    if len(args) < 2:
        lo, hi = casino.bet_limits()
        return await reply(message, f"{E('money')} Укажите ставку: <b>орел 50</b> или <b>решка 50</b> (от {fmt(lo)} до {fmt(hi)} ₽, можно «все»).")
    bet = parse_amount(args[1], uid)
    res = casino.coin_flip(uid, bet, side)               # списание, бросок и выплата — одной транзакцией
    sent = await reply(message, f"{E('money')} {_name_of(message)} ставит <b>{money(bet)}</b> на <b>{casino.SIDES[side].lower()}</b>…\n\n<b>🪙</b> Монета в воздухе…")
    try:
        await asyncio.sleep(ROLL_DELAY)
    except Exception:  # noqa: BLE001
        pass
    result = casino.SIDES[res["result"]]
    note, rows = _claim_note(uid)
    if res["win"]:
        text = (f"{E('trophy')} <b>🪙 {result}!</b> {_name_of(message)} угадал(а) и выигрывает <b>{res['diamonds']} 💎</b> (ставка {money(bet)}).\n"
                f"{E('card')} Баланс: <b>{money(res['balance'])}</b>{note}")
    else:
        text = (f"{E('minus')} <b>🪙 {result}.</b> {_name_of(message)}, не угадали — ставка <b>{money(bet)}</b> не сыграла.\n"
                f"{E('card')} Баланс: <b>{money(res['balance'])}</b>")
    if not await _edit(sent, text, rows):                # не удалось отредактировать — результат нельзя потерять
        await reply(message, text, rows)


# ───────────────────────── минёр ─────────────────────────

def _cells(v: dict) -> list:
    rows = []
    for r in range(5):
        row = []
        for c in range(5):
            i = r * 5 + c
            if v["status"] == "active":
                row.append(ui.B("💎", "gm:x") if i in v["open"] else ui.B("▫️", f"gm:o:{v['id']}:{i}"))
            else:
                txt = "💥" if i == v["boom"] else "💣" if i in v["mines"] else "💎" if i in v["open"] else "▫️"
                row.append(ui.B(txt, "gm:x"))
        rows.append(row)
    return rows


def _board(g) -> tuple[str, list]:
    v = casino.mines_view(g)
    u = services.get_user(g["user_id"])
    n = len(v["open"])
    head = f"{E('fire')} <b>МИНЁР</b> · {_name(u)}\n{E('card')} Ставка <b>{money(v['bet'])}</b> · мин <b>{v['m']}</b> · открыто <b>{n}</b>"
    rows = _cells(v)
    if v["status"] == "active":
        if n:
            rows.append([ui.B(f"Забрать {v['diamonds']} 💎 · ×{fmt(v['mult'])}", f"gm:c:{v['id']}", icon="money", style="success")])
            nxt = f" · дальше ×{fmt(v['next'])}" if v["next"] else ""
            body = f"{E('trophy')} Сейчас можно забрать: <b>{v['diamonds']} 💎</b> (×{fmt(v['mult'])}){nxt}"
        else:
            body = f"{E('note')} Откройте первую клетку — она даст ×{fmt(v['next'])}. Играть может только {esc(u['full_name'] or 'владелец')}."
        return f"{head}\n{body}", rows
    note, claim_rows = _claim_note(g["user_id"])
    if v["status"] == "cashed":
        body = f"{E('trophy')} Забрал(а) <b>{v['diamonds']} 💎</b> (×{fmt(v['mult'])}). Баланс: <b>{money(u['balance'])}</b>{note}"
    else:
        body = f"{E('minus')} Мина! Ставка <b>{money(v['bet'])}</b> сгорела. Баланс: <b>{money(u['balance'])}</b>"
    return f"{head}\n{body}", rows + claim_rows


async def _mines(message, args) -> None:
    uid = message.from_user.id
    g = casino.active_mines(uid)
    if g and not args:                                    # «минер» без ставки — вернуть своё поле в ленту чата
        text, rows = _board(g)
        return await reply(message, text, rows)
    if not args:
        lo, hi = casino.bet_limits()
        return await reply(message, f"{E('fire')} Укажите ставку: <b>минер 50</b> (от {fmt(lo)} до {fmt(hi)} ₽, можно «все»). "
                                    f"Мин на поле: {casino.mines_count()}, множители: " + " · ".join(f"{n} кл. ×{fmt(k)}" for n, k in casino.mult_ladder(4)) + " …")
    bet = parse_amount(args[0], uid)
    g = casino.mines_start(uid, bet)
    text, rows = _board(g)
    await reply(message, text, rows)


@group_cb(r"^gm:x$")
async def gm_noop(call, state=None) -> None:
    await ui.alert(call, "Эта клетка уже открыта.", popup=False)


@group_cb(r"^gm:o:(\d+):(\d+)$")
async def gm_open(call, state=None) -> None:
    _, _, gid, cell = call.data.split(":")
    await _press(call, "o", int(gid), int(cell))


@group_cb(r"^gm:c:(\d+)$")
async def gm_cash(call, state=None) -> None:
    await _press(call, "c", int(call.data.split(":")[2]), None)


async def _press(call, kind: str, gid: int, cell: int | None) -> None:
    ui.reset_answered()
    try:
        m = call.message
        if m is None or not is_game_chat(m.chat):
            return await ui.alert(call, "Эта кнопка устарела.")
        uid = call.from_user.id
        if casino.get_game(gid, uid) is None:
            return await ui.alert(call, "Это не ваша игра. Начните свою: напишите «минер 50».")
        if services.is_banned(uid):
            return await ui.alert(call, "Ваш аккаунт ограничен администрацией PERC.")
        try:
            g = casino.mines_open(uid, gid, cell) if kind == "o" else casino.mines_cashout(uid, gid)
        except services.ServiceError as exc:
            return await ui.alert(call, str(exc))
        text, rows = _board(g)
        await ui.edit_card(m.chat.id, m.message_id, text, rows)
    except Exception:  # noqa: BLE001
        log.exception("Ошибка кнопки минёра в чате")
        await ui.alert(call, "Не получилось выполнить действие. Попробуйте ещё раз.")
    finally:
        if not ui.was_answered():
            try:
                await call.answer()
            except Exception:  # noqa: BLE001
                pass
