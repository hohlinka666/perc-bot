"""Мелкие помощники: экранирование HTML, форматирование денег и дат."""
from __future__ import annotations

import html
import re
from datetime import datetime


def esc(value) -> str:
    """Экранирование пользовательского текста для HTML parse_mode."""
    return html.escape("" if value is None else str(value), quote=False)


def money(value) -> str:
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        v = 0.0
    if abs(v - round(v)) < 0.005:
        s = f"{int(round(v)):,}".replace(",", " ")
    else:
        s = f"{v:,.2f}".replace(",", " ")
    return f"{s} ₽"


def signed_money(value) -> str:
    v = float(value or 0)
    return ("+" if v > 0 else "") + money(v) if v >= 0 else "−" + money(abs(v))


def dt(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(value).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return str(value)


def d(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(value).strftime("%d.%m.%Y")
    except ValueError:
        return str(value)


def uname(username: str | None) -> str:
    return f"@{esc(username)}" if username else "без username"


def user_label(u) -> str:
    """Имя · @username · ID — для карточек администратора и капитана."""
    if u is None:
        return "неизвестный пользователь"
    return f"{esc(u['full_name'] or 'Без имени')} · {uname(u['username'])} · ID <code>{u['user_id']}</code>"


def user_link(uid: int, name: str | None) -> str:
    return f'<a href="tg://user?id={uid}">{esc(name or "Игрок")}</a>'


def clip(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse_amount(text: str) -> float | None:
    """'1 500', '1500,50', '1500.5₽' → float. None если не число или ≤ 0."""
    t = re.sub(r"[^\d,.\-]", "", (text or "").replace(" ", " ").replace(" ", ""))
    t = t.replace(",", ".")
    if not t or t.count(".") > 1 or t.startswith("-"):
        return None
    try:
        v = round(float(t), 2)
    except ValueError:
        return None
    return v if v > 0 else None


def parse_signed_amount(text: str) -> float | None:
    t = (text or "").strip().replace(",", ".").replace(" ", "")
    m = re.fullmatch(r"([+-]?)(\d+(?:\.\d{1,2})?)", t)
    if not m:
        return None
    v = float(m.group(2))
    if v <= 0:
        return None
    return -v if m.group(1) == "-" else v
