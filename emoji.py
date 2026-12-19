"""Premium (custom) emoji для PERC BOT.

Как это работает
----------------
В коде везде используются *смысловые имена* иконок (``E("trophy")``). Настоящие
``custom_emoji_id`` определяются так:

1. ``emoji_ids.json`` (если есть) — ручное соответствие «имя → custom_emoji_id».
   Имеет наивысший приоритет.
2. При старте бот вызывает ``getStickerSet(TgAndroidIcons)`` и берёт ``custom_emoji_id``
   стикеров, чей эмодзи совпадает с одним из «кандидатов» иконки (см. ICONS).
3. Если id не найден — используется обычный эмодзи-запасной вариант, бот работает.

В тексте иконка превращается в ``<tg-emoji emoji-id="ID">fallback</tg-emoji>``,
в кнопках — в поле ``icon_custom_emoji_id`` (запасной эмодзи ставится в начало подписи).
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger("perc.emoji")

# имя: (запасной эмодзи, [эмодзи-кандидаты для поиска в паке])
ICONS: dict[str, tuple[str, list[str]]] = {
    "spark": ("✦", ["✨", "⭐", "🌟", "💫"]),
    "violet": ("🟣", ["🟣", "💜", "🔮"]),
    "diamond": ("💎", ["💎", "🔷", "🔮"]),
    "profile": ("👤", ["👤", "🙂", "😀", "🧑"]),
    "id": ("🆔", ["🆔", "🪪"]),
    "rank": ("🏅", ["🏅", "🎖", "🥇"]),
    "trophy": ("🏆", ["🏆", "🥇"]),
    "game": ("🎮", ["🎮", "🕹", "👾"]),
    "star": ("⭐", ["⭐", "🌟", "✨"]),
    "money": ("💰", ["💰", "💵", "🪙", "💸"]),
    "card": ("💳", ["💳", "👛", "💰"]),
    "team": ("👥", ["👥", "👪", "🫂"]),
    "crown": ("👑", ["👑"]),
    "rating": ("📊", ["📊", "📈", "🏆"]),
    "link": ("🔗", ["🔗", "📎"]),
    "history": ("🕘", ["🕘", "🕐", "⏳", "📜"]),
    "support": ("🛟", ["🛟", "💬", "🎧", "❓", "📞"]),
    "chat": ("💬", ["💬", "🗨", "✉️"]),
    "admin": ("🛡", ["🛡", "⚙️", "🔧", "🔒"]),
    "settings": ("⚙️", ["⚙️", "🔧", "🛠"]),
    "back": ("◀️", ["◀️", "⬅️", "🔙", "↩️"]),
    "next": ("▶️", ["▶️", "➡️"]),
    "ok": ("✅", ["✅", "☑️", "✔️", "👍"]),
    "no": ("❌", ["❌", "✖️", "🚫", "👎"]),
    "warn": ("⚠️", ["⚠️", "❗", "❕"]),
    "info": ("ℹ️", ["ℹ️", "💡", "📌"]),
    "bell": ("🔔", ["🔔", "📣", "📢"]),
    "calendar": ("🗓", ["🗓", "📅", "📆"]),
    "clock": ("⏰", ["⏰", "⏱", "🕒"]),
    "note": ("📝", ["📝", "📄", "📋", "✏️"]),
    "rules": ("📋", ["📋", "📜", "📄"]),
    "edit": ("✏️", ["✏️", "📝", "🖊"]),
    "trash": ("🗑", ["🗑", "🚮", "❌"]),
    "search": ("🔍", ["🔍", "🔎"]),
    "plus": ("➕", ["➕", "🆕"]),
    "minus": ("➖", ["➖"]),
    "refresh": ("🔄", ["🔄", "🔁", "♻️"]),
    "gift": ("🎁", ["🎁", "🎉"]),
    "fire": ("🔥", ["🔥"]),
    "sword": ("⚔️", ["⚔️", "🗡", "🎯"]),
    "shield": ("🛡", ["🛡"]),
    "lock": ("🔒", ["🔒", "🔐"]),
    "mail": ("✉️", ["✉️", "📩", "📨", "📧"]),
    "megaphone": ("📣", ["📣", "📢"]),
    "door": ("🚪", ["🚪", "👋"]),
    "pin": ("📌", ["📌", "📍"]),
    "chart": ("📈", ["📈", "📊"]),
    "bag": ("🎒", ["🎒", "👜"]),
    "medal": ("🥇", ["🥇", "🏅", "🎖"]),
    "wallet": ("👛", ["👛", "💳"]),
    "download": ("📥", ["📥", "⬇️"]),
    "upload": ("📤", ["📤", "⬆️"]),
}

_ids: dict[str, str] = {}          # смысловое имя -> custom_emoji_id
_pack_chars: dict[str, str] = {}   # нормализованный эмодзи -> custom_emoji_id (первый в паке)
_enabled = True
_failures = 0
_last_pairs: list[tuple[str, str]] = []

_VS = "️"
_TAG_RE = re.compile(r'<tg-emoji emoji-id="[^"]*">(.*?)</tg-emoji>', re.S)


def norm(ch: str) -> str:
    return ch.replace(_VS, "").strip()


def set_enabled(value: bool) -> None:
    global _enabled
    _enabled = value


def is_enabled() -> bool:
    return _enabled


def report_failure() -> bool:
    """Telegram отказался принять premium-эмодзи. После 3 отказов отключаем их глобально."""
    global _failures, _enabled
    _failures += 1
    if _failures >= 3 and _enabled:
        _enabled = False
        log.warning("Telegram несколько раз отклонил custom emoji — premium-эмодзи отключены, "
                    "используются обычные. Проверьте требования (Premium у владельца бота).")
        return True
    return False


def fallback(name: str) -> str:
    return ICONS[name][0]


def icon_id(name: str) -> str | None:
    if not _enabled:
        return None
    if name not in ICONS:
        raise KeyError(f"Неизвестная иконка: {name}")
    return _ids.get(name)


def E(name: str) -> str:
    """Иконка для текста сообщения (HTML)."""
    fb = fallback(name)
    eid = icon_id(name)
    if eid:
        return f'<tg-emoji emoji-id="{eid}">{fb}</tg-emoji>'
    return fb


def strip_custom(text: str) -> str:
    """Убрать <tg-emoji>, оставив обычный эмодзи."""
    return _TAG_RE.sub(r"\1", text) if text else text


def load_overrides(path: Path) -> int:
    """Ручное соответствие из emoji_ids.json: {"trophy": "5368324170671202286", ...}."""
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("Не удалось прочитать %s: %s", path, exc)
        return 0
    n = 0
    for name, eid in data.items():
        if name in ICONS and str(eid).isdigit():
            _ids[name] = str(eid)
            n += 1
        else:
            log.warning("emoji_ids.json: пропущено «%s»", name)
    return n


def apply_pack(pairs: list[tuple[str, str]]) -> int:
    """pairs = [(эмодзи, custom_emoji_id), ...] из набора. Заполняет _ids по кандидатам."""
    _pack_chars.clear()
    for ch, eid in pairs:
        _pack_chars.setdefault(norm(ch), eid)
    resolved = 0
    for name, (_fb, candidates) in ICONS.items():
        if name in _ids:      # ручной override приоритетнее
            resolved += 1
            continue
        for cand in candidates:
            eid = _pack_chars.get(norm(cand))
            if eid:
                _ids[name] = eid
                resolved += 1
                break
    return resolved


async def load_pack(bot, set_name: str, overrides_path: Path) -> dict:
    """Загрузить id из набора и ручной файл. Возвращает сводку для лога/админа."""
    _ids.clear()
    manual = load_overrides(overrides_path)
    pairs: list[tuple[str, str]] = []
    error = None
    try:
        sticker_set = await bot.get_sticker_set(set_name)
        for st in sticker_set.stickers:
            ch = getattr(st, "emoji", None)
            eid = getattr(st, "custom_emoji_id", None)
            if ch and eid:
                pairs.append((ch, eid))
    except Exception as exc:  # noqa: BLE001
        error = str(exc)
        log.warning("Не удалось загрузить набор %s: %s", set_name, exc)
    global _last_pairs
    _last_pairs = pairs
    resolved = apply_pack(pairs)
    summary = {"set": set_name, "pack_size": len(pairs), "manual": manual,
               "resolved": resolved, "total": len(ICONS), "error": error, "pairs": pairs}
    log.info("Custom emoji: набор %s — %s стикеров, сопоставлено %s/%s иконок (вручную: %s)",
             set_name, len(pairs), resolved, len(ICONS), manual)
    return summary


def status_lines() -> list[str]:
    return [f"{name}: {_ids.get(name, '— (обычный эмодзи ' + ICONS[name][0] + ')')}" for name in ICONS]
