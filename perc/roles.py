"""Главные админы разделов: казино, турниры, магазин алмазов.

Если для раздела назначен главный (``CASINO_ADMIN_ID`` и т.п.), раздел доступен только ему и владельцу, и уведомления
раздела получают только они. Если не назначен — всё как раньше: любой админ.
"""
from __future__ import annotations

from . import config, owner

# виды уведомлений админам, относящиеся к разделу
NOTICE_KINDS = {"app": "tourney", "duelclose": "tourney", "duelfull": "tourney", "rlprize": "casino", "wager": "tourney"}


def _heads(section: str) -> set[int]:
    return {"casino": config.CASINO_ADMIN_IDS, "tourney": config.TOURNEY_ADMIN_IDS, "shop": config.SHOP_ADMIN_IDS}[section]


def allowed(section: str | None, uid: int) -> bool:
    if owner.is_owner(uid):
        return True
    heads = _heads(section) if section else set()
    if section == "shop" and heads:          # главному по магазину не нужны права в основном боте
        return uid in heads
    if uid not in config.ADMIN_IDS:
        return False
    return not heads or uid in heads


def recipients(section: str | None) -> list[int]:
    ids = set(config.ADMIN_IDS) | (_heads(section) if section else set())
    return sorted(uid for uid in ids if allowed(section, uid))


def section_of(fn) -> str | None:
    """К какому разделу относится админский обработчик (по модулю и имени функции)."""
    module, name = fn.__module__.rsplit(".", 1)[-1], fn.__name__
    if module in ("casino", "roulette"):
        return "casino"
    if module == "admin" and name.startswith(("tour", "app_", "apps_", "result_", "t_step", "match")):
        return "tourney"
    if module == "wagers":
        return "tourney"
    if module == "admin_extra" and name.startswith("duel"):
        return "tourney"
    return None
