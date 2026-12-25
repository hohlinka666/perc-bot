"""Казино: общие настройки, личные «подкрутки» шансов и игры на баланс бота — «Орёл и решка» и «Минёр».

Принципы
--------
* Все исходы определяются на сервере (``SystemRandom``), ставка списывается и результат записывается одной транзакцией.
* Игрок видит только ставку и множитель выигрыша. Шансы — настройка админа: общая для каждой игры и личная для конкретного игрока
  (например, чтобы администратор мог проверить, что выдача работает). Личный шанс всегда важнее общего.
* Виды шансов: ``free`` — ежедневная рулетка, ``paid`` — платная рулетка, ``coin`` — орёл и решка, ``mines`` — минёр,
  ``case`` — кейсы (личная «удача»: вес выигрышных выпадений ×N/100; применяется только к одиночному открытию кейса).
  Для игрока рулетка — одна игра; разделение нужно только админу.
* Экономика: множитель орла/решки и «комиссия» минёра задаются админом, лимиты — максимальная ставка и максимальный выигрыш.
* Ставка в «Орле и решке» и «Минёре» списывается с рублёвого баланса, а ВЫИГРЫШ выдаётся алмазами Mobile Legends, а не рублями.
  Выигрыш считается в рублёвом эквиваленте (ставка × множитель, с ограничением максимального выигрыша) и переводится в алмазы
  по курсу «₽ за 1 💎» (настройка админа). Алмазы попадают в ту же очередь призов, что и у рулетки (``roulette_spins``):
  игрок присылает Game ID + Server ID, админ пополняет аккаунт вручную. На рублёвый баланс игрок ничего не получает.
"""
from __future__ import annotations

import json
import random
import re
from typing import Any

from . import duels
from .db import now, row, rows, scalar, tx
from .services import ServiceError, _adjust, get_setting, set_setting

_rng = random.SystemRandom()

KINDS = {"free": "Ежедневная рулетка", "paid": "Платная рулетка", "coin": "Орёл и решка", "mines": "Минёр", "case": "Кейсы"}
LIMITS = {"free": (0.1, 100.0), "paid": (0.1, 100.0), "coin": (0.1, 100.0), "mines": (1.0, 300.0), "case": (1.0, 1000.0)}
_ALIASES = {
    "free": ("free", "daily", "ежедн", "дневн", "беспл", "бесплат"),
    "paid": ("paid", "плат", "докрут"),
    "coin": ("coin", "орел", "орёл", "решк", "монет"),
    "mines": ("mines", "мин"),
    "case": ("case", "кейс"),
}
_RESET = ("", "-", "сброс", "reset", "off")
GAMES = {"coin": "Орёл и решка", "mines": "Минёр"}
GRID = 25          # поле минёра 5×5
SIDES = {"h": "Орёл", "t": "Решка"}

DEFAULT_MIN_BET, DEFAULT_MAX_BET, DEFAULT_MAX_WIN = 10.0, 500.0, 10_000.0
DEFAULT_COIN_CHANCE, DEFAULT_COIN_MULT = 50.0, 1.9
DEFAULT_MINES, DEFAULT_EDGE, DEFAULT_LUCK = 3, 5.0, 100.0
DEFAULT_DIAMOND_RATE = 3.0          # ₽ за 1 💎 при переводе рублёвого выигрыша в алмазы


def fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


# ───────────────────────── личные шансы ─────────────────────────

def parse_kinds(token: str) -> list[str]:
    """«ежедн», «плат», «орёл», «минёр»; пусто или «все» — все виды."""
    t = (token or "").strip().lower().replace("ё", "е")
    if t in ("", "все", "всё", "all", "рулетка", "рулетку"):
        return ["free", "paid"] if t in ("рулетка", "рулетку") else list(KINDS)
    for kind, names in _ALIASES.items():
        if any(t.startswith(n.replace("ё", "е")) for n in names):
            return [kind]
    raise ServiceError("Не понял игру. Варианты: ежедн, плат, орёл, минёр, все.")


def parse_pct(text: str, kind: str) -> float:
    lo, hi = LIMITS[kind]
    t = (text or "").strip().replace(",", ".").replace(" ", "").replace("%", "")
    if not re.fullmatch(r"\d{1,4}(\.\d{1,2})?", t) or not (lo <= float(t) <= hi):
        raise ServiceError(f"Для «{KINDS[kind]}» нужен процент от {fmt(lo)} до {fmt(hi)}, например 50 или 12,5. Чтобы убрать личный шанс — «сброс».")
    return float(t)


