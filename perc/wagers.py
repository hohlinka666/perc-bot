"""Дуэль на деньги: два игрока ставят рубли с баланса и играют матч 1×1 в Mobile Legends под присмотром админа-судьи.

Порядок
-------
1. Игрок создаёт вызов: ставка уходит в «эскроу» (списывается с баланса сразу) — статус ``open``.
2. Другой игрок принимает вызов с такой же ставкой — статус ``matched``. Админы получают карточку матча.
3. Админ берёт матч на себя («судья») — статус ``ready``. Без судьи матч не начинается и выплата невозможна.
   Судья присылает игрокам комнату, видит, кто готов, и сам вносит победителя.
4. Победитель получает банк за вычетом комиссии (настройка ``wager_fee``, %). Отмена возвращает обе ставки целиком.
5. Нет соперника за ``OPEN_TTL`` или судья не пришёл за ``JUDGE_TTL`` — ставки возвращаются автоматически.

Деньги двигаются только внутри транзакций и только из состояний, в которых это разрешено: выплатить или вернуть ставку
второй раз нельзя. Игрок может участвовать только в одном незавершённом матче одновременно.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from . import owner
from .db import now, row, rows, scalar, tx
from .services import ServiceError, _adjust, get_setting, set_setting

OPEN_TTL = 30 * 60       # сколько живёт вызов без соперника
JUDGE_TTL = 15 * 60      # сколько ждём судью после того, как соперник найден
ACTIVE = ("open", "matched", "ready")

DEFAULT_MIN, DEFAULT_MAX, DEFAULT_FEE = 50.0, 5000.0, 10.0
MAX_FEE = 50.0


def _num(key: str, default: float) -> float:
    try:
        return float(get_setting(key))        # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def is_enabled() -> bool:
    return (get_setting("wager_enabled", "1") or "1") == "1"


def toggle_enabled() -> bool:
    new = not is_enabled()
    set_setting("wager_enabled", "1" if new else "0")
    return new


def limits() -> tuple[float, float]:
    lo, hi = _num("wager_min", DEFAULT_MIN), _num("wager_max", DEFAULT_MAX)
    return lo, max(lo, hi)


def fee_pct() -> float:
    v = _num("wager_fee", DEFAULT_FEE)
    return v if 0 <= v <= MAX_FEE else DEFAULT_FEE


def set_fee(text: str) -> float:
    try:
        v = round(float((text or "").replace(",", ".").replace("%", "").replace(" ", "")), 2)
    except ValueError:
        raise ServiceError("Комиссия — число в процентах, например 10.") from None
    if not 0 <= v <= MAX_FEE:
        raise ServiceError(f"Комиссия — от 0 до {fmt(MAX_FEE)}%.")
    set_setting("wager_fee", fmt(v))
    return v


def set_limits(text: str) -> tuple[float, float]:
    import re
    parts = [x.strip().replace(",", ".") for x in re.split(r"[|;/]", text or "")]
    try:
        lo, hi = (float(x) for x in parts)
    except ValueError:
        raise ServiceError("Формат: <мин. ставка> | <макс. ставка>, например 50 | 5000") from None
    if not (1 <= lo <= hi <= 100_000):
        raise ServiceError("Нужно: 1 ≤ мин ≤ макс ≤ 100000.")
    set_setting("wager_min", fmt(lo))
    set_setting("wager_max", fmt(hi))
    return lo, hi


def parse_stake(text) -> float:
    import re
    t = str(text or "").strip().replace(",", ".").replace(" ", "").replace("₽", "")
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", t):
        raise ServiceError("Ставка — число в рублях, например 100.")
    v = round(float(t), 2)
    lo, hi = limits()
    if not lo <= v <= hi:
        raise ServiceError(f"Ставка — от {fmt(lo)} до {fmt(hi)} ₽.")
    return v


def presets() -> list[float]:
    lo, hi = limits()
    out = [x for x in (50.0, 100.0, 200.0, 500.0, 1000.0) if lo <= x <= hi]
    return out or [lo]


def prize(stake: float, fee: float) -> float:
    """Сколько получает победитель: оба взноса минус комиссия."""
    return round(2 * stake * (1 - fee / 100.0), 2)


def get(wid: int):
    return row("SELECT * FROM wagers WHERE id=?", (wid,))


def active_of(uid: int):
    return row("SELECT * FROM wagers WHERE status IN ('open','matched','ready') AND (creator_id=? OR opp_id=?) ORDER BY id DESC",
               (uid, uid))


def open_list(exclude_uid: int | None = None, limit: int = 10) -> list[sqlite3.Row]:
    return rows("SELECT * FROM wagers WHERE status='open' AND creator_id<>? ORDER BY id DESC LIMIT ?", (exclude_uid or 0, limit))


def admin_list(limit: int = 20) -> list[sqlite3.Row]:
    return rows("SELECT * FROM wagers WHERE status IN ('matched','ready') ORDER BY id LIMIT ?", (limit,))


def history(uid: int, limit: int = 5) -> list[sqlite3.Row]:
    return rows("SELECT * FROM wagers WHERE status IN ('done','cancelled') AND (creator_id=? OR opp_id=?) ORDER BY id DESC LIMIT ?",
                (uid, uid, limit))


def stats() -> dict:
    return {"active": int(scalar("SELECT COUNT(*) FROM wagers WHERE status IN ('open','matched','ready')")),
            "done": int(scalar("SELECT COUNT(*) FROM wagers WHERE status='done'")),
            "turnover": float(scalar("SELECT COALESCE(SUM(stake*2),0) FROM wagers WHERE status='done'")),
            "fees": float(scalar("SELECT COALESCE(SUM(stake*2-payout),0) FROM wagers WHERE status='done'"))}


def _check_nick(nick: str) -> str:
    nick = (nick or "").strip()
    if not 2 <= len(nick) <= 24:
        raise ServiceError("Игровой ник — от 2 до 24 символов.")
    return nick


def _no_other_active(c, uid: int) -> None:
    if c.execute("SELECT 1 FROM wagers WHERE status IN ('open','matched','ready') AND (creator_id=? OR opp_id=?)", (uid, uid)).fetchone():
        raise ServiceError("У вас уже есть незавершённая дуэль на деньги. Завершите или отмените её.")


# ───────────────────────── игроки ─────────────────────────

def create(uid: int, stake: float, nick: str) -> int:
    if not is_enabled():
        raise ServiceError("Дуэли на деньги сейчас на паузе.")
    stake, nick = parse_stake(stake), _check_nick(nick)
    with tx() as c:
        _no_other_active(c, uid)
        _adjust(c, uid, -stake, "wager", "Дуэль на деньги: ставка")
        return c.execute("INSERT INTO wagers(creator_id,stake,fee_pct,status,creator_nick,created_at) VALUES(?,?,?,'open',?,?)",
                         (uid, stake, fee_pct(), nick, now())).lastrowid


def join(wid: int, uid: int, nick: str):
    if not is_enabled():
        raise ServiceError("Дуэли на деньги сейчас на паузе.")
    nick = _check_nick(nick)
    with tx() as c:
        w = c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()
        if not w or w["status"] != "open":
            raise ServiceError("Этот вызов уже недоступен.")
        if w["creator_id"] == uid:
            raise ServiceError("Нельзя играть против самого себя.")
        _no_other_active(c, uid)
        _adjust(c, uid, -w["stake"], "wager", f"Дуэль на деньги #{wid}: ставка")
        c.execute("UPDATE wagers SET opp_id=?, opp_nick=?, status='matched', matched_at=? WHERE id=?", (uid, nick, now(), wid))
        return c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()


def cancel_open(wid: int, uid: int) -> bool:
    """Автор отменяет вызов, пока никто не принял. Ставка возвращается."""
    with tx() as c:
        w = c.execute("SELECT * FROM wagers WHERE id=? AND status='open' AND creator_id=?", (wid, uid)).fetchone()
        if not w:
            raise ServiceError("Отменить можно только свой вызов, который ещё никто не принял.")
        _refund(c, w, "Дуэль на деньги: вызов отменён")
        return True


def set_ready(wid: int, uid: int):
    with tx() as c:
        w = c.execute("SELECT * FROM wagers WHERE id=? AND status='ready'", (wid,)).fetchone()
        if not w or uid not in (w["creator_id"], w["opp_id"]):
            raise ServiceError("Матч ещё не готов или уже завершён.")
        col = "creator_ready" if uid == w["creator_id"] else "opp_ready"
        c.execute(f"UPDATE wagers SET {col}=1 WHERE id=?", (wid,))
        return c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()


# ───────────────────────── админ-судья ─────────────────────────

def take(wid: int, admin_id: int):
    """Судья берёт матч. Только один админ может быть судьёй."""
    with tx() as c:
        cur = c.execute("UPDATE wagers SET status='ready', judge_id=?, judged_at=? WHERE id=? AND status='matched'", (admin_id, now(), wid))
        if cur.rowcount != 1:
            w = c.execute("SELECT judge_id FROM wagers WHERE id=?", (wid,)).fetchone()
            raise ServiceError("Матч уже ведёт другой админ." if w and w["judge_id"] else "Матч уже завершён или отменён.")
        return c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()


def _is_judge(w, admin_id: int) -> bool:
    return w["judge_id"] == admin_id or owner.is_owner(admin_id)


def finish(wid: int, admin_id: int, winner_id: int, note: str = ""):
    """Судья вносит победителя: банк минус комиссия уходит ему на баланс."""
    with tx() as c:
        w = c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()
        if not w or w["status"] != "ready":
            raise ServiceError("Матч уже завершён, отменён или судья ещё не назначен.")
        if not _is_judge(w, admin_id):
            raise ServiceError("Результат вносит только судья этого матча.")
        if winner_id not in (w["creator_id"], w["opp_id"]):
            raise ServiceError("Победитель должен быть одним из двух игроков.")
        pay = prize(w["stake"], w["fee_pct"])
        _adjust(c, winner_id, pay, "wager", f"Дуэль на деньги #{wid}: победа")
        c.execute("UPDATE wagers SET status='done', winner_id=?, payout=?, note=?, finished_at=? WHERE id=?",
                  (winner_id, pay, (note or "")[:500], now(), wid))
        return c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()


def cancel_by_admin(wid: int, admin_id: int, reason: str = ""):
    """Отмена матча судьёй (или любым админом, пока судьи нет): обе ставки возвращаются полностью."""
    with tx() as c:
        w = c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()
        if not w or w["status"] not in ("matched", "ready"):
            raise ServiceError("Матч уже завершён или отменён.")
        if w["status"] == "ready" and not _is_judge(w, admin_id):
            raise ServiceError("Отменить может только судья этого матча.")
        _refund(c, w, "Дуэль на деньги: матч отменён", reason)
        return c.execute("SELECT * FROM wagers WHERE id=?", (wid,)).fetchone()


def _refund(c, w, why: str, note: str = "") -> None:
    for uid in (w["creator_id"], w["opp_id"]):
        if uid:
            _adjust(c, uid, w["stake"], "wager", f"{why} #{w['id']}")
    c.execute("UPDATE wagers SET status='cancelled', note=?, finished_at=? WHERE id=?", ((note or "")[:500], now(), w["id"]))


# ───────────────────────── таймауты ─────────────────────────

def expire() -> list[sqlite3.Row]:
    """Возвращает ставки по вызовам без соперника и матчам без судьи. Возвращает отменённые матчи (для уведомлений)."""
    out = []
    t = datetime.now()
    open_cut = (t - timedelta(seconds=OPEN_TTL)).isoformat(timespec="seconds")
    judge_cut = (t - timedelta(seconds=JUDGE_TTL)).isoformat(timespec="seconds")
    with tx() as c:
        due = c.execute("SELECT * FROM wagers WHERE (status='open' AND created_at<=?) OR (status='matched' AND matched_at<=?)",
                        (open_cut, judge_cut)).fetchall()
        for w in due:
            _refund(c, w, "Дуэль на деньги: время вышло", "время ожидания истекло")
            out.append(w)
    return out
