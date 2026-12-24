"""Пополнение через Crypto Bot (@send).

* С ``CRYPTOBOT_TOKEN`` — Crypto Pay API: свой счёт в рублях на каждую оплату, зачисление автоматически.
* Без токена — оплата по общей ссылке ``CRYPTOBOT_LINK``, поступление подтверждает владелец (или админы, если его нет).

API: https://help.send.tg/en/articles/10279948-crypto-pay-api
"""
from __future__ import annotations

import logging

from . import config, owner
from .db import execute, now, row, rows, scalar, tx
from .services import ServiceError, _adjust

log = logging.getLogger("perc.crypto")

INVOICE_TTL = 3600       # сколько секунд действует автоматический счёт
MAX_ACTIVE = 5           # неоплаченных счетов на одного игрока


def auto() -> bool:
    return bool(config.CRYPTOBOT_TOKEN)


def enabled() -> bool:
    return bool(config.CRYPTOBOT_TOKEN or config.CRYPTOBOT_LINK)


async def api(method: str, params: dict):
    """Запрос к Crypto Pay. Токен передаётся только в заголовке и нигде не логируется."""
    import aiohttp
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            async with s.post(f"{config.CRYPTOBOT_API}/{method}", json=params,
                              headers={"Crypto-Pay-API-Token": config.CRYPTOBOT_TOKEN}) as r:
                data = await r.json(content_type=None)
    except Exception as exc:  # noqa: BLE001
        log.warning("Crypto Pay %s: %s", method, type(exc).__name__)
        raise ServiceError("Crypto Bot сейчас не отвечает. Попробуйте ещё раз через минуту.") from None
    if not isinstance(data, dict) or not data.get("ok"):
        log.warning("Crypto Pay %s отклонён: %s", method, data.get("error") if isinstance(data, dict) else data)
        raise ServiceError("Crypto Bot отклонил запрос. Попробуйте позже или выберите другой способ оплаты.")
    return data["result"]


def check_amount(amount) -> float:
    if amount is None or not config.MIN_TOPUP <= amount <= config.MAX_AMOUNT:
        raise ServiceError(f"Сумма — от {config.MIN_TOPUP:g} до {config.MAX_AMOUNT:g} ₽.")
    return amount


def get(cid: int):
    return row("SELECT * FROM crypto_payments WHERE id=?", (cid,))


async def create_invoice(uid: int, amount: float):
    """Автоматический счёт на сумму в рублях."""
    check_amount(amount)
    if scalar("SELECT COUNT(*) FROM crypto_payments WHERE user_id=? AND status='active'", (uid,)) >= MAX_ACTIVE:
        raise ServiceError("У вас слишком много неоплаченных счетов. Оплатите один из них или подождите час.")
    cid = execute("INSERT INTO crypto_payments(user_id,amount,status,created_at) VALUES(?,?,'new',?)", (uid, amount, now()))
    try:
        inv = await api("createInvoice", {"currency_type": "fiat", "fiat": "RUB", "amount": f"{amount:.2f}", "payload": str(cid),
                                          "description": f"Пополнение баланса PERC #{cid}", "expires_in": INVOICE_TTL})
    except ServiceError:
        execute("DELETE FROM crypto_payments WHERE id=?", (cid,))
        raise
    execute("UPDATE crypto_payments SET status='active', invoice_id=?, pay_url=? WHERE id=?",
            (inv["invoice_id"], inv["bot_invoice_url"], cid))
    return get(cid)


def _credit(cid: int, from_status: str, amount: float, admin_id: int | None = None):
    """Зачисление ровно один раз: статус и баланс меняются в одной транзакции."""
    with tx() as c:
        cur = c.execute("UPDATE crypto_payments SET status='paid', amount=?, decided_at=?, decided_by=? WHERE id=? AND status=?",
                        (amount, now(), admin_id, cid, from_status))
        if cur.rowcount != 1:
            return None
        p = c.execute("SELECT * FROM crypto_payments WHERE id=?", (cid,)).fetchone()
        _adjust(c, p["user_id"], amount, "crypto", f"Оплата через Crypto Bot #{cid}", ref=f"crypto:{cid}")
        return p


async def sync(only: int | None = None) -> list:
    """Проверяет неоплаченные счета в Crypto Pay. Возвращает только что зачисленные."""
    if not auto():
        return []
    items = [p for p in rows("SELECT * FROM crypto_payments WHERE status='active' ORDER BY id") if only in (None, p["id"])]
    done = []
    for i in range(0, len(items), 100):
        chunk = {p["invoice_id"]: p for p in items[i:i + 100]}
        res = await api("getInvoices", {"invoice_ids": ",".join(map(str, chunk)), "count": 100})
        for inv in res.get("items", []) if isinstance(res, dict) else res:
            p = chunk.get(inv.get("invoice_id"))
            if p is None:
                continue
            if inv.get("status") == "paid" and str(inv.get("payload")) == str(p["id"]):
                paid = _credit(p["id"], "active", p["amount"])
                if paid:
                    done.append(paid)
            elif inv.get("status") == "expired":
                execute("UPDATE crypto_payments SET status='expired' WHERE id=? AND status='active'", (p["id"],))
    return done


# ───────────────────────── ручная проверка (без токена) ─────────────────────────

def open_claim(uid: int):
    return row("SELECT * FROM crypto_payments WHERE user_id=? AND status='claimed'", (uid,))


def claim(uid: int, amount: float, proof_text: str | None, proof_file: str | None):
    check_amount(amount)
    if not (proof_text or proof_file):
        raise ServiceError("Пришлите скриншот оплаты или комментарий.")
    with tx() as c:
        if c.execute("SELECT 1 FROM crypto_payments WHERE user_id=? AND status='claimed'", (uid,)).fetchone():
            raise ServiceError("Ваша предыдущая оплата ещё проверяется.")
        cid = c.execute("INSERT INTO crypto_payments(user_id,amount,status,proof_text,proof_file,created_at) VALUES(?,?,'claimed',?,?,?)",
                        (uid, amount, (proof_text or "")[:500] or None, proof_file, now())).lastrowid
    return get(cid)


def approve(cid: int, admin_id: int, amount: float | None = None):
    p = get(cid)
    if not p or p["status"] != "claimed":
        raise ServiceError("Эта оплата уже обработана.")
    value = p["amount"] if amount is None else amount
    if not 0 < value <= config.MAX_AMOUNT:
        raise ServiceError("Некорректная сумма.")
    paid = _credit(cid, "claimed", value, admin_id)
    if paid is None:
        raise ServiceError("Эта оплата уже обработана.")
    return paid


def decline(cid: int, admin_id: int):
    with tx() as c:
        cur = c.execute("UPDATE crypto_payments SET status='declined', decided_at=?, decided_by=? WHERE id=? AND status='claimed'",
                        (now(), admin_id, cid))
        if cur.rowcount != 1:
            raise ServiceError("Эта оплата уже обработана.")
    return get(cid)


def reviewers() -> list[int]:
    """Деньги по общей ссылке приходят её хозяину — проверять поступление может только он."""
    return owner.top_ids()
