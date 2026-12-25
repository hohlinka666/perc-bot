"""Ежедневная рулетка: одна прокрутка в сутки (по МСК), призы — алмазы Mobile Legends.

Принципы
--------
* Результат определяется на сервере (``random.SystemRandom``) и записывается в базу ДО анимации,
  поэтому закрытие чата, повторные нажатия и гонки ничего не меняют. Одна прокрутка в сутки на игрока
  гарантируется уникальным индексом (user_id, day).
* Первая прокрутка в сутки бесплатная. После неё можно докручивать за баланс бота: пакетами по 1, 5 или 10 прокруток
  по цене ``ROULETTE_PRICE`` (по умолчанию 25 ₽) за каждую. Деньги списываются и прокрутки записываются одной транзакцией.
  Платные прокрутки не тратят дневной бюджет (он ограничивает только бесплатные): их стоимость покрывает расход алмазов.
* Таблица призов (алмазы + относительный вес), общий **шанс победы** (в %), цена и дневной бюджет хранятся в ``settings``
  и меняются в админке. Шанс победы — вероятность выиграть хоть что-то; внутри выигрыша призы делятся по весам таблицы.
  Игрокам шансы не показываются — только размер возможных призов.
  Дневной бюджет бесплатных прокруток — защита кошелька: призы, которые не помещаются в остаток бюджета, не выпадают
  (их вес уходит на «не повезло»), а когда бюджет исчерпан — прокрутка не расходуется.
* Алмазы выдаёт администратор вручную (пополнение по Game ID + Server ID). Игрок вводит ID один раз — он
  применяется ко всем его невостребованным призам, админ видит одну заявку с суммой. Один игровой аккаунт нельзя
  оформить на двух разных Telegram-игроков в течение суток (защита от мультиаккаунтов).
"""
from __future__ import annotations

import json
import random
from collections import Counter
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from . import casino, config, duels
from .db import now, row, rows, scalar, tx
from .services import ServiceError, _adjust, get_setting, set_setting

_rng = random.SystemRandom()

# Статусы: miss — пусто · need_id — ждём ID игрока · pending — ждёт выдачи админом ·
# issued — выдано · declined — отклонено
OPEN_STATUSES = ("need_id", "pending")

DEFAULT_WIN_CHANCE = 50.0        # ежедневная (бесплатная) рулетка: шанс выиграть хоть что-то, %
DEFAULT_PAID_WIN_CHANCE = 60.0   # платная докрутка: по умолчанию выше, чем у бесплатной
MIN_WIN_CHANCE = 0.1
DEFAULT_PRIZES: list[dict[str, Any]] = [
    {"diamonds": 5, "weight": 28.0},
    {"diamonds": 11, "weight": 12.0},
    {"diamonds": 22, "weight": 6.0},
    {"diamonds": 55, "weight": 3.0},
    {"diamonds": 110, "weight": 0.9},
    {"diamonds": 275, "weight": 0.1},
]
MAX_PRIZES = 12
MAX_DIAMONDS = 100_000
PACKS = (1, 5, 10)          # сколько прокруток можно купить за один раз


# ───────────────────────── время (МСК) ─────────────────────────

def today() -> str:
    return duels.msk_now().strftime("%Y-%m-%d")


def seconds_to_next_spin() -> int:
    n = duels.msk_now()
    nxt = (n + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((nxt - n).total_seconds()))


def left_text(seconds: int | None = None) -> str:
    s = seconds_to_next_spin() if seconds is None else seconds
    h, m = s // 3600, (s % 3600) // 60
    return f"{h} ч {m:02d} мин" if h else f"{max(1, m)} мин"


# ───────────────────────── настройки ─────────────────────────

def label(diamonds: int) -> str:
    return "Не повезло" if diamonds <= 0 else f"{diamonds} 💎"