def user_overrides() -> dict[int, dict[str, float]]:
    """user_id → {вид: %}. Понимает и старый формат (одно число = ежедневная и платная рулетка)."""
    out: dict[int, dict[str, float]] = {}
    for key in ("roulette_user_chances", "casino_user_chances"):
        try:
            raw = json.loads(get_setting(key) or "{}")
        except (ValueError, TypeError):
            continue
        for uid, val in (raw.items() if isinstance(raw, dict) else []):
            try:
                if isinstance(val, dict):
                    items = {k: float(v) for k, v in val.items() if k in KINDS}
                else:
                    items = {"free": float(val), "paid": float(val)}
            except (ValueError, TypeError):
                continue
            items = {k: v for k, v in items.items() if LIMITS[k][0] <= v <= LIMITS[k][1]}
            if items:
                out.setdefault(int(uid), {}).update(items)
    return out


def user_override(uid: int, kind: str) -> float | None:
    return user_overrides().get(int(uid), {}).get(kind)


def set_user_override(uid: int, kinds: list[str], text: str) -> float | None:
    """Задаёт (или сбрасывает) личный шанс. Возвращает значение либо None при сбросе."""
    reset = (text or "").strip().lower() in _RESET
    values = {k: (None if reset else parse_pct(text, k)) for k in kinds}      # сперва проверяем всё, потом пишем
    data = user_overrides()
    cur = data.setdefault(int(uid), {})
    for k, v in values.items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = v
    if not cur:
        data.pop(int(uid), None)
    set_setting("casino_user_chances", json.dumps({str(u): d for u, d in data.items()}))
    set_setting("roulette_user_chances", "{}")                     # старый формат уже перенесён
    return None if reset else next(iter(values.values()))


def chance(uid: int, kind: str, default: float) -> float:
    """Личный шанс игрока, если задан, иначе общий (default)."""
    v = user_override(uid, kind)
    return default if v is None else v


# ───────────────────────── общие настройки ─────────────────────────

def _num(key: str, default: float) -> float:
    try:
        return float(get_setting(key))        # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def bet_limits() -> tuple[float, float]:
    lo, hi = _num("casino_min_bet", DEFAULT_MIN_BET), _num("casino_max_bet", DEFAULT_MAX_BET)
    return (lo, max(lo, hi))


def max_win() -> float:
    return _num("casino_max_win", DEFAULT_MAX_WIN)


def set_limits(text: str) -> tuple[float, float, float]:
    """``мин | макс ставка | макс выигрыш``: ставки в рублях, выигрыш — рублёвый эквивалент (выдаётся алмазами по курсу)."""
    parts = [x.strip().replace(",", ".") for x in re.split(r"[|;/]", text or "")]
    try:
        lo, hi, win = (float(x) for x in parts)
    except ValueError:
        raise ServiceError("Формат: <мин. ставка> | <макс. ставка> | <макс. выигрыш>, например 10 | 500 | 10000") from None
    if not (1 <= lo <= hi <= 100_000) or win < hi or win > 10_000_000:
        raise ServiceError("Нужно: 1 ≤ мин ≤ макс ≤ 100000, а максимальный выигрыш не меньше максимальной ставки.")
    set_setting("casino_min_bet", fmt(lo))
    set_setting("casino_max_bet", fmt(hi))
    set_setting("casino_max_win", fmt(win))
    return lo, hi, win


def parse_bet(text) -> float:
    t = str(text or "").strip().replace(",", ".").replace(" ", "").replace("₽", "")
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", t):
        raise ServiceError("Сумма ставки — число в рублях, например 50.")
    v = round(float(t), 2)
    lo, hi = bet_limits()
    if v < lo or v > hi:
        raise ServiceError(f"Ставка — от {fmt(lo)} до {fmt(hi)} ₽.")
    return v


def presets() -> list[float]:
    lo, hi = bet_limits()
    return [float(x) for x in (10, 25, 50, 100, 250, 500, 1000) if lo <= x <= hi][:5] or [lo]


def is_enabled(game: str) -> bool:
    return get_setting(f"{game}_enabled", "1") == "1"


def toggle(game: str) -> bool:
    new = not is_enabled(game)
    set_setting(f"{game}_enabled", "1" if new else "0")
    return new


