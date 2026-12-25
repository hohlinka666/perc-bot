"""Кейсы, батлы кейсов и мини-игры игрового чата.

Личная «удача» из ``perc.casino`` (вид ``case``) действует только при одиночном открытии кейса. В играх с кубиком Telegram
значение выбирает сам Telegram, а в играх «игрок против игрока» (дуэль, батл) личные настройки НЕ применяются —
иначе ставка одного живого игрока уходила бы другому.
В играх на кубиках значение выбирает сам Telegram (``sendDice``). Ставка — с рублёвого баланса, выигрыш — алмазы.
"""
from __future__ import annotations

import json
import time

from . import casino
from .db import now, row, rows, tx
from .services import ServiceError, _adjust

PVP_TTL = 300            # секунд ждём соперника (и бросок кубика), потом возвращаем ставки
DUEL_FEE = 0.05

# цена в ₽ и содержимое: (множитель цены, шанс из 1000)
CASES = {
    1: ("Новичок", 29, ((0.3, 400), (0.6, 300), (1.0, 180), (2.0, 85), (5.0, 30), (20.0, 5))),
    2: ("Боец", 99, ((0.4, 500), (0.6, 290), (1.2, 145), (3.0, 45), (8.0, 16), (30.0, 4))),
    3: ("Легенда", 299, ((0.3, 530), (0.7, 290), (1.5, 130), (3.0, 34), (10.0, 13), (40.0, 3))),
}

# игра → (название, эмодзи кубика, {значение: множитель})
DICE_GAMES = {
    "basket": ("Баскетбол", "🏀", {4: 2.3, 5: 2.3}),
    "football": ("Футбол", "⚽", {3: 1.5, 4: 1.5, 5: 1.5}),
    "darts": ("Дартс", "🎯", {6: 4.0, 5: 1.0, 4: 0.5}),
    "slots": ("Слоты", "🎰", {64: 28.0, 1: 10.0, 22: 10.0, 43: 10.0}),
}
CUBE_PICKS = {"чет": ("чётное", {2, 4, 6}, 1.85), "нечет": ("нечётное", {1, 3, 5}, 1.85),
              "больше": ("больше трёх", {4, 5, 6}, 1.85), "меньше": ("меньше четырёх", {1, 2, 3}, 1.85),
              **{str(n): (f"число {n}", {n}, 5.5) for n in range(1, 7)}}


