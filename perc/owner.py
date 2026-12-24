"""Главный администратор (владелец, ``OWNER_ID``): пауза бота, состав админов, скрытый приём платежей, журнал.

Если ``OWNER_ID`` не задан, всё работает как раньше: панель владельца отключена.
"""
from __future__ import annotations

import contextvars

from . import config
from .db import execute, now, row, rows, tx

PAUSED_TEXT = "Бот временно на техническом обслуживании. Попробуйте позже."

# кто выполняет текущее действие — чтобы операции владельца по балансу не показывались админам
_actor: contextvars.ContextVar[int | None] = contextvars.ContextVar("perc_actor", default=None)


def is_owner(uid) -> bool:
    return bool(config.OWNER_ID) and uid == config.OWNER_ID


def is_top(uid: int) -> bool:
    """Доступ к базе целиком (копия/восстановление): только владелец, а без него — любой админ."""
    return is_owner(uid) if config.OWNER_ID else uid in config.ADMIN_IDS


def top_ids() -> list[int]:
    return [config.OWNER_ID] if config.OWNER_ID else list(config.ADMIN_IDS)


def set_actor(uid: int | None):
    return _actor.set(uid)


def reset_actor(token) -> None:
    _actor.reset(token)


def acting_as_owner() -> bool:
    return is_owner(_actor.get())


def signature(user) -> str:
    """Имя админа для карточек, которые видят другие. Имя владельца не показывается."""
    return "" if is_owner(user.id) else f" {user.full_name}"


# ───────────────────────── настройки ─────────────────────────

def _get(key: str) -> str:
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return "" if r is None else (r["value"] or "")


def _set(key: str, value: str) -> None:
    execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def log(action: str) -> None:
    execute("INSERT INTO owner_log(action,created_at) VALUES(?,?)", (action, now()))


def journal(limit: int = 15):
    return rows("SELECT * FROM owner_log ORDER BY id DESC LIMIT ?", (limit,))


# ───────────────────────── пауза ─────────────────────────

def paused() -> bool:
    return bool(config.OWNER_ID) and _get("paused") == "1"


def set_paused(value: bool) -> None:
    _set("paused", "1" if value else "0")
    log("Бот остановлен" if value else "Бот запущен")


def blocked(uid: int) -> bool:
    return paused() and not is_owner(uid)


# ───────────────────────── состав админов ─────────────────────────

def _ids(key: str) -> set[int]:
    return {int(x) for x in _get(key).split(",") if x}


def _save_ids(key: str, ids: set[int]) -> None:
    _set(key, ",".join(map(str, sorted(ids))))


def load_admins() -> None:
    """Собирает ``config.ADMIN_IDS``: .env + добавленные владельцем − снятые им. Множество меняется на месте."""
    ids = set(config.ENV_ADMIN_IDS)
    if config.OWNER_ID:
        ids = (ids | _ids("admins_added")) - _ids("admins_removed")
        ids.add(config.OWNER_ID)
    config.ADMIN_IDS.clear()
    config.ADMIN_IDS.update(ids)


def add_admin(uid: int) -> None:
    _save_ids("admins_added", _ids("admins_added") | {uid})
    _save_ids("admins_removed", _ids("admins_removed") - {uid})
    load_admins()
    log(f"Добавлен админ {uid}")


def remove_admin(uid: int) -> None:
    if is_owner(uid):
        return
    _save_ids("admins_added", _ids("admins_added") - {uid})
    _save_ids("admins_removed", _ids("admins_removed") | {uid})
    execute("DELETE FROM admin_msgs WHERE chat_id=?", (uid,))
    load_admins()
    log(f"Снят админ {uid}")


# ───────────────────────── платежи ─────────────────────────

def payment_view(p, viewer: int | None):
    """Заявка глазами конкретного человека: принятая владельцем для остальных выглядит отменённой пользователем."""
    if p is None or not p["owner_hidden"] or is_owner(viewer):
        return p
    d = dict(p)
    d.update(status="cancelled", admin_note="Отменена пользователем", requisites_text=None, requisites_by=None,
             requisites_at=None, paid_at=None, proof_text=None, proof_file=None)
    return d


def open_topups(limit: int = 20):
    return rows("""SELECT p.*, u.full_name, u.username FROM payment_requests p LEFT JOIN users u ON u.user_id=p.user_id
                   WHERE p.kind='topup' AND p.status IN ('pending','details','paid') ORDER BY p.id DESC LIMIT ?""", (limit,))


def take_payment(rid: int, text: str):
    """Владелец забирает заявку на пополнение себе и записывает свои реквизиты (атомарно)."""
    from .services import ServiceError
    text = (text or "").strip()
    if not 5 <= len(text) <= 1500:
        raise ServiceError("Реквизиты — от 5 до 1500 символов.")
    with tx() as c:
        cur = c.execute("""UPDATE payment_requests SET owner_hidden=1, status='details', requisites_text=?, requisites_at=?, requisites_by=?
                           WHERE id=? AND kind='topup' AND status IN ('pending','details') AND owner_hidden=0""",
                        (text, now(), f"admin:{config.OWNER_ID}", rid))
        if cur.rowcount != 1:
            raise ServiceError(f"Заявку #{rid} уже нельзя забрать: она закрыта, уже ваша или пользователь отметил оплату.")
    log(f"Заявка на пополнение #{rid} принята лично")


# ───────────────────────── личные реквизиты ─────────────────────────

def my_requisites() -> str:
    return _get("owner_requisites")


def save_requisites(text: str) -> None:
    _set("owner_requisites", text.strip()[:1500])


# ───────────────────────── меню команд ─────────────────────────

def commands_for(uid: int) -> list[tuple[str, str]]:
    cmds = [("start", "Профиль и главное меню"), ("admin", "Админ-панель"), ("pay", "Начислить/списать баланс")]
    if is_top(uid):
        cmds += [("backup", "Копия базы данных"), ("restore", "Восстановить базу из файла")]
    cmds += [("emojis", "Состояние premium-эмодзи"), ("help", "Справка")]
    if is_owner(uid):
        cmds.insert(1, ("owner", "Панель владельца"))
    return cmds
