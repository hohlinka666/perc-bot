"""Баланс: пополнение, вывод, начисления, история операций."""
from __future__ import annotations

from .. import config, services, ui
from ..db import scalar
from ..emoji import E
from ..routing import cb, msg
from ..util import dt, esc, money, parse_amount, signed_money

KIND = {"topup": "Пополнение", "withdraw_hold": "Вывод (резерв суммы)", "refund": "Возврат", "prize": "Призовые",
        "referral": "Награда за реферала", "admin": "Корректировка администратором", "bonus": "Бонус"}


def _kind(k: str | None) -> str:
    return KIND.get(k or "admin", k or "Операция")


def _tx_line(t) -> str:
    sign = E("plus") if t["amount"] > 0 else E("minus")
    return (f"{sign} <b>{signed_money(t['amount'])}</b> — {_kind(t['kind'])}\n     {esc(t['reason'])} · {dt(t['created_at'])}")


@cb(r"^b:home$")
async def balance_home(call, state):
    uid = call.from_user.id
    u = services.get_user(uid)
    tx = services.transactions(uid, 5)
    income = scalar("SELECT COALESCE(SUM(amount),0) FROM transactions WHERE user_id=? AND amount>0", (uid,), 0.0)
    spent = scalar("SELECT COALESCE(SUM(-amount),0) FROM transactions WHERE user_id=? AND amount<0", (uid,), 0.0)
    hist = "\n\n".join(_tx_line(t) for t in tx) if tx else "Операций пока нет — они появятся после пополнения, призовых или награды за рефералов."
    pend = []
    for kind, label in (("topup", "пополнение"), ("withdraw", "вывод")):
        n = scalar("SELECT COUNT(*) FROM payment_requests WHERE user_id=? AND kind=? AND status='pending'", (uid, kind))
        if n:
            pend.append(f"{E('clock')} Заявка на {label} ожидает решения администратора")
    await ui.show(call, (
        f"{ui.head('card', 'БАЛАНС')}\n"
        f"{E('money')} Доступно: <b>{money(u['balance'])}</b>\n"
        f"{E('plus')} Всего поступлений: <b>{money(income)}</b>  ·  {E('minus')} списаний: <b>{money(spent)}</b>\n"
        f"{E('trophy')} Призовых заработано: <b>{money(u['prize_total'])}</b>\n"
        + ("\n".join(pend) + "\n" if pend else "") +
        f"\n{E('history')} <b>Последние операции</b>\n{hist}"),
        [[ui.B("Пополнить", "b:topup", icon="download", style="success"), ui.B("Вывести", "b:wd", icon="upload", style="primary")],
         [ui.B("Вся история операций", "b:hist:0", icon="history")],
         [ui.home_btn()]])


