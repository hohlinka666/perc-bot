"""Оплата звёздами Telegram и приём подарков/NFT: настройки, зачисление на баланс (ровно один раз), заявки на подарки."""
from __future__ import annotations

import re
import sqlite3

from . import config
from .db import execute, now, row, rows, scalar, tx
from .services import ServiceError, _adjust, get_setting, set_setting

_USERNAME = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{4,31})$")
_LINK = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{4,31})/?$", re.I)


# ───────────────────────── настройки ─────────────────────────

def stars_enabled() -> bool:
    return get_setting("stars_on", "1") == "1"


def gifts_enabled() -> bool:
    return get_setting("gifts_on", "1") == "1"


def toggle(kind: str) -> bool:
    key = {"stars": "stars_on", "gifts": "gifts_on"}[kind]
    new = "0" if get_setting(key, "1") == "1" else "1"
    set_setting(key, new)
    return new == "1"


def rate() -> float:
    try:
        return float(get_setting("stars_rate", str(config.STARS_RATE)))
    except (TypeError, ValueError):
        return config.STARS_RATE


def min_stars() -> int:
    try:
        return int(get_setting("stars_min", str(config.STARS_MIN)))
    except (TypeError, ValueError):
        return config.STARS_MIN


def to_rub(stars: int) -> float:
    return round(stars * rate(), 2)


def set_rate(text: str) -> float:
    try:
        v = float((text or "").replace(",", ".").replace("₽", "").strip())
    except ValueError:
        raise ServiceError("Курс — число, например <code>1.5</code> (рублей за 1 звезду).") from None
    if not 0.01 <= v <= 1000:
        raise ServiceError("Курс должен быть от 0.01 до 1000 ₽ за звезду.")
    set_setting("stars_rate", repr(round(v, 4)))
    return v


def set_min_stars(text: str) -> int:
    t = (text or "").strip()
    if not t.isdigit() or not 1 <= int(t) <= config.STARS_MAX:
        raise ServiceError(f"Минимум — целое число звёзд от 1 до {config.STARS_MAX}.")
    set_setting("stars_min", t)
    return int(t)


def gift_profile() -> str:
    return get_setting("gift_profile", "") or ""


def set_gift_profile(text: str) -> str:
    """Профиль, на который пользователи пересылают подарки/NFT. Принимает @username или ссылку t.me/username."""
    t = (text or "").strip()
    m = _USERNAME.match(t) or _LINK.match(t)
    if not m:
        raise ServiceError("Отправьте профиль в виде <code>@username</code> или ссылки <code>https://t.me/username</code>.")
    name = "@" + m.group(1)
    set_setting("gift_profile", name)
    return name


def clear_gift_profile() -> None:
    set_setting("gift_profile", "")


def validate_stars(n: int) -> int:
    if not stars_enabled():
        raise ServiceError("Оплата звёздами сейчас отключена.")
    if n < min_stars():
        raise ServiceError(f"Минимум — {min_stars()} ⭐.")
    if n > config.STARS_MAX:
        raise ServiceError(f"Максимум за один раз — {config.STARS_MAX} ⭐.")
    return n


def parse_stars(text: str) -> int:
    t = (text or "").replace(" ", "").strip()
    if not t.isdigit():
        raise ServiceError("Отправьте количество звёзд целым числом, например <code>100</code>.")
    return validate_stars(int(t))


# ───────────────────────── зачисление звёзд ─────────────────────────

def credit_stars(uid: int, stars: int, rub: float, charge_id: str) -> float | None:
    """Зачисляет оплату один раз. Повторное уведомление с тем же charge_id возвращает None и ничего не меняет."""
    if not charge_id:
        raise ServiceError("Нет идентификатора платежа.")
    with tx() as c:
        try:
            c.execute("INSERT INTO star_payments(user_id,stars,rub,charge_id,created_at) VALUES(?,?,?,?,?)",
                      (uid, stars, rub, charge_id, now()))
        except sqlite3.IntegrityError:
            return None
        return _adjust(c, uid, rub, "stars", f"Оплата звёздами: {stars} ⭐", ref=f"stars:{charge_id}")


def stars_total() -> tuple[int, float]:
    return scalar("SELECT COALESCE(SUM(stars),0) FROM star_payments", (), 0), scalar("SELECT COALESCE(SUM(rub),0) FROM star_payments", (), 0.0)


# ───────────────────────── подарки / NFT ─────────────────────────

def create_gift(uid: int, description: str, proof_file_id: str | None) -> int:
    description = (description or "").strip()
    if not proof_file_id and len(description) < 5:
        raise ServiceError("Опишите подарок (ссылка на NFT или название) или приложите скриншот.")
    if len(description) > 800:
        raise ServiceError("Описание слишком длинное — максимум 800 символов.")
    if not gift_profile() or not gifts_enabled():
        raise ServiceError("Приём подарков сейчас недоступен.")
    with tx() as c:
        if c.execute("SELECT 1 FROM gift_requests WHERE user_id=? AND status='pending'", (uid,)).fetchone():
            raise ServiceError("У вас уже есть подарок на проверке — дождитесь решения администратора.")
        return c.execute("INSERT INTO gift_requests(user_id,description,proof_file_id,status,created_at) VALUES(?,?,?,'pending',?)",
                         (uid, description, proof_file_id, now())).lastrowid


def get_gift(gid: int):
    return row("SELECT * FROM gift_requests WHERE id=?", (gid,))


def user_gifts(uid: int, limit: int = 3):
    return rows("SELECT * FROM gift_requests WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))


def list_gifts(status: str, limit: int, offset: int):
    return rows("SELECT * FROM gift_requests WHERE status=? ORDER BY id DESC LIMIT ? OFFSET ?", (status, limit, offset))


def count_gifts(status: str = "pending") -> int:
    return scalar("SELECT COUNT(*) FROM gift_requests WHERE status=?", (status,))


def resolve_gift(gid: int, admin_id: int, approve: bool, amount: float = 0, note: str = ""):
    """Админ зачисляет подарок суммой в ₽ или отклоняет. Решение принимается один раз."""
    if approve:
        amount = round(float(amount), 2)
        if not 0 < amount <= config.MAX_AMOUNT:
            raise ServiceError("Сумма должна быть больше нуля и не больше лимита.")
    with tx() as c:
        g = c.execute("SELECT * FROM gift_requests WHERE id=?", (gid,)).fetchone()
        if not g:
            raise ServiceError("Заявка на подарок не найдена.")
        if g["status"] != "pending":
            raise ServiceError(f"Заявка #{gid} уже обработана (статус: {g['status']}).")
        if approve:
            _adjust(c, g["user_id"], amount, "gift", f"Подарок (заявка #{gid})", ref=f"gift:{gid}")
            c.execute("UPDATE gift_requests SET status='credited', amount=?, admin_id=?, note=?, decided_at=? WHERE id=?",
                      (amount, admin_id, note, now(), gid))
        else:
            c.execute("UPDATE gift_requests SET status='declined', admin_id=?, note=?, decided_at=? WHERE id=?",
                      (admin_id, note, now(), gid))
    return get_gift(gid)