def _clean(prizes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for p in prizes:
        d, w = int(p["diamonds"]), float(p["weight"])
        if d < 0 or d > MAX_DIAMONDS or w <= 0:
            continue
        out.append({"diamonds": d, "weight": w})
    return out


def _stored_prizes() -> tuple[list[dict[str, Any]], float | None]:
    """(призы с алмазами из настроек, вес «пустого» исхода из старой таблицы или None)."""
    raw = get_setting("roulette_prizes")
    if raw:
        try:
            parsed = _clean(json.loads(raw))
            wins = [p for p in parsed if p["diamonds"] > 0]
            if wins:
                return wins, sum(p["weight"] for p in parsed if p["diamonds"] == 0)
        except (ValueError, TypeError, KeyError):
            pass
    return [dict(p) for p in DEFAULT_PRIZES], None


def win_chance(kind: str = "free") -> float:
    """Общий шанс выиграть хоть что-то, % — для ежедневной (``free``) или платной (``paid``) рулетки."""
    if kind == "paid":
        raw = get_setting("roulette_win_chance_paid")
        try:
            v = float(raw) if raw is not None else DEFAULT_PAID_WIN_CHANCE
        except ValueError:
            v = DEFAULT_PAID_WIN_CHANCE
        return v if MIN_WIN_CHANCE <= v <= 100 else DEFAULT_PAID_WIN_CHANCE
    raw = get_setting("roulette_win_chance")
    if raw is not None:
        try:
            v = float(raw)
            if MIN_WIN_CHANCE <= v <= 100:
                return v
        except ValueError:
            pass
    wins, zero_w = _stored_prizes()
    if get_setting("roulette_prizes") and zero_w is not None:     # таблица, сохранённая до появления отдельной настройки
        total = sum(p["weight"] for p in wins) + zero_w
        return sum(p["weight"] for p in wins) * 100.0 / total if total else 100.0
    return DEFAULT_WIN_CHANCE


def user_win_chance(uid: int, kind: str = "free") -> float:
    """Шанс игрока: личный (подкрутка админа), если задан, иначе общий для этого вида прокруток."""
    return casino.chance(uid, kind, win_chance(kind))


def prizes(win: float | None = None) -> list[dict[str, Any]]:
    """Текущая таблица исходов: призы + «не повезло» с весом, который даёт заданный шанс победы (по умолчанию — ежедневный)."""
    wins, _ = _stored_prizes()
    win = win_chance() if win is None else win
    out = [dict(p) for p in wins]
    if win < 100:
        s = sum(p["weight"] for p in wins)
        out.insert(0, {"diamonds": 0, "weight": s * (100.0 - win) / win})
    return out


def prize_amounts() -> list[int]:
    """Размеры возможных призов (алмазы) по возрастанию — это единственное, что видит игрок."""
    return sorted(p["diamonds"] for p in _stored_prizes()[0])


def set_win_chance(text: str, kind: str = "free") -> float:
    v = casino.parse_pct(text, kind)
    set_setting("roulette_win_chance_paid" if kind == "paid" else "roulette_win_chance", repr(v))
    return v


def with_chances(items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    items = prizes() if items is None else items
    total = sum(p["weight"] for p in items) or 1.0
    return [{**p, "label": label(p["diamonds"]), "chance": p["weight"] * 100.0 / total} for p in items]


def pct(value: float) -> str:
    s = f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{s}%"


def parse_prizes(text: str) -> list[dict[str, Any]]:
    """Строки вида ``алмазы | вес`` (вес — любое число, шансы считаются из долей). ``0 | 50`` — пустой исход."""
    items: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.fullmatch(r"(\d{1,6})\s*(?:💎|алм\w*)?\s*[|;:\-–—=]+\s*(\d+(?:[.,]\d+)?)\s*%?", line, flags=re.I)
        if not m:
            raise ServiceError(f"Не понял строку «{line[:40]}». Формат: <алмазы> | <шанс>, например 11 | 12")
        d, w = int(m.group(1)), float(m.group(2).replace(",", "."))
        if d > MAX_DIAMONDS:
            raise ServiceError(f"Слишком много алмазов в одной строке (максимум {MAX_DIAMONDS}).")
        if w <= 0:
            raise ServiceError("Шанс должен быть больше нуля.")
        items.append({"diamonds": d, "weight": w})
    if not items:
        raise ServiceError("Пришлите хотя бы одну строку, например: 0 | 50")
    if len(items) > MAX_PRIZES:
        raise ServiceError(f"Не больше {MAX_PRIZES} строк.")
    if len({p["diamonds"] for p in items}) != len(items):
        raise ServiceError("Значения алмазов в строках не должны повторяться.")
    if not any(p["diamonds"] > 0 for p in items):
        raise ServiceError("Нужен хотя бы один приз с алмазами больше нуля.")
    return items


def save_prizes(text: str) -> list[dict[str, Any]]:
    """Сохраняет призы. Строка ``0 | вес`` (если есть) задаёт шанс победы; без неё шанс победы остаётся прежним."""
    items = parse_prizes(text)
    wins = sorted((p for p in items if p["diamonds"] > 0), key=lambda p: p["diamonds"])
    zero_w = sum(p["weight"] for p in items if p["diamonds"] == 0)
    win = win_chance()
    if zero_w > 0:
        s = sum(p["weight"] for p in wins)
        win = max(MIN_WIN_CHANCE, s * 100.0 / (s + zero_w))
    set_setting("roulette_prizes", json.dumps(wins))
    set_setting("roulette_win_chance", repr(round(win, 6)))
    return prizes()


def expected_diamonds(items: list[dict[str, Any]] | None = None, kind: str = "free") -> float:
    """Среднее число алмазов на прокрутку (по умолчанию — при общем шансе ежедневной рулетки; kind='paid' — платной)."""
    items = prizes(win_chance(kind)) if items is None else items
    return sum(p["diamonds"] * p["chance"] / 100.0 for p in with_chances(items))


def is_enabled() -> bool:
    raw = get_setting("roulette_enabled")
    return config.ROULETTE_ENABLED if raw is None else raw == "1"


def toggle_enabled() -> bool:
    new = not is_enabled()
    set_setting("roulette_enabled", "1" if new else "0")
    return new


def daily_budget() -> int:
    raw = get_setting("roulette_budget")
    try:
        return max(0, int(float(raw))) if raw is not None else config.ROULETTE_BUDGET
    except ValueError:
        return config.ROULETTE_BUDGET


def set_budget(text: str) -> int:
    t = (text or "").strip().replace(" ", "")
    if not re.fullmatch(r"\d{1,7}", t):
        raise ServiceError("Нужно целое число алмазов в сутки, например 500. 0 — без ограничения.")
    set_setting("roulette_budget", str(int(t)))
    return int(t)


def price() -> float:
    raw = get_setting("roulette_price")
    try:
        v = float(raw) if raw is not None else config.ROULETTE_PRICE
    except ValueError:
        v = config.ROULETTE_PRICE
    return v if v > 0 else config.ROULETTE_PRICE


def set_price(text: str) -> float:
    t = (text or "").strip().replace(",", ".").replace(" ", "").replace("₽", "")
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", t) or float(t) <= 0:
        raise ServiceError("Нужна сумма в рублях больше нуля, например 25.")
    set_setting("roulette_price", t)
    return float(t)


def pack_price(n: int) -> float:
    return round(price() * n, 2)


# ───────────────────────── бюджет и розыгрыш ─────────────────────────

def spent_today(day: str | None = None) -> int:
    return int(scalar("SELECT COALESCE(SUM(diamonds),0) FROM roulette_spins WHERE day=? AND kind='free' AND status<>'declined'", (day or today(),)))


def fund_left(day: str | None = None) -> int | None:
    """Остаток дневного бюджета (None — без ограничения)."""
    b = daily_budget()
    return None if b <= 0 else max(0, b - spent_today(day))


def fund_exhausted() -> bool:
    left = fund_left()
    if left is None:
        return False
    smallest = min((p["diamonds"] for p in prizes() if p["diamonds"] > 0), default=0)
    return left < smallest


def _pick(items: list[dict[str, Any]], left: int | None) -> dict[str, Any]:
    pool = [dict(p) for p in items]
    if left is not None:
        zero = next((p for p in pool if p["diamonds"] == 0), None)
        keep = []
        for p in pool:
            if p["diamonds"] > left:
                if zero is not None:
                    zero["weight"] += p["weight"]   # не помещается в бюджет → вес уходит на «не повезло»
                continue
            keep.append(p)
        pool = keep or [{"diamonds": 0, "weight": 1.0}]
    total = sum(p["weight"] for p in pool)
    x = _rng.uniform(0, total)
    acc = 0.0
    for p in pool:
        acc += p["weight"]
        if x < acc:
            return p
    return pool[-1]


def get_spin(sid: int):
    return row("SELECT * FROM roulette_spins WHERE id=?", (sid,))


def today_spin(uid: int):
    """Сегодняшняя БЕСПЛАТНАЯ прокрутка игрока (None — ещё не крутил)."""
    return row("SELECT * FROM roulette_spins WHERE user_id=? AND day=? AND kind='free'", (uid, today()))


def can_buy(uid: int) -> bool:
    """Платные прокрутки открываются после бесплатной (или если бесплатную нельзя использовать из-за исчерпанного фонда)."""
    return roulette_open() and (today_spin(uid) is not None or fund_exhausted())


def roulette_open() -> bool:
    return is_enabled()


def spin(uid: int):
    """Бесплатная прокрутка: проверки, выбор приза и запись — одной транзакцией. Возвращает строку roulette_spins."""
    if not is_enabled():
        raise ServiceError("Рулетка сейчас на паузе. Загляните позже.")
    day = today()
    with tx() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")      # блокируем запись: бюджет и «одна бесплатная» проверяются без гонок
        if c.execute("SELECT 1 FROM roulette_spins WHERE user_id=? AND day=? AND kind='free'", (uid, day)).fetchone():
            raise ServiceError(f"Бесплатная прокрутка сегодня уже использована. Новая — через {left_text()}, "
                               "а докрутить можно прямо сейчас за баланс.")
        budget = daily_budget()
        left = None
        if budget > 0:
            spent = c.execute("SELECT COALESCE(SUM(diamonds),0) s FROM roulette_spins WHERE day=? AND kind='free' AND status<>'declined'", (day,)).fetchone()["s"]
            left = max(0, budget - spent)
            smallest = min((p["diamonds"] for p in prizes() if p["diamonds"] > 0), default=0)
            if left < smallest:
                raise ServiceError("Призовой фонд бесплатных прокруток на сегодня закончился — прокрутка не потрачена. Приходите завтра!")
        prize = _pick(prizes(user_win_chance(uid, "free")), left)
        try:
            cur = c.execute("""INSERT INTO roulette_spins(user_id,day,diamonds,status,kind,price,created_at)
                               VALUES(?,?,?,?,'free',0,?)""",
                            (uid, day, prize["diamonds"], "need_id" if prize["diamonds"] > 0 else "miss", now()))
        except sqlite3.IntegrityError:
            raise ServiceError("Бесплатная прокрутка сегодня уже использована.")
        if prize["diamonds"] > 0:
            c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
                      (uid, "roulette", "Рулетка: выигрыш", f"Выпало {prize['diamonds']} 💎. Укажите игровой ID, чтобы получить приз.", now()))
        return c.execute("SELECT * FROM roulette_spins WHERE id=?", (cur.lastrowid,)).fetchone()


def buy_spins(uid: int, n: int) -> list:
    """Платные прокрутки пакетом (1/5/10): списание с баланса и все результаты — одной транзакцией (всё или ничего)."""
    if n not in PACKS:
        raise ServiceError("Можно купить 1, 5 или 10 прокруток.")
    if not is_enabled():
        raise ServiceError("Рулетка сейчас на паузе. Загляните позже.")
    day = today()
    with tx() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        used_free = c.execute("SELECT 1 FROM roulette_spins WHERE user_id=? AND day=? AND kind='free'", (uid, day)).fetchone()
        if not used_free and not fund_exhausted():
            raise ServiceError("Сначала используйте бесплатную прокрутку — докрутка откроется после неё.")
        cost = pack_price(n)
        _adjust(c, uid, -cost, "roulette", f"Рулетка: {n} прокр.", ref=f"roulette:{day}")
        items = prizes(user_win_chance(uid, "paid"))
        per = round(cost / n, 2)
        ids = []
        for _ in range(n):
            prize = _pick(items, None)
            cur = c.execute("""INSERT INTO roulette_spins(user_id,day,diamonds,status,kind,price,created_at)
                               VALUES(?,?,?,?,'paid',?,?)""",
                            (uid, day, prize["diamonds"], "need_id" if prize["diamonds"] > 0 else "miss", per, now()))
            ids.append(cur.lastrowid)
        won = [i for i in ids if c.execute("SELECT diamonds FROM roulette_spins WHERE id=?", (i,)).fetchone()["diamonds"] > 0]
        if won:
            total = c.execute(f"SELECT SUM(diamonds) s FROM roulette_spins WHERE id IN ({','.join('?' * len(won))})", won).fetchone()["s"]
            c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
                      (uid, "roulette", "Рулетка: выигрыш", f"Докрутка ×{n}: выпало {total} 💎. Укажите игровой ID, чтобы получить приз.", now()))
        return c.execute(f"SELECT * FROM roulette_spins WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id", ids).fetchall()


