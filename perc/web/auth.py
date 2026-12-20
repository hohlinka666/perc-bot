"""Проверка подписи Telegram WebApp ``initData`` (HMAC-SHA256 по токену бота).

https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
Подпись проверяется на КАЖДЫЙ запрос — никаких сессий и доверия к user_id от клиента.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from .. import config

MAX_AGE = 24 * 3600          # initData старше суток не принимается


class AuthError(Exception):
    pass


def validate(init_data: str, token: str | None = None, now: float | None = None, max_age: int = MAX_AGE) -> dict:
    """Возвращает данные пользователя Telegram (dict с id, first_name…) или бросает AuthError."""
    token = token if token is not None else config.TOKEN
    if not init_data or not token:
        raise AuthError("нет данных авторизации")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise AuthError("неверный формат initData") from None
    data = dict(pairs)
    got = data.pop("hash", None)
    if not got:
        raise AuthError("нет подписи")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        raise AuthError("подпись не совпадает")
    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError:
        raise AuthError("неверная дата") from None
    if (now if now is not None else time.time()) - auth_date > max_age:
        raise AuthError("сессия устарела — откройте приложение заново")
    try:
        user = json.loads(data.get("user", ""))
        int(user["id"])
    except (ValueError, KeyError, TypeError):
        raise AuthError("нет данных пользователя") from None
    return user


def sign(user: dict, token: str, auth_date: int | None = None, extra: dict | None = None) -> str:
    """Собирает корректный initData (нужен тестам и локальной проверке интерфейса)."""
    from urllib.parse import urlencode
    data = {"user": json.dumps(user, ensure_ascii=False, separators=(",", ":")), "auth_date": str(auth_date or int(time.time())),
            **(extra or {})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)
