"""Резервные копии базы: согласованный снимок SQLite (даже во время работы бота) и отправка админам файлом в Telegram."""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from . import app, config, owner
from .services import get_setting, set_setting

log = logging.getLogger("perc.backup")
TG_FILE_LIMIT = 49 * 1024 * 1024          # Telegram принимает файлы бота до 50 МБ


def make_snapshot() -> Path:
    """Копия базы через sqlite backup API: целостная, без блокировки работы бота."""
    from .duels import MSK
    stamp = datetime.now(MSK).strftime("%Y%m%d-%H%M")
    try:
        folder = Path(tempfile.mkdtemp(prefix="perc_backup_"))
    except OSError:                      # на хостинге с read-only /tmp берём папку данных бота
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="perc_backup_", dir=str(config.DATA_DIR)))
    path = folder / f"perc-{stamp}.sqlite3"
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


LAST_ERROR = ""


async def send_backup(chat_id: int, auto: bool = False) -> bool:
    """Делает снимок и отправляет файл. Возвращает True при успехе (причина неудачи — в LAST_ERROR). Временный файл всегда удаляется."""
    global LAST_ERROR
    LAST_ERROR = ""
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
    except Exception as exc:  # noqa: BLE001
        LAST_ERROR = f"{type(exc).__name__}: {exc}"[:300]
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
    for admin in owner.top_ids():
        sent += 1 if await send_backup(admin, auto=True) else 0
    return sent


# ───────────────────────── восстановление из файла ─────────────────────────

class RestoreError(Exception):
    """Понятная пользователю причина, по которой файл нельзя использовать как базу."""


def inspect_database(path: Path) -> dict:
    """Проверяет присланный файл: это SQLite, целая, и в ней есть данные PERC. Возвращает краткую сводку."""
    try:
        with open(path, "rb") as f:
            if f.read(16) != b"SQLite format 3\x00":
                raise RestoreError("Это не файл базы SQLite. Пришлите файл, который бот присылал по /backup (perc-….sqlite3).")
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    except OSError as exc:
        raise RestoreError(f"Не удалось прочитать файл: {exc}") from exc
    except sqlite3.Error as exc:
        raise RestoreError(f"Файл не открывается как база: {exc}") from exc
    try:
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestoreError("Файл базы повреждён (проверка целостности не пройдена).")
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"users", "transactions", "settings"} <= tables:
                raise RestoreError("В файле нет таблиц PERC (users, transactions, settings) — это не база этого бота.")
            n = lambda q: con.execute(q).fetchone()[0] or 0  # noqa: E731
            return {"users": n("SELECT COUNT(*) FROM users"), "balance": n("SELECT SUM(balance) FROM users"),
                    "teams": n("SELECT COUNT(*) FROM teams") if "teams" in tables else 0,
                    "tx": n("SELECT COUNT(*) FROM transactions"), "size": path.stat().st_size}
        except sqlite3.Error as exc:
            raise RestoreError(f"Файл не похож на базу PERC: {exc}") from exc
    finally:
        con.close()


def restore_database(path: Path) -> dict:
    """Заменяет содержимое рабочей базы данными из файла (sqlite backup API — безопасно при работающем боте).

    Перед заменой текущая база сохраняется в DATA_DIR/pre_restore_*.sqlite3. После — применяются миграции схемы,
    поэтому подойдёт и копия от более старой версии бота."""
    from . import db
    from .duels import MSK
    info = inspect_database(path)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    safety = None
    if config.DB_PATH.exists():
        safety = config.DATA_DIR / f"pre_restore_{datetime.now(MSK).strftime('%Y%m%d-%H%M%S')}.sqlite3"
        cur = sqlite3.connect(str(config.DB_PATH), timeout=30)
        dst = sqlite3.connect(str(safety))
        try:
            cur.backup(dst)
        finally:
            dst.close()
            cur.close()
        # хранить последние 5 страховочных копий
        old = sorted(config.DATA_DIR.glob("pre_restore_*.sqlite3"))[:-5]
        for f in old:
            try:
                f.unlink()
            except OSError:
                pass
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    live = sqlite3.connect(str(config.DB_PATH), timeout=60)
    try:
        src.backup(live)
    finally:
        live.close()
        src.close()
    db.init_db()
    owner.load_admins()
    info["safety"] = safety
    return info
