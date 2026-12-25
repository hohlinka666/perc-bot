"""Баланс: пополнение, вывод, начисления, история операций."""
from __future__ import annotations

from .. import config, services, ui
from ..db import scalar
from ..emoji import E
from ..routing import cb, msg
from ..util import dt, esc, money, parse_amount, signed_money

KIND = {"topup": "Пополнение", "withdraw_hold": "Вывод (резерв суммы)", "refund": "Возврат", "prize": "Призовые",
        "duel_fee": "Взнос за турнир 1v1", "duel_prize": "Приз за турнир 1v1", "duel_refund": "Возврат взноса 1v1",
        "referral": "Награда за реферала", "stars": "Оплата звёздами", "shop": "Покупка в магазине", "shop_refund": "Возврат из магазина", "crypto": "Оплата через Crypto Bot", "gift": "Зачисление за подарок", "admin": "Корректировка администратором", "bonus": "Бонус", "roulette": "Рулетка", "casino": "Казино"}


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
    open_top = services.row("SELECT * FROM payment_requests WHERE user_id=? AND kind='topup' AND status IN ('pending','details','paid')", (uid,))
    if open_top:
        pend.append(f"{E('clock')} Пополнение #{open_top['id']} на {money(open_top['amount'])}: {ui.status(open_top['status'])}")
    if scalar("SELECT COUNT(*) FROM payment_requests WHERE user_id=? AND kind='withdraw' AND status='pending'", (uid,)):
        pend.append(f"{E('clock')} Заявка на вывод ожидает решения администратора")
    await ui.show(call, (
        f"{ui.head('card', 'БАЛАНС')}\n"
        f"{E('money')} Доступно: <b>{money(u['balance'])}</b>\n"
        f"{E('plus')} Всего поступлений: <b>{money(income)}</b>  ·  {E('minus')} списаний: <b>{money(spent)}</b>\n"
        f"{E('trophy')} Призовых заработано: <b>{money(u['prize_total'])}</b>\n"
        + ("\n".join(pend) + "\n" if pend else "") +
        f"\n{E('history')} <b>Последние операции</b>\n{hist}"),
        [[ui.B("Моя заявка на пополнение" if open_top else "Пополнить", f"b:tp:{open_top['id']}" if open_top else "b:topup", icon="download", style="success"),
          ui.B("Вывести", "b:wd", icon="upload", style="primary")],
         [ui.B("Оплатить звёздами", "b:stars", icon="star", style="success"), ui.B("Подарки / NFT", "b:gifts", icon="gift", style="success")],
         *([[ui.B("Crypto Bot", "b:crypto", icon="money", style="success")]] if config.CRYPTOBOT_TOKEN or config.CRYPTOBOT_LINK else []),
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

def _msk(value: str | None) -> str:
    from datetime import datetime
    from ..duels import MSK
    try:
        return datetime.fromisoformat(value).astimezone(MSK).strftime("%H:%M")
    except (TypeError, ValueError):
        return "—"


def _wait_minutes() -> int:
    return max(1, round(config.REQUISITES_WAIT / 60))


def topup_text(p) -> str:
    """Экран заявки на пополнение — зависит от статуса."""
    head = ui.head("download", f"ПОПОЛНЕНИЕ · ЗАЯВКА #{p['id']}")
    base = f"{E('money')} Сумма: <b>{money(p['amount'])}</b>\n{E('pin')} Статус: <b>{ui.status(p['status'])}</b>\n\n"
    if p["status"] == "pending":
        from datetime import datetime, timedelta
        try:
            until = (datetime.fromisoformat(p["created_at"]) + timedelta(seconds=config.REQUISITES_WAIT)).isoformat()
        except ValueError:
            until = None
        return (f"{head}\n{base}{E('clock')} Администратор пришлёт реквизиты в течение <b>{_wait_minutes()} мин.</b> "
                f"(примерно до {_msk(until)} МСК). Если он не успеет, бот сам выдаст свободные реквизиты — ждать вручную не придётся.\n\n"
                f"{E('info')} Сообщение с реквизитами придёт сюда. Оплачивать до его получения не нужно.")
    if p["status"] == "details":
        return (f"{head}\n{base}{E('card')} <b>Реквизиты для оплаты</b>\n{esc(p['requisites_text'])}\n\n"
                f"{E('warn')} Переведите ровно <b>{money(p['amount'])}</b>, затем нажмите «Я оплатил(а)». "
                "Деньги зачислятся после проверки администратором.")
    if p["status"] == "paid":
        return (f"{head}\n{base}{E('clock')} Вы сообщили об оплате — администратор проверяет платёж и зачислит сумму на баланс. "
                "Мы пришлём уведомление сразу после подтверждения.\n\n"
                f"{E('info')} Можно приложить чек (скриншот) или комментарий — это ускорит проверку.")
    note = f"\n{E('info')} {esc(p['admin_note'])}" if p["admin_note"] else ""
    return f"{head}\n{base}Заявка завершена.{note}"


def topup_rows(p) -> list:
    rows = []
    if p["status"] == "details":
        rows.append([ui.B("Я оплатил(а)", f"b:paid:{p['id']}", icon="ok", style="success")])
    if p["status"] == "paid":
        rows.append([ui.B("Приложить чек", f"b:proof:{p['id']}", icon="note", style="primary")])
    if p["status"] in ("pending", "details"):
        rows.append([ui.B("Отменить заявку", f"b:tcx:{p['id']}", icon="trash", style="danger")])
    rows.append([ui.B("Баланс", "b:home", icon="card", style="primary"), ui.home_btn("Меню")])
    return rows


async def send_requisites_to_user(pid: int) -> None:
    """Отправляет пользователю реквизиты (вызывается админом и таймером)."""
    p = services.get_payment(pid)
    if p and p["status"] == "details":
        await ui.notify(p["user_id"], topup_text(p), topup_rows(p))


@cb(r"^b:topup$")
async def topup_start(call, state):
    open_req = services.row("SELECT id FROM payment_requests WHERE user_id=? AND kind='topup' AND status IN ('pending','details','paid')",
                            (call.from_user.id,))
    if open_req:
        return await topup_view_screen(call, open_req["id"])
    await state.set_state("b:topup_amt")
    await ui.show(call, (
        f"{ui.head('download', 'ПОПОЛНЕНИЕ БАЛАНСА')}\n"
        f"{E('note')} Отправьте <b>сумму пополнения</b> в рублях (минимум {config.MIN_TOPUP:g} ₽), например <code>500</code>.\n\n"
        f"{E('info')} <b>Как это работает</b>\n"
        f"1. Вы указываете сумму — заявка уходит администратору.\n"
        f"2. В течение {_wait_minutes()} минут приходят реквизиты (если админ занят, бот выдаст их автоматически).\n"
        "3. Вы платите и нажимаете «Я оплатил(а)».\n4. После проверки сумма зачисляется на баланс — один раз, повторное зачисление невозможно."),
        [[ui.cancel_btn("b:home")]])


async def topup_view_screen(event, rid: int) -> None:
    p = services.get_payment(rid)
    if not p or p["user_id"] != event.from_user.id or p["kind"] != "topup":
        return await ui.alert(event, "Заявка не найдена.")
    await ui.show(event, topup_text(p), topup_rows(p))


@cb(r"^b:tp:(\d+)$")
async def topup_view(call, state):
    await topup_view_screen(call, int(call.data.split(":")[2]))


@msg("b:topup_amt")
async def topup_amount(message, state):
    from .admin import notify_new_payment
    amount = parse_amount(message.text or "")
    if amount is None or amount < config.MIN_TOPUP or amount > config.MAX_AMOUNT:
        return await ui.show(message, (f"{ui.head('download', 'ПОПОЛНЕНИЕ БАЛАНСА')}\n{E('warn')} Не получилось принять сумму. "
                                       f"Введите число от {config.MIN_TOPUP:g} до {config.MAX_AMOUNT:g} ₽, например <code>500</code>."),
                             [[ui.cancel_btn("b:home")]])
    rid = services.create_topup_request(message.from_user.id, amount)
    await state.clear()
    services.log_event(message.from_user.id, "payment", f"Заявка на пополнение #{rid}", f"Сумма {money(amount)}. Ожидает реквизитов.")
    await notify_new_payment(rid)
    p = services.get_payment(rid)
    await ui.show(message, topup_text(p), topup_rows(p))


@cb(r"^b:paid:(\d+)$")
async def topup_paid(call, state):
    from .admin import notify_new_payment, refresh_pay_cards
    rid = int(call.data.split(":")[2])
    p, first = services.mark_topup_paid(rid, call.from_user.id)
    if first:
        services.log_event(call.from_user.id, "payment", f"Оплата по заявке #{rid} отмечена", f"Сумма {money(p['amount'])}. Ждёт проверки.")
        await refresh_pay_cards(rid, alert=True)
    await state.set_state("b:proof")
    await state.update_data(rid=rid)
    await ui.show(call, (f"{topup_text(p)}\n\n{E('note')} Пришлите <b>скриншот чека</b> или напишите комментарий "
                         "(имя отправителя, последние цифры карты) — одним сообщением. Это необязательно."),
                  [[ui.B("Без чека", f"b:tp:{rid}", icon="ok", style="success")], [ui.B("Баланс", "b:home", icon="card")]])


@cb(r"^b:proof:(\d+)$")
async def topup_proof_start(call, state):
    rid = int(call.data.split(":")[2])
    p = services.get_payment(rid)
    if not p or p["user_id"] != call.from_user.id or p["status"] != "paid":
        return await ui.alert(call, "Заявка уже обработана.")
    await state.set_state("b:proof")
    await state.update_data(rid=rid)
    await ui.show(call, (f"{ui.head('note', 'ЧЕК ОБ ОПЛАТЕ', f'Заявка #{rid}')}\n{E('note')} Пришлите скриншот чека или комментарий одним сообщением."),
                  [[ui.B("Назад", f"b:tp:{rid}", icon="back")]])


@msg("b:proof")
async def topup_proof_input(message, state):
    from .admin import send_proof_to_admins
    rid = (await state.get_data()).get("rid")
    file_id = message.photo[-1].file_id if getattr(message, "photo", None) else None
    text = (message.text or getattr(message, "caption", None) or "").strip() or None
    if not (file_id or text):
        return await ui.show(message, f"{ui.head('note', 'ЧЕК ОБ ОПЛАТЕ')}\n{E('warn')} Пришлите фото или текст.", [[ui.B("Назад", f"b:tp:{rid}", icon="back")]])
    p = services.save_topup_proof(rid, message.from_user.id, text, file_id)
    await state.clear()
    await send_proof_to_admins(p)
    await ui.show(message, topup_text(p) + f"\n\n{E('ok')} Чек передан администратору.", topup_rows(p))


@cb(r"^b:tcx:(\d+)$")
async def topup_cancel_ask(call, state):
    rid = int(call.data.split(":")[2])
    p = services.get_payment(rid)
    if not p or p["user_id"] != call.from_user.id or p["status"] not in ("pending", "details"):
        return await ui.alert(call, "Эту заявку уже нельзя отменить.")
    await ui.show(call, (f"{ui.head('warn', 'ОТМЕНА ЗАЯВКИ')}\nОтменить заявку на пополнение <b>#{rid}</b> на {money(p['amount'])}? "
                         "Если вы уже оплатили — не отменяйте, а нажмите «Я оплатил(а)»."),
                  [[ui.B("Да, отменить", f"b:tcxok:{rid}", icon="trash", style="danger")], [ui.back_btn(f"b:tp:{rid}", "Нет")]])


@cb(r"^b:tcxok:(\d+)$")
async def topup_cancel_do(call, state):
    from .admin import refresh_pay_cards
    rid = int(call.data.split(":")[2])
    p = services.cancel_topup(rid, call.from_user.id)
    services.log_event(call.from_user.id, "payment", f"Заявка на пополнение #{rid} отменена", "Отменена пользователем.")
    await refresh_pay_cards(rid, final=f"{E('minus')} Заявка #{rid} отменена пользователем.")
    await ui.show(call, f"{ui.head('ok', 'ЗАЯВКА ОТМЕНЕНА')}\nЗаявка <b>#{rid}</b> отменена. Новую можно создать в любой момент.",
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
