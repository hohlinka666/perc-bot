"""Проверка подписок на @moveperc (канал) и @percmlbbchat (чат)."""
from __future__ import annotations

import logging
import time

from . import app, config

log = logging.getLogger("perc.subs")

GOOD = {"member", "administrator", "creator"}
_cache: dict[int, float] = {}
_last_admin_alert = 0.0

_NOT_MEMBER = ("user not found", "participant_id_invalid", "user_not_participant", "member not found")
_CONFIG_ERR = ("chat not found", "bot is not a member", "forbidden", "not enough rights", "member list is inaccessible",
               "chat_admin_required", "have no rights", "channel_private")


class SubCheckError(Exception):
    """Telegram временно не ответил — результат проверки неизвестен."""


async def _is_member(chat: str, uid: int) -> bool | None:
    """True/False или None, если проверить невозможно из-за настроек бота (бот не админ и т.п.)."""
    try:
        m = await app.bot.get_chat_member(chat, uid)
    except Exception as exc:  # noqa: BLE001
        s = str(exc).lower()
        if any(k in s for k in _NOT_MEMBER):
            return False
        if any(k in s for k in _CONFIG_ERR):
            log.error("Не могу проверить подписку на %s: %s. Добавьте бота администратором в %s.", chat, exc, chat)
            return None
        raise SubCheckError(str(exc)) from exc
    status = getattr(m, "status", None)
    status = getattr(status, "value", status)
    if status in GOOD:
        return True
    if status == "restricted":
        return bool(getattr(m, "is_member", False))
    return False


def invalidate(uid: int) -> None:
    _cache.pop(uid, None)


async def check(uid: int, force: bool = False) -> tuple[bool, list[str]]:
    """(всё_в_порядке, [чего_не_хватает]). Положительный результат кэшируется на минуту."""
    global _last_admin_alert
    if not force and time.time() - _cache.get(uid, 0) < config.SUB_CACHE_SECONDS:
        return True, []
    missing: list[str] = []
    broken: list[str] = []
    for key, chat in (("channel", config.CHANNEL), ("chat", config.CHAT)):
        res = await _is_member(chat, uid)
        if res is None:
            broken.append(chat)
        elif res is False:
            missing.append(key)
    if broken and time.time() - _last_admin_alert > 3600:
        _last_admin_alert = time.time()
        for admin in config.ADMIN_IDS:
            try:
                await app.bot.send_message(
                    admin, "⚠️ <b>Проверка подписки не работает</b>\n\nБот не может проверить участников: "
                           + ", ".join(broken) + ".\nДобавьте бота администратором в канал и чат. "
                           "Пока это не сделано, проверка по этим источникам пропускается.", parse_mode="HTML")
            except Exception:  # noqa: BLE001
                pass
    if not missing:
        _cache[uid] = time.time()
    return (not missing), missing
