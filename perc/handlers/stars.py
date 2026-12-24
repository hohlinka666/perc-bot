"""Оплата звёздами Telegram (автоматическое зачисление) и приём подарков/NFT (с ручной проверкой админом) + настройки в админке."""
from __future__ import annotations

import logging

from .. import app, config, services, stars, ui, owner
from ..emoji import E
from ..routing import cb, msg, payment, pre_checkout
from ..util import dt, esc, money, user_label
from .admin import ADM_HOME, PER, cancel, notify_admins, sync_admin_cards

log = logging.getLogger("perc.stars")
PACKS = (50, 100, 250, 500)
PAYLOAD = "stars"


# ═════════════════════════ звёзды: пользователь ═════════════════════════

@cb(r"^b:stars$")
async def stars_home(call, state):
    if not stars.stars_enabled():
        return await ui.alert(call, "Оплата звёздами сейчас отключена.")
    await state.set_state("st:amt")
    rows = [[ui.B(f"{n} ⭐ → {money(stars.to_rub(n))}", f"st:buy:{n}", icon="star", style="success") for n in PACKS[i:i + 2]] for i in range(0, len(PACKS), 2)]
    rows.append([ui.back_btn("b:home", "Баланс"), ui.home_btn("Меню")])
    await ui.show(call, (
        f"{ui.head('star', 'ОПЛАТА ЗВЁЗДАМИ')}\n"
        f"{E('money')} Курс: <b>1 ⭐ = {stars.rate():g} ₽</b> · минимум {stars.min_stars()} ⭐\n\n"
        f"{E('info')} <b>Как это работает</b>\n1. Выберите пакет или отправьте своё количество звёзд сообщением.\n"
        "2. Бот пришлёт счёт — оплатите его звёздами Telegram.\n3. Сумма в рублях зачислится на баланс <b>автоматически</b>, сразу после оплаты."),
        rows)


@cb(r"^st:buy:(\d+)$")
async def stars_buy(call, state):
    await _invoice(call, stars.validate_stars(int(call.data.split(":")[2])))


@msg("st:amt")
async def stars_amount(message, state):
    try:
        n = stars.parse_stars(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('star', 'ОПЛАТА ЗВЁЗДАМИ')}\n{E('warn')} {esc(exc)}", [[ui.cancel_btn("b:home")]])
    await state.clear()
    await _invoice(message, n)


async def _invoice(event, n: int) -> None:
    uid = event.from_user.id
    rub = stars.to_rub(n)
    await app.bot.send_invoice(
        chat_id=uid, title=f"Пополнение баланса PERC · {n} ⭐",
        description=f"Зачисление {rub:g} ₽ на баланс в боте PERC.",
        payload=f"{PAYLOAD}:{n}:{rub}", currency="XTR", prices=[{"label": f"{n} ⭐", "amount": n}])
    await ui.show(event, (f"{ui.head('star', 'СЧЁТ ОТПРАВЛЕН')}\n{E('card')} Оплатите счёт на <b>{n} ⭐</b> в сообщении ниже — "
                          f"на баланс придёт <b>{money(rub)}</b>."),
                  [[ui.B("Баланс", "b:home", icon="card", style="primary"), ui.home_btn("Меню")]])


def _parse_payload(payload: str) -> tuple[int, float] | None:
    parts = (payload or "").split(":")
    if len(parts) != 3 or parts[0] != PAYLOAD:
        return None
    try:
        return int(parts[1]), float(parts[2])
    except ValueError:
        return None


@pre_checkout
async def on_pre_checkout(query) -> None:
    parsed = _parse_payload(query.invoice_payload)
    error = None
    if not parsed or query.currency != "XTR" or parsed[0] != query.total_amount:
        error = "Счёт недействителен. Создайте новый в разделе «Баланс»."
    elif not stars.stars_enabled():
        error = "Оплата звёздами сейчас отключена."
    elif owner.blocked(query.from_user.id):
        error = owner.PAUSED_TEXT
    elif services.is_banned(query.from_user.id):
        error = "Ваш аккаунт ограничен администрацией."
    await query.answer(ok=error is None, error_message=error)


