"""Резервные копии базы: согласованный снимок SQLite (даже во время работы бота) и отправка админам файлом в Telegram."""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from . import app, config
from .services import get_setting, set_setting

log = logging.getLogger("perc.backup")
TG_FILE_LIMIT = 49 * 1024 * 1024          # Telegram принимает файлы бота до 50 МБ


def make_snapshot() -> Path:
    """Копия базы через sqlite backup API: целостная, без блокировки работы бота."""
    from .duels import MSK
    stamp = datetime.now(MSK).strftime("%Y%m%d-%H%M")
    path = Path(tempfile.mkdtemp(prefix="perc_backup_")) / f"perc-{stamp}.sqlite3"
    src = sqlite3.connect(str(config.DB_PATH), timeout=30)
    dst = sqlite3.connect(str(path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return path


def _document(path: Path):
    try:
        from aiogram.types import FSInputFile
        return FSInputFile(path)
    except ImportError:          # тесты без aiogram
        return path


async def send_backup(chat_id: int, auto: bool = False) -> bool:
    """Делает снимок и отправляет файл. Возвращает True при успехе. Временный файл всегда удаляется."""
    path = None
    try:
        path = make_snapshot()
        size = path.stat().st_size
        if size > TG_FILE_LIMIT:
            await app.bot.send_message(chat_id, f"⚠️ База весит {size // 1024 // 1024} МБ — больше лимита Telegram (50 МБ), отправить файл нельзя. "
                                                "Скачайте её с хостинга вручную.")
            return False
        caption = (f"{'Автоматическая копия' if auto else 'Резервная копия'} базы PERC · {path.stem[5:]} МСК · {max(1, size // 1024)} КБ\n"
                   "Храните файл в надёжном месте: в нём балансы и данные игроков.")
        await app.bot.send_document(chat_id, _document(path), caption=caption)
        return True
    except Exception:  # noqa: BLE001
        log.exception("Не удалось отправить резервную копию в %s", chat_id)
        return False
    finally:
        if path is not None:
            try:
                path.unlink()
                path.parent.rmdir()
            except OSError:
                pass


def due_today() -> bool:
    """Пора ли делать суточную копию: настроенный час по МСК наступил, а за сегодня копии ещё не было."""
    from .duels import MSK
    if not config.BACKUP_AUTO:
        return False
    n = datetime.now(MSK)
    return n.hour >= config.BACKUP_HOUR and get_setting("last_backup_day", "") != n.strftime("%Y-%m-%d")


async def daily_backup() -> int:
    """Раз в сутки отправляет копию всем админам. День отмечается после попытки, чтобы не слать копии каждые 15 секунд."""
    from .duels import MSK
    if not due_today():
        return 0
    set_setting("last_backup_day", datetime.now(MSK).strftime("%Y-%m-%d"))
    sent = 0
    for admin in config.ADMIN_IDS:
        sent += 1 if await send_backup(admin, auto=True) else 0
    return sent
