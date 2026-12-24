"""Баланс → Crypto Bot."""
from __future__ import annotations

from .. import config, crypto, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import esc, money, parse_amount, user_label
from .admin import sync_admin_cards


def _head(hint: str | None = None) -> str:
    return ui.head("money", "CRYPTO BOT", hint)


def _back():
    return [ui.back_btn("b:home", "Баланс"), ui.home_btn("Меню")]


@cb(r"^b:crypto$")
async def start(call, state):
    if not crypto.enabled():
        return await ui.alert(call, "Оплата через Crypto Bot сейчас отключена.")
    if not crypto.auto() and crypto.open_claim(call.from_user.id):
        return await ui.alert(call, "Ваша предыдущая оплата ещё проверяется.")
    await state.set_state("cr:amt")
    await ui.show(call, f"{_head()}\n{E('note')} Отправьте <b>сумму пополнения</b> в рублях (от {config.MIN_TOPUP:g} ₽).",
                  [[ui.cancel_btn("b:home")]])


def _invoice_rows(p) -> list:
    return [[ui.B("Оплатить", url=p["pay_url"], icon="money", style="success")],
            [ui.B("Проверить оплату", f"cr:check:{p['id']}", icon="refresh", style="primary")], _back()]


@msg("cr:amt")
async def amount_input(message, state):
    amount = parse_amount(message.text or "")
    try:
        crypto.check_amount(amount)
        if crypto.auto():
            p = await crypto.create_invoice(message.from_user.id, amount)
    except services.ServiceError as exc:
        return await ui.show(message, f"{_head()}\n{E('warn')} {esc(exc)}", [[ui.cancel_btn("b:home")]])
    if crypto.auto():
        await state.clear()
        return await ui.show(message, (f"{_head()}\n{E('money')} Сумма: <b>{money(amount)}</b>\n\n"
                                       f"{E('info')} Нажмите «Оплатить» и выберите криптовалюту. Счёт действует {crypto.INVOICE_TTL // 60} мин., "
                                       "деньги зачислятся на баланс автоматически."), _invoice_rows(p))
    await state.set_state("cr:wait")
    await state.update_data(amount=amount)
    await ui.show(message, (f"{_head()}\n{E('money')} Сумма: <b>{money(amount)}</b>\n\n"
                            f"1. Откройте Crypto Bot и оплатите эквивалент <b>{money(amount)}</b>.\n2. Вернитесь и нажмите «Я оплатил(а)»."),
                  [[ui.B("Открыть Crypto Bot", url=config.CRYPTOBOT_LINK, icon="money", style="success")],
                   [ui.B("Я оплатил(а)", "cr:paid", icon="ok", style="primary")], [ui.cancel_btn("b:home")]])


@cb(r"^cr:check:(\d+)$")
async def check(call, state):
    p = crypto.get(int(call.data.split(":")[2]))
    if not p or p["user_id"] != call.from_user.id:
        return await ui.alert(call, "Счёт не найден.")
    for paid in await crypto.sync(p["id"]):
        await notify_paid(paid)
    p = crypto.get(p["id"])
    if p["status"] == "active":
        return await ui.alert(call, "Оплата пока не поступила. Если вы только что заплатили, подождите полминуты.")
    text = (f"{E('ok')} Оплачено, <b>{money(p['amount'])}</b> на балансе." if p["status"] == "paid"
            else f"{E('warn')} Срок счёта истёк. Создайте новый.")
    await ui.show(call, f"{_head()}\n{text}", [_back()])


async def notify_paid(p) -> None:
    u = services.get_user(p["user_id"])
    services.log_event(p["user_id"], "payment", f"Оплата через Crypto Bot #{p['id']}", f"Зачислено {money(p['amount'])}.")
    await ui.notify(p["user_id"], f"{ui.head('ok', 'ОПЛАТА ПОЛУЧЕНА')}\n{E('money')} Зачислено: <b>{money(p['amount'])}</b>\n"
                                  f"{E('card')} Баланс: <b>{money(u['balance'])}</b>",
                    [[ui.B("Баланс", "b:home", icon="card", style="primary")]])


# ───────────────────────── ручной режим ─────────────────────────