# ───────────────────────── выигрыш в алмазах ─────────────────────────

def diamond_rate() -> float:
    """Сколько рублей стоит один алмаз при переводе выигрыша (₽ за 💎)."""
    v = _num("casino_diamond_rate", DEFAULT_DIAMOND_RATE)
    return v if v > 0 else DEFAULT_DIAMOND_RATE


def set_diamond_rate(text: str) -> float:
    t = (text or "").strip().replace(",", ".").replace(" ", "").replace("₽", "")
    if not re.fullmatch(r"\d{1,4}(\.\d{1,2})?", t) or not (0.1 <= float(t) <= 500):
        raise ServiceError("Курс — сколько рублей приходится на 1 💎, число от 0.1 до 500, например 3.")
    set_setting("casino_diamond_rate", t)
    return float(t)


def to_diamonds(rub: float, rate: float | None = None) -> int:
    """Рублёвый эквивалент выигрыша → целое число алмазов (округление вниз, но победа даёт минимум 1 💎)."""
    if rub <= 0:
        return 0
    rate = diamond_rate() if rate is None else rate
    return max(1, int((rub + 1e-9) // rate))


def _award(c, uid: int, kind: str, diamonds: int, title: str) -> None:
    """Записывает выигрыш алмазами в общую очередь призов (как выигрыш рулетки): дальше игрок присылает Game ID."""
    c.execute("INSERT INTO roulette_spins(user_id,day,diamonds,status,kind,price,created_at) VALUES(?,?,?,?,?,0,?)",
              (uid, roulette_today(), diamonds, "need_id", kind, now()))
    c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
              (uid, "roulette", f"{title}: выигрыш", f"Выпало {diamonds} 💎. Укажите игровой ID, чтобы получить приз.", now()))


def roulette_today() -> str:
    return duels.msk_now().strftime("%Y-%m-%d")


# ───────────────────────── Орёл и решка ─────────────────────────

def coin_chance() -> float:
    return _num("coin_win_chance", DEFAULT_COIN_CHANCE)


def coin_mult() -> float:
    return _num("coin_mult", DEFAULT_COIN_MULT)


def set_coin_chance(text: str) -> float:
    v = parse_pct(text, "coin")
    set_setting("coin_win_chance", fmt(v))
    return v


def set_coin_mult(text: str) -> float:
    t = (text or "").strip().replace(",", ".").lower().lstrip("x×")
    if not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", t) or not (1.01 <= float(t) <= 50):
        raise ServiceError("Множитель — число от 1.01 до 50, например 1.9 (ставка 100 ₽ → выигрыш на 190 ₽ в алмазах по текущему курсу).")
    set_setting("coin_mult", t)
    return float(t)


def coin_flip(uid: int, bet: float, side: str) -> dict[str, Any]:
    """Одна игра: списание, бросок и выплата — одной транзакцией. side: ``h`` (орёл) или ``t`` (решка)."""
    if side not in SIDES:
        raise ServiceError("Выберите орла или решку.")
    if not is_enabled("coin"):
        raise ServiceError("Орёл и решка сейчас на паузе. Загляните позже.")
    bet = parse_bet(bet)
    with tx() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        _adjust(c, uid, -bet, "casino", "Орёл и решка: ставка")
        win = _rng.random() * 100.0 < chance(uid, "coin", coin_chance())
        payout = min(round(bet * coin_mult(), 2), max_win()) if win else 0.0     # рублёвый эквивалент
        diamonds = to_diamonds(payout)
        if diamonds:
            _award(c, uid, "coin", diamonds, "Орёл и решка")                      # выигрыш — алмазы, не рубли
        result = side if win else ("t" if side == "h" else "h")
        ts = now()
        c.execute("INSERT INTO casino_games(user_id,game,bet,status,payout,diamonds,state,created_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (uid, "coin", bet, "won" if win else "lost", payout, diamonds, json.dumps({"pick": side, "result": result}), ts, ts))
        bal = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()["balance"]
    return {"win": win, "bet": bet, "payout": payout, "diamonds": diamonds, "pick": side, "result": result, "balance": bal}


# ───────────────────────── Минёр ─────────────────────────

def mines_count() -> int:
    return int(min(10, max(1, _num("mines_count", DEFAULT_MINES))))


def mines_edge() -> float:
    return min(50.0, max(0.0, _num("mines_edge", DEFAULT_EDGE)))


def mines_luck() -> float:
    return _num("mines_luck", DEFAULT_LUCK)


def set_mines_luck(text: str) -> float:
    v = parse_pct(text, "mines")
    set_setting("mines_luck", fmt(v))
    return v


def set_mines_edge(text: str) -> float:
    t = (text or "").strip().replace(",", ".").replace("%", "")
    if not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", t) or float(t) > 50:
        raise ServiceError("Комиссия — процент от 0 до 50, например 5.")
    set_setting("mines_edge", t)
    return float(t)


def set_mines_count(text: str) -> int:
    t = (text or "").strip()
    if not re.fullmatch(r"\d{1,2}", t) or not (1 <= int(t) <= 10):
        raise ServiceError("Число мин — от 1 до 10.")
    set_setting("mines_count", t)
    return int(t)


def mult(opened: int, m: int | None = None, edge: float | None = None) -> float:
    """Множитель после ``opened`` безопасных клеток: честный коэффициент минус комиссия."""
    m = mines_count() if m is None else m
    edge = mines_edge() if edge is None else edge
    k = 1.0
    for i in range(opened):
        k *= (GRID - i) / (GRID - m - i)
    return round(k * (1 - edge / 100.0), 2)


def mult_ladder(limit: int = 6) -> list[tuple[int, float]]:
    m = mines_count()
    return [(n, mult(n, m)) for n in range(1, min(limit, GRID - m) + 1)]


def _state(g) -> dict[str, Any]:
    return json.loads(g["state"] or "{}")


def mines_view(g) -> dict[str, Any]:
    """Данные игры для экрана: открытые клетки, мины (когда игра закончена), текущий множитель и выплата."""
    st = _state(g)
    n = len(st["open"])
    m = st["m"]
    k = mult(n, m, st["edge"]) if n else 0.0
    payout = g["payout"] if g["status"] != "active" else min(round(g["bet"] * k, 2), max_win())
    diamonds = int(g["diamonds"] or 0) if g["status"] != "active" else to_diamonds(payout)
    return {"id": g["id"], "bet": g["bet"], "status": g["status"], "m": m, "open": st["open"], "mines": st.get("mines", []),
            "mult": k, "payout": payout, "diamonds": diamonds,
            "next": mult(n + 1, m, st["edge"]) if n < GRID - m else None, "boom": st.get("boom")}


def active_mines(uid: int):
    return row("SELECT * FROM casino_games WHERE user_id=? AND game='mines' AND status='active'", (uid,))


def get_game(gid: int, uid: int):
    return row("SELECT * FROM casino_games WHERE id=? AND user_id=? AND game='mines'", (gid, uid))


def mines_start(uid: int, bet: float):
    if not is_enabled("mines"):
        raise ServiceError("Минёр сейчас на паузе. Загляните позже.")
    bet = parse_bet(bet)
    with tx() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM casino_games WHERE user_id=? AND game='mines' AND status='active'", (uid,)).fetchone():
            raise ServiceError("У вас уже есть незавершённая игра в «Минёр». Продолжите её или заберите выигрыш.")
        _adjust(c, uid, -bet, "casino", "Минёр: ставка")
        st = {"m": mines_count(), "edge": mines_edge(), "open": []}
        cur = c.execute("INSERT INTO casino_games(user_id,game,bet,status,payout,state,created_at) VALUES(?,?,?,?,0,?,?)",
                        (uid, "mines", bet, "active", json.dumps(st), now()))
        return c.execute("SELECT * FROM casino_games WHERE id=?", (cur.lastrowid,)).fetchone()


def _finish(c, g, st: dict[str, Any], status: str, payout: float):
    unopened = [i for i in range(GRID) if i not in st["open"]]
    if status == "lost":
        pool = [i for i in unopened if i != st["boom"]]
        st["mines"] = [st["boom"]] + _rng.sample(pool, st["m"] - 1)
    else:
        st["mines"] = _rng.sample(unopened, st["m"])
    diamonds = to_diamonds(payout)
    if diamonds:
        _award(c, g["user_id"], "mines", diamonds, "Минёр")                     # выигрыш — алмазы, не рубли
    c.execute("UPDATE casino_games SET status=?, payout=?, diamonds=?, state=?, finished_at=? WHERE id=?",
              (status, payout, diamonds, json.dumps(st), now(), g["id"]))
    return c.execute("SELECT * FROM casino_games WHERE id=?", (g["id"],)).fetchone()


def _payout(g, st) -> float:
    return min(round(g["bet"] * mult(len(st["open"]), st["m"], st["edge"]), 2), max_win())


def mines_open(uid: int, gid: int, cell: int):
    if not 0 <= cell < GRID:
        raise ServiceError("Нет такой клетки.")
    with tx() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        g = c.execute("SELECT * FROM casino_games WHERE id=? AND user_id=? AND game='mines'", (gid, uid)).fetchone()
        if not g or g["status"] != "active":
            raise ServiceError("Эта игра уже завершена.")
        st = _state(g)
        if cell in st["open"]:
            return g
        n, m = len(st["open"]), st["m"]
        p_safe = min(1.0, ((GRID - m - n) / (GRID - n)) * chance(uid, "mines", mines_luck()) / 100.0)
        if _rng.random() >= p_safe:
            st["boom"] = cell
            return _finish(c, g, st, "lost", 0.0)
        st["open"].append(cell)
        pay = _payout(g, st)
        if len(st["open"]) >= GRID - m or pay >= max_win():
            return _finish(c, g, st, "cashed", pay)          # поле пройдено или достигнут максимум выигрыша
        c.execute("UPDATE casino_games SET state=? WHERE id=?", (json.dumps(st), gid))
        return c.execute("SELECT * FROM casino_games WHERE id=?", (gid,)).fetchone()


def mines_cashout(uid: int, gid: int):
    with tx() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        g = c.execute("SELECT * FROM casino_games WHERE id=? AND user_id=? AND game='mines'", (gid, uid)).fetchone()
        if not g or g["status"] != "active":
            raise ServiceError("Эта игра уже завершена.")
        st = _state(g)
        if not st["open"]:
            raise ServiceError("Откройте хотя бы одну клетку, чтобы забрать выигрыш.")
        return _finish(c, g, st, "cashed", _payout(g, st))


# ───────────────────────── статистика для админа ─────────────────────────

def stats(game: str) -> dict[str, float]:
    day = duels.msk_now().strftime("%Y-%m-%d")
    def agg(where: str, args: tuple):
        r = row(f"SELECT COUNT(*) n, COALESCE(SUM(bet),0) bets, COALESCE(SUM(payout),0) paid, COALESCE(SUM(diamonds),0) dia "
                f"FROM casino_games WHERE game=? AND status<>'active'{where}", (game, *args))
        return int(r["n"]), float(r["bets"]), float(r["paid"]), int(r["dia"])
    n, bets, paid, dia = agg(" AND substr(created_at,1,10)=?", (day,))
    nt, bt, pt, dt_ = agg("", ())
    # paid — рублёвый эквивалент выплат (в алмазах они выдаются по курсу на момент игры), diamonds — сколько алмазов выпало
    return {"n_today": n, "bets_today": bets, "paid_today": paid, "diamonds_today": dia, "profit_today": bets - paid,
            "n_total": nt, "bets_total": bt, "paid_total": pt, "diamonds_total": dt_, "profit_total": bt - pt,
            "active": int(scalar("SELECT COUNT(*) FROM casino_games WHERE game=? AND status='active'", (game,)))}


# ───────────────────────── статистика игрока и топ (для чата и профиля) ─────────────────────────

def user_stats(uid: int) -> dict[str, float]:
    """Сколько игр в «Орёл и решка»/«Минёр» сыграл игрок, на какую сумму ставил и сколько алмазов выиграл (все игры казино + рулетка)."""
    r = row("SELECT COUNT(*) n, COALESCE(SUM(bet),0) bets FROM casino_games WHERE user_id=? AND status<>'active'", (uid,))
    won = scalar("SELECT COALESCE(SUM(diamonds),0) FROM roulette_spins WHERE user_id=? AND diamonds>0 AND status<>'declined'", (uid,))
    return {"games": int(r["n"]), "bets": float(r["bets"]), "diamonds": int(won)}


def top_winners(limit: int = 10):
    """Топ игроков по алмазам, выигранным в рулетке и казино за всё время (отклонённые заявки не считаются)."""
    return rows("""SELECT u.user_id, u.full_name, u.username, SUM(s.diamonds) AS dia
                   FROM roulette_spins s JOIN users u ON u.user_id=s.user_id
                   WHERE s.diamonds>0 AND s.status<>'declined' AND u.banned=0
                   GROUP BY u.user_id ORDER BY dia DESC, u.user_id LIMIT ?""", (limit,))
