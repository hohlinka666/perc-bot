"""UI-слой: кнопки, единое «живое» сообщение, уведомления, оформление текстов.

Принципы
--------
* У каждого пользователя одно основное сообщение — оно редактируется, а не дублируется.
* Сообщения пользователя в режиме ввода удаляются, чтобы чат не засорялся.
* Premium-эмодзи: в тексте через <tg-emoji>, в кнопках через icon_custom_emoji_id.
  Если Telegram их не принимает — автоматически отправляется версия с обычными эмодзи.
"""
from __future__ import annotations

import contextvars
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import app, emoji, services
from .emoji import E
from .util import esc

log = logging.getLogger("perc.ui")

SEP = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬"


# ───────────────────────── кнопки ─────────────────────────

@dataclass
class B:
    text: str
    data: str | None = None
    url: str | None = None
    icon: str | None = None
    web_app: str | None = None   # адрес Mini App: кнопка открывает веб-апп прямо в Telegram
    style: str | None = None   # primary | success | danger


Rows = list[list[B]]


def _make_button(b: B, icons: bool) -> Any:
    label = b.text
    kwargs: dict[str, Any] = {}
    if b.icon:
        eid = emoji.icon_id(b.icon) if icons else None
        if eid:
            kwargs["icon_custom_emoji_id"] = eid
        else:
            label = f"{emoji.fallback(b.icon)} {b.text}"
    if b.style:
        kwargs["style"] = b.style
    if b.web_app:
        try:
            from aiogram.types import WebAppInfo
            kwargs["web_app"] = WebAppInfo(url=b.web_app)
        except ImportError:          # тесты без aiogram
            kwargs["web_app"] = {"url": b.web_app}
    elif b.url:
        kwargs["url"] = b.url
    else:
        kwargs["callback_data"] = b.data or "noop"
    kwargs["text"] = label
    try:
        from aiogram.types import InlineKeyboardButton
    except ImportError:          # тесты без aiogram
        return kwargs
    return InlineKeyboardButton(**kwargs)


_webapp_blocked = False   # Telegram отклонил кнопку Mini App — до перезапуска показываем меню без неё


def webapp_ok(url: str | None) -> bool:
    """Кнопку Mini App можно показывать: адрес https:// и Telegram её ещё не отклонял."""
    return bool(url) and url.lower().startswith("https://") and not _webapp_blocked


def render(rows: Rows | None, icons: bool = True):
    if not rows:
        return None
    # кнопка Mini App с неподходящим адресом ломает ВСЁ сообщение (Telegram отвечает BUTTON_URL_INVALID) — такие кнопки не отправляем
    grid = [[_make_button(b, icons) for b in row if not b.web_app or webapp_ok(b.web_app)] for row in rows if row]
    grid = [row for row in grid if row]
    if not grid:
        return None
    try:
        from aiogram.types import InlineKeyboardMarkup
    except ImportError:
        return {"inline_keyboard": grid}
    return InlineKeyboardMarkup(inline_keyboard=grid)


def iter_buttons(markup):
    """Список (text, callback_data, url) из готовой клавиатуры (для тестов и проверок)."""
    if markup is None:
        return []
    grid = markup["inline_keyboard"] if isinstance(markup, dict) else markup.inline_keyboard
    out = []
    for row in grid:
        for b in row:
            if isinstance(b, dict):
                out.append((b["text"], b.get("callback_data"), b.get("url")))
            else:
                out.append((b.text, b.callback_data, b.url))
    return out


# частые кнопки
def home_btn(text: str = "Главное меню") -> B:
    return B(text, "home", icon="profile")


def back_btn(to: str, text: str = "Назад") -> B:
    return B(text, to, icon="back")


def cancel_btn(to: str, text: str = "Отмена") -> B:
    return B(text, to, icon="no", style="danger")


