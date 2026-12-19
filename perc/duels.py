"""Ежедневный турнир 1v1: 8 игроков, регистрация по МСК, взнос с баланса, приз победителю.

Всё время считается по Москве (UTC+3, без перехода на летнее время), независимо от часового пояса сервера.
Настройки (взнос, приз, места, окно регистрации) хранятся в таблице settings и меняются в админ-панели;
каждый турнир запоминает свои значения в момент создания.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, time, timedelta, timezone
from typing import Any

from . import config
from .db import execute, now, row, rows, scalar, tx
from .services import (LANES, ServiceError, _adjust, get_setting, normalize_lane, rank_for, set_setting)

MSK = timezone(timedelta(hours=3))


def msk_now() -> datetime:
    """Текущее время по Москве. В тестах подменяется."""
    return datetime.now(MSK)


# ───────────────────────── настройки ─────────────────────────

def parse_hhmm(text: str) -> time:
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", text or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ServiceError("Время нужно в формате ЧЧ:ММ, например 17:00.")
    return time(int(m.group(1)), int(m.group(2)))


def settings() -> dict[str, Any]:
    def f(key, default):
        try:
            return float(get_setting(key, str(default)))
        except (TypeError, ValueError):
            return float(default)
    return {
        "fee": f("duel_fee", config.DUEL_FEE),
        "prize": f("duel_prize", config.DUEL_PRIZE),
        "slots": int(f("duel_slots", config.DUEL_SLOTS)),
        "open": get_setting("duel_open", config.DUEL_OPEN) or "17:00",
        "close": get_setting("duel_close", config.DUEL_CLOSE) or "19:00",
        "enabled": (get_setting("duel_enabled", "1") or "1") == "1",
    }


def update_setting(key: str, raw: str) -> None:
    if key in ("fee", "prize"):
        try:
            v = round(float(raw.replace(",", ".").replace(" ", "")), 2)
        except ValueError:
            raise ServiceError("Нужно число, например 99.")
        if not 0 <= v <= config.MAX_AMOUNT:
            raise ServiceError("Сумма вне допустимых пределов.")
        set_setting(f"duel_{key}", v)
    elif key == "slots":
        if not raw.strip().isdigit() or not 2 <= int(raw) <= 64:
            raise ServiceError("Количество мест — целое число от 2 до 64.")
        set_setting("duel_slots", int(raw))
    elif key in ("open", "close"):
        t = parse_hhmm(raw)
        other = parse_hhmm(settings()["close" if key == "open" else "open"])
        if key == "open" and t >= other or key == "close" and t <= other:
            raise ServiceError("Время открытия должно быть раньше времени закрытия.")
        set_setting(f"duel_{key}", t.strftime("%H:%M"))
    else:
        raise ServiceError("Неизвестная настройка.")


def toggle_enabled() -> bool:
    new = not settings()["enabled"]
    set_setting("duel_enabled", "1" if new else "0")
    return new


# ───────────────────────── турнир дня ─────────────────────────

def today_key(at: datetime | None = None) -> str:
    return (at or msk_now()).strftime("%Y-%m-%d")


def get_duel(did: int):
    return row("SELECT * FROM duels WHERE id=?", (did,))


def ensure_today(at: datetime | None = None):
    """Турнир на сегодня (МСК): создаётся при первом обращении. None — если ежедневные турниры отключены и его нет."""
    day = today_key(at)
    st = settings()
    with tx() as c:
        d = c.execute("SELECT * FROM duels WHERE day=?", (day,)).fetchone()
        if d is None:
            if not st["enabled"]:
                return None
            c.execute("""INSERT INTO duels(day,status,fee,prize,slots,open_time,close_time,created_at)
                         VALUES(?,?,?,?,?,?,?,?)""", (day, "active", st["fee"], st["prize"], st["slots"], st["open"], st["close"], now()))
        elif d["status"] == "active" and not c.execute(
                "SELECT 1 FROM duel_entries WHERE duel_id=? AND status IN ('paid','dq')", (d["id"],)).fetchone():
            # пока никто не записался, турнир следует актуальным настройкам
            c.execute("UPDATE duels SET fee=?,prize=?,slots=?,open_time=?,close_time=? WHERE id=?",
                      (st["fee"], st["prize"], st["slots"], st["open"], st["close"], d["id"]))
        return c.execute("SELECT * FROM duels WHERE day=?", (day,)).fetchone()


def _bounds(d, at: datetime | None = None) -> tuple[datetime, datetime]:
    day = datetime.strptime(d["day"], "%Y-%m-%d")
    o, c = parse_hhmm(d["open_time"]), parse_hhmm(d["close_time"])
    return (datetime.combine(day.date(), o, tzinfo=MSK), datetime.combine(day.date(), c, tzinfo=MSK))


def phase(d, at: datetime | None = None) -> str:
    """cancelled | finished | upcoming | open | closed."""
    if d["status"] == "cancelled":
        return "cancelled"
    if d["status"] == "finished":
        return "finished"
    if d["reg_override"] == "open":
        return "open"
    if d["reg_override"] == "closed":
        return "closed"
    at = at or msk_now()
    start, end = _bounds(d)
    if at < start:
        return "upcoming"
    if at >= end:
        return "closed"
    return "open"


def phase_label(d, at: datetime | None = None) -> str:
    return {"cancelled": "отменён", "finished": "завершён", "upcoming": "регистрация ещё не началась",
            "open": "регистрация открыта", "closed": "регистрация закрыта"}[phase(d, at)]


def window_text(d) -> str:
    return f"{d['open_time']}–{d['close_time']} МСК"


def entries(did: int, include_all: bool = False):
    where = "" if include_all else "AND e.status IN ('paid','dq')"
    return rows(f"""SELECT e.*, u.full_name, u.username FROM duel_entries e LEFT JOIN users u ON u.user_id=e.user_id
                    WHERE e.duel_id=? {where} ORDER BY e.id""", (did,))


def active_entries(did: int):
    return [e for e in entries(did) if e["status"] == "paid"]


def seats_taken(did: int) -> int:
    return scalar("SELECT COUNT(*) FROM duel_entries WHERE duel_id=? AND status='paid'", (did,))


def entry_of(did: int, uid: int):
    return row("SELECT * FROM duel_entries WHERE duel_id=? AND user_id=? AND status IN ('paid','dq')", (did, uid))


def user_duels(uid: int, limit: int = 8):
    return rows("""SELECT e.*, d.day, d.status AS duel_status, d.prize, d.winner_id FROM duel_entries e
                   JOIN duels d ON d.id=e.duel_id WHERE e.user_id=? AND e.status IN ('paid','dq')
                   ORDER BY e.id DESC LIMIT ?""", (uid, limit))


def list_duels(limit: int, offset: int):
    return rows("SELECT * FROM duels ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))


def count_duels() -> int:
    return scalar("SELECT COUNT(*) FROM duels")


def unfinished_duels():
    return rows("""SELECT * FROM duels WHERE status='active' AND id IN
                   (SELECT duel_id FROM duel_entries WHERE status='paid') ORDER BY id""")


# ───────────────────────── участие ─────────────────────────

def join(did: int, uid: int, nick: str, lane: str, at: datetime | None = None):
    """Запись на турнир: проверки + списание взноса с баланса — одной транзакцией. Дубли невозможны."""
    nick = (nick or "").strip()
    if not 2 <= len(nick) <= 24:
        raise ServiceError("Игровой ник — от 2 до 24 символов.")
    lane = normalize_lane(lane) or ""
    if lane not in LANES:
        raise ServiceError("Выберите игровую линию из списка.")
    with tx() as c:
        d = c.execute("SELECT * FROM duels WHERE id=?", (did,)).fetchone()
        if not d:
            raise ServiceError("Турнир не найден.")
        ph = phase(d, at)
        if ph == "upcoming":
            raise ServiceError(f"Регистрация ещё не началась: она идёт {window_text(d)}.")
        if ph != "open":
            raise ServiceError("Регистрация на этот турнир закрыта." if ph == "closed" else f"Турнир {phase_label(d, at)}.")
        mine = c.execute("SELECT status FROM duel_entries WHERE duel_id=? AND user_id=? AND status IN ('paid','dq')", (did, uid)).fetchone()
        if mine:
            raise ServiceError("Вы дисквалифицированы с этого турнира." if mine["status"] == "dq"
                               else "Вы уже зарегистрированы на этот турнир — повторная запись не нужна.")
        taken = c.execute("SELECT COUNT(*) n FROM duel_entries WHERE duel_id=? AND status='paid'", (did,)).fetchone()["n"]
        if taken >= d["slots"]:
            raise ServiceError(f"Все места заняты ({taken}/{d['slots']}).")
        if d["fee"] > 0:
            _adjust(c, uid, -d["fee"], "duel_fee", f"Взнос за турнир 1v1 от {d['day']}", ref=f"duel:{did}")
        try:
            cur = c.execute("""INSERT INTO duel_entries(duel_id,user_id,nick,lane,status,fee,created_at)
                               VALUES(?,?,?,?,'paid',?,?)""", (did, uid, nick, lane, d["fee"], now()))
        except sqlite3.IntegrityError:
            raise ServiceError("Вы уже зарегистрированы на этот турнир — повторная запись не нужна.")
        return c.execute("SELECT * FROM duel_entries WHERE id=?", (cur.lastrowid,)).fetchone()


def leave(did: int, uid: int, at: datetime | None = None):
    """Отмена участия до закрытия регистрации — взнос возвращается."""
    with tx() as c:
        d = c.execute("SELECT * FROM duels WHERE id=?", (did,)).fetchone()
        if not d:
            raise ServiceError("Турнир не найден.")
        if phase(d, at) != "open":
            raise ServiceError("Отменить участие можно только пока идёт регистрация. Обратитесь в поддержку.")
        e = c.execute("SELECT * FROM duel_entries WHERE duel_id=? AND user_id=? AND status='paid'", (did, uid)).fetchone()
        if not e:
            raise ServiceError("Вы не записаны на этот турнир.")
        c.execute("UPDATE duel_entries SET status='refunded' WHERE id=? AND status='paid'", (e["id"],))
        if e["fee"] > 0:
            _adjust(c, uid, e["fee"], "duel_refund", f"Возврат взноса: отмена участия в турнире 1v1 от {d['day']}", ref=f"duel:{did}")
        return e


# ───────────────────────── управление ─────────────────────────

def set_override(did: int, value: str | None) -> None:
    if value not in (None, "open", "closed"):
        raise ServiceError("Недопустимое значение.")
    d = get_duel(did)
    if not d or d["status"] != "active":
        raise ServiceError("Турнир уже завершён или отменён.")
    execute("UPDATE duels SET reg_override=? WHERE id=?", (value, did))


def cancel_duel(did: int, admin_id: int) -> list[Any]:
    """Отмена турнира: всем участникам возвращается взнос. Возвращает список возвратов [(user_id, fee)]."""
    with tx() as c:
        d = c.execute("SELECT * FROM duels WHERE id=?", (did,)).fetchone()
        if not d:
            raise ServiceError("Турнир не найден.")
        if d["status"] != "active":
            raise ServiceError("Турнир уже завершён или отменён.")
        c.execute("UPDATE duels SET status='cancelled', finished_at=? WHERE id=? AND status='active'", (now(), did))
        refunds = []
        for e in c.execute("SELECT * FROM duel_entries WHERE duel_id=? AND status='paid'", (did,)).fetchall():
            c.execute("UPDATE duel_entries SET status='refunded' WHERE id=?", (e["id"],))
            if e["fee"] > 0:
                _adjust(c, e["user_id"], e["fee"], "duel_refund", f"Возврат взноса: турнир 1v1 от {d['day']} отменён", ref=f"duel:{did}")
            refunds.append((e["user_id"], e["fee"]))
        return refunds


def disqualify(did: int, uid: int, admin_id: int, reason: str = ""):
    """Дисквалификация игрока: место освобождается для подсчёта победителя, взнос не возвращается."""
    with tx() as c:
        d = c.execute("SELECT * FROM duels WHERE id=?", (did,)).fetchone()
        if not d or d["status"] != "active":
            raise ServiceError("Турнир уже завершён или отменён — дисквалификация невозможна.")
        e = c.execute("SELECT * FROM duel_entries WHERE duel_id=? AND user_id=? AND status IN ('paid','dq')", (did, uid)).fetchone()
        if not e:
            raise ServiceError("Игрок не участвует в этом турнире.")
        if e["status"] == "dq":
            raise ServiceError("Игрок уже дисквалифицирован.")
        c.execute("UPDATE duel_entries SET status='dq', dq_reason=? WHERE id=?", ((reason or "")[:300], e["id"]))
        return d, e


def set_winner(did: int, uid: int, admin_id: int) -> dict[str, Any]:
    """Итог дня: победитель получает приз на баланс, у всех участников +1 турнир. Повторно внести нельзя."""
    with tx() as c:
        d = c.execute("SELECT * FROM duels WHERE id=?", (did,)).fetchone()
        if not d:
            raise ServiceError("Турнир не найден.")
        if d["status"] != "active":
            raise ServiceError("Результат уже внесён или турнир отменён.")
        if phase(d) == "open":
            raise ServiceError("Регистрация ещё идёт — закройте её, прежде чем вносить результат.")
        players = [r["user_id"] for r in c.execute("SELECT user_id FROM duel_entries WHERE duel_id=? AND status='paid'", (did,))]
        if uid not in players:
            raise ServiceError("Победитель должен быть участником турнира (не дисквалифицированным).")
        for p in players:
            win = 1 if p == uid else 0
            c.execute("""UPDATE users SET tournaments=tournaments+1, wins=wins+?, prizes=prizes+?, prize_total=prize_total+?
                         WHERE user_id=?""", (win, win, d["prize"] if win else 0, p))
            u = c.execute("SELECT tournaments,wins FROM users WHERE user_id=?", (p,)).fetchone()
            c.execute("UPDATE users SET rank=? WHERE user_id=?", (rank_for(u["tournaments"], u["wins"]), p))
            title = f"Турнир 1v1 от {d['day']}"
            c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
                      (p, "result", f"Итог: {title}",
                       ("Победа! " + f"Приз {d['prize']:g} ₽ начислен на баланс.") if win else "Участие.", now()))
        if d["prize"] > 0:
            _adjust(c, uid, d["prize"], "duel_prize", f"Приз: турнир 1v1 от {d['day']}", ref=f"duel:{did}")
        c.execute("UPDATE duels SET status='finished', winner_id=?, finished_at=? WHERE id=? AND status='active'", (uid, now(), did))
        return {"duel": d, "winner": uid, "players": players}


# ───────────────────────── для планировщика ─────────────────────────

def due_close_notices(at: datetime | None = None):
    """Турниры, у которых регистрация закрылась, а уведомление ещё не отправлялось."""
    out = []
    for d in rows("SELECT * FROM duels WHERE status='active' AND notified_close=0"):
        if phase(d, at) == "closed":
            out.append(d)
    return out


def mark_close_notified(did: int) -> bool:
    with tx() as c:
        cur = c.execute("UPDATE duels SET notified_close=1 WHERE id=? AND notified_close=0", (did,))
        return cur.rowcount == 1