def summarize(spins) -> dict[str, Any]:
    """Сводка пакета: сколько пустых, выигрыши по номиналам, сумма алмазов."""
    cnt = Counter(s["diamonds"] for s in spins)
    return {"n": len(spins), "misses": cnt.get(0, 0), "wins": {d: k for d, k in sorted(cnt.items(), reverse=True) if d > 0},
            "total": sum(s["diamonds"] for s in spins)}


# ───────────────────────── получение приза ─────────────────────────

_ID_RE = re.compile(r"^\s*(\d{6,12})\s*(?:[\s(/,:;\-–—]+)\s*(\d{3,6})\s*\)?\s*$")


def parse_game_id(text: str) -> tuple[str, str]:
    m = _ID_RE.match(text or "")
    if not m:
        raise ServiceError("Не понял ID. Пришлите Game ID и Server ID через пробел, например: 123456789 (1234)")
    return m.group(1), m.group(2)


def unclaimed(uid: int):
    return rows("SELECT * FROM roulette_spins WHERE user_id=? AND status='need_id' AND diamonds>0 ORDER BY id", (uid,))


def unclaimed_total(uid: int) -> tuple[int, int]:
    """(штук выигрышей, алмазов) без игрового ID."""
    r = row("SELECT COUNT(*) n, COALESCE(SUM(diamonds),0) t FROM roulette_spins WHERE user_id=? AND status='need_id' AND diamonds>0", (uid,))
    return int(r["n"]), int(r["t"])


