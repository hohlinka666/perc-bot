"""Бот магазина алмазов: тот же стиль и тот же профиль, что в основном боте."""
from __future__ import annotations

import asyncio
import logging

from . import app, card, config, owner, roles, services, shop, ui
from .emoji import E
from .util import dt, esc, money, user_label

log = logging.getLogger("perc.shop")

STATUS = {"new": "⏳ в работе", "done": "✅ выдан", "rejected": "❌ отклонён, деньги возвращены"}


# ───────────────────────── вывод ─────────────────────────

async def send(chat_id: int, text: str, rows=None, photo=None):
    async def go(plain: bool):
        markup = ui.render(rows, icons=not plain)
        if photo is not None:
            return await shop.bot.send_photo(chat_id=chat_id, photo=ui._photo_input(photo), caption=ui._txt(text, plain),
                                             reply_markup=markup, parse_mode="HTML")
        return await shop.bot.send_message(chat_id=chat_id, text=ui._txt(text, plain), reply_markup=markup, parse_mode="HTML")
    try:
        return await ui._try(go)
    except Exception as exc:  # noqa: BLE001
        log.warning("Магазин: не удалось написать %s: %s", chat_id, exc)
        return None


async def show(event, text: str, rows=None, photo=None) -> None:
    """Кнопка — редактируем это же сообщение; если нельзя (фото) или это текст от игрока — присылаем новое."""
    m = getattr(event, "message", None)
    if m is None:
        await send(event.chat.id, text, rows, photo)
        return
    if photo is None and not getattr(m, "photo", None):
        async def go(plain: bool):
            return await shop.bot.edit_message_text(chat_id=m.chat.id, message_id=m.message_id, text=ui._txt(text, plain),
                                                    reply_markup=ui.render(rows, icons=not plain), parse_mode="HTML")
        try:
            await ui._try(go)
            return
        except Exception as exc:  # noqa: BLE001
            if "not modified" in str(exc).lower():
                return
    if await send(m.chat.id, text, rows, photo) is not None:
        try:
            await shop.bot.delete_message(chat_id=m.chat.id, message_id=m.message_id)
        except Exception:  # noqa: BLE001
            pass


def _back():
    return [ui.B("Профиль", "s:home", icon="profile")]


def _topup_url() -> str:
    return f"https://t.me/{app.bot_username}?start=topup"


# ───────────────────────── игрок ─────────────────────────

async def home(event) -> None:
    from .handlers.profile import profile_text
    uid = event.from_user.id
    path = None
    try:
        u = services.get_user(uid)
        avatar = await card.fetch_avatar(shop.bot, uid)
        path = await asyncio.to_thread(card.render_card, u, services.refresh_rank(uid), avatar)
    except Exception:  # noqa: BLE001
        log.exception("Магазин: карточка профиля не нарисована")
    rows = [[ui.B("Купить алмазы", "s:cat", icon="diamond", style="success")],
            [ui.B("Мои заказы", "s:my", icon="history", style="primary"), ui.B("Пополнить баланс", url=_topup_url(), icon="card")]]
    if roles.allowed("shop", uid):
        rows.append([ui.B("Управление магазином", "s:adm", icon="admin", style="success")])
    await show(event, profile_text(uid), rows, photo=path)


async def catalog(event) -> None:
    items = shop.items()
    u = services.get_user(event.from_user.id)
    rows = [[ui.B(f"{i['title']} — {money(i['price'])}", f"s:item:{i['id']}", icon="diamond", style="primary")] for i in items]
    rows.append(_back())
    await show(event, f"{ui.head('diamond', 'АЛМАЗЫ MOBILE LEGENDS')}\n{E('card')} Ваш баланс: <b>{money(u['balance'])}</b>"
                      + ("" if items else "\n\nТоваров пока нет."), rows)


async def _ask_game_id(event, state, iid: int) -> None:
    it = shop.item(iid)
    if not it or not it["active"]:
        return await show(event, "Этот товар больше не продаётся.", [_back()])
    u = services.get_user(event.from_user.id)
    if u["balance"] < it["price"]:
        return await show(event, f"{ui.head('card', 'НЕ ХВАТАЕТ СРЕДСТВ')}\n{esc(it['title'])}: <b>{money(it['price'])}</b>\n"
                                 f"Баланс: <b>{money(u['balance'])}</b>\n\n{E('info')} Пополните в основном боте — баланс общий.",
                          [[ui.B("Пополнить баланс", url=_topup_url(), icon="card", style="success")], _back()])
    await state.set_state("shop:gid")
    await state.update_data(iid=iid, price=it["price"])
    await show(event, f"{ui.head('game', esc(it['title']))}\nОтправьте <b>Game ID и Server ID</b>, например <code>123456789 (1234)</code>.",
               [_back()])


