"""Кейсы (в личке и в чате), батлы и мини-игры, доступные только в игровом чате."""
from __future__ import annotations

import asyncio
import logging
import re

from .. import app, casino, config, minigames as mg, services, subs, ui
from ..casino import fmt
from ..emoji import E
from ..routing import cb, group_cb, is_admin
from ..util import esc, money
from . import chatgames as chat

log = logging.getLogger("perc.minigames")

DICE_DELAY = 4.0          # столько длится анимация кубика (в тестах обнуляется)


def _drops(cid: int) -> str:
    return "\n".join(f"• <b>{d} 💎</b> — {fmt(p)}%" for d, p in mg.contents(cid))


def _case_text(cid: int) -> str:
    name, price, _ = mg.case(cid)
    return (f"{ui.head('gift', f'КЕЙС «{name.upper()}»')}\n{E('money')} Цена: <b>{money(price)}</b>\n\n{_drops(cid)}\n\n"
            f"{E('info')} В среднем возвращается <b>{fmt(round(mg.return_pct(cid) * 100, 1))}%</b> цены, алмазами по курсу "
            f"{fmt(casino.diamond_rate())} ₽ за 1 💎. Шансы в списке — базовые.")


def _result_text(r: dict) -> str:
    got = f"выпало <b>{r['diamonds']} 💎</b>" if r["diamonds"] else "в этот раз пусто"
    return f"{E('gift')} Кейс «{r['name']}»: {got}.\n{E('card')} Баланс: <b>{money(r['balance'])}</b>"


# ───────────────────────── кейсы в личке ─────────────────────────

@cb(r"^ks:home$")
async def cases_home(call, state):
    rows = [[ui.B(f"{name} · {price} ₽", f"ks:v:{cid}", icon="gift", style="primary")] for cid, (name, price, _) in mg.CASES.items()]
    await ui.show(call, f"{ui.head('gift', 'КЕЙСЫ', 'Выберите кейс — внутри видно всё содержимое')}\n"
                        f"{E('card')} На балансе: <b>{money(services.get_user(call.from_user.id)['balance'])}</b>",
                  rows + [[ui.back_btn("cs:home", "Казино")]])


def _case_rows(cid: int) -> list:
    return [[ui.B(f"Открыть за {mg.case(cid)[1]} ₽", f"ks:o:{cid}", icon="gift", style="success")],
            [ui.back_btn("ks:home", "Кейсы"), ui.B("Пополнить", "b:topup", icon="download")]]


@cb(r"^ks:v:(\d+)$")
async def case_view(call, state):
    cid = int(call.data.split(":")[2])
    await ui.show(call, _case_text(cid), _case_rows(cid))


@cb(r"^ks:o:(\d+)$")
async def case_open(call, state):
    r = mg.open_case(call.from_user.id, int(call.data.split(":")[2]))     # результат записан до анимации
    await ui.show(call, f"{ui.head('gift', 'КЕЙС')}\n\n<b>🎁 …</b>")
    await asyncio.sleep(chat.ROLL_DELAY)
    rows = [[ui.B("Получить алмазы", "rl:claim", icon="diamond", style="primary")]] if r["diamonds"] else []
    await ui.show(call, _result_text(r), rows + _case_rows(r["case"]))


# ───────────────────────── команды чата ─────────────────────────

_SOLO = {"баскет": "basket", "баскетбол": "basket", "футбол": "football", "дартс": "darts", "слоты": "slots", "слот": "slots"}


def parse(words: list[str]) -> tuple[str, list[str]] | None:
    """Разбор уже нормализованной команды. Без полной формы («футбол» в разговоре) бот молчит."""
    head, rest = words[0], words[1:]
    if head in ("кейсы", "игрычата") and not rest:
        return ("cases" if head == "кейсы" else "minihelp"), []
    if head in ("кейс", "батл", "баттл") and len(rest) == 1 and re.fullmatch(r"\d", rest[0]):
        return ("case" if head == "кейс" else "battle"), rest
    if head in _SOLO and len(rest) == 1 and chat._is_amount(rest[0]):
        return "solo", [_SOLO[head], rest[0]]
    if head == "кубик" and len(rest) == 2 and chat._is_amount(rest[0]) and rest[1] in mg.CUBE_PICKS:
        return "solo", ["cube", rest[0], rest[1]]
    if head == "дуэль" and len(rest) == 1 and chat._is_amount(rest[0]):
        return "duel", rest
    return None


