"""Отзывы пользователей: хранение, ограничение частоты, статус публикации в чате отзывов."""
from __future__ import annotations

from datetime import datetime, timedelta

from .db import execute, now, row, rows, scalar, tx
from .services import ServiceError

MIN_LEN, MAX_LEN = 10, 1000
COOLDOWN_MIN = 60


def check_text(text: str) -> str:
    text = (text or "").strip()
    if len(text) < MIN_LEN:
        raise ServiceError(f"Отзыв слишком короткий — напишите хотя бы {MIN_LEN} символов.")
    if len(text) > MAX_LEN:
        raise ServiceError(f"Отзыв слишком длинный — максимум {MAX_LEN} символов.")
    return text


def _check_cooldown(c, uid: int) -> None:
    last = c.execute("SELECT created_at FROM reviews WHERE user_id=? ORDER BY id DESC", (uid,)).fetchone()
    if last:
        wait = datetime.fromisoformat(last["created_at"]) + timedelta(minutes=COOLDOWN_MIN) - datetime.now()
        if wait.total_seconds() > 0:
            raise ServiceError(f"Отзывы можно отправлять раз в {COOLDOWN_MIN} минут. Попробуйте через {int(wait.total_seconds() // 60) + 1} мин.")


def check_cooldown(uid: int) -> None:
    """Ранняя проверка лимита — чтобы не просить текст у того, кто всё равно не сможет отправить."""
    with tx() as c:
        _check_cooldown(c, uid)


def create_review(uid: int, text: str, anonymous: bool) -> int:
    text = check_text(text)
    with tx() as c:
        _check_cooldown(c, uid)
        cur = c.execute("INSERT INTO reviews(user_id,text,anonymous,status,created_at) VALUES(?,?,?,'pending',?)",
                        (uid, text, 1 if anonymous else 0, now()))
        return cur.lastrowid


def get_review(rid: int):
    return row("""SELECT r.*, u.full_name, u.username FROM reviews r LEFT JOIN users u ON u.user_id=r.user_id WHERE r.id=?""", (rid,))


def mark_sent(rid: int, message_id: int | None) -> None:
    execute("UPDATE reviews SET status='sent', chat_message_id=?, error=NULL WHERE id=?", (message_id, rid))


def mark_failed(rid: int, error: str) -> None:
    execute("UPDATE reviews SET status='failed', error=? WHERE id=?", ((error or "")[:300], rid))


def mark_hidden(rid: int) -> None:
    execute("UPDATE reviews SET status='hidden' WHERE id=?", (rid,))


def list_reviews(status: str | None, limit: int, offset: int):
    where, args = ("WHERE r.status=?", [status]) if status else ("", [])
    return rows(f"""SELECT r.*, u.full_name, u.username FROM reviews r LEFT JOIN users u ON u.user_id=r.user_id
                    {where} ORDER BY r.id DESC LIMIT ? OFFSET ?""", (*args, limit, offset))


def count_reviews(status: str | None = None) -> int:
    return scalar("SELECT COUNT(*) FROM reviews" + (" WHERE status=?" if status else ""), (status,) if status else ())


def user_reviews(uid: int, limit: int = 5):
    return rows("SELECT * FROM reviews WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))