def submit_id(uid: int, text: str):
    """Игровой ID применяется ко ВСЕМ невостребованным призам игрока: получается одна заявка (batch) с общей суммой."""
    gid, srv = parse_game_id(text)
    with tx() as c:
        mine = c.execute("SELECT id, diamonds FROM roulette_spins WHERE user_id=? AND status='need_id' AND diamonds>0 ORDER BY id", (uid,)).fetchall()
        if not mine:
            raise ServiceError("Невостребованных призов нет.")
        cutoff = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        clash = c.execute("""SELECT 1 FROM roulette_spins WHERE game_id=? AND server_id=? AND user_id<>?
                             AND status IN ('pending','issued') AND claimed_at>=?""", (gid, srv, uid, cutoff)).fetchone()
        if clash:
            raise ServiceError("На этот игровой аккаунт за последние сутки уже оформлен приз другим игроком. Один аккаунт — один владелец.")
        batch = mine[0]["id"]
        ts = now()
        c.execute(f"""UPDATE roulette_spins SET status='pending', game_id=?, server_id=?, claimed_at=?, batch=?
                      WHERE status='need_id' AND id IN ({','.join('?' * len(mine))})""", (gid, srv, ts, batch, *[m["id"] for m in mine]))
        total = sum(m["diamonds"] for m in mine)
        c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
                  (uid, "roulette", "Рулетка: заявка на приз", f"{total} 💎 · ID {gid} ({srv}). Ожидает выдачи.", ts))
        return get_claim(batch, c)