def pager(prefix: str, page: int, total: int, per_page: int) -> list[B]:
    """Кнопки «‹ N/M ›». prefix — например 't:list' → t:list:2."""
    pages = max(1, -(-total // per_page))
    if pages <= 1:
        return []
    row: list[B] = []
    if page > 0:
        row.append(B("‹", f"{prefix}:{page - 1}"))
    row.append(B(f"{page + 1}/{pages}", "noop"))
    if page < pages - 1:
        row.append(B("›", f"{prefix}:{page + 1}"))
    return row


# ───────────────────────── оформление текста ─────────────────────────

def head(icon: str, title: str, hint: str | None = None) -> str:
    s = f"{E(icon)} <b>{title}</b>\n{SEP}"
    if hint:
        s += f"\n<i>{hint}</i>"
    return s


def kv(icon: str, label: str, value: Any) -> str:
    return f"{E(icon)} {label}: <b>{value}</b>"


_TAG = re.compile(r"<[^>]+>")


def visible_len(text: str) -> int:
    return len(_TAG.sub("", text))


# ───────────────────────── отправка ─────────────────────────

_EMOJI_ERR = ("emoji", "entit", "icon", "premium", "button_")


def _emoji_error(exc: Exception) -> bool:
    s = str(exc).lower()
    return any(k in s for k in _EMOJI_ERR)


_WEBAPP_ERR = ("button_url_invalid", "button_type_invalid", "web_app", "webapp")


def _webapp_error(exc: Exception) -> bool:
    s = str(exc).lower()
    return any(k in s for k in _WEBAPP_ERR)


def _not_modified(exc: Exception) -> bool:
    return "message is not modified" in str(exc).lower()


async def _try(factory):
    """factory(plain: bool). Первая попытка — с premium-эмодзи, при отказе Telegram — обычные."""
    plain = not emoji.is_enabled()
    try:
        return await factory(plain)
    except Exception as exc:  # noqa: BLE001
        global _webapp_blocked
        if not _webapp_blocked and _webapp_error(exc):       # раньше проверки эмодзи: «button_» подходит под обе
            _webapp_blocked = True
            log.error("Telegram отклонил кнопку Mini App (%s). Проверьте WEBAPP_URL: нужен рабочий https-адрес с доменом. "
                      "Меню показываю без кнопки приложения.", exc)
            return await factory(plain)
        if not plain and _emoji_error(exc):
            log.warning("Telegram отклонил premium-эмодзи (%s) — повтор с обычными", exc)
            emoji.report_failure()
            return await factory(True)
        raise


def _txt(text: str, plain: bool) -> str:
    return emoji.strip_custom(text) if plain else text


def _photo_input(photo):
    if isinstance(photo, Path):
        try:
            from aiogram.types import FSInputFile
            return FSInputFile(photo)
        except ImportError:
            return photo
    return photo  # file_id


async def send(chat_id: int, text: str, rows: Rows | None = None, *, photo=None):
    """Отправить НОВОЕ сообщение (текст или фото с подписью)."""
    bot = app.bot

    async def go(plain: bool):
        markup = render(rows, icons=not plain)
        if photo is not None:
            return await bot.send_photo(chat_id=chat_id, photo=_photo_input(photo), caption=_txt(text, plain),
                                        reply_markup=markup, parse_mode="HTML")
        return await bot.send_message(chat_id=chat_id, text=_txt(text, plain), reply_markup=markup, parse_mode="HTML")

    return await _try(go)


async def notify(user_id: int, text: str, rows: Rows | None = None):
    """Уведомление пользователю/админу. Если бот заблокирован — тихо возвращает None."""
    try:
        return await send(user_id, text, rows)
    except Exception as exc:  # noqa: BLE001
        log.warning("Не удалось отправить уведомление %s: %s", user_id, exc)
        return None


async def edit_card(chat_id: int, message_id: int, text: str, rows: Rows | None = None) -> bool:
    """Обновить чужую карточку (например, у другого администратора). Ошибки не критичны."""
    async def go(plain: bool):
        return await app.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=_txt(text, plain),
                                               reply_markup=render(rows, icons=not plain), parse_mode="HTML")
    try:
        await _try(go)
        return True
    except Exception as exc:  # noqa: BLE001
        if not _not_modified(exc):
            log.info("Не удалось обновить карточку %s/%s: %s", chat_id, message_id, exc)
        return False


async def _delete(chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        await app.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:  # noqa: BLE001
        pass


async def _render(chat_id: int, mid: int | None, cur_is_photo: bool, text: str, rows: Rows | None, photo):
    """Показать экран в сообщении mid (редактированием, если возможно). Возвращает (message_id, is_photo)."""
    bot = app.bot
    want_photo = photo is not None
    if mid is not None and want_photo == cur_is_photo:
        async def edit(plain: bool):
            markup = render(rows, icons=not plain)
            if want_photo:
                try:
                    from aiogram.types import InputMediaPhoto
                    media = InputMediaPhoto(media=_photo_input(photo), caption=_txt(text, plain), parse_mode="HTML")
                except ImportError:   # тесты без aiogram
                    media = {"type": "photo", "media": photo, "caption": _txt(text, plain)}
                return await bot.edit_message_media(chat_id=chat_id, message_id=mid, media=media, reply_markup=markup)
            return await bot.edit_message_text(chat_id=chat_id, message_id=mid, text=_txt(text, plain),
                                               reply_markup=markup, parse_mode="HTML")
        try:
            await _try(edit)
            return mid, want_photo
        except Exception as exc:  # noqa: BLE001
            if _not_modified(exc):
                return mid, want_photo
            log.info("Редактирование не удалось (%s) — отправляю новое сообщение", exc)
    sent = await send(chat_id, text, rows, photo=photo if want_photo else None)
    if mid is not None:
        await _delete(chat_id, mid)
    return sent.message_id, want_photo


def _is_callback(event) -> bool:
    return hasattr(event, "data") and hasattr(event, "message")


async def show(event, text: str, rows: Rows | None = None, *, photo=None, adopt: bool = False) -> None:
    """Показать экран пользователю, редактируя его «живое» сообщение.

    event — CallbackQuery или Message. photo — Path (локальный файл) или file_id.
    adopt=True — сделать это сообщение основным (используется для кнопок из уведомлений).
    """
    uid = event.from_user.id
    if photo is not None and visible_len(text) > 1024:
        photo = None  # подпись к фото ограничена 1024 символами — показываем как текст
    stored = services.get_user(uid)
    s_chat = stored["ui_chat"] if stored else None
    s_mid = stored["ui_message"] if stored else None
    s_photo = bool(stored["ui_photo"]) if stored else False

    if _is_callback(event) and getattr(event, "message", None) is not None:
        m = event.message
        chat_id, mid = m.chat.id, m.message_id
        cur_photo = bool(getattr(m, "photo", None))
        is_main = (s_mid == mid)
        new_mid, is_photo = await _render(chat_id, mid, cur_photo, text, rows, photo)
        if is_main or adopt or not s_mid:
            if adopt and s_mid and s_mid != mid and s_chat:
                await _delete(s_chat, s_mid)
            services.set_ui(uid, chat_id, new_mid, is_photo)
        elif new_mid != mid:
            pass  # карточка-уведомление была заменена на новое сообщение; основное не трогаем
        return

    # Message: пользователь прислал текст/фото
    chat_id = event.chat.id
    await _delete(chat_id, event.message_id)
    new_mid, is_photo = await _render(s_chat or chat_id, s_mid, s_photo, text, rows, photo)
    services.set_ui(uid, s_chat or chat_id, new_mid, is_photo)


# ───────────────────────── ответы на callback ─────────────────────────

_answered: contextvars.ContextVar[bool] = contextvars.ContextVar("perc_answered", default=False)


def reset_answered() -> None:
    _answered.set(False)


def was_answered() -> bool:
    return _answered.get()


async def alert(call, text: str, *, popup: bool = True) -> None:
    """Всплывающее уведомление (popup=True — окно с «OK», False — короткий тост)."""
    _answered.set(True)
    try:
        await call.answer(emoji.strip_custom(text)[:200], show_alert=popup)
    except Exception as exc:  # noqa: BLE001
        log.debug("callback.answer: %s", exc)


async def toast(call, text: str) -> None:
    await alert(call, text, popup=False)


def esc_(v) -> str:
    return esc(v)


_STATUS = {
    "pending": ("clock", "на рассмотрении"),
    "approved": ("ok", "одобрена"),
    "declined": ("no", "отклонена"),
    "cancelled": ("minus", "отозвана"),
    "answered": ("mail", "есть ответ"),
    "open": ("clock", "ожидает ответа"),
    "closed": ("ok", "закрыто"),
    "disbanded": ("trash", "распущена"),
    "disqualified": ("no", "дисквалифицирована"),
    "details": ("card", "реквизиты отправлены"),
    "paid": ("clock", "оплата на проверке"),
    "expired": ("minus", "истекла"),
    "credited": ("ok", "зачислено"),
}


def status(value: str) -> str:
    icon, label = _STATUS.get(value, ("info", value or "—"))
    return f"{E(icon)} {label}"