@payment
async def on_payment(message, state) -> None:
    sp = message.successful_payment
    parsed = _parse_payload(sp.invoice_payload)
    if not parsed or sp.currency != "XTR":
        return
    n, rub = parsed
    uid = message.from_user.id
    try:
        balance = stars.credit_stars(uid, n, rub, sp.telegram_payment_charge_id)
    except Exception as exc:  # noqa: BLE001 — деньги получены, но не зачислены: админы должны узнать сразу
        log.exception("Не удалось зачислить оплату звёздами")
        await notify_admins("starsfail", uid, (f"{ui.head('warn', 'ОПЛАТА ЗВЁЗДАМИ НЕ ЗАЧИСЛЕНА')}\n{user_label(services.get_user(uid))}\n"
                                              f"{n} ⭐ → {money(rub)}\nID платежа: <code>{esc(sp.telegram_payment_charge_id)}</code>\n"
                                              f"Ошибка: <code>{esc(str(exc)[:150])}</code>\nЗачислите вручную: <code>/pay {uid} {rub:g} звёзды</code> "
                                              "или верните звёзды через refundStarPayment."), [])
        return await ui.show(message, f"{ui.head('warn', 'ОПЛАТА ПОЛУЧЕНА')}\nПлатёж получен, но зачисление задержалось — администратор уже уведомлён.",
                             [[ui.home_btn()]])
    if balance is None:
        return                       # повторная доставка того же платежа — второй раз не зачисляем
    services.log_event(uid, "payment", "Оплата звёздами", f"{n} ⭐ → {money(rub)}")
    await ui.show(message, (f"{ui.head('ok', 'ОПЛАТА ПОЛУЧЕНА')}\n{E('star')} Оплачено: <b>{n} ⭐</b>\n{E('plus')} Зачислено: <b>{money(rub)}</b>\n"
                            f"{E('money')} Баланс: <b>{money(balance)}</b>"),
                  [[ui.B("Баланс", "b:home", icon="card", style="primary"), ui.home_btn("Меню")]])


# ═════════════════════════ подарки / NFT: пользователь ═════════════════════════

def _gift_label(g) -> str:
    extra = f" · {money(g['amount'])}" if g["status"] == "credited" else ""
    return f"• #{g['id']} — {ui.status(g['status'])}{extra}"


@cb(r"^b:gifts$")
async def gifts_home(call, state):
    profile = stars.gift_profile()
    if not stars.gifts_enabled() or not profile:
        return await ui.alert(call, "Приём подарков пока не настроен. Попробуйте позже или используйте другой способ пополнения.")
    mine = stars.user_gifts(call.from_user.id, 3)
    hist = f"\n\n{E('history')} <b>Ваши заявки</b>\n" + "\n".join(_gift_label(g) for g in mine) if mine else ""
    pending = any(g["status"] == "pending" for g in mine)
    rows = [[ui.B(f"Открыть профиль {profile}", url=f"https://t.me/{profile.lstrip('@')}", icon="profile", style="primary")]]
    if not pending:
        rows.append([ui.B("Я отправил(а) подарок", "gf:new", icon="ok", style="success")])
    rows.append([ui.back_btn("b:home", "Баланс"), ui.home_btn("Меню")])
    await ui.show(call, (
        f"{ui.head('gift', 'ПОДАРКИ И NFT')}\nПополняйте баланс подарками Telegram, в том числе NFT-подарками.\n\n"
        f"{E('info')} <b>Как это работает</b>\n1. Отправьте подарок в профиль <b>{esc(profile)}</b> — со своего аккаунта, который используете в боте.\n"
        "2. Нажмите «Я отправил(а) подарок» и пришлите ссылку на подарок (для NFT — ссылка вида <code>t.me/nft/…</code>) или скриншот.\n"
        "3. Администратор проверит подарок и зачислит сумму на баланс — её определяет администратор по стоимости подарка.\n\n"
        f"{E('warn')} Подарок нельзя вернуть. Отправляйте только то, что готовы обменять на баланс.{hist}"), rows)


