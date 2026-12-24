"""Панель владельца. Все маршруты с ``owner=True``: для остальных их как будто не существует."""
from __future__ import annotations

import asyncio

from .. import app, config, emoji, owner, services, ui
from ..emoji import E
from ..routing import cb, cmd, msg
from ..util import clip, dt, esc, money, parse_amount, user_label
from . import admin as adm

HOME = "own:home"


def _back():
    return [ui.back_btn(HOME, "Панель владельца")]


def _head(title: str, hint: str | None = None) -> str:
    return ui.head("crown", title, hint)


def _arg(call) -> int:
    return int(call.data.split(":")[2])


async def _home(event) -> None:
    stopped = owner.paused()
    state = f"{E('no')} <b>остановлен</b> — работает только у вас" if stopped else f"{E('ok')} <b>работает</b>"
    await ui.show(event, (f"{_head('ПАНЕЛЬ ВЛАДЕЛЬЦА')}\nБот: {state}\n"
                          f"{E('admin')} Админов: <b>{len(config.ADMIN_IDS - {config.OWNER_ID})}</b>"),
                  [[ui.B("Запустить бота" if stopped else "Остановить бота", "own:run" if stopped else "own:stop",
                         icon="ok" if stopped else "lock", style="success" if stopped else "danger")],
                   [ui.B("Админы", "own:adm", icon="admin", style="primary"), ui.B("Написать админам", "own:bc", icon="megaphone", style="primary")],
                   [ui.B("Заявка от игрока", "own:req", icon="plus", style="primary"), ui.B("Пополнения", "own:pays", icon="card", style="primary")],
                   [ui.B("Мои реквизиты", "own:card", icon="wallet"), ui.B("Журнал", "own:log", icon="history")],
                   [ui.back_btn("a:home", "Админ-панель")]])


@cmd("owner", owner=True)
async def owner_cmd(message, state):
    await state.clear()
    await _home(message)


@cb(r"^own:home$", owner=True)
async def owner_home(call, state):
    await _home(call)


# ───────────────────────── пауза ─────────────────────────

@cb(r"^own:stop$", owner=True)
async def stop_ask(call, state):
    await ui.show(call, (f"{_head('ОСТАНОВИТЬ БОТА?')}\nИгроки и админы увидят сообщение о техническом обслуживании: в личке, в игровом чате и в веб-апе. "
                         "Оплата новых счетов звёздами будет отклоняться, выдача реквизитов по таймеру остановится."),
                  [[ui.B("Да, остановить", "own:stopok", icon="lock", style="danger")], _back()])


@cb(r"^own:stopok$", owner=True)
async def stop_do(call, state):
    owner.set_paused(True)
    await _home(call)


@cb(r"^own:run$", owner=True)
async def run_do(call, state):
    owner.set_paused(False)
    await _home(call)


# ───────────────────────── админы ─────────────────────────

async def _set_commands(uid: int, is_admin: bool) -> None:
    try:
        from aiogram.types import BotCommand, BotCommandScopeChat
        scope = BotCommandScopeChat(chat_id=uid)
        if is_admin:
            await app.bot.set_my_commands([BotCommand(command=c, description=d) for c, d in owner.commands_for(uid)], scope=scope)
        else:
            await app.bot.delete_my_commands(scope=scope)
    except Exception:  # noqa: BLE001 — меню команд не критично
        pass


async def _admins(event) -> None:
    lines, rows = [], [[ui.B("Добавить админа", "own:aadd", icon="plus", style="success")]]
    for uid in sorted(config.ADMIN_IDS - {config.OWNER_ID}):
        u = services.get_user(uid)
        lines.append(user_label(u) if u else f"ID <code>{uid}</code> · ещё не запускал бота")
        rows.append([ui.B(f"Снять: {u['full_name'] if u else uid}"[:56], f"own:adel:{uid}", icon="trash", style="danger")])
    rows.append(_back())
    await ui.show(event, clip(f"{_head('АДМИНЫ')}\n" + ("\n".join(lines) or "Кроме вас админов нет."), 3900), rows)


@cb(r"^own:adm$", owner=True)
async def admins(call, state):
    await _admins(call)


@cb(r"^own:aadd$", owner=True)
async def admin_add_start(call, state):
    await state.set_state("own:aadd")
    await ui.show(call, f"{_head('НОВЫЙ АДМИН')}\n{E('note')} Отправьте числовой ID или @username.", [[ui.cancel_btn("own:adm")]])


@msg("own:aadd", owner=True)
async def admin_add(message, state):
    text = (message.text or "").strip()
    u = services.find_user(text)
    uid = u["user_id"] if u else (int(text) if text.isdigit() else None)
    if not uid:
        return await ui.show(message, f"{_head('НОВЫЙ АДМИН')}\n{E('warn')} Не найден. По @username ищутся только те, кто запускал бота.",
                             [[ui.cancel_btn("own:adm")]])
    owner.add_admin(uid)
    await _set_commands(uid, True)
    await state.clear()
    await _admins(message)