def help_text() -> str:
    return (f"{ui.head('diamond', 'ИГРЫ ЧАТА', 'Напишите команду сообщением')}\n"
            "🎁 <b>кейсы</b> · <b>кейс 1</b> — открыть кейс\n⚔️ <b>батл 1</b> — двое открывают кейс, лучший забирает всё\n"
            "🎲 <b>кубик 50 чет</b> / нечет / больше / меньше — ×1.85; <b>кубик 50 5</b> — угадать число, ×5.5\n"
            "🎲 <b>дуэль 50</b> — у кого больше, забирает банк минус 5%\n🏀 <b>баскет 50</b> — попадание ×2.3\n⚽ <b>футбол 50</b> — гол ×1.5\n"
            "🎯 <b>дартс 50</b> — центр ×4, рядом ×1, дальше ×0.5\n🎰 <b>слоты 50</b> — 777 ×28, три одинаковых ×10\n\n"
            f"{E('info')} Выигрыш — алмазами 💎, с округлением вниз.")


async def cases(message, args) -> None:
    lines = [f"<b>{cid}. {name}</b> — {money(price)}\n" + " · ".join(f"{d}💎 {fmt(p)}%" for d, p in mg.contents(cid))
             for cid, (name, price, _) in mg.CASES.items()]
    await chat.reply(message, f"{ui.head('gift', 'КЕЙСЫ')}\n" + "\n\n".join(lines) + "\n\n<b>кейс 1</b> — открыть · <b>батл 1</b> — против игрока")


async def minihelp(message, args) -> None:
    await chat.reply(message, help_text())


async def open_in_chat(message, args) -> None:
    r = mg.open_case(message.from_user.id, int(args[0]))
    sent = await chat.reply(message, f"🎁 {chat._name_of(message)} открывает кейс «{r['name']}»…")
    await asyncio.sleep(chat.ROLL_DELAY)
    note, rows = chat._claim_note(message.from_user.id)
    text = f"{chat._name_of(message)}\n{_result_text(r)}{note}"
    if not await chat._edit(sent, text, rows):
        await chat.reply(message, text, rows)


async def _throw(message, emoji: str) -> int:
    sent = await app.bot.send_dice(chat_id=message.chat.id, emoji=emoji, reply_parameters=chat._reply_params(message.message_id))
    return sent.dice.value


async def solo(message, args) -> None:
    uid = message.from_user.id
    game, bet = args[0], chat.parse_amount(args[1], uid)
    pick = args[2] if game == "cube" else None
    gid = mg.start_dice(uid, game, bet, pick)
    try:
        value = await _throw(message, "🎲" if game == "cube" else mg.DICE_GAMES[game][1])
    except Exception:  # noqa: BLE001 — кубик не отправился: ставку возвращаем
        mg.refund(gid)
        raise
    r = mg.finish_dice(gid, value)
    await asyncio.sleep(DICE_DELAY)
    note, rows = chat._claim_note(uid)
    head = f"{chat._name_of(message)}" + (f" · ставка на {mg.CUBE_PICKS[pick][0]}" if pick else "")
    body = (f"{E('trophy')} выигрыш <b>{r['diamonds']} 💎</b> (×{fmt(r['mult'])}){note}" if r["diamonds"]
            else f"{E('minus')} мимо, ставка <b>{money(r['bet'])}</b> сгорела")
    await chat.reply(message, f"{head}\n{body}\n{E('card')} Баланс: <b>{money(r['balance'])}</b>", rows)


def _invite_rows(prefix: str, gid: int) -> list:
    return [[ui.B("Принять вызов", f"{prefix}:j:{gid}", icon="ok", style="success"), ui.B("Отменить", f"{prefix}:x:{gid}", icon="no")]]


async def duel(message, args) -> None:
    bet = chat.parse_amount(args[0], message.from_user.id)
    gid = mg.start_duel(message.from_user.id, bet)
    sent = await chat.reply(message, f"🎲 {chat._name_of(message)} вызывает на дуэль кубиков!\nСтавка каждого: <b>{money(bet)}</b>. "
                                     f"Ждём {mg.PVP_TTL // 60} минут.", _invite_rows("du", gid))
    if sent is None:
        mg.refund(gid)