@cb(r"^gf:new$")
async def gift_new(call, state):
    if not stars.gifts_enabled() or not stars.gift_profile():
        return await ui.alert(call, "Приём подарков сейчас недоступен.")
    if any(g["status"] == "pending" for g in stars.user_gifts(call.from_user.id, 3)):
        return await ui.alert(call, "У вас уже есть подарок на проверке.")
    await state.set_state("gf:proof")
    await ui.show(call, (f"{ui.head('gift', 'ПОДТВЕРЖДЕНИЕ ПОДАРКА')}\n{E('note')} Отправьте <b>одним сообщением</b> ссылку на подарок/NFT "
                         f"или его название, либо <b>скриншот</b> (можно с подписью). Подарок должен быть отправлен в профиль {esc(stars.gift_profile())}."),
                  [[ui.cancel_btn("b:gifts")]])


@msg("gf:proof")
async def gift_proof(message, state):
    text = (message.text or getattr(message, "caption", None) or "").strip()
    photos = getattr(message, "photo", None)
    file_id = photos[-1].file_id if photos else None
    try:
        gid = stars.create_gift(message.from_user.id, text, file_id)
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('gift', 'ПОДТВЕРЖДЕНИЕ ПОДАРКА')}\n{E('warn')} {esc(exc)}", [[ui.cancel_btn("b:gifts")]])
    await state.clear()
    services.log_event(message.from_user.id, "payment", f"Подарок #{gid}", text[:120] or "скриншот")
    await _notify_gift(gid)
    await ui.show(message, (f"{ui.head('ok', 'ЗАЯВКА ОТПРАВЛЕНА')}\n{E('pin')} Подарок: <b>#{gid}</b> — {ui.status('pending')}\n\n"
                            f"{E('info')} Администратор проверит подарок и зачислит сумму на баланс. Мы пришлём уведомление."),
                  [[ui.B("Баланс", "b:home", icon="card", style="primary"), ui.home_btn("Меню")]])


# ═════════════════════════ подарки: админ ═════════════════════════

def gift_card(g) -> str:
    desc = esc(g["description"] or "—")
    gid = g["id"]
    body = (f"{ui.head('gift', f'ПОДАРОК #{gid}')}\n{E('profile')} {user_label(services.get_user(g['user_id']))}\n"
            f"{E('pin')} Статус: <b>{ui.status(g['status'])}</b> · {dt(g['created_at'])}\n"
            f"{E('note')} {desc[:500] if g['proof_file_id'] else desc}")
    if g["proof_file_id"]:
        body += "\n(скриншот во вложении)"
    if g["status"] == "credited":
        body += f"\n{E('plus')} Зачислено: <b>{money(g['amount'])}</b>"
    elif g["status"] == "declined":
        body += f"\n{E('no')} Причина: {esc(g['note'] or '—')}"
    return body


def gift_rows(g) -> list:
    rows = []
    if g["status"] == "pending":
        rows.append([ui.B("Зачислить сумму", f"a:gok:{g['id']}", icon="ok", style="success"), ui.B("Отклонить", f"a:gno:{g['id']}", icon="no", style="danger")])
    rows.append([ui.B("Профиль автора", f"a:user:{g['user_id']}", icon="profile"), ui.back_btn("a:gl:0", "К подаркам")])
    return rows


async def _notify_gift(gid: int) -> None:
    g = stars.get_gift(gid)
    for admin in config.ADMIN_IDS:
        sent = None
        try:
            sent = await ui.send(admin, gift_card(g), gift_rows(g), photo=g["proof_file_id"] or None)
        except Exception:  # noqa: BLE001
            sent = await ui.notify(admin, gift_card(g), gift_rows(g))
        if sent is not None:
            services.remember_admin_msg("gift", gid, sent.chat.id, sent.message_id)