@cb(r"^own:adel:(\d+)$", owner=True)
async def admin_del_ask(call, state):
    uid = _arg(call)
    await ui.show(call, f"{_head('СНЯТЬ АДМИНА?')}\n<code>{uid}</code> потеряет доступ к админ-панели.",
                  [[ui.B("Да, снять", f"own:adelok:{uid}", icon="trash", style="danger")], [ui.back_btn("own:adm", "Отмена")]])


@cb(r"^own:adelok:(\d+)$", owner=True)
async def admin_del(call, state):
    uid = _arg(call)
    owner.remove_admin(uid)
    await _set_commands(uid, False)
    await _admins(call)


# ───────────────────────── сообщение админам ─────────────────────────

@cb(r"^own:bc$", owner=True)
async def bc_start(call, state):
    await state.set_state("own:bc")
    await ui.show(call, f"{_head('СООБЩЕНИЕ АДМИНАМ')}\n{E('note')} Отправьте текст или фото с подписью.", [[ui.cancel_btn(HOME)]])


@msg("own:bc", owner=True)
async def bc_preview(message, state):
    photo = message.photo[-1].file_id if getattr(message, "photo", None) else None
    text = (message.text or getattr(message, "caption", None) or "").strip()[:800 if photo else 3500]
    if not (text or photo):
        return await ui.show(message, f"{_head('СООБЩЕНИЕ АДМИНАМ')}\n{E('warn')} Нужен текст или фото.", [[ui.cancel_btn(HOME)]])
    await state.update_data(text=text, photo=photo)
    n = len(config.ADMIN_IDS - {config.OWNER_ID})
    await ui.show(message, f"{_head('ПРЕДПРОСМОТР')}\n{esc(text) or '(фото без подписи)'}" + (f"\n{E('note')} С фото" if photo else "")
                  + f"\n{ui.SEP}\nПолучателей: <b>{n}</b>",
                  [[ui.B("Отправить", "own:bcok", icon="ok", style="success")], [ui.cancel_btn(HOME)]])


@cb(r"^own:bcok$", owner=True, keep=True)
async def bc_send(call, state):
    data = await state.get_data()
    text, photo = data.get("text"), data.get("photo")
    if not (text or photo):
        return await ui.alert(call, "Сообщение потеряно. Начните заново.")
    await state.clear()
    sent = failed = 0
    body = f"{ui.head('megaphone', 'СООБЩЕНИЕ РУКОВОДСТВА')}\n{esc(text)}"
    for uid in config.ADMIN_IDS - {config.OWNER_ID}:
        try:
            await ui.send(uid, body, photo=photo)
            sent += 1
        except Exception:  # noqa: BLE001
            failed += 1
        await asyncio.sleep(0.05)
    owner.log(f"Сообщение админам (доставлено {sent})")
    await ui.show(call, f"{_head('ОТПРАВЛЕНО')}\nДоставлено: <b>{sent}</b> · не доставлено: <b>{failed}</b>", [_back()])


# ───────────────────────── заявка от имени игрока ─────────────────────────

@cb(r"^own:req$", owner=True)
async def req_start(call, state):
    await state.set_state("own:req_user")
    await ui.show(call, f"{_head('ЗАЯВКА ОТ ИГРОКА')}\n{E('note')} Отправьте ID или @username игрока.", [[ui.cancel_btn(HOME)]])


@msg("own:req_user", owner=True)
async def req_user(message, state):
    u = services.find_user(message.text or "")
    if not u:
        return await ui.show(message, f"{_head('ЗАЯВКА ОТ ИГРОКА')}\n{E('warn')} Игрок не найден.", [[ui.cancel_btn(HOME)]])
    await state.update_data(uid=u["user_id"])
    await state.set_state("own:req_amt")
    await ui.show(message, f"{_head('ЗАЯВКА ОТ ИГРОКА')}\n{user_label(u)}\n\n{E('note')} Сумма пополнения в ₽ (от {config.MIN_TOPUP:g}).",
                  [[ui.cancel_btn(HOME)]])


@msg("own:req_amt", owner=True)
async def req_amount(message, state):
    amount = parse_amount(message.text or "")
    if amount is None or not config.MIN_TOPUP <= amount <= config.MAX_AMOUNT:
        return await ui.show(message, f"{_head('ЗАЯВКА ОТ ИГРОКА')}\n{E('warn')} Число от {config.MIN_TOPUP:g} до {config.MAX_AMOUNT:g}.",
                             [[ui.cancel_btn(HOME)]])
    uid = (await state.get_data())["uid"]
    rid = services.create_topup_request(uid, amount)
    await state.clear()
    # запись в истории игрока — такая же, как у обычной заявки
    services.log_event(uid, "payment", f"Заявка на пополнение #{rid}", f"Сумма {money(amount)}. Ожидает реквизитов.")
    owner.log(f"Создана заявка #{rid} на {amount:g} ₽ от игрока {uid}")
    await adm.notify_new_payment(rid)
    await ui.show(message, f"{_head('ЗАЯВКА СОЗДАНА')}\nЗаявка <b>#{rid}</b> на {money(amount)} ушла админам как обычная.",
                  [[ui.B("Открыть", f"own:pay:{rid}", icon="card", style="primary")], _back()])