async def battle(message, args) -> None:
    cid = int(args[0])
    gid = mg.start_battle(message.from_user.id, cid)
    name, price, _ = mg.case(cid)
    sent = await chat.reply(message, f"⚔️ {chat._name_of(message)} зовёт на батл: кейс «{name}», <b>{money(price)}</b> с каждого.\n"
                                     f"Шансы — командой «кейсы». Ждём {mg.PVP_TTL // 60} минут.", _invite_rows("bt", gid))
    if sent is None:
        mg.refund(gid)


HANDLERS = {"cases": cases, "minihelp": minihelp, "case": open_in_chat, "solo": solo, "duel": duel, "battle": battle}


def _player(uid: int) -> str:
    return chat._name(services.get_user(uid))


# ───────────────────────── кнопки вызовов ─────────────────────────

async def _may_play(call) -> bool:
    u = call.from_user
    services.upsert_user(u.id, u.username, u.full_name)
    if is_admin(u.id):
        return True
    if services.is_banned(u.id):
        await ui.alert(call, "Ваш аккаунт ограничен администрацией PERC.")
        return False
    try:
        ok, _ = await subs.check(u.id)
    except subs.SubCheckError:
        ok = False
    if not ok:
        await ui.alert(call, f"Сначала подпишитесь на {config.CHANNEL} и {config.CHAT} и нажмите «Старт» в боте.")
    return ok


async def _guarded(call, action) -> None:
    ui.reset_answered()
    try:
        m = call.message
        if m is None or not chat.is_game_chat(m.chat):
            return await ui.alert(call, "Эта кнопка устарела.")
        await action(int(call.data.split(":")[2]), m)
    except services.ServiceError as exc:
        await ui.alert(call, str(exc))
    except Exception:  # noqa: BLE001
        log.exception("Ошибка кнопки мини-игры")
        await ui.alert(call, "Не получилось выполнить действие.")
    finally:
        if not ui.was_answered():
            try:
                await call.answer()
            except Exception:  # noqa: BLE001
                pass


@group_cb(r"^(du|bt):x:(\d+)$")
async def cancel_invite(call, state=None) -> None:
    async def act(gid, m):
        g = mg.get(gid)
        if not g or g["user_id"] != call.from_user.id:
            return await ui.alert(call, "Отменить вызов может только его автор.")
        if '"opp"' in g["state"] or not mg.refund(gid):
            return await ui.alert(call, "Игра уже началась.")
        await ui.edit_card(m.chat.id, m.message_id, f"{E('minus')} Вызов отменён, ставка возвращена.")

    await _guarded(call, act)


@group_cb(r"^du:j:(\d+)$")
async def accept_duel(call, state=None) -> None:
    async def act(gid, m):
        if not await _may_play(call):
            return
        g = mg.join_duel(gid, call.from_user.id)
        a, b = _player(g["user_id"]), _player(call.from_user.id)
        await ui.edit_card(m.chat.id, m.message_id, f"🎲 Дуэль: {a} против {b}. Бросаем: первый кубик — {a}, второй — {b}.")
        try:
            values = [(await app.bot.send_dice(chat_id=m.chat.id, emoji="🎲")).dice.value for _ in range(2)]
        except Exception:  # noqa: BLE001
            mg.refund(gid)
            raise
        r = mg.finish_duel(gid, *values)
        await asyncio.sleep(DICE_DELAY)
        result = ("Ничья, ставки возвращены." if r["winner"] is None
                  else f"Побеждает {_player(r['winner'])} и получает <b>{r['diamonds']} 💎</b>! Приз — в боте.")
        await ui.edit_card(m.chat.id, m.message_id, f"🎲 {a}: <b>{values[0]}</b> · {b}: <b>{values[1]}</b>\n{E('trophy')} {result}")

    await _guarded(call, act)


@group_cb(r"^bt:j:(\d+)$")
async def accept_battle(call, state=None) -> None:
    async def act(gid, m):
        if not await _may_play(call):
            return
        r = mg.join_battle(gid, call.from_user.id)
        lines = "\n".join(f"{_player(p)}: <b>{d} 💎</b>" for p, d in zip(r["players"], r["drops"]))
        result = ("Ничья — каждый забирает своё." if r["winner"] is None
                  else f"{_player(r['winner'])} забирает всё: <b>{r['total']} 💎</b>!")
        await ui.edit_card(m.chat.id, m.message_id, f"⚔️ Батл «{esc(mg.case(r['case'])[0])}»\n{lines}\n{E('trophy')} {result}")

    await _guarded(call, act)