@cb(r"^a:sg$", admin=True)
async def sg_home(call, state):
    total_stars, total_rub = stars.stars_total()
    profile = stars.gift_profile()
    pending = stars.count_gifts("pending")
    on = lambda v: "включена" if v else "выключена"  # noqa: E731
    await ui.show(call, (
        f"{ui.head('star', 'ЗВЁЗДЫ И ПОДАРКИ')}\n"
        f"{E('star')} Оплата звёздами: <b>{on(stars.stars_enabled())}</b> · курс <b>1 ⭐ = {stars.rate():g} ₽</b> · минимум <b>{stars.min_stars()} ⭐</b>\n"
        f"{E('money')} Получено звёзд: <b>{total_stars} ⭐</b> ({money(total_rub)} зачислено пользователям)\n\n"
        f"{E('gift')} Приём подарков: <b>{on(stars.gifts_enabled())}</b>\n"
        f"{E('profile')} Профиль для пересылки подарков/NFT: <b>{esc(profile) if profile else 'не задан'}</b>\n"
        f"{E('clock')} Подарков на проверке: <b>{pending}</b>"
        + ("" if profile else f"\n{E('warn')} Пока профиль не задан, пользователи не видят раздел подарков.")),
        [[ui.B("Звёзды: " + ("выкл" if stars.stars_enabled() else "вкл"), "a:sgt:stars", icon="refresh", style="primary"),
          ui.B("Подарки: " + ("выкл" if stars.gifts_enabled() else "вкл"), "a:sgt:gifts", icon="refresh", style="primary")],
         [ui.B("Курс звезды", "a:sgr", icon="money"), ui.B("Минимум звёзд", "a:sgm", icon="star")],
         [ui.B("Профиль для подарков", "a:sgp", icon="profile", style="success")],
         [ui.B(f"Подарки на проверке ({pending})", "a:gl:0", icon="gift", style="primary")],
         [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:sgt:(stars|gifts)$", admin=True)
async def sg_toggle(call, state):
    stars.toggle(call.data.split(":")[2])
    await sg_home(call, state)


async def _ask(call, state, st: str, title: str, hint: str) -> None:
    await state.set_state(st)
    await ui.show(call, f"{ui.head('star', title)}\n{E('note')} {hint}", [[cancel("a:sg")]])


@cb(r"^a:sgr$", admin=True)
async def sg_rate_start(call, state):
    await _ask(call, state, "adm:sg_rate", "КУРС ЗВЕЗДЫ", f"Сколько рублей зачислять за 1 ⭐? Сейчас: <b>{stars.rate():g}</b>. Например: <code>1.5</code>")


@msg("adm:sg_rate", admin=True)
async def sg_rate_set(message, state):
    v = stars.set_rate(message.text or "")
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'КУРС ОБНОВЛЁН')}\n1 ⭐ = <b>{v:g} ₽</b>. Действует для новых счетов.", [[ui.B("Звёзды и подарки", "a:sg", icon="star", style="primary")]])


@cb(r"^a:sgm$", admin=True)
async def sg_min_start(call, state):
    await _ask(call, state, "adm:sg_min", "МИНИМУМ ЗВЁЗД", f"Минимальная оплата в звёздах. Сейчас: <b>{stars.min_stars()}</b>.")


@msg("adm:sg_min", admin=True)
async def sg_min_set(message, state):
    v = stars.set_min_stars(message.text or "")
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'МИНИМУМ ОБНОВЛЁН')}\nМинимум: <b>{v} ⭐</b>.", [[ui.B("Звёзды и подарки", "a:sg", icon="star", style="primary")]])


@cb(r"^a:sgp$", admin=True)
async def sg_profile_start(call, state):
    cur = stars.gift_profile()
    await state.set_state("adm:sg_prof")
    rows = [[cancel("a:sg")]]
    if cur:
        rows.insert(0, [ui.B("Убрать профиль", "a:sgpx", icon="trash", style="danger")])
    await ui.show(call, (f"{ui.head('profile', 'ПРОФИЛЬ ДЛЯ ПОДАРКОВ')}\nСейчас: <b>{esc(cur) if cur else 'не задан'}</b>\n\n"
                         f"{E('note')} Отправьте <code>@username</code> или ссылку <code>https://t.me/username</code> аккаунта, "
                         "на который пользователи будут пересылать подарки и NFT. Он покажется им в разделе «Подарки / NFT»."), rows)


@msg("adm:sg_prof", admin=True)
async def sg_profile_set(message, state):
    name = stars.set_gift_profile(message.text or "")
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'ПРОФИЛЬ СОХРАНЁН')}\nПодарки и NFT принимаются на <b>{esc(name)}</b>.", [[ui.B("Звёзды и подарки", "a:sg", icon="star", style="primary")]])


@cb(r"^a:sgpx$", admin=True)
async def sg_profile_clear(call, state):
    stars.clear_gift_profile()
    await sg_home(call, state)