# ───────────────────────── пополнения и личный приём ─────────────────────────

@cb(r"^own:pays$", owner=True)
async def pays(call, state):
    items = owner.open_topups()
    rows = [[ui.B(f"{'★ ' if p['owner_hidden'] else ''}#{p['id']} · {p['amount']:g} ₽ · {p['full_name']}"[:56], f"own:pay:{p['id']}",
                  icon="card", style="success" if p["owner_hidden"] else "primary")] for p in items]
    rows.append(_back())
    await ui.show(call, f"{_head('ПОПОЛНЕНИЯ', f'Открытых: {len(items)}')}\n★ — принятые вами, админы их не видят.", rows)


@cb(r"^own:pay:(\d+)$", owner=True)
async def pay_view(call, state):
    p = services.get_payment(_arg(call))
    if not p:
        return await ui.alert(call, "Заявка не найдена.")
    rows = adm._pay_rows(p, call.from_user.id) + [[ui.back_btn("own:pays", "К пополнениям")]]
    await ui.show(call, adm.pay_card(p), rows)


@cb(r"^own:take:(\d+)$", owner=True)
async def take_start(call, state):
    rid = _arg(call)
    p = services.get_payment(rid)
    if not p or p["kind"] != "topup" or p["status"] not in ("pending", "details") or p["owner_hidden"]:
        return await ui.alert(call, "Эту заявку уже нельзя забрать.")
    warn = (f"\n{E('warn')} Админ уже выдал реквизиты: игрок мог перевести деньги по ним. Проверьте это." if p["status"] == "details" else "")
    await state.set_state("own:take")
    await state.update_data(rid=rid)
    rows = [[ui.B("Мои сохранённые реквизиты", f"own:takesaved:{rid}", icon="wallet", style="success")]] if owner.my_requisites() else []
    rows.append([ui.cancel_btn(f"own:pay:{rid}")])
    hint = f"Заявка #{rid} · {money(p['amount'])}"
    await ui.show(call, (f"{_head('ПРИНЯТЬ САМОМУ', hint)}{warn}\n{E('note')} Отправьте реквизиты одним сообщением. "
                         "Игрок получит их, а у админов заявка станет «отменена пользователем»."), rows)


async def _take(event, state, rid: int, text: str) -> None:
    from .balance import send_requisites_to_user
    owner.take_payment(rid, text)
    await state.clear()
    p = services.get_payment(rid)
    services.log_event(p["user_id"], "payment", f"Реквизиты по заявке #{rid}", "Отправил администратор.")
    cancelled = emoji.strip_custom(f"{E('minus')} Заявка #{rid} отменена пользователем.")
    msgs = [m for kind in ("pay", "payalert") for m in services.admin_msgs(kind, rid)]
    services.forget_admin_msgs("pay", rid)
    services.forget_admin_msgs("payalert", rid)
    for m in msgs:
        if m["chat_id"] == config.OWNER_ID:
            await ui.edit_card(m["chat_id"], m["message_id"], adm.pay_card(p), adm._pay_rows(p, config.OWNER_ID))
            services.remember_admin_msg("ownpay", rid, m["chat_id"], m["message_id"])
        else:
            await ui.edit_card(m["chat_id"], m["message_id"], cancelled)
    await send_requisites_to_user(rid)
    await ui.show(event, f"{_head('РЕКВИЗИТЫ ОТПРАВЛЕНЫ')}\nЗаявка <b>#{rid}</b> теперь видна только вам.",
                  [[ui.B("К заявке", f"own:pay:{rid}", icon="card", style="primary")], _back()])


@msg("own:take", owner=True)
async def take_text(message, state):
    rid = (await state.get_data()).get("rid")
    await _take(message, state, rid, message.text or "")


@cb(r"^own:takesaved:(\d+)$", owner=True)
async def take_saved(call, state):
    await _take(call, state, _arg(call), owner.my_requisites())


# ───────────────────────── мои реквизиты и журнал ─────────────────────────

@cb(r"^own:card$", owner=True)
async def card(call, state):
    await state.set_state("own:card")
    cur = f"<code>{esc(owner.my_requisites())}</code>" if owner.my_requisites() else "не сохранены"
    await ui.show(call, f"{_head('МОИ РЕКВИЗИТЫ')}\nСейчас: {cur}\n\n{E('note')} Отправьте новый текст. В общий пул он не попадает.",
                  [[ui.cancel_btn(HOME, "Назад")]])


@msg("own:card", owner=True)
async def card_save(message, state):
    text = (message.text or "").strip()
    if len(text) < 5:
        return await ui.show(message, f"{_head('МОИ РЕКВИЗИТЫ')}\n{E('warn')} Слишком коротко.", [[ui.cancel_btn(HOME)]])
    owner.save_requisites(text)
    await state.clear()
    await _home(message)


@cb(r"^own:log$", owner=True)
async def journal(call, state):
    lines = [f"{dt(r['created_at'])} — {esc(r['action'])}" for r in owner.journal()]
    await ui.show(call, f"{_head('ЖУРНАЛ')}\n" + ("\n".join(lines) or "Пока пусто."), [_back()])
