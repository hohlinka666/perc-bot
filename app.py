"""Глобальный доступ к экземпляру Bot (устанавливается в main.py; в тестах подменяется)."""
from __future__ import annotations

bot = None  # type: ignore[assignment]
bot_username: str = ""


def set_bot(b, username: str = "") -> None:
    global bot, bot_username
    bot = b
    bot_username = username