async def _confirm(message, state) -> None:
    data = await state.get_data()
    try:
        gid, srv = shop.parse_game_id(message.text or "")
    except services.ServiceError as exc:
        return await show(message, f"{E('warn')} {esc(exc)}", [_back()])
    it = shop.item(data["iid"])
    await state.update_data(gid=gid, srv=srv)
    await state.set_state("shop:confirm")
    await show(message, f"{ui.head('ok', 'ПРОВЕРЬТЕ ЗАКАЗ')}\n{E('diamond')} {esc(it['title'])} — <b>{money(data['price'])}</b>\n"
                        f"{E('game')} Game ID: <code>{gid}</code> · Server: <code>{srv}</code>\n\n{E('warn')} Неверный ID — алмазы уйдут не туда.",
               [[ui.B("Оплатить с баланса", "s:pay", icon="ok", style="success")], _back()])


def _order_card(o) -> str:
    return (f"{ui.head('diamond', 'ЗАКАЗ #' + str(o['id']))}\n{user_label(services.get_user(o['user_id']))}\n"
            f"{E('diamond')} <b>{esc(o['title'])}</b> · {money(o['price'])}\n"
            f"{E('game')} Game ID: <code>{o['game_id']}</code> · Server: <code>{o['server_id']}</code>\n"
            f"{E('clock')} {dt(o['created_at'])}\n{STATUS[o['status']]}")


def _order_rows(o) -> list:
    if o["status"] != "new":
        return []
    return [[ui.B("Выдано", f"s:done:{o['id']}", icon="ok", style="success"),
             ui.B("Отклонить и вернуть", f"s:rej:{o['id']}", icon="no", style="danger")]]


async def _buy(call, state) -> None:
    data = await state.get_data()
    ready = await state.get_state() == "shop:confirm"
    await state.clear()                       # повторное нажатие ничего не купит
    if not ready:
        return await show(call, "Заказ устарел. Откройте каталог заново.", [_back()])
    o = shop.buy(call.from_user.id, data["iid"], data["price"], data["gid"], data["srv"])
    services.log_event(o["user_id"], "payment", f"Заказ #{o['id']} в магазине", f"{o['title']}, {money(o['price'])}.")
    for uid in roles.recipients("shop"):
        sent = await send(uid, _order_card(o), _order_rows(o))
        if sent is not None:
            services.remember_admin_msg("shop", o["id"], sent.chat.id, sent.message_id)
    await show(call, f"{ui.head('ok', 'ЗАКАЗ ПРИНЯТ')}\nЗаказ <b>#{o['id']}</b>: {esc(o['title'])}. Мы напишем, когда алмазы отправят.", [_back()])


# ───────────────────────── админ магазина ─────────────────────────