@cb(r"^a:gl:(\d+)$", admin=True)
async def gifts_list(call, state):
    page = int(call.data.split(":")[2])
    total = stars.count_gifts("pending")
    items = stars.list_gifts("pending", PER, page * PER)
    rows = [[ui.B(f"#{g['id']} · {services.get_user(g['user_id'])['full_name'][:24]}", f"a:gv:{g['id']}", icon="gift", style="primary")] for g in items]
    pg = ui.pager("a:gl", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("a:sg", "Звёзды и подарки")])
    await ui.show(call, f"{ui.head('gift', 'ПОДАРКИ НА ПРОВЕРКЕ', f'Всего: {total}')}\n" + ("" if total else "Новых подарков нет."), rows)


@cb(r"^a:gv:(\d+)$", admin=True)
async def gift_view(call, state):
    g = stars.get_gift(int(call.data.split(":")[2]))
    if not g:
        return await ui.alert(call, "Заявка не найдена.")
    await ui.show(call, gift_card(g), gift_rows(g))


@cb(r"^a:gok:(\d+)$", admin=True)
async def gift_ok_start(call, state):
    gid = int(call.data.split(":")[2])
    g = stars.get_gift(gid)
    if not g or g["status"] != "pending":
        return await ui.alert(call, "Заявка уже обработана.")
    await state.set_state("adm:gf_amt")
    await state.update_data(gid=gid)
    await ui.show(call, f"{gift_card(g)}\n\n{E('note')} Отправьте <b>сумму в ₽</b>, которую нужно зачислить на баланс пользователя.", [[cancel(f"a:gv:{gid}")]])


@msg("adm:gf_amt", admin=True)
async def gift_ok_amount(message, state):
    from ..util import parse_amount
    gid = (await state.get_data()).get("gid")
    amount = parse_amount(message.text or "")
    if amount is None:
        raise services.ServiceError("Отправьте сумму числом, например 500.")
    g = stars.resolve_gift(gid, message.from_user.id, True, amount)
    await state.clear()
    services.log_event(g["user_id"], "payment", f"Подарок #{gid} зачислен", money(g["amount"]))
    await ui.notify(g["user_id"], (f"{ui.head('ok', 'ПОДАРОК ЗАЧИСЛЕН')}\nЗаявка <b>#{gid}</b> проверена: на баланс зачислено <b>{money(g['amount'])}</b>. Спасибо!"),
                    [[ui.B("Баланс", "b:home", icon="card", style="primary")]])
    await sync_admin_cards("gift", gid, f"{E('ok')} Подарок #{gid}: зачислено {money(g['amount'])} (администратор{owner.signature(message.from_user)}).")
    await ui.show(message, f"{ui.head('ok', 'ЗАЧИСЛЕНО')}\nПодарок <b>#{gid}</b>: <b>{money(g['amount'])}</b> на балансе пользователя, он уведомлён.",
                  [[ui.B("К подаркам", "a:gl:0", icon="gift", style="primary")]])


@cb(r"^a:gno:(\d+)$", admin=True)
async def gift_no_start(call, state):
    gid = int(call.data.split(":")[2])
    g = stars.get_gift(gid)
    if not g or g["status"] != "pending":
        return await ui.alert(call, "Заявка уже обработана.")
    await state.set_state("adm:gf_no")
    await state.update_data(gid=gid)
    await ui.show(call, f"{gift_card(g)}\n\n{E('note')} Напишите <b>причину отказа</b> — её увидит пользователь.", [[cancel(f"a:gv:{gid}")]])


@msg("adm:gf_no", admin=True)
async def gift_no_reason(message, state):
    gid = (await state.get_data()).get("gid")
    reason = (message.text or "").strip()[:300]
    g = stars.resolve_gift(gid, message.from_user.id, False, note=reason)
    await state.clear()
    await ui.notify(g["user_id"], f"{ui.head('no', 'ПОДАРОК НЕ ПРИНЯТ')}\nЗаявка <b>#{gid}</b> отклонена.\n{E('note')} Причина: {esc(reason or '—')}",
                    [[ui.B("Поддержка", "s:home", icon="support", style="primary")]])
    await sync_admin_cards("gift", gid, f"{E('no')} Подарок #{gid} отклонён (администратор{owner.signature(message.from_user)}).")
    await ui.show(message, f"{ui.head('ok', 'ОТКЛОНЕНО')}\nЗаявка <b>#{gid}</b> отклонена, пользователь уведомлён.",
                  [[ui.B("К подаркам", "a:gl:0", icon="gift", style="primary")]])