def get_claim(batch: int, c=None):
    """Заявка целиком: игрок, ID, сумма, число выигрышей, статус."""
    sql = """SELECT batch, user_id, game_id, server_id, claimed_at, status, note, admin_id, decided_at,
                    SUM(diamonds) total, COUNT(*) n, MIN(day) day_from, MAX(day) day_to
             FROM roulette_spins WHERE batch=? GROUP BY batch"""
    return c.execute(sql, (batch,)).fetchone() if c is not None else row(sql, (batch,))


def _transition(batch: int, admin_id: int, new_status: str, note: str = ""):
    with tx() as c:
        cl = get_claim(batch, c)
        if not cl:
            raise ServiceError("Заявка не найдена.")
        if cl["status"] != "pending":
            raise ServiceError("Заявка уже обработана другим администратором.")
        if new_status == "need_id":
            c.execute("""UPDATE roulette_spins SET status='need_id', game_id=NULL, server_id=NULL, claimed_at=NULL, batch=NULL,
                         admin_id=?, note=? WHERE batch=? AND status='pending'""", (admin_id, note[:300], batch))
            return cl, None
        c.execute("UPDATE roulette_spins SET status=?, admin_id=?, note=?, decided_at=? WHERE batch=? AND status='pending'",
                  (new_status, admin_id, note[:300], now(), batch))
        return cl, get_claim(batch, c)


