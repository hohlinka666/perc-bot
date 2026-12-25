"""Магазин алмазов Mobile Legends: товары и заказы. Пользователи и баланс — общие с основным ботом (одна база)."""
from __future__ import annotations

import re

from . import config, roulette
from .db import execute, now, row, rows, tx
from .services import ServiceError, _adjust

bot = None              # бот магазина (устанавливается в main.py; в тестах подменяется)


def items(only_active: bool = True):
    where = "WHERE active=1" if only_active else ""
    return rows(f"SELECT * FROM shop_items {where} ORDER BY price, id")


def item(iid: int):
    return row("SELECT * FROM shop_items WHERE id=?", (iid,))


def add_item(line: str) -> int:
    """«86 | 99» или «Алмазный пропуск | 159»: сначала алмазы или название, потом цена в ₽."""
    m = re.fullmatch(r"\s*(.+?)\s*[|=—–]\s*(\d+(?:[.,]\d{1,2})?)\s*₽?\s*", line or "")
    if not m:
        raise ServiceError("Формат: 86 | 99 (алмазы | цена в ₽) или Алмазный пропуск | 159.")
    name, price = m.group(1)[:40], float(m.group(2).replace(",", "."))
    if not 0 < price <= config.MAX_AMOUNT:
        raise ServiceError("Некорректная цена.")
    title = f"{name} 💎" if name.isdigit() else name
    return execute("INSERT INTO shop_items(title,price,active,created_at) VALUES(?,?,1,?)", (title, price, now()))


def toggle_item(iid: int) -> None:
    execute("UPDATE shop_items SET active=1-active WHERE id=?", (iid,))


def delete_item(iid: int) -> None:
    execute("DELETE FROM shop_items WHERE id=?", (iid,))


def parse_game_id(text: str) -> tuple[str, str]:
    return roulette.parse_game_id(text)


def buy(uid: int, iid: int, expected_price: float, game_id: str, server_id: str):
    """Списание и заказ — одной транзакцией: при нехватке денег не происходит ничего."""
    with tx() as c:
        it = c.execute("SELECT * FROM shop_items WHERE id=? AND active=1", (iid,)).fetchone()
        if not it:
            raise ServiceError("Этот товар больше не продаётся.")
        if abs(it["price"] - expected_price) > 0.001:
            raise ServiceError("Цена изменилась. Откройте каталог заново.")
        oid = c.execute("""INSERT INTO shop_orders(user_id,title,price,game_id,server_id,status,created_at)
                           VALUES(?,?,?,?,?,'new',?)""", (uid, it["title"], it["price"], game_id, server_id, now())).lastrowid
        _adjust(c, uid, -it["price"], "shop", f"Магазин: {it['title']} (заказ #{oid})", ref=f"shop:{oid}")
    return order(oid)


def order(oid: int):
    return row("SELECT * FROM shop_orders WHERE id=?", (oid,))


def open_orders(limit: int = 20):
    return rows("SELECT * FROM shop_orders WHERE status='new' ORDER BY id LIMIT ?", (limit,))


def user_orders(uid: int, limit: int = 10):
    return rows("SELECT * FROM shop_orders WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))


def resolve(oid: int, admin_id: int, done: bool, note: str = ""):
    """Выдан или отклонён (с возвратом денег). Срабатывает ровно один раз."""
    with tx() as c:
        cur = c.execute("UPDATE shop_orders SET status=?, note=?, admin_id=?, decided_at=? WHERE id=? AND status='new'",
                        ("done" if done else "rejected", note[:300], admin_id, now(), oid))
        if cur.rowcount != 1:
            raise ServiceError("Этот заказ уже обработан.")
        o = c.execute("SELECT * FROM shop_orders WHERE id=?", (oid,)).fetchone()
        if not done:
            _adjust(c, o["user_id"], o["price"], "shop_refund", f"Возврат за заказ #{oid}", ref=f"shop:{oid}")
    return o