@cb(r"^cr:paid$", keep=True)
async def paid_button(call, state):
    amount = (await state.get_data()).get("amount")
    if not amount:
        return await ui.alert(call, "Сумма потеряна. Начните заново: Баланс → Crypto Bot.")
    await state.set_state("cr:proof")
    await ui.show(call, f"{_head()}\n{E('note')} Пришлите <b>скриншот оплаты</b> или номер чека одним сообщением.", [[ui.cancel_btn("b:home")]])


def _card(p) -> str:
    return (f"{ui.head('money', 'CRYPTO BOT · ПРОВЕРКА')}\n"
            f"Оплата <b>#{p['id']}</b>\n{user_label(services.get_user(p['user_id']))}\n{E('money')} Сумма: <b>{money(p['amount'])}</b>"
            + (f"\n{E('note')} {esc(p['proof_text'])}" if p["proof_text"] else "")
            + f"\n\n{E('warn')} Перед зачислением проверьте поступление в своём Crypto Bot.")


def _card_rows(p) -> list:
    return [[ui.B("Зачислить", f"cr:ok:{p['id']}", icon="ok", style="success"), ui.B("Отклонить", f"cr:no:{p['id']}", icon="no", style="danger")],
            [ui.B("Другая сумма", f"cr:sum:{p['id']}", icon="note")]]


@msg("cr:proof")
async def proof_input(message, state):
    amount = (await state.get_data()).get("amount")
    photo = message.photo[-1].file_id if getattr(message, "photo", None) else None
    text = (message.text or getattr(message, "caption", None) or "").strip() or None
    p = crypto.claim(message.from_user.id, amount, text, photo)
    await state.clear()
    for uid in crypto.reviewers():
        try:
            sent = await ui.send(uid, _card(p), _card_rows(p), photo=p["proof_file"])
            services.remember_admin_msg("crypto", p["id"], sent.chat.id, sent.message_id)
        except Exception:  # noqa: BLE001
            pass
    await ui.show(message, f"{_head()}\n{E('clock')} Оплата <b>#{p['id']}</b> на {money(p['amount'])} отправлена на проверку.", [_back()])


async def _finish(event, cid: int, text: str) -> None:
    """Убирает кнопки у всех карточек проверки и показывает итог."""
    from .. import app
    for m in services.admin_msgs("crypto", cid):
        try:      # карточка может быть фото — тогда меняется подпись
            await app.bot.edit_message_caption(chat_id=m["chat_id"], message_id=m["message_id"], caption=text)
        except Exception:  # noqa: BLE001
            await ui.edit_card(m["chat_id"], m["message_id"], text)
    services.forget_admin_msgs("crypto", cid)
    uid = event.from_user.id
    await ui.notify(uid, text)


@cb(r"^cr:ok:(\d+)$", admin=True, top=True)
async def approve(call, state):
    p = crypto.approve(int(call.data.split(":")[2]), call.from_user.id)
    await notify_paid(p)
    await _finish(call, p["id"], f"Crypto Bot #{p['id']}: зачислено {money(p['amount'])}.")


@cb(r"^cr:sum:(\d+)$", admin=True, top=True)
async def other_sum(call, state):
    cid = int(call.data.split(":")[2])
    await state.set_state("cr:sum")
    await state.update_data(cid=cid)
    await ui.notify(call.from_user.id, f"Оплата #{cid}: отправьте фактическую сумму в ₽ для зачисления.")


@msg("cr:sum", admin=True, top=True)
async def other_sum_input(message, state):
    cid = (await state.get_data()).get("cid")
    amount = parse_amount(message.text or "")
    if amount is None:
        raise services.ServiceError("Нужно число. Отправьте сумму ещё раз.")
    p = crypto.approve(cid, message.from_user.id, amount)
    await state.clear()
    await notify_paid(p)
    await _finish(message, cid, f"Crypto Bot #{cid}: зачислено {money(p['amount'])}.")


@cb(r"^cr:no:(\d+)$", admin=True, top=True)
async def decline(call, state):
    p = crypto.decline(int(call.data.split(":")[2]), call.from_user.id)
    await ui.notify(p["user_id"], f"{ui.head('no', 'ОПЛАТА НЕ НАЙДЕНА')}\nОплата #{p['id']} на {money(p['amount'])} через Crypto Bot отклонена. "
                                  "Если вы платили — напишите в поддержку.", [[ui.B("Поддержка", "s:home", icon="support")]])
    await _finish(call, p["id"], f"Crypto Bot #{p['id']}: отклонено.")