@cb(r"^b:hist:(\d+)$")
async def balance_history(call, state):
    uid = call.from_user.id
    per = 8
    total = services.transactions_count(uid)
    page = max(0, min(int(call.data.split(":")[2]), max(0, (total - 1) // per)))
    tx = services.transactions(uid, per, page * per)
    body = "\n\n".join(_tx_line(t) for t in tx) if tx else "Операций пока нет."
    rows = []
    pg = ui.pager("b:hist", page, total, per)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("b:home", "Баланс"), ui.home_btn("Меню")])
    await ui.show(call, f"{ui.head('history', 'ИСТОРИЯ ОПЕРАЦИЙ', f'Всего операций: {total}')}\n\n{body}", rows)


# ───────────────────────── пополнение ─────────────────────────

@cb(r"^b:topup$")
async def topup_start(call, state):
    await state.set_state("b:topup_amt")
    await ui.show(call, (
        f"{ui.head('download', 'ПОПОЛНЕНИЕ БАЛАНСА', 'Шаг 1 из 2')}\n"
        f"{E('note')} Отправьте <b>сумму пополнения</b> в рублях (минимум {config.MIN_TOPUP:g} ₽), например <code>500</code>.\n\n"
        f"{E('info')} Заявку проверит администратор, после подтверждения оплаты сумма зачислится на баланс."),
        [[ui.cancel_btn("b:home")]])


@msg("b:topup_amt")
async def topup_amount(message, state):
    amount = parse_amount(message.text or "")
    if amount is None or amount < config.MIN_TOPUP or amount > config.MAX_AMOUNT:
        return await ui.show(message, (f"{ui.head('download', 'ПОПОЛНЕНИЕ БАЛАНСА', 'Шаг 1 из 2')}\n{E('warn')} Не получилось принять сумму. "
                                       f"Введите число от {config.MIN_TOPUP:g} до {config.MAX_AMOUNT:g} ₽, например <code>500</code>."),
                             [[ui.cancel_btn("b:home")]])
    await state.update_data(amount=amount)
    pay = esc(config.PAYMENT_INFO) if config.PAYMENT_INFO else "Реквизиты пришлёт администратор в этот чат сразу после отправки заявки."
    await ui.show(message, (
        f"{ui.head('download', 'ПОПОЛНЕНИЕ БАЛАНСА', 'Шаг 2 из 2')}\n"
        f"{E('money')} Сумма: <b>{money(amount)}</b>\n\n{E('card')} <b>Как оплатить</b>\n{pay}\n\n"
        f"{E('info')} Оплатите и нажмите «Я оплатил(а)» — администратор получит заявку, проверит платёж и зачислит средства. "
        "Если вы ещё не платили, заявку можно отправить сразу, чтобы получить реквизиты."),
        [[ui.B("Я оплатил(а) / отправить заявку", "b:topup_ok", icon="ok", style="success")], [ui.cancel_btn("b:home")]])


@cb(r"^b:topup_ok$", keep=True)
async def topup_confirm(call, state):
    from .admin import notify_new_payment
    amount = (await state.get_data()).get("amount")
    if not amount:
        return await ui.alert(call, "Данные заявки устарели. Начните пополнение заново.")
    rid = services.create_payment_request(call.from_user.id, "topup", amount, "Пользователь подтвердил оплату")
    await state.clear()
    services.log_event(call.from_user.id, "payment", f"Заявка на пополнение #{rid}", f"Сумма {money(amount)}. Ожидает проверки.")
    await notify_new_payment(rid)
    await ui.show(call, (
        f"{ui.head('ok', 'ЗАЯВКА НА ПОПОЛНЕНИЕ ОТПРАВЛЕНА')}\n"
        f"{E('pin')} Заявка: <b>#{rid}</b>\n{E('money')} Сумма: <b>{money(amount)}</b>\n{E('clock')} Статус: <b>на рассмотрении</b>\n\n"
        f"{E('info')} Мы пришлём уведомление, как только администратор проверит платёж. Баланс и история обновятся автоматически."),
        [[ui.B("Баланс", "b:home", icon="card", style="primary")], [ui.home_btn()]])


# ───────────────────────── вывод ─────────────────────────

@cb(r"^b:wd$")
async def withdraw_start(call, state):
    u = services.get_user(call.from_user.id)
    if u["balance"] < config.MIN_WITHDRAW:
        return await ui.alert(call, f"Минимальная сумма вывода — {config.MIN_WITHDRAW:g} ₽. Ваш баланс: {u['balance']:.0f} ₽.")
    await state.set_state("b:wd_amt")
    await ui.show(call, (
        f"{ui.head('upload', 'ВЫВОД СРЕДСТВ', 'Шаг 1 из 3')}\n{E('money')} Доступно: <b>{money(u['balance'])}</b>\n\n"
        f"{E('note')} Отправьте <b>сумму вывода</b> (от {config.MIN_WITHDRAW:g} ₽ до вашего баланса)."),
        [[ui.cancel_btn("b:home")]])


@msg("b:wd_amt")
async def withdraw_amount(message, state):
    u = services.get_user(message.from_user.id)
    amount = parse_amount(message.text or "")
    if amount is None or amount < config.MIN_WITHDRAW or amount > u["balance"]:
        return await ui.show(message, (f"{ui.head('upload', 'ВЫВОД СРЕДСТВ', 'Шаг 1 из 3')}\n{E('warn')} Сумма должна быть числом от "
                                       f"{config.MIN_WITHDRAW:g} ₽ до {money(u['balance'])}. Отправьте её ещё раз."), [[ui.cancel_btn("b:home")]])
    await state.update_data(amount=amount)
    await state.set_state("b:wd_det")
    await ui.show(message, (f"{ui.head('upload', 'ВЫВОД СРЕДСТВ', 'Шаг 2 из 3')}\n{E('money')} Сумма: <b>{money(amount)}</b>\n\n"
                            f"{E('note')} Отправьте <b>реквизиты для выплаты</b>: банк/кошелёк, номер карты или телефона и имя получателя."),
                  [[ui.cancel_btn("b:home")]])


@msg("b:wd_det")
async def withdraw_details(message, state):
    details = (message.text or "").strip()
    if len(details) < 6 or len(details) > 300:
        return await ui.show(message, f"{ui.head('upload', 'ВЫВОД СРЕДСТВ', 'Шаг 2 из 3')}\n{E('warn')} Реквизиты должны быть от 6 до 300 символов. Отправьте их ещё раз.",
                             [[ui.cancel_btn("b:home")]])
    data = await state.get_data()
    await state.update_data(details=details)
    await ui.show(message, (
        f"{ui.head('ok', 'ПРОВЕРЬТЕ ЗАЯВКУ НА ВЫВОД', 'Шаг 3 из 3')}\n{E('money')} Сумма: <b>{money(data['amount'])}</b>\n"
        f"{E('card')} Реквизиты: <code>{esc(details)}</code>\n\n"
        f"{E('info')} После отправки сумма будет <b>зарезервирована</b> на балансе. Если администратор отклонит заявку, деньги вернутся автоматически."),
        [[ui.B("Отправить заявку", "b:wd_ok", icon="ok", style="success")], [ui.cancel_btn("b:home")]])


@cb(r"^b:wd_ok$", keep=True)
async def withdraw_confirm(call, state):
    from .admin import notify_new_payment
    data = await state.get_data()
    if not data.get("amount") or not data.get("details"):
        return await ui.alert(call, "Данные заявки устарели. Начните вывод заново.")
    rid = services.create_payment_request(call.from_user.id, "withdraw", data["amount"], data["details"])
    await state.clear()
    services.log_event(call.from_user.id, "payment", f"Заявка на вывод #{rid}", f"Сумма {money(data['amount'])} зарезервирована.")
    await notify_new_payment(rid)
    await ui.show(call, (
        f"{ui.head('ok', 'ЗАЯВКА НА ВЫВОД ОТПРАВЛЕНА')}\n{E('pin')} Заявка: <b>#{rid}</b>\n{E('money')} Сумма: <b>{money(data['amount'])}</b> (зарезервирована)\n"
        f"{E('clock')} Статус: <b>на рассмотрении</b>\n\n{E('info')} Администратор проверит заявку и выплатит средства по указанным реквизитам. Вы получите уведомление."),
        [[ui.B("Баланс", "b:home", icon="card", style="primary")], [ui.home_btn()]])