def mark_issued(batch: int, admin_id: int):
    return _transition(batch, admin_id, "issued")


def decline(batch: int, admin_id: int, reason: str = ""):
    return _transition(batch, admin_id, "declined", reason)


def request_id_again(batch: int, admin_id: int, reason: str = ""):
    return _transition(batch, admin_id, "need_id", reason)


# ───────────────────────── выборки ─────────────────────────

def user_spins(uid: int, limit: int = 8):
    return rows("SELECT * FROM roulette_spins WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))


def user_day_summary(uid: int, limit: int = 7):
    """Итоги по дням: бесплатная/платные прокрутки и алмазы."""
    return rows("""SELECT day, SUM(kind IN ('free','paid')) n, SUM(kind='paid') paid, SUM(kind IN ('coin','mines','case','chat')) casino,
                          SUM(diamonds) total, GROUP_CONCAT(DISTINCT status) statuses FROM roulette_spins
                   WHERE user_id=? GROUP BY day ORDER BY day DESC LIMIT ?""", (uid, limit))


def queue(status: str, limit: int, offset: int):
    """Очередь для админа: для pending/issued/declined — заявки (batch), для need_id — игроки с невостребованными призами."""
    if status == "need_id":
        return rows("""SELECT NULL batch, s.user_id, SUM(s.diamonds) total, COUNT(*) n, u.full_name, u.username
                       FROM roulette_spins s LEFT JOIN users u ON u.user_id=s.user_id
                       WHERE s.status='need_id' AND s.diamonds>0 GROUP BY s.user_id ORDER BY MAX(s.id) DESC LIMIT ? OFFSET ?""", (limit, offset))
    return rows("""SELECT s.batch, s.user_id, SUM(s.diamonds) total, COUNT(*) n, u.full_name, u.username
                   FROM roulette_spins s LEFT JOIN users u ON u.user_id=s.user_id
                   WHERE s.status=? AND s.batch IS NOT NULL GROUP BY s.batch ORDER BY s.batch DESC LIMIT ? OFFSET ?""", (status, limit, offset))


def count(status: str) -> int:
    if status == "need_id":
        return int(scalar("SELECT COUNT(DISTINCT user_id) FROM roulette_spins WHERE status='need_id' AND diamonds>0"))
    return int(scalar("SELECT COUNT(DISTINCT batch) FROM roulette_spins WHERE status=? AND batch IS NOT NULL", (status,)))


def stats() -> dict[str, Any]:
    day = today()
    return {
        "spins_today": int(scalar("SELECT COUNT(*) FROM roulette_spins WHERE day=? AND kind IN ('free','paid')", (day,))),
        "paid_today": int(scalar("SELECT COUNT(*) FROM roulette_spins WHERE day=? AND kind='paid'", (day,))),
        "revenue_today": float(scalar("SELECT COALESCE(SUM(price),0) FROM roulette_spins WHERE day=? AND kind='paid'", (day,))),
        "wins_today": int(scalar("SELECT COUNT(*) FROM roulette_spins WHERE day=? AND diamonds>0 AND kind IN ('free','paid')", (day,))),
        "diamonds_today": int(scalar("SELECT COALESCE(SUM(diamonds),0) FROM roulette_spins WHERE day=? AND kind IN ('free','paid') AND status<>'declined'", (day,))),
        "free_spent_today": spent_today(day),
        "spins_total": int(scalar("SELECT COUNT(*) FROM roulette_spins WHERE kind IN ('free','paid')")),
        "revenue_total": float(scalar("SELECT COALESCE(SUM(price),0) FROM roulette_spins WHERE kind='paid'")),
        "issued_total": int(scalar("SELECT COALESCE(SUM(diamonds),0) FROM roulette_spins WHERE status='issued'")),
        "pending": count("pending"),
        "need_id": count("need_id"),
    }