def diamonds(rub: float) -> int:
    """Всегда округление вниз — без гарантированного минимума, чтобы показанные шансы совпадали с выплатой."""
    return int((min(rub, casino.max_win()) + 1e-9) // casino.diamond_rate()) if rub > 0 else 0


def case(cid: int):
    if cid not in CASES:
        raise ServiceError("Нет такого кейса. Напишите «кейсы».")
    return CASES[cid]


def contents(cid: int) -> list[tuple[int, float]]:
    """[(алмазы, шанс %)] — ровно то, что может выпасть."""
    _, price, items = case(cid)
    return [(diamonds(price * m), w / 10) for m, w in items]


def return_pct(cid: int) -> float:
    price = case(cid)[1]
    return sum(d * p / 100 for d, p in contents(cid)) * casino.diamond_rate() / price      # доля: 0.82 = 82%


def _roll(cid: int, uid: int | None = None) -> int:
    """Выпавшие алмазы. С ``uid`` учитывается личная удача: вес выпадений, которые не меньше цены кейса, умножается на N/100."""
    drops = contents(cid)
    luck = casino.chance(uid, "case", 100.0) / 100.0 if uid else 1.0
    weights = [p * (luck if mult >= 1.0 else 1.0) for (_, p), (mult, _) in zip(drops, case(cid)[2])]
    return casino._rng.choices([d for d, _ in drops], weights=weights)[0]


def _check_on(key: str) -> None:
    if not casino.is_enabled(key):
        raise ServiceError("Эта игра сейчас на паузе.")


def _record(c, uid: int, game: str, bet: float, won: int, state: dict) -> None:
    payout = round(won * casino.diamond_rate(), 2)
    c.execute("INSERT INTO casino_games(user_id,game,bet,status,payout,diamonds,state,created_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?)",
              (uid, game, bet, "won" if won else "lost", payout, won, json.dumps(state), now(), now()))


def _balance(c, uid: int) -> float:
    return c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()["balance"]


# ───────────────────────── кейсы ─────────────────────────

def open_case(uid: int, cid: int) -> dict:
    _check_on("cases")
    name, price, _ = case(cid)
    with tx() as c:
        _adjust(c, uid, -price, "casino", f"Кейс «{name}»")
        won = _roll(cid, uid)
        if won:
            casino._award(c, uid, "case", won, f"Кейс «{name}»")
        _record(c, uid, "case", price, won, {"case": cid})
        return {"case": cid, "name": name, "price": price, "diamonds": won, "balance": _balance(c, uid)}


# ───────────────────────── игры с кубиком Telegram ─────────────────────────

def _start(uid: int, game: str, bet: float, state: dict) -> int:
    """Списывает ставку и открывает игру, ожидающую соперника или броска."""
    with tx() as c:
        if c.execute("SELECT 1 FROM casino_games WHERE user_id=? AND game=? AND status='active'", (uid, game)).fetchone():
            raise ServiceError("У вас уже есть незавершённая игра. Дождитесь её окончания.")
        _adjust(c, uid, -bet, "casino", "Игровой чат: ставка")
        return c.execute("INSERT INTO casino_games(user_id,game,bet,status,payout,state,created_at) VALUES(?,?,?,'active',0,?,?)",
                         (uid, game, bet, json.dumps({**state, "ts": time.time()}), now())).lastrowid


def get(gid: int):
    return row("SELECT * FROM casino_games WHERE id=?", (gid,))


def start_dice(uid: int, game: str, bet: float, pick: str | None = None) -> int:
    _check_on("minigames")
    return _start(uid, "dice", casino.parse_bet(bet), {"kind": game, "pick": pick})


def multiplier(game: str, pick: str | None, value: int) -> float:
    if game == "cube":
        return CUBE_PICKS[pick][2] if value in CUBE_PICKS[pick][1] else 0.0
    return DICE_GAMES[game][2].get(value, 0.0)


def finish_dice(gid: int, value: int) -> dict:
    with tx() as c:
        g = c.execute("SELECT * FROM casino_games WHERE id=? AND game='dice' AND status='active'", (gid,)).fetchone()
        if not g:
            raise ServiceError("Игра уже завершена.")
        st = json.loads(g["state"])
        k = multiplier(st["kind"], st["pick"], value)
        won = diamonds(g["bet"] * k)
        if won:
            casino._award(c, g["user_id"], "chat", won, "Мини-игра в чате")
        c.execute("UPDATE casino_games SET status=?, payout=?, diamonds=?, finished_at=? WHERE id=?",
                  ("won" if won else "lost", round(won * casino.diamond_rate(), 2), won, now(), gid))
        return {"mult": k, "diamonds": won, "bet": g["bet"], "balance": _balance(c, g["user_id"])}


def refund(gid: int) -> list[tuple[int, float]]:
    """Отменяет незавершённую игру и возвращает ставки. Пустой список — возвращать уже нечего."""
    with tx() as c:
        g = c.execute("SELECT * FROM casino_games WHERE id=? AND game IN ('dice','duel','battle') AND status='active'", (gid,)).fetchone()
        if not g:
            return []
        back = [(g["user_id"], g["bet"])]
        opp = json.loads(g["state"]).get("opp")
        if opp:
            back.append((opp, g["bet"]))
        for uid, amount in back:
            _adjust(c, uid, amount, "casino", "Игровой чат: возврат ставки")
        c.execute("DELETE FROM casino_games WHERE id=?", (gid,))
        return back


def expired() -> list:
    out = []
    for g in rows("SELECT * FROM casino_games WHERE game IN ('dice','duel','battle') AND status='active'"):
        if time.time() - json.loads(g["state"]).get("ts", 0) >= PVP_TTL:
            out.append(g)
    return out


# ───────────────────────── игрок против игрока ─────────────────────────

def start_duel(uid: int, bet: float) -> int:
    _check_on("minigames")
    return _start(uid, "duel", casino.parse_bet(bet), {})


def start_battle(uid: int, cid: int) -> int:
    _check_on("cases")
    return _start(uid, "battle", float(case(cid)[1]), {"case": cid})


def _join(c, gid: int, uid: int, game: str):
    g = c.execute("SELECT * FROM casino_games WHERE id=? AND game=? AND status='active'", (gid, game)).fetchone()
    st = json.loads(g["state"]) if g else {}
    if not g or st.get("opp") or time.time() - st["ts"] >= PVP_TTL:
        raise ServiceError("К этой игре уже нельзя присоединиться.")
    if g["user_id"] == uid:
        raise ServiceError("Нельзя играть против самого себя.")
    _adjust(c, uid, -g["bet"], "casino", "Игровой чат: ставка")
    return g, st


def join_duel(gid: int, uid: int):
    _check_on("minigames")
    with tx() as c:
        g, st = _join(c, gid, uid, "duel")
        st.update(opp=uid, ts=time.time())
        c.execute("UPDATE casino_games SET state=? WHERE id=?", (json.dumps(st), gid))
        return g


def finish_duel(gid: int, first: int, second: int) -> dict:
    with tx() as c:
        g = c.execute("SELECT * FROM casino_games WHERE id=? AND game='duel' AND status='active'", (gid,)).fetchone()
        if not g:
            raise ServiceError("Игра уже завершена.")
        opp, bet = json.loads(g["state"])["opp"], g["bet"]
        players = (g["user_id"], opp)
        if first == second:
            for uid in players:
                _adjust(c, uid, bet, "casino", "Дуэль кубиков: ничья")
            c.execute("DELETE FROM casino_games WHERE id=?", (gid,))
            return {"winner": None, "diamonds": 0, "bet": bet, "players": players}
        winner = players[0] if first > second else players[1]
        won = diamonds(2 * bet * (1 - DUEL_FEE))
        if won:
            casino._award(c, winner, "chat", won, "Дуэль кубиков")
        c.execute("DELETE FROM casino_games WHERE id=?", (gid,))
        for uid in players:
            _record(c, uid, "duel", bet, won if uid == winner else 0, {})
        return {"winner": winner, "diamonds": won, "bet": bet, "players": players}


def join_battle(gid: int, uid: int) -> dict:
    """Соперник платит, оба открывают кейс; у кого больше — забирает всё, при равенстве каждый получает своё."""
    _check_on("cases")
    with tx() as c:
        g, st = _join(c, gid, uid, "battle")
        cid, bet = st["case"], g["bet"]
        players = (g["user_id"], uid)
        drops = (_roll(cid), _roll(cid))
        winner = None if drops[0] == drops[1] else players[0] if drops[0] > drops[1] else players[1]
        c.execute("DELETE FROM casino_games WHERE id=?", (gid,))
        for player, drop in zip(players, drops):
            won = drop if winner is None else sum(drops) if player == winner else 0
            if won:
                casino._award(c, player, "case", won, "Батл кейсов")
            _record(c, player, "battle", bet, won, {"case": cid, "drop": drop})
        return {"case": cid, "players": players, "drops": drops, "winner": winner, "total": sum(drops)}