async def _finish(call, oid: int, done: bool, note: str = "") -> None:
    o = shop.resolve(oid, call.from_user.id, done, note)
    head = ui.head("ok" if done else "no", "АЛМАЗЫ ОТПРАВЛЕНЫ" if done else "ЗАКАЗ ОТКЛОНЁН")
    await send(o["user_id"], f"{head}\nЗаказ #{oid}: {esc(o['title'])}" + ("" if done else f"\nДеньги вернулись на баланс: <b>{money(o['price'])}</b>")
               + (f"\nПричина: {esc(note)}" if note else ""), [_back()])
    services.log_event(o["user_id"], "payment", f"Заказ #{oid} " + ("выдан" if done else "отклонён"), note)
    for m in services.admin_msgs("shop", oid):
        try:
            await shop.bot.edit_message_text(chat_id=m["chat_id"], message_id=m["message_id"],
                                             text=ui._txt(_order_card(o), True), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            pass
    services.forget_admin_msgs("shop", oid)


async def admin_screen(event) -> None:
    n = len(shop.open_orders(100))
    await show(event, ui.head("admin", "УПРАВЛЕНИЕ МАГАЗИНОМ"),
               [[ui.B(f"Заказы ({n})", "s:orders", icon="bell", style="primary"), ui.B("Товары", "s:items", icon="diamond", style="primary")], _back()])


async def items_screen(event) -> None:
    rows = [[ui.B("Добавить товар", "s:add", icon="plus", style="success")]]
    for i in shop.items(False):
        rows.append([ui.B(f"{i['title']} — {money(i['price'])} · {'вкл' if i['active'] else 'выкл'}", f"s:tog:{i['id']}", icon="refresh"),
                     ui.B("Удалить", f"s:del:{i['id']}", icon="trash", style="danger")])
    rows.append([ui.B("Назад", "s:adm", icon="back")])
    await show(event, f"{ui.head('diamond', 'ТОВАРЫ')}\nНажатие на товар включает или выключает его.", rows)


async def _admin_callback(call, state, action: str, arg: int) -> None:
    if not roles.allowed("shop", call.from_user.id):
        return await home(call)
    if action == "adm":
        await admin_screen(call)
    elif action == "orders":
        rows = [[ui.B(f"#{o['id']} · {o['title']} · {money(o['price'])}", f"s:ord:{o['id']}", icon="diamond")] for o in shop.open_orders()]
        await show(call, ui.head("bell", "ЗАКАЗЫ В РАБОТЕ"), rows + [[ui.B("Назад", "s:adm", icon="back")]])
    elif action == "ord":
        o = shop.order(arg)
        await show(call, _order_card(o), _order_rows(o) + [[ui.B("Назад", "s:orders", icon="back")]])
    elif action == "done":
        await _finish(call, arg, True)
        await admin_screen(call)
    elif action == "rej":
        await state.set_state("shop:reason")
        await state.update_data(oid=arg)
        await show(call, f"Заказ #{arg}: напишите причину отказа (или «-»). Деньги вернутся игроку.", [[ui.B("Назад", "s:adm", icon="back")]])
    elif action == "items":
        await items_screen(call)
    elif action == "add":
        await state.set_state("shop:add")
        await show(call, f"{ui.head('plus', 'НОВЫЙ ТОВАР')}\nОтправьте <code>86 | 99</code> (алмазы | цена в ₽). Можно несколько строк.",
                   [[ui.B("Назад", "s:items", icon="back")]])
    elif action in ("tog", "del"):
        (shop.toggle_item if action == "tog" else shop.delete_item)(arg)
        await items_screen(call)


# ───────────────────────── входящие события ─────────────────────────

def _enter(event):
    u = event.from_user
    services.upsert_user(u.id, u.username, u.full_name)
    if owner.blocked(u.id):
        return owner.PAUSED_TEXT
    if services.is_banned(u.id) and not roles.allowed("shop", u.id):
        return "Ваш аккаунт ограничен администрацией PERC."
    return None


async def on_callback(call, state) -> None:
    token = owner.set_actor(call.from_user.id)
    try:
        denied = _enter(call)
        if denied:
            await state.clear()
            return await show(call, denied)
        parts = (call.data or "").split(":")
        action, rest = (parts[1] if len(parts) > 1 else "home"), parts[2:]
        arg = int(rest[0]) if rest and rest[0].isdigit() else 0
        if action == "pay":
            return await _buy(call, state)
        await state.clear()
        if action == "cat":
            await catalog(call)
        elif action == "item":
            await _ask_game_id(call, state, arg)
        elif action == "my":
            lines = [f"#{o['id']} · {esc(o['title'])} · {money(o['price'])} — {STATUS[o['status']]}" for o in shop.user_orders(call.from_user.id)]
            await show(call, f"{ui.head('history', 'МОИ ЗАКАЗЫ')}\n" + ("\n".join(lines) or "Заказов пока нет."), [_back()])
        elif action in ("adm", "orders", "ord", "done", "rej", "items", "add", "tog", "del"):
            await _admin_callback(call, state, action, arg)
        else:
            await home(call)
    except services.ServiceError as exc:
        await show(call, f"{E('warn')} {esc(exc)}", [_back()])
    finally:
        owner.reset_actor(token)
        try:
            await call.answer()
        except Exception:  # noqa: BLE001
            pass


async def on_message(message, state) -> None:
    token = owner.set_actor(message.from_user.id)
    try:
        denied = _enter(message)
        if denied:
            await state.clear()
            return await show(message, denied)
        text = (message.text or "").strip()
        current = None if text.startswith("/") else await state.get_state()
        if current in ("shop:gid", "shop:confirm"):
            return await _confirm(message, state)
        if current in ("shop:reason", "shop:add") and roles.allowed("shop", message.from_user.id):
            if current == "shop:add":
                for line in filter(str.strip, text.splitlines()):
                    shop.add_item(line)
                await state.clear()
                return await items_screen(message)
            oid = (await state.get_data())["oid"]
            await state.clear()
            await _finish(message, oid, False, "" if text == "-" else text)
            return await admin_screen(message)
        await state.clear()
        await home(message)
    except services.ServiceError as exc:
        await show(message, f"{E('warn')} {esc(exc)}", [_back()])
    finally:
        owner.reset_actor(token)


def build_router():
    from aiogram import F, Router
    router = Router(name="perc-shop")
    router.message.register(on_message, F.chat.type == "private")
    router.callback_query.register(on_callback)
    return router
