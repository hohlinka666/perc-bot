"""Админ-панель: пользователи, команды, заявки, турниры, баланс, поддержка, рассылка, статистика."""
from __future__ import annotations

import asyncio
import io

from .. import app, config, emoji, owner, roles, services, ui
from ..emoji import E
from ..routing import cb, cmd, msg
from ..util import clip, d, dt, esc, money, parse_amount, parse_signed_amount, uname, user_label

PER = config.PAGE_SIZE
ADM_HOME = "a:home"


def cancel(to: str = ADM_HOME):
    return ui.cancel_btn(to)


# ───────────────────────── уведомления админам и синхронизация карточек ─────────────────────────

async def notify_admins(kind: str, ref_id: int, text: str, rows) -> None:
    for admin in roles.recipients(roles.NOTICE_KINDS.get(kind)):
        sent = await ui.notify(admin, text, rows)
        if sent is not None:
            services.remember_admin_msg(kind, ref_id, sent.chat.id, sent.message_id)


async def sync_admin_cards(kind: str, ref_id: int, result_text: str, skip: tuple[int, int] | None = None) -> None:
    """Убирает кнопки у карточек, которые видят остальные админы, и пишет итог решения."""
    for m in services.admin_msgs(kind, ref_id):
        if skip and (m["chat_id"], m["message_id"]) == skip:
            continue
        try:
            await app.bot.edit_message_text(chat_id=m["chat_id"], message_id=m["message_id"],
                                            text=emoji.strip_custom(result_text), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            pass
    services.forget_admin_msgs(kind, ref_id)


def _me(event) -> tuple[int, int] | None:
    m = getattr(event, "message", None)
    return (m.chat.id, m.message_id) if m is not None else None


# ───────────────────────── карточки ─────────────────────────

def app_card(a) -> str:
    cap = services.get_user(a["user_id"])
    kind = "командная" if a["kind"] == "team" else "одиночная"
    extra = ""
    if a["status"] == "approved":
        extra = f"\n{E('link')} Чат: {esc(a['team_chat'])}"
    elif a["status"] == "declined":
        extra = f"\n{E('warn')} Причина: {esc(a['decline_reason'] or '—')}"
    elif a["status"] == "disqualified":
        extra = f"\n{E('no')} Дисквалифицирована: {esc(a['dq_reason'] or 'причина не указана')}"
    if a["result_applied"]:
        extra += f"\n{E('trophy')} Итог внесён: <b>{esc(a['result'])}</b>" + (f", приз {money(a['prize_each'])} каждому" if a["prize_each"] else "")
    return (f"{ui.head('note', 'ЗАЯВКА НА ТУРНИР #' + str(a['id']), kind)}\n"
            f"{E('trophy')} Турнир: <b>{esc(a['tour_title'])}</b> · {esc(a['tour_date'])}\n"
            f"{E('team')} Участник: <b>{esc(a['team_name'])}</b>\n"
            f"{E('crown')} Подал: {user_label(cap)}\n"
            f"{E('clock')} Подана: {dt(a['created_at'])}\n"
            f"{E('pin')} Статус: {ui.status(a['status'])}{extra}\n\n"
            f"{E('game')} <b>Состав:</b>\n{esc(a['roster'])}")


def team_card(t) -> str:
    owner = services.get_user(t["owner_id"])
    extra = ""
    if t["status"] == "approved":
        extra = f"\n{E('link')} Чат: {esc(t['chat_link'])}\n{E('team')} Игроков: {services.team_member_count(t['id'])}/{config.TEAM_MAX_MEMBERS}"
    elif t["status"] == "declined":
        extra = f"\n{E('warn')} Причина: {esc(t['decline_reason'] or '—')}"
    return (f"{ui.head('team', 'КОМАНДА #' + str(t['id']) + '')}\n"
            f"{E('team')} Название: <b>{esc(t['name'])}</b> [{esc(t['tag'] or '—')}]\n"
            f"{E('crown')} Капитан: {user_label(owner)}\n"
            f"{E('note')} {esc(t['description'])}\n"
            f"{E('clock')} Подана: {dt(t['created_at'])}\n{E('pin')} Статус: {ui.status(t['status'])}{extra}")


def pay_card(p) -> str:
    u = services.get_user(p["user_id"])
    kind = "ПОПОЛНЕНИЕ" if p["kind"] == "topup" else "ВЫВОД"
    lines = [f"{ui.head('card', str(kind) + ' · ЗАЯВКА #' + str(p['id']))}",
             f"{E('profile')} Пользователь: {user_label(u)}", f"{E('money')} Сумма: <b>{money(p['amount'])}</b>"]
    if p["kind"] == "withdraw":
        lines.append(f"{E('note')} Реквизиты для выплаты: <code>{esc(p['details'])}</code>")
    else:
        if p["requisites_text"]:
            by = "выдал бот из пула" if (p["requisites_by"] or "").startswith("auto") else "отправил администратор"
            lines.append(f"{E('card')} Реквизиты ({by}, {dt(p['requisites_at'])}):\n<code>{esc(p['requisites_text'])}</code>")
        elif p["status"] == "pending":
            mins = max(1, round(config.REQUISITES_WAIT / 60))
            lines.append(f"{E('clock')} Отправьте реквизиты в течение <b>{mins} мин.</b> — иначе бот сам выдаст случайные из пула.")
        if p["paid_at"]:
            lines.append(f"{E('ok')} Пользователь отметил оплату: {dt(p['paid_at'])}")
        if p["proof_text"]:
            lines.append(f"{E('note')} Комментарий: {esc(p['proof_text'])}")
        if p["proof_file"]:
            lines.append(f"{E('note')} Чек приложен — он отправлен отдельным сообщением")
    lines.append(f"{E('clock')} Подана: {dt(p['created_at'])}")
    lines.append(f"{E('pin')} Статус: {ui.status(p['status'])}" + (f"\n{E('info')} Комментарий: {esc(p['admin_note'])}" if p["admin_note"] else ""))
    return "\n".join(lines)


def _payment(pid: int, viewer: int):
    """Заявка в том виде, в каком её должен видеть этот админ."""
    return owner.payment_view(services.get_payment(pid), viewer)


def _closed_text(p, default: str = "Эта заявка уже обработана.") -> str:
    return "Пользователь отменил заявку." if p and p["status"] == "cancelled" else default


def _pay_rows(p, viewer: int | None = None) -> list:
    rows = []
    if owner.is_owner(viewer) and p["kind"] == "topup" and p["status"] in ("pending", "details") and not p["owner_hidden"]:
        rows.append([ui.B("Принять самому", f"own:take:{p['id']}", icon="crown", style="primary")])
    if p["kind"] == "topup":
        if p["status"] == "pending":
            rows.append([ui.B("Отправить реквизиты", f"a:rsend:{p['id']}", icon="card", style="success"),
                         ui.B("Отклонить", f"a:prn:{p['id']}", icon="no", style="danger")])
        elif p["status"] in ("details", "paid"):
            rows.append([ui.B("Подтвердить оплату", f"a:pry:{p['id']}", icon="ok", style="success"),
                         ui.B("Отклонить", f"a:prn:{p['id']}", icon="no", style="danger")])
    elif p["status"] == "pending":
        rows.append([ui.B("Подтвердить", f"a:pry:{p['id']}", icon="ok", style="success"), ui.B("Отклонить", f"a:prn:{p['id']}", icon="no", style="danger")])
    rows.append([ui.B("Написать пользователю", f"a:msg:{p['user_id']}", icon="mail")])
    return rows


def _app_rows(a):
    rows = []
    if a["status"] == "pending":
        rows.append([ui.B("Одобрить", f"a:aok:{a['id']}", icon="ok", style="success"), ui.B("Отклонить", f"a:ano:{a['id']}", icon="no", style="danger")])
    if a["status"] == "approved" and not a["result_applied"]:
        rows.append([ui.B("Победа", f"a:res:{a['id']}:win", icon="trophy", style="success"), ui.B("Призёр", f"a:res:{a['id']}:prize", icon="medal", style="primary")])
        rows.append([ui.B("Участие без места", f"a:res:{a['id']}:part", icon="game")])
    if a["status"] in ("pending", "approved") and not a["result_applied"]:
        rows.append([ui.B("Дисквалифицировать", f"a:adq:{a['id']}", icon="no", style="danger")])
    rows.append([ui.B("Профиль подавшего", f"a:user:{a['user_id']}", icon="profile"), ui.B("Написать", f"a:msg:{a['user_id']}", icon="mail")])
    return rows


async def notify_new_application(aid: int) -> None:
    a = services.get_application(aid)
    hint = ("При одобрении у команды уже есть чат — бот сразу отправит его капитану, ссылку вводить не нужно."
            if services.application_default_link(aid) else "При одобрении бот попросит ссылку на чат и отправит её игроку.")
    await notify_admins("app", aid, app_card(a) + f"\n\n{E('info')} {hint}", _app_rows(a))


async def notify_new_team(tid: int) -> None:
    t = services.get_team(tid)
    await notify_admins("team", tid, team_card(t) + f"\n\n{E('info')} При одобрении нужно будет вручную указать ссылку на чат команды.",
                        [[ui.B("Одобрить", f"a:tok:{tid}", icon="ok", style="success"), ui.B("Отклонить", f"a:tno:{tid}", icon="no", style="danger")],
                         [ui.B("Профиль капитана", f"a:user:{t['owner_id']}", icon="profile")]])


async def _send_pay_cards(p) -> None:
    """Свежие карточки заявки: всем админам, а принятой владельцем — только ему."""
    hidden = p["owner_hidden"]
    for admin in [config.OWNER_ID] if hidden else list(config.ADMIN_IDS):
        sent = await ui.notify(admin, pay_card(p), _pay_rows(p, admin))
        if sent is not None:
            services.remember_admin_msg("ownpay" if hidden else "pay", p["id"], sent.chat.id, sent.message_id)


async def notify_new_payment(pid: int) -> None:
    await _send_pay_cards(services.get_payment(pid))


async def refresh_pay_cards(pid: int, alert: bool = False, final: str | None = None) -> None:
    """Обновляет карточки платежа у всех админов. alert=True — дополнительно присылает свежую карточку (с уведомлением)."""
    p = services.get_payment(pid)
    kind = "ownpay" if p["owner_hidden"] else "pay"
    if final:
        return await sync_admin_cards(kind, pid, final)
    for m in services.admin_msgs(kind, pid):
        await ui.edit_card(m["chat_id"], m["message_id"], pay_card(p), _pay_rows(p, m["chat_id"]))
    if alert:
        await _send_pay_cards(p)


async def send_proof_to_admins(p) -> None:
    u = services.get_user(p["user_id"])
    caption = (f"{ui.head('note', 'ЧЕК · ЗАЯВКА #' + str(p['id']))}\n{user_label(u)}\n{E('money')} Сумма: <b>{money(p['amount'])}</b>"
               + (f"\n{E('note')} {esc(p['proof_text'])}" if p["proof_text"] else ""))
    for admin in [config.OWNER_ID] if p["owner_hidden"] else list(config.ADMIN_IDS):
        to = f"own:pay:{p['id']}" if p["owner_hidden"] else f"a:pr:{p['id']}"
        try:
            await ui.send(admin, caption, [[ui.B("Открыть заявку", to, icon="card", style="primary")]], photo=p["proof_file"] or None)
        except Exception:  # noqa: BLE001
            pass


async def notify_ticket(tid: int, text: str, is_new: bool) -> None:
    t = services.get_ticket(tid)
    await notify_admins("ticket", tid, (
        f"{ui.head('support', f'ОБРАЩЕНИЕ #{tid}', 'новое' if is_new else 'новое сообщение')}\n"
        f"{E('profile')} Автор: {user_label(services.get_user(t['user_id']))}\n\n{esc(text)}"),
        [[ui.B("Ответить", f"a:tkr:{tid}", icon="mail", style="success"), ui.B("Закрыть", f"a:tkc:{tid}", icon="ok")],
         [ui.B("Профиль автора", f"a:user:{t['user_id']}", icon="profile"), ui.B("Вся переписка", f"a:tk:{tid}", icon="chat")]])


# ───────────────────────── главное меню админа ─────────────────────────

def _badge(n: int) -> str:
    return f" ({n})" if n else ""


@cb(r"^a:home$", admin=True)
async def admin_home(call, state):
    await _admin_home(call)


@cmd("admin", admin=True)
async def admin_cmd(message, state):
    await state.clear()
    await _admin_home(message)


async def _admin_home(event) -> None:
    from .. import duels, lfg, reviews, roulette, stars, wagers
    c = services.admin_counters()
    inbox = c["apps"] + c["teams"] + c["pay"]
    d = duels.ensure_today()
    duel_line = (f"{E('sword')} 1v1 сегодня: <b>{duels.seats_taken(d['id'])}/{d['slots']}</b> · {duels.phase_label(d)}" if d
                 else f"{E('sword')} 1v1: ежедневные турниры отключены")
    failed = reviews.count_reviews("failed")
    gifts_wait = stars.count_gifts("pending")
    uid = event.from_user.id
    hidden = {data for section, datas in (("tourney", ("a:tours:0", "a:duels", "a:wg")), ("casino", ("a:cs",)))
              if not roles.allowed(section, uid) for data in datas}
    text = (
        f"{ui.head('admin', 'АДМИН-ПАНЕЛЬ')}\n"
        f"{E('bell')} Ожидают решения: заявки на турниры <b>{c['apps']}</b> · команды <b>{c['teams']}</b> · платежи <b>{c['pay']}</b>\n"
        f"{E('support')} Обращений без ответа: <b>{c['tickets']}</b>\n{duel_line}\n"
        f"{E('megaphone')} Объявлений о наборе: <b>{lfg.count_posts('published')}</b>" + (f" · отзывов не доставлено: <b>{failed}</b>" if failed else "") +
        "\n\nВыберите раздел:")
    menu = [[ui.B("Входящие" + _badge(inbox), "a:inbox", icon="bell", style="primary"), ui.B("Турниры", "a:tours:0", icon="trophy", style="primary")],
         [ui.B("Турнир 1v1", "a:duels", icon="sword", style="primary"), ui.B("Команды", "a:teams:approved:0", icon="team", style="primary")],
         [ui.B("Пользователи", "a:users:0", icon="profile", style="primary"), ui.B("Баланс", "a:bal", icon="card", style="primary")],
         [ui.B("Реквизиты", "a:req", icon="wallet", style="primary"), ui.B("Поддержка" + _badge(c["tickets"]), "a:tick:0", icon="support", style="primary")],
         [ui.B("Звёзды и подарки" + _badge(gifts_wait), "a:sg", icon="star", style="primary"),
          ui.B("Казино" + _badge(roulette.count("pending")), "a:cs", icon="diamond", style="primary")],
         [ui.B("Дуэли на деньги" + _badge(len(wagers.admin_list(50))), "a:wg", icon="sword", style="primary"),
          ui.B("Объявления", "a:lfg:0", icon="megaphone", style="primary")],
         [ui.B("Отзывы" + _badge(failed), "a:rev:0", icon="star", style="primary")],
         [ui.B("Статистика", "a:stats", icon="chart"), ui.B("Рассылка", "a:bc", icon="megaphone")],
         *([[ui.B("Восстановить базу", "a:rst", icon="upload")]] if owner.is_top(event.from_user.id) else []),
         *([[ui.B("Панель владельца", "own:home", icon="crown", style="success")]] if owner.is_owner(event.from_user.id) else []),
         [ui.home_btn("Профиль")]]
    await ui.show(event, text, [[b for b in line if b.data not in hidden] for line in menu])


@cb(r"^a:inbox$", admin=True)
async def inbox(call, state):
    c = services.admin_counters()
    await ui.show(call, (f"{ui.head('bell', 'ВХОДЯЩИЕ ЗАЯВКИ')}\n{E('trophy')} Заявки на турниры: <b>{c['apps']}</b>\n"
                         f"{E('team')} Заявки на создание команд: <b>{c['teams']}</b>\n{E('card')} Платежи (пополнения и выводы): <b>{c['pay']}</b>"),
                  [[ui.B("Заявки на турниры" + _badge(c["apps"]), "a:apps:0", icon="trophy", style="primary")],
                   [ui.B("Заявки на команды" + _badge(c["teams"]), "a:teams:pending:0", icon="team", style="primary")],
                   [ui.B("Платежи" + _badge(c["pay"]), "a:pay:0", icon="card", style="primary")],
                   [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:stats$", admin=True)
async def stats(call, state):
    s = services.admin_stats()
    await ui.show(call, (
        f"{ui.head('chart', 'СТАТИСТИКА')}\n"
        f"{E('profile')} Пользователей: <b>{s['users']}</b> (сегодня +{s['users_today']}, заблокировано {s['banned']})\n"
        f"{E('team')} Команд: <b>{s['teams_ok']}</b> (на проверке {s['teams_pending']}), игроков в командах: <b>{s['members']}</b>\n"
        f"{E('trophy')} Турниров: <b>{s['tours_total']}</b> (активных {s['tours_active']})\n"
        f"{E('note')} Заявки на турниры: одобрено <b>{s['apps_ok']}</b>, на рассмотрении <b>{s['apps_pending']}</b>\n"
        f"{E('link')} Рефералов засчитано: <b>{s['referrals']}</b>\n\n"
        f"{E('card')} Сумма балансов: <b>{money(s['balance_total'])}</b>\n"
        f"{E('money')} Выдано призовых: <b>{money(s['prizes_total'])}</b>\n"
        f"{E('download')} Пополнено: <b>{money(s['topups'])}</b> · {E('upload')} выведено: <b>{money(s['withdrawn'])}</b>\n"
        f"{E('support')} Открытых обращений: <b>{s['tickets_open']}</b> · платежей в очереди: <b>{s['pay_pending']}</b>"),
        [[ui.B("Обновить", "a:stats", icon="refresh")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


# ───────────────────────── заявки на турниры ─────────────────────────

@cb(r"^a:apps:(\d+)$", admin=True)
async def apps_list(call, state):
    page = int(call.data.split(":")[2])
    total = services.count_apps_admin("pending")
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = services.list_apps_admin("pending", PER, page * PER)
    if not items:
        return await ui.show(call, f"{ui.head('trophy', 'ЗАЯВКИ НА ТУРНИРЫ')}\n{E('ok')} Необработанных заявок нет.",
                             [[ui.back_btn("a:inbox", "Входящие")]])
    rows = [[ui.B(f"#{a['id']} · {a['team_name']} · {a['tour_title']}"[:56], f"a:app:{a['id']}", icon="note", style="primary")] for a in items]
    pg = ui.pager("a:apps", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("a:inbox", "Входящие")])
    await ui.show(call, f"{ui.head('trophy', 'ЗАЯВКИ НА ТУРНИРЫ', f'Ожидают решения: {total}')}\nВыберите заявку:", rows)


@cb(r"^a:app:(\d+)$", admin=True)
async def app_view(call, state):
    a = services.get_application(int(call.data.split(":")[2]))
    if not a:
        return await ui.alert(call, "Заявка не найдена.")
    rows = _app_rows(a) + [[ui.back_btn(f"a:tapps:{a['tournament_id']}:0", "К заявкам турнира"), ui.back_btn("a:apps:0", "В очередь")]]
    await ui.show(call, clip(app_card(a), 3900), rows)


async def _link_prompt(event, state, st: str, data: dict, title: str, card: str, hint: str, back: str):
    await state.set_state(st)
    await state.update_data(**data)
    await ui.show(event, f"{card}\n\n{ui.head('link', title)}\n{hint}", [[cancel(back)]])


async def _approve_apply(event, aid: int, link_text: str | None) -> None:
    """Одобряет заявку: у команды с готовым чатом ссылка подставляется автоматически, иначе берётся введённая вручную."""
    a = services.resolve_application(aid, True, event.from_user.id, link=link_text)
    link = a["team_chat"]
    services.log_event(a["user_id"], "application", f"Заявка #{aid} одобрена", f"Турнир «{a['tour_title']}». Чат: {link}")
    await ui.notify(a["user_id"], (
        f"{ui.head('ok', 'ЗАЯВКА ОДОБРЕНА')}\n"
        f"{E('trophy')} Турнир: <b>{esc(a['tour_title'])}</b> · {esc(a['tour_date'])}\n{E('team')} Участник: <b>{esc(a['team_name'])}</b>\n"
        f"{E('pin')} Заявка: <b>#{aid}</b> — {ui.status('approved')}\n{E('link')} Чат команды: {esc(link)}\n\n"
        f"{E('info')} <b>Что делать дальше:</b>\n1. Вступите в чат по кнопке ниже — там организаторы сообщат детали.\n"
        "2. Соберите состав и будьте онлайн к началу турнира.\n3. Следите за уведомлениями бота: матчи и итоги придут сюда."),
        [[ui.B("Открыть чат команды", url=link, icon="chat", style="success")],
         [ui.B("Моя заявка", f"t:app:{aid}", icon="note", style="primary"), ui.home_btn("Меню")]])
    await sync_admin_cards("app", aid, f"{E('ok')} Заявка #{aid} одобрена администратором{owner.signature(event.from_user)}.", skip=_me(event))
    await ui.show(event, f"{ui.head('ok', 'ЗАЯВКА ОДОБРЕНА')}\nЗаявка <b>#{aid}</b> одобрена, ссылка отправлена игроку.\n{E('link')} {esc(link)}",
                  [[ui.B("К очереди заявок", "a:apps:0", icon="note", style="primary")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:aok:(\d+)$", admin=True)
async def app_approve_start(call, state):
    aid = int(call.data.split(":")[2])
    a = services.get_application(aid)
    if not a or a["status"] != "pending":
        return await ui.alert(call, "Эта заявка уже обработана другим администратором.")
    if services.application_default_link(aid):
        return await _approve_apply(call, aid, None)      # у команды уже есть чат — ссылку не спрашиваем
    await _link_prompt(call, state, "adm:app_link", {"aid": aid}, "ССЫЛКА НА ЧАТ — ОБЯЗАТЕЛЬНО",
                       app_card(a),
                       f"{E('note')} Для одобрения отправьте <b>ссылку на чат</b> (например, <code>https://t.me/+AbCd…</code>). "
                       "Без ссылки заявку одобрить нельзя. Бот сразу отправит её игроку.", f"a:app:{aid}")


@msg("adm:app_link", admin=True)
async def app_approve_link(message, state):
    aid = (await state.get_data()).get("aid")
    a = services.get_application(aid) if aid else None
    if not a:
        await state.clear()
        raise services.ServiceError("Сценарий устарел. Откройте заявку заново.")
    try:
        await _approve_apply(message, aid, message.text or "")
    except services.ServiceError as exc:
        if "уже обработана" in str(exc) or "Лимит" in str(exc):
            await state.clear()
            raise
        return await ui.show(message, f"{app_card(a)}\n\n{ui.head('link', 'ССЫЛКА НА ЧАТ — ОБЯЗАТЕЛЬНО')}\n{E('warn')} {esc(exc)}",
                             [[cancel(f'a:app:{aid}')]])
    await state.clear()


@cb(r"^a:adq:(\d+)$", admin=True)
async def app_dq_start(call, state):
    aid = int(call.data.split(":")[2])
    a = services.get_application(aid)
    if not a or a["status"] not in ("pending", "approved") or a["result_applied"]:
        return await ui.alert(call, "Дисквалифицировать можно только активную заявку без внесённого итога.")
    await _link_prompt(call, state, "adm:app_dq", {"aid": aid}, "ДИСКВАЛИФИКАЦИЯ", app_card(a),
                       f"{E('warn')} Заявка и <b>все игроки состава</b> будут дисквалифицированы, они получат уведомление. "
                       "Напишите причину (или «-» без причины).", f"a:app:{aid}")


@msg("adm:app_dq", admin=True)
async def app_dq_apply(message, state):
    aid = (await state.get_data()).get("aid")
    reason = (message.text or "").strip()
    reason = "" if reason == "-" else reason[:300]
    a = services.disqualify_application(aid, message.from_user.id, reason)
    await state.clear()
    players = services.application_participants(aid) or [a["user_id"]]
    for uid in dict.fromkeys(players):
        services.log_event(uid, "application", f"Дисквалификация · «{a['tour_title']}»", reason or "Причина не указана.")
        await ui.notify(uid, (
            f"{ui.head('no', 'ДИСКВАЛИФИКАЦИЯ')}\n{E('trophy')} Турнир: <b>{esc(a['tour_title'])}</b>\n{E('team')} Участник: <b>{esc(a['team_name'])}</b>\n"
            f"{E('warn')} Причина: {esc(reason or 'не указана')}\n\n{E('info')} Если вы считаете, что это ошибка, — напишите в поддержку."),
            [[ui.B("Поддержка", "s:home", icon="support", style="primary"), ui.home_btn("Меню")]])
    await sync_admin_cards("app", aid, f"{E('no')} Заявка #{aid} дисквалифицирована администратором{owner.signature(message.from_user)}.")
    await ui.show(message, f"{ui.head('no', 'ДИСКВАЛИФИЦИРОВАНО')}\nЗаявка <b>#{aid}</b> дисквалифицирована, уведомлено игроков: {len(set(players))}.",
                  [[ui.B("К заявке", f"a:app:{aid}", icon="note", style="primary")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:ano:(\d+)$", admin=True)
async def app_decline_start(call, state):
    aid = int(call.data.split(":")[2])
    a = services.get_application(aid)
    if not a or a["status"] != "pending":
        return await ui.alert(call, "Эта заявка уже обработана другим администратором.")
    await _link_prompt(call, state, "adm:app_reason", {"aid": aid}, "ПРИЧИНА ОТКЛОНЕНИЯ", app_card(a),
                       f"{E('note')} Напишите причину — игрок увидит её в уведомлении. Отправьте «-», чтобы отклонить без причины.", f"a:app:{aid}")


@msg("adm:app_reason", admin=True)
async def app_decline_reason(message, state):
    aid = (await state.get_data()).get("aid")
    reason = (message.text or "").strip()
    reason = "" if reason == "-" else reason[:300]
    a = services.resolve_application(aid, False, message.from_user.id, reason=reason)
    await state.clear()
    services.log_event(a["user_id"], "application", f"Заявка #{aid} отклонена", reason or "Без указания причины.")
    await ui.notify(a["user_id"], (
        f"{ui.head('no', 'ЗАЯВКА ОТКЛОНЕНА')}\n{E('trophy')} Турнир: <b>{esc(a['tour_title'])}</b>\n{E('team')} Участник: <b>{esc(a['team_name'])}</b>\n"
        f"{E('pin')} Заявка: <b>#{aid}</b>\n{E('warn')} Причина: {esc(reason or 'не указана')}\n\n"
        f"{E('info')} Вы можете исправить данные и подать новую заявку, пока регистрация открыта, либо написать в поддержку."),
        [[ui.B("К турнирам", "t:list:0", icon="trophy", style="primary"), ui.B("Поддержка", "s:home", icon="support")]])
    await sync_admin_cards("app", aid, f"{E('no')} Заявка #{aid} отклонена администратором{owner.signature(message.from_user)}.")
    await ui.show(message, f"{ui.head('no', 'ЗАЯВКА ОТКЛОНЕНА')}\nЗаявка <b>#{aid}</b> отклонена, игрок уведомлён.",
                  [[ui.B("К очереди заявок", "a:apps:0", icon="note", style="primary")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


# ───────────────────────── результаты турнира ─────────────────────────

@cb(r"^a:res:(\d+):(win|prize|part)$", admin=True)
async def result_start(call, state):
    _, _, aid_s, kind = call.data.split(":")
    aid = int(aid_s)
    a = services.get_application(aid)
    if not a or a["status"] != "approved" or a["result_applied"]:
        return await ui.alert(call, "Результат можно внести только для одобренной заявки, по которой его ещё нет.")
    label = {"win": "победа", "prize": "призовое место", "part": "участие без места"}[kind]
    await state.set_state("adm:res_prize")
    await state.update_data(aid=aid, kind=kind)
    await ui.show(call, (f"{app_card(a)}\n\n{ui.head('money', 'ИТОГ ТУРНИРА')}\nРезультат: <b>{label}</b>.\n\n"
                         f"{E('note')} Отправьте <b>приз каждому игроку</b> в рублях (например <code>500</code>) или <code>0</code>, если призовых нет. "
                         "Сумма будет начислена на баланс каждого участника, а статистика и ранги обновятся."),
                  [[cancel(f"a:app:{aid}")]])


@msg("adm:res_prize", admin=True)
async def result_apply(message, state):
    data = await state.get_data()
    txt = (message.text or "").strip()
    prize = 0.0 if txt in ("0", "-") else parse_amount(txt)
    if prize is None:
        return await ui.show(message, f"{ui.head('money', 'ИТОГ ТУРНИРА')}\n{E('warn')} Нужно число: сумма приза или 0. Отправьте ещё раз.",
                             [[cancel(f"a:app:{data.get('aid')}")]])
    kind = {"win": "win", "prize": "prize", "part": "participated"}[data["kind"]]
    res = services.apply_result(data["aid"], kind, None, prize, message.from_user.id)
    await state.clear()
    for uid in res["players"]:
        await ui.notify(uid, (f"{ui.head('trophy', 'ИТОГИ ТУРНИРА')}\nТурнир: <b>{esc(res['title'])}</b>\nРезультат: <b>{esc(res['label'])}</b>\n"
                              + (f"{E('money')} Начислено на баланс: <b>{money(res['prize_each'])}</b>\n" if res["prize_each"] else "")
                              + f"\n{E('info')} Статистика, ранг и рейтинг обновлены."),
                        [[ui.B("Мой профиль", "home", icon="profile", style="primary"), ui.B("Баланс", "b:home", icon="card")]])
    await ui.show(message, f"{ui.head('ok', 'РЕЗУЛЬТАТ ВНЕСЁН')}\nЗаявка <b>#{data['aid']}</b>: {esc(res['label'])}. Обновлено игроков: <b>{len(res['players'])}</b>"
                           + (f", выплачено по {money(res['prize_each'])}" if res["prize_each"] else "") + ".",
                  [[ui.B("К заявке", f"a:app:{data['aid']}", icon="note")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


# ───────────────────────── заявки на команды / каталог ─────────────────────────

_TEAM_FILTERS = [("pending", "Заявки"), ("approved", "Активные"), ("declined", "Отклонённые"), ("disbanded", "Распущенные")]


@cb(r"^a:teams:(pending|approved|declined|disbanded):(\d+)$", admin=True)
async def teams_list(call, state):
    _, _, flt, p = call.data.split(":")
    total = services.count_teams_admin(flt)
    page = max(0, min(int(p), max(0, (total - 1) // PER)))
    items = services.list_teams_admin(flt, PER, page * PER)
    rows = [[ui.B(label + ("*" if k == flt else ""), f"a:teams:{k}:0", style="primary" if k == flt else None) for k, label in _TEAM_FILTERS[:2]],
            [ui.B(label + ("*" if k == flt else ""), f"a:teams:{k}:0", style="primary" if k == flt else None) for k, label in _TEAM_FILTERS[2:]]]
    for t in items:
        rows.append([ui.B(f"#{t['id']} · {t['name']}" + (f" [{t['tag']}]" if t["tag"] else ""), f"a:team:{t['id']}", icon="team")])
    pg = ui.pager(f"a:teams:{flt}", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    label = dict(_TEAM_FILTERS)[flt]
    body = "Выберите команду:" if items else f"{E('info')} В разделе «{label}» пока пусто."
    await ui.show(call, f"{ui.head('team', 'КОМАНДЫ', f'{label}: {total}')}\n{body}", rows)


@cb(r"^a:team:(\d+)$", admin=True)
async def team_view(call, state):
    t = services.get_team(int(call.data.split(":")[2]))
    if not t:
        return await ui.alert(call, "Команда не найдена.")
    rows = []
    if t["status"] == "pending":
        rows.append([ui.B("Одобрить", f"a:tok:{t['id']}", icon="ok", style="success"), ui.B("Отклонить", f"a:tno:{t['id']}", icon="no", style="danger")])
    if t["status"] == "approved":
        rows.append([ui.B("Изменить ссылку на чат", f"a:tlink:{t['id']}", icon="link", style="primary"), ui.B("Состав", f"tm:roster:{t['id']}", icon="team")])
        rows.append([ui.B("Распустить команду", f"a:tdis:{t['id']}", icon="trash", style="danger")])
    rows.append([ui.B("Профиль капитана", f"a:user:{t['owner_id']}", icon="profile"), ui.B("Написать", f"a:msg:{t['owner_id']}", icon="mail")])
    rows.append([ui.back_btn(f"a:teams:{t['status'] if t['status'] in dict(_TEAM_FILTERS) else 'approved'}:0", "К списку")])
    text = team_card(t)
    if t["status"] == "approved":
        text += "\n\n" + "\n".join(f"{i}. " + _plain_member(m) for i, m in enumerate(services.team_members(t["id"]), 1))
    await ui.show(call, clip(text, 3900), rows)


def _plain_member(m) -> str:
    return f"{'👑 ' if m['role'] == 'captain' else ''}<b>{esc(m['game_nick'] or m['full_name'])}</b> {uname(m['username'])} · ID <code>{m['user_id']}</code>"


@cb(r"^a:tok:(\d+)$", admin=True)
async def team_approve_start(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_team(tid)
    if not t or t["status"] != "pending":
        return await ui.alert(call, "Эта заявка уже обработана другим администратором.")
    await _link_prompt(call, state, "adm:team_link", {"tid": tid}, "ССЫЛКА НА ЧАТ — ОБЯЗАТЕЛЬНО", team_card(t),
                       f"{E('note')} Для одобрения отправьте <b>ссылку на чат команды</b> (например, <code>https://t.me/+AbCd…</code>). "
                       "Ссылка сохранится и сразу уйдёт капитану. Без неё одобрить команду нельзя.", f"a:team:{tid}")


@msg("adm:team_link", admin=True)
async def team_approve_link(message, state):
    tid = (await state.get_data()).get("tid")
    t = services.get_team(tid) if tid else None
    if not t:
        await state.clear()
        raise services.ServiceError("Сценарий устарел. Откройте заявку заново.")
    try:
        t = services.resolve_team(tid, True, message.from_user.id, link=message.text or "")
    except services.ServiceError as exc:
        if "уже обработана" in str(exc) or "уже вступил" in str(exc):
            await state.clear()
            raise
        return await ui.show(message, f"{team_card(t)}\n\n{ui.head('link', 'ССЫЛКА НА ЧАТ — ОБЯЗАТЕЛЬНО')}\n{E('warn')} {esc(exc)}", [[cancel(f'a:team:{tid}')]])
    await state.clear()
    from .teams import invite_link
    services.log_event(t["owner_id"], "team", f"Команда «{t['name']}» одобрена", f"Чат: {t['chat_link']}")
    await ui.notify(t["owner_id"], (
        f"{ui.head('ok', 'КОМАНДА ОДОБРЕНА')}\n{E('team')} Команда: <b>{esc(t['name'])}</b> [{esc(t['tag'])}]\n{E('pin')} Заявка: <b>#{tid}</b> — {ui.status('approved')}\n\n"
        f"{E('link')} <b>Чат команды:</b> {esc(t['chat_link'])}\n{E('link')} <b>Пригласительная ссылка для игроков:</b>\n<code>{invite_link(tid)}</code>\n\n"
        f"{E('info')} <b>Что дальше:</b>\n1. Вступите в чат и добавьте туда игроков.\n"
        "2. Отправляйте игрокам пригласительную ссылку — они подадут заявку, а вы примете или отклоните её.\n"
        "3. Когда состав готов, подайте заявку на турнир в разделе «Турниры»."),
        [[ui.B("Чат команды", url=t["chat_link"], icon="chat", style="success")],
         [ui.B("Моя команда", "tm:mine", icon="team", style="primary"), ui.home_btn("Меню")]])
    await sync_admin_cards("team", tid, f"{E('ok')} Команда #{tid} одобрена администратором{owner.signature(message.from_user)}.")
    await ui.show(message, f"{ui.head('ok', 'КОМАНДА ОДОБРЕНА')}\n<b>{esc(t['name'])}</b> добавлена в каталог. Ссылка на чат сохранена и отправлена капитану.\n{E('link')} {esc(t['chat_link'])}",
                  [[ui.B("К заявкам на команды", "a:teams:pending:0", icon="team", style="primary")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:tno:(\d+)$", admin=True)
async def team_decline_start(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_team(tid)
    if not t or t["status"] != "pending":
        return await ui.alert(call, "Эта заявка уже обработана другим администратором.")
    await _link_prompt(call, state, "adm:team_reason", {"tid": tid}, "ПРИЧИНА ОТКЛОНЕНИЯ", team_card(t),
                       f"{E('note')} Напишите причину — капитан увидит её. Отправьте «-», чтобы отклонить без причины.", f"a:team:{tid}")


@msg("adm:team_reason", admin=True)
async def team_decline_reason(message, state):
    tid = (await state.get_data()).get("tid")
    reason = (message.text or "").strip()
    reason = "" if reason == "-" else reason[:300]
    t = services.resolve_team(tid, False, message.from_user.id, reason=reason)
    await state.clear()
    services.log_event(t["owner_id"], "team", f"Команда «{t['name']}» отклонена", reason or "Без указания причины.")
    await ui.notify(t["owner_id"], (
        f"{ui.head('no', 'КОМАНДА ОТКЛОНЕНА')}\n{E('team')} Команда: <b>{esc(t['name'])}</b>\n{E('warn')} Причина: {esc(reason or 'не указана')}\n\n"
        f"{E('info')} Вы можете подать новую заявку с исправлениями или написать в поддержку."),
        [[ui.B("Создать команду", "tm:create", icon="plus", style="primary"), ui.B("Поддержка", "s:home", icon="support")]])
    await sync_admin_cards("team", tid, f"{E('no')} Команда #{tid} отклонена администратором{owner.signature(message.from_user)}.")
    await ui.show(message, f"{ui.head('no', 'КОМАНДА ОТКЛОНЕНА')}\nЗаявка <b>#{tid}</b> отклонена, капитан уведомлён.",
                  [[ui.B("К заявкам на команды", "a:teams:pending:0", icon="team", style="primary")], [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:tlink:(\d+)$", admin=True)
async def team_newlink_start(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_team(tid)
    if not t or t["status"] != "approved":
        return await ui.alert(call, "Команда недоступна.")
    await _link_prompt(call, state, "adm:team_newlink", {"tid": tid}, "НОВАЯ ССЫЛКА НА ЧАТ", team_card(t),
                       f"{E('note')} Отправьте новую ссылку на чат команды. Капитан получит уведомление.", f"a:team:{tid}")


@msg("adm:team_newlink", admin=True)
async def team_newlink_apply(message, state):
    tid = (await state.get_data()).get("tid")
    t = services.get_team(tid)
    try:
        link = services.set_team_chat_link(tid, message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{team_card(t)}\n\n{E('warn')} {esc(exc)}", [[cancel(f'a:team:{tid}')]])
    await state.clear()
    await ui.notify(t["owner_id"], f"{ui.head('link', 'ССЫЛКА НА ЧАТ ОБНОВЛЕНА')}\nНовый чат команды <b>{esc(t['name'])}</b>: {esc(link)}",
                    [[ui.B("Чат команды", url=link, icon="chat", style="success")]])
    await ui.show(message, f"{ui.head('ok', 'ССЫЛКА СОХРАНЕНА')}\n{esc(link)}\nКапитан уведомлён.", [[ui.B("К команде", f"a:team:{tid}", icon="team")]])


@cb(r"^a:tdis:(\d+)$", admin=True)
async def team_disband_ask(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_team(tid)
    if not t or t["status"] != "approved":
        return await ui.alert(call, "Команда недоступна.")
    await ui.show(call, f"{ui.head('warn', 'РОСПУСК КОМАНДЫ')}\nРаспустить <b>{esc(t['name'])}</b>? Все игроки будут исключены и уведомлены. Действие необратимо.",
                  [[ui.B("Да, распустить", f"a:tdisok:{tid}", icon="trash", style="danger")], [ui.back_btn(f"a:team:{tid}", "Отмена")]])


@cb(r"^a:tdisok:(\d+)$", admin=True)
async def team_disband_do(call, state):
    tid = int(call.data.split(":")[2])
    t, ids = services.disband_team(tid, call.from_user.id, is_admin=True)
    for uid in ids:
        services.log_event(uid, "team", f"Команда «{t['name']}» распущена администрацией", "")
        await ui.notify(uid, f"{ui.head('trash', 'КОМАНДА РАСПУЩЕНА')}\nАдминистрация распустила команду <b>{esc(t['name'])}</b>. "
                             "По вопросам напишите в поддержку.", [[ui.B("Поддержка", "s:home", icon="support")]])
    await ui.show(call, f"{ui.head('ok', 'КОМАНДА РАСПУЩЕНА')}\n<b>{esc(t['name'])}</b> закрыта, игроков уведомлено: {len(ids)}.",
                  [[ui.B("К командам", "a:teams:approved:0", icon="team")]])


# ───────────────────────── платежи ─────────────────────────

@cb(r"^a:pay:(\d+)$", admin=True)
async def pay_list(call, state):
    page = int(call.data.split(":")[2])
    total = services.count_payments_open()
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = services.list_payments_open(PER, page * PER)
    if not items:
        return await ui.show(call, f"{ui.head('card', 'ПЛАТЕЖИ')}\n{E('ok')} Необработанных заявок на пополнение и вывод нет.", [[ui.back_btn("a:inbox", "Входящие")]])
    def _lbl(p):
        what = ("реквизиты" if p["status"] == "pending" else "оплачено") if p["kind"] == "topup" else "вывод"
        return f"#{p['id']} · {what} · {p['amount']:g} ₽ · {p['full_name']}"[:56]
    rows = [[ui.B(_lbl(p), f"a:pr:{p['id']}", icon="card", style="primary")] for p in items]
    pg = ui.pager("a:pay", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("a:inbox", "Входящие")])
    await ui.show(call, f"{ui.head('card', 'ПЛАТЕЖИ', f'Ожидают решения: {total}')}\nВыберите заявку:", rows)


@cb(r"^a:pr:(\d+)$", admin=True)
async def pay_view(call, state):
    p = _payment(int(call.data.split(":")[2]), call.from_user.id)
    if not p:
        return await ui.alert(call, "Заявка не найдена.")
    rows = _pay_rows(p, call.from_user.id)
    rows.append([ui.back_btn("a:pay:0", "К списку")])
    await ui.show(call, pay_card(p), rows)


@cb(r"^a:pry:(\d+)$", admin=True)
async def pay_approve_ask(call, state):
    p = _payment(int(call.data.split(":")[2]), call.from_user.id)
    if not p or p["status"] not in (services.TOPUP_OPEN if p["kind"] == "topup" else ("pending",)):
        return await ui.alert(call, _closed_text(p))
    action = "зачислит" if p["kind"] == "topup" else "отметит выплаченной"
    await ui.show(call, f"{pay_card(p)}\n\n{E('warn')} Подтвердить? Бот {action} <b>{money(p['amount'])}</b>."
                        + (" Деньги по реквизитам вы переводите самостоятельно." if p["kind"] == "withdraw" else ""),
                  [[ui.B("Да, подтвердить", f"a:pryok:{p['id']}", icon="ok", style="success")], [ui.back_btn(f"a:pr:{p['id']}", "Отмена")]])


@cb(r"^a:pryok:(\d+)$", admin=True)
async def pay_approve_do(call, state):
    pid = int(call.data.split(":")[2])
    p = services.resolve_payment(pid, call.from_user.id, True)
    kind = "Пополнение" if p["kind"] == "topup" else "Вывод"
    services.log_event(p["user_id"], "payment", f"{kind} #{pid} подтверждено", f"Сумма {money(p['amount'])}.")
    u = services.get_user(p["user_id"])
    await ui.notify(p["user_id"], (f"{ui.head('ok', f'{kind.upper()} ПОДТВЕРЖДЕНО')}\n{E('pin')} Заявка: <b>#{pid}</b>\n{E('money')} Сумма: <b>{money(p['amount'])}</b>\n"
                                   + (f"{E('card')} Баланс: <b>{money(u['balance'])}</b>" if p["kind"] == "topup" else f"{E('info')} Выплата отправлена по указанным реквизитам. Спасибо!")),
                    [[ui.B("Баланс", "b:home", icon="card", style="primary")]])
    await sync_admin_cards("pay", pid, f"{E('ok')} Заявка #{pid} подтверждена администратором{owner.signature(call.from_user)}.", skip=_me(call))
    await ui.show(call, f"{ui.head('ok', 'ПОДТВЕРЖДЕНО')}\n{pay_card(p)}", [[ui.B("К платежам", "a:pay:0", icon="card", style="primary")]])


@cb(r"^a:prn:(\d+)$", admin=True)
async def pay_decline_start(call, state):
    pid = int(call.data.split(":")[2])
    p = _payment(pid, call.from_user.id)
    if not p or p["status"] not in (services.TOPUP_OPEN if p["kind"] == "topup" else ("pending",)):
        return await ui.alert(call, _closed_text(p))
    await _link_prompt(call, state, "adm:pay_reason", {"pid": pid}, "ПРИЧИНА ОТКЛОНЕНИЯ", pay_card(p),
                       f"{E('note')} Напишите причину для пользователя (или «-»)." + (" Зарезервированная сумма вернётся на баланс." if p["kind"] == "withdraw" else ""),
                       f"a:pr:{pid}")


@msg("adm:pay_reason", admin=True)
async def pay_decline_reason(message, state):
    pid = (await state.get_data()).get("pid")
    reason = (message.text or "").strip()
    reason = "" if reason == "-" else reason[:300]
    p = services.resolve_payment(pid, message.from_user.id, False, reason)
    await state.clear()
    kind = "Пополнение" if p["kind"] == "topup" else "Вывод"
    services.log_event(p["user_id"], "payment", f"{kind} #{pid} отклонено", reason or "Без причины.")
    await ui.notify(p["user_id"], (f"{ui.head('no', f'{kind.upper()} ОТКЛОНЕНО')}\n{E('pin')} Заявка: <b>#{pid}</b> на {money(p['amount'])}\n{E('warn')} Причина: {esc(reason or 'не указана')}\n"
                                   + (f"{E('ok')} Зарезервированная сумма вернулась на баланс.\n" if p["kind"] == "withdraw" else "")
                                   + f"\n{E('info')} Если это ошибка — напишите в поддержку."),
                    [[ui.B("Баланс", "b:home", icon="card", style="primary"), ui.B("Поддержка", "s:home", icon="support")]])
    await sync_admin_cards("pay", pid, f"{E('no')} Заявка #{pid} отклонена администратором{owner.signature(message.from_user)}.")
    await ui.show(message, f"{ui.head('no', 'ОТКЛОНЕНО')}\nЗаявка <b>#{pid}</b> отклонена, пользователь уведомлён.", [[ui.B("К платежам", "a:pay:0", icon="card", style="primary")]])


# ───────────────────────── турниры ─────────────────────────

@cb(r"^a:tours:(\d+)$", admin=True)
async def tours_list(call, state):
    page = int(call.data.split(":")[2])
    total = services.count_tournaments(False)
    page = max(0, min(page, max(0, (total - 1) // PER)))
    items = services.list_tournaments(False, PER, page * PER)
    rows = [[ui.B("Создать турнир", "a:tnew", icon="plus", style="success")]]
    for t in items:
        flag = "завершён" if t["finished"] else ("активен" if t["active"] else "скрыт")
        rows.append([ui.B(f"#{t['id']} · {t['title']} · {flag}"[:56], f"a:tour:{t['id']}", icon="trophy", style="primary")])
    pg = ui.pager("a:tours", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    await ui.show(call, f"{ui.head('trophy', 'ТУРНИРЫ', f'Всего: {total}')}\n" + ("Выберите турнир или создайте новый." if items else f"{E('info')} Турниров пока нет — создайте первый."), rows)


def tour_admin_text(t) -> str:
    c = services.tournament_counts(t["id"])
    flags = (f"{'активен' if t['active'] else 'скрыт'} · регистрация {'открыта' if t['reg_open'] else 'закрыта'}" + (" · завершён" if t["finished"] else ""))
    return (f"{ui.head('trophy', 'ТУРНИР #' + str(t['id']))}\n<b>{esc(t['title'])}</b>\n{E('calendar')} {esc(t['date_text'])} · {E('game')} {esc(t['format'])}\n"
            f"{E('team')} Участники: {esc(t['slots'])} · {E('money')} Приз: {esc(t['prize'])}\n{E('pin')} Статус: <b>{flags}</b>\n"
            f"{E('note')} Заявок: одобрено <b>{c['approved']}</b>, на рассмотрении <b>{c['pending']}</b>")


@cb(r"^a:tour:(\d+)$", admin=True)
async def tour_view(call, state):
    t = services.get_tournament(int(call.data.split(":")[2]))
    if not t:
        return await ui.alert(call, "Турнир не найден.")
    tid = t["id"]
    await ui.show(call, tour_admin_text(t), [
        [ui.B("Заявки турнира", f"a:tapps:{tid}:0", icon="note", style="primary")],
        [ui.B("Закрыть регистрацию" if t["reg_open"] else "Открыть регистрацию", f"a:ttog:{tid}:reg", icon="lock" if t["reg_open"] else "ok"),
         ui.B("Скрыть" if t["active"] else "Показать", f"a:ttog:{tid}:vis", icon="minus" if t["active"] else "plus")],
        [ui.B("Вернуть из завершённых" if t["finished"] else "Отметить завершённым", f"a:ttog:{tid}:fin", icon="medal")],
        [ui.B("Разослать анонс", f"a:tann:{tid}", icon="megaphone", style="success")],
        [ui.B("Удалить турнир", f"a:tdel:{tid}", icon="trash", style="danger")],
        [ui.back_btn("a:tours:0", "К турнирам")]])


@cb(r"^a:ttog:(\d+):(reg|vis|fin)$", admin=True)
async def tour_toggle(call, state):
    _, _, tid_s, what = call.data.split(":")
    tid = int(tid_s)
    t = services.get_tournament(tid)
    if not t:
        return await ui.alert(call, "Турнир не найден.")
    field = {"reg": "reg_open", "vis": "active", "fin": "finished"}[what]
    services.set_tournament_flag(tid, field, 0 if t[field] else 1)
    await ui.toast(call, "Сохранено")
    await tour_view(call, state)


@cb(r"^a:tapps:(\d+):(\d+)$", admin=True)
async def tour_apps(call, state):
    _, _, tid_s, p = call.data.split(":")
    tid = int(tid_s)
    t = services.get_tournament(tid)
    if not t:
        return await ui.alert(call, "Турнир не найден.")
    c = services.tournament_counts(tid)
    total = scalar_count(tid)
    page = max(0, min(int(p), max(0, (total - 1) // PER)))
    items = services.tournament_applications(tid, PER, page * PER)
    rows = [[ui.B(f"#{a['id']} · {a['team_name']} · {a['status']}"[:56], f"a:app:{a['id']}", icon="note", style="primary")] for a in items]
    pg = ui.pager(f"a:tapps:{tid}", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(f"a:tour:{tid}", "К турниру")])
    await ui.show(call, f"{ui.head('note', 'ЗАЯВКИ ТУРНИРА', esc(t['title']))}\nОдобрено: <b>{c['approved']}</b> · на рассмотрении: <b>{c['pending']}</b> · всего: <b>{total}</b>\n"
                        + ("Выберите заявку:" if items else "Заявок пока нет."), rows)


def scalar_count(tid: int) -> int:
    from ..db import scalar
    return scalar("SELECT COUNT(*) FROM applications WHERE tournament_id=?", (tid,))


@cb(r"^a:tdel:(\d+)$", admin=True)
async def tour_delete_ask(call, state):
    t = services.get_tournament(int(call.data.split(":")[2]))
    if not t:
        return await ui.alert(call, "Турнир не найден.")
    await ui.show(call, f"{ui.head('warn', 'УДАЛЕНИЕ ТУРНИРА')}\nУдалить <b>{esc(t['title'])}</b> вместе со всеми заявками? Действие необратимо. "
                        "Участники с активными заявками получат уведомление. Если турнир просто завершён — лучше скрыть его.",
                  [[ui.B("Да, удалить", f"a:tdelok:{t['id']}", icon="trash", style="danger")], [ui.back_btn(f"a:tour:{t['id']}", "Отмена")]])


@cb(r"^a:tdelok:(\d+)$", admin=True)
async def tour_delete_do(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_tournament(tid)
    if not t:
        return await ui.alert(call, "Турнир уже удалён.")
    users = services.delete_tournament(tid)
    for uid in users:
        services.log_event(uid, "application", f"Турнир «{t['title']}» отменён", "Заявка аннулирована.")
        await ui.notify(uid, f"{ui.head('warn', 'ТУРНИР ОТМЕНЁН')}\nТурнир <b>{esc(t['title'])}</b> удалён организаторами, ваша заявка аннулирована.",
                        [[ui.B("К турнирам", "t:list:0", icon="trophy", style="primary")]])
    await ui.show(call, f"{ui.head('ok', 'ТУРНИР УДАЛЁН')}\n<b>{esc(t['title'])}</b> удалён. Уведомлено участников: {len(users)}.", [[ui.B("К турнирам", "a:tours:0", icon="trophy")]])


@cb(r"^a:tann:(\d+)$", admin=True)
async def tour_announce_ask(call, state):
    t = services.get_tournament(int(call.data.split(":")[2]))
    if not t:
        return await ui.alert(call, "Турнир не найден.")
    n = len(services.all_user_ids())
    await ui.show(call, f"{ui.head('megaphone', 'АНОНС ТУРНИРА')}\nРазослать анонс «{esc(t['title'])}» всем пользователям бота (<b>{n}</b>)?",
                  [[ui.B("Разослать", f"a:tannok:{t['id']}", icon="megaphone", style="success")], [ui.back_btn(f"a:tour:{t['id']}", "Отмена")]])


@cb(r"^a:tannok:(\d+)$", admin=True)
async def tour_announce_do(call, state):
    t = services.get_tournament(int(call.data.split(":")[2]))
    if not t:
        return await ui.alert(call, "Турнир не найден.")
    await ui.toast(call, "Рассылка запущена…")
    text = (f"{ui.head('trophy', 'НОВЫЙ ТУРНИР')}\n<b>{esc(t['title'])}</b>\n{E('calendar')} {esc(t['date_text'])} · {E('game')} {esc(t['format'])}\n"
            f"{E('money')} Призовой фонд: <b>{esc(t['prize'])}</b>\n\n{E('info')} Откройте карточку, чтобы прочитать правила и подать заявку.")
    sent, failed = await _broadcast(text, [[ui.B("Открыть турнир", f"t:view:{t['id']}", icon="trophy", style="success")]])
    await ui.show(call, f"{ui.head('ok', 'АНОНС РАЗОСЛАН')}\nДоставлено: <b>{sent}</b> · не доставлено: <b>{failed}</b>.", [[ui.B("К турниру", f"a:tour:{t['id']}", icon="trophy")]])


# создание турнира: шаги
_T_STEPS = [
    ("adm:t_title", "title", "Название турнира", "Отправьте <b>название</b> турнира."),
    ("adm:t_desc", "description", "Описание", "Отправьте <b>описание</b>: формат, условия, важные детали."),
    ("adm:t_date", "date_text", "Дата и время", "Укажите <b>дату и время</b> (например: 15 декабря, 18:00 МСК)."),
    ("adm:t_fmt", "fmt", "Формат", "Укажите <b>формат</b> (например: 5×5, драфт-пик)."),
    ("adm:t_slots", "slots", "Участники", "Укажите <b>количество команд или участников</b> (например: 16 команд). Первое число станет лимитом мест."),
    ("adm:t_prize", "prize", "Призовой фонд", "Укажите <b>призовой фонд</b> (например: 10 000 ₽)."),
    ("adm:t_rules", "rules", "Правила", "Отправьте <b>правила</b> турнира."),
]


def _t_prompt(i: int, error: str | None = None) -> str:
    err = f"\n{E('warn')} {esc(error)}\n" if error else ""
    if i < len(_T_STEPS):
        _, _, title, hint = _T_STEPS[i]
        return f"{ui.head('plus', f'НОВЫЙ ТУРНИР · ШАГ {i + 1} ИЗ 8', title)}{err}\n{E('note')} {hint}"
    return f"{ui.head('plus', 'НОВЫЙ ТУРНИР · ШАГ 8 ИЗ 8', 'Афиша')}{err}\n{E('note')} Отправьте <b>фото</b> турнира или напишите <code>НЕТ</code>, если афиша не нужна."


@cb(r"^a:tnew$", admin=True)
async def tour_new(call, state):
    await state.set_state(_T_STEPS[0][0])
    await state.update_data(step=0)
    await ui.show(call, _t_prompt(0), [[cancel("a:tours:0")]])


async def _t_text_step(message, state, i: int):
    text = (message.text or "").strip()
    if not text:
        return await ui.show(message, _t_prompt(i, "Нужен текст. Отправьте сообщением."), [[cancel("a:tours:0")]])
    await state.update_data(**{_T_STEPS[i][1]: text})
    nxt = i + 1
    await state.set_state(_T_STEPS[nxt][0] if nxt < len(_T_STEPS) else "adm:t_photo")
    await ui.show(message, _t_prompt(nxt), [[cancel("a:tours:0")]])


def _mk_step(i: int):
    async def handler(message, state):
        await _t_text_step(message, state, i)
    handler.__name__ = f"t_step_{i}"
    return handler


for _i, (_st, *_rest) in enumerate(_T_STEPS):
    msg(_st, admin=True)(_mk_step(_i))


@msg("adm:t_photo", admin=True)
async def tour_photo(message, state):
    photo_id = None
    if message.photo:
        photo_id = message.photo[-1].file_id
    elif (message.text or "").strip().lower() not in ("нет", "no", "-"):
        return await ui.show(message, _t_prompt(7, "Пришлите фото или напишите НЕТ."), [[cancel("a:tours:0")]])
    data = await state.get_data()
    tid = services.create_tournament(data["title"], data["description"], data["date_text"], data["fmt"], data["slots"],
                                     data["prize"], data["rules"], photo_id)
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'ТУРНИР СОЗДАН')}\nТурнир <b>#{tid}</b> опубликован в разделе «Турниры». Теперь можно разослать анонс всем пользователям.",
                  [[ui.B("Разослать анонс", f"a:tann:{tid}", icon="megaphone", style="success")], [ui.B("Управление турниром", f"a:tour:{tid}", icon="trophy", style="primary")]])


# ───────────────────────── пользователи и баланс ─────────────────────────

@cb(r"^a:users:(\d+)$", admin=True)
async def users_list(call, state):
    total = services.count_users()
    page = max(0, min(int(call.data.split(":")[2]), max(0, (total - 1) // PER)))
    items = services.list_users(PER, page * PER)
    rows = [[ui.B("Найти по ID или @username", "a:ufind", icon="search", style="primary")]]
    for u in items:
        rows.append([ui.B(f"{u['full_name']} · {u['user_id']}"[:56] + (" ⛔" if u["banned"] else ""), f"a:user:{u['user_id']}", icon="profile")])
    pg = ui.pager("a:users", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    await ui.show(call, f"{ui.head('profile', 'ПОЛЬЗОВАТЕЛИ', f'Всего: {total}')}\nНовые сверху. Выберите пользователя или найдите по ID.", rows)


@cb(r"^a:ufind$", admin=True)
async def user_find_start(call, state):
    await state.set_state("adm:ufind")
    await ui.show(call, f"{ui.head('search', 'ПОИСК ПОЛЬЗОВАТЕЛЯ')}\n{E('note')} Отправьте числовой ID или @username пользователя.", [[cancel("a:users:0")]])


@msg("adm:ufind", admin=True)
async def user_find_do(message, state):
    u = services.find_user(message.text or "")
    if not u:
        return await ui.show(message, f"{ui.head('search', 'ПОИСК ПОЛЬЗОВАТЕЛЯ')}\n{E('warn')} Пользователь не найден (он должен был хотя бы раз запустить бота). Попробуйте ещё раз.", [[cancel("a:users:0")]])
    await state.clear()
    await _user_card(message, u["user_id"])


def user_admin_card(uid: int) -> tuple[str, list]:
    u = services.get_user(uid)
    team = services.user_team(uid)
    st = services.referral_stats(uid)
    text = (f"{ui.head('profile', 'ПОЛЬЗОВАТЕЛЬ')}\n{E('profile')} {user_label(u)}\n"
            f"{E('rank')} Ранг: <b>{esc(u['rank'])}</b> · турниров {u['tournaments']} · побед {u['wins']} · призовых {u['prizes']}\n"
            f"{E('money')} Призовые: <b>{money(u['prize_total'])}</b> · {E('card')} баланс: <b>{money(u['balance'])}</b>\n"
            f"{E('team')} Команда: <b>{esc(team['name']) if team else 'нет'}</b>\n"
            f"{E('link')} Рефералов: <b>{u['referrals']}</b> (пригласил: {esc(u['referrer'] or '—')}) · заработано {money(st['earned'])}\n"
            f"{E('calendar')} Регистрация: {dt(u['created_at'])}\n{E('lock')} Статус: <b>{'заблокирован' if u['banned'] else 'активен'}</b>")
    rows = [[ui.B("Изменить баланс", f"a:bal:{uid}", icon="card", style="primary"), ui.B("Написать", f"a:msg:{uid}", icon="mail")],
            [ui.B("Разблокировать" if u["banned"] else "Заблокировать", f"a:ban:{uid}", icon="ok" if u["banned"] else "no", style="success" if u["banned"] else "danger")],
            [ui.back_btn("a:users:0", "К списку")]]
    return text, rows


async def _user_card(event, uid: int):
    text, rows = user_admin_card(uid)
    await ui.show(event, text, rows)


@cb(r"^a:user:(\d+)$", admin=True)
async def user_view(call, state):
    uid = int(call.data.split(":")[2])
    if not services.get_user(uid):
        return await ui.alert(call, "Пользователь не найден.")
    await _user_card(call, uid)


@cb(r"^a:ban:(\d+)$", admin=True)
async def user_ban(call, state):
    uid = int(call.data.split(":")[2])
    u = services.get_user(uid)
    if not u:
        return await ui.alert(call, "Пользователь не найден.")
    if uid in config.ADMIN_IDS:
        return await ui.alert(call, "Администратора нельзя заблокировать.")
    new = not u["banned"]
    services.set_banned(uid, new)
    await ui.notify(uid, (f"{ui.head('lock', 'ДОСТУП ОГРАНИЧЕН')}\nВаш аккаунт ограничен администрацией PERC. Если это ошибка — напишите в чат игроков." if new
                          else f"{ui.head('ok', 'ДОСТУП ВОССТАНОВЛЕН')}\nВаш аккаунт снова активен. Нажмите /start."))
    await ui.toast(call, "Заблокирован" if new else "Разблокирован")
    await _user_card(call, uid)


@cb(r"^a:bal$", admin=True)
async def balance_hub(call, state):
    s = services.admin_stats()
    await ui.show(call, (f"{ui.head('card', 'БАЛАНС · АДМИНИСТРИРОВАНИЕ')}\n{E('card')} Сумма балансов: <b>{money(s['balance_total'])}</b>\n"
                         f"{E('clock')} Платежей в очереди: <b>{s['pay_pending']}</b>\n\nНачисление и списание фиксируются в истории игрока, он получает уведомление."),
                  [[ui.B("Начислить / списать", "a:balu", icon="money", style="success")],
                   [ui.B("Заявки на пополнение и вывод" + _badge(s["pay_pending"]), "a:pay:0", icon="card", style="primary")],
                   [ui.back_btn(ADM_HOME, "Админ-панель")]])


@cb(r"^a:balu$", admin=True)
async def bal_user_start(call, state):
    await state.set_state("adm:bal_user")
    await ui.show(call, f"{ui.head('money', 'ИЗМЕНЕНИЕ БАЛАНСА', 'Шаг 1 из 3')}\n{E('note')} Отправьте ID или @username пользователя.", [[cancel("a:bal")]])


@msg("adm:bal_user", admin=True)
async def bal_user_input(message, state):
    u = services.find_user(message.text or "")
    if not u:
        return await ui.show(message, f"{ui.head('money', 'ИЗМЕНЕНИЕ БАЛАНСА', 'Шаг 1 из 3')}\n{E('warn')} Пользователь не найден. Отправьте ID или @username ещё раз.", [[cancel("a:bal")]])
    await _bal_amount_prompt(message, state, u["user_id"])


async def _bal_amount_prompt(event, state, uid: int):
    u = services.get_user(uid)
    await state.set_state("adm:bal_amt")
    await state.update_data(uid=uid)
    await ui.show(event, (f"{ui.head('money', 'ИЗМЕНЕНИЕ БАЛАНСА', 'Шаг 2 из 3')}\n{E('profile')} {user_label(u)}\n{E('card')} Баланс: <b>{money(u['balance'])}</b>\n\n"
                          f"{E('note')} Отправьте сумму: <code>500</code> — начислить, <code>-200</code> — списать."), [[cancel("a:bal")]])


@cb(r"^a:bal:(\d+)$", admin=True)
async def bal_for_user(call, state):
    uid = int(call.data.split(":")[2])
    if not services.get_user(uid):
        return await ui.alert(call, "Пользователь не найден.")
    await _bal_amount_prompt(call, state, uid)


@msg("adm:bal_amt", admin=True)
async def bal_amount_input(message, state):
    amount = parse_signed_amount(message.text or "")
    uid = (await state.get_data()).get("uid")
    if amount is None or abs(amount) > config.MAX_AMOUNT:
        return await ui.show(message, f"{ui.head('money', 'ИЗМЕНЕНИЕ БАЛАНСА', 'Шаг 2 из 3')}\n{E('warn')} Нужно число, например <code>500</code> или <code>-200</code>.", [[cancel("a:bal")]])
    await state.update_data(amount=amount)
    await state.set_state("adm:bal_reason")
    await ui.show(message, f"{ui.head('money', 'ИЗМЕНЕНИЕ БАЛАНСА', 'Шаг 3 из 3')}\nСумма: <b>{money(amount) if amount > 0 else '−' + money(-amount)}</b>\n\n{E('note')} Напишите причину — её увидит пользователь.", [[cancel("a:bal")]])


@msg("adm:bal_reason", admin=True)
async def bal_reason_input(message, state):
    data = await state.get_data()
    reason = (message.text or "").strip()[:200]
    if len(reason) < 3:
        return await ui.show(message, f"{ui.head('money', 'ИЗМЕНЕНИЕ БАЛАНСА', 'Шаг 3 из 3')}\n{E('warn')} Причина слишком короткая — напишите хотя бы 3 символа.", [[cancel("a:bal")]])
    uid, amount = data["uid"], data["amount"]
    new = services.adjust_balance(uid, amount, "admin", reason)
    await state.clear()
    services.log_event(uid, "payment", "Изменение баланса администратором", f"{amount:+g} ₽. {reason}")
    await ui.notify(uid, (f"{ui.head('card', 'БАЛАНС ИЗМЕНЁН')}\n{E('plus') if amount > 0 else E('minus')} {'Начислено' if amount > 0 else 'Списано'}: <b>{money(abs(amount))}</b>\n"
                          f"{E('note')} Причина: {esc(reason)}\n{E('money')} Баланс: <b>{money(new)}</b>"), [[ui.B("Баланс", "b:home", icon="card", style="primary")]])
    await ui.show(message, f"{ui.head('ok', 'БАЛАНС ИЗМЕНЁН')}\nПользователь <code>{uid}</code>: {amount:+g} ₽. Новый баланс: <b>{money(new)}</b>.",
                  [[ui.B("Профиль", f"a:user:{uid}", icon="profile")], [ui.back_btn("a:bal", "Баланс")]])


@cb(r"^a:rst$", admin=True, top=True)
async def restore_btn(call, state):
    await state.set_state("adm:restore")
    await ui.show(call, (
        f"{ui.head('upload', 'ВОССТАНОВЛЕНИЕ БАЗЫ')}\n"
        f"{E('note')} Пришлите файлом копию базы — ту, что бот присылал по <code>/backup</code> (<code>perc-….sqlite3</code>).\n\n"
        f"{E('warn')} Текущие данные будут <b>заменены</b>. Перед заменой бот сохранит страховочную копию и попросит подтверждение.\n"
        f"{E('info')} Лимит Telegram для скачивания файла ботом — 20 МБ."), [[cancel()]])


@cmd("restore", admin=True, top=True)
async def restore_cmd(message, state):
    await state.clear()
    await state.set_state("adm:restore")
    await ui.show(message, (
        f"{ui.head('upload', 'ВОССТАНОВЛЕНИЕ БАЗЫ')}\n"
        f"{E('note')} Пришлите файлом (как документ) копию базы — ту, что бот присылал по <code>/backup</code> "
        "(<code>perc-….sqlite3</code>).\n\n"
        f"{E('warn')} Текущие данные будут <b>заменены</b> содержимым файла. Перед заменой бот сам сохранит страховочную копию текущей базы. "
        "Сначала я покажу, что в файле, и попрошу подтвердить.\n"
        f"{E('info')} Лимит Telegram для скачивания файла ботом — 20 МБ; если база больше, положите её на хостинг вручную."),
        [[cancel()]])


@msg("adm:restore", admin=True, top=True)
async def restore_file(message, state):
    import os
    import tempfile
    from pathlib import Path
    from .. import backup
    doc = getattr(message, "document", None)
    if doc is None:
        return await ui.show(message, (f"{ui.head('warn', 'НУЖЕН ФАЙЛ')}\n{E('no')} Пришлите базу <b>файлом</b> (скрепка → файл), а не текстом."),
                             [[cancel()]])
    if (doc.file_size or 0) > 20 * 1024 * 1024:
        return await ui.show(message, f"{ui.head('warn', 'ФАЙЛ СЛИШКОМ БОЛЬШОЙ')}\n{E('no')} Бот может скачать файл до 20 МБ. Загрузите базу на хостинг вручную.",
                             [[cancel()]])
    folder = tempfile.mkdtemp(prefix="perc_restore_")
    path = Path(folder) / "upload.sqlite3"
    try:
        f = await app.bot.get_file(doc.file_id)
        await app.bot.download_file(f.file_path, destination=str(path))
        info = backup.inspect_database(path)
    except backup.RestoreError as exc:
        _drop(path)
        return await ui.show(message, f"{ui.head('warn', 'ФАЙЛ НЕ ПОДХОДИТ')}\n{E('no')} {esc(str(exc))}\n\nПришлите другой файл.", [[cancel()]])
    except Exception as exc:  # noqa: BLE001
        _drop(path)
        return await ui.show(message, f"{ui.head('warn', 'НЕ УДАЛОСЬ СКАЧАТЬ')}\n{E('no')} <code>{esc(type(exc).__name__ + ': ' + str(exc))[:200]}</code>",
                             [[cancel()]])
    await state.update_data(path=str(path))
    await ui.show(message, (
        f"{ui.head('upload', 'ПОДТВЕРДИТЕ ЗАМЕНУ БАЗЫ')}\n"
        f"{E('ok')} Файл прошёл проверку: <b>{esc(doc.file_name or 'база')}</b>\n"
        f"{E('profile')} Пользователей: <b>{info['users']}</b> · {E('team')} команд: <b>{info['teams']}</b>\n"
        f"{E('card')} Операций по балансу: <b>{info['tx']}</b> · сумма балансов: <b>{money(info['balance'])}</b>\n\n"
        f"{E('warn')} Текущая база будет заменена. Её копия сохранится на сервере."),
        [[ui.B("Заменить базу", "a:rstgo", icon="ok", style="danger")], [cancel()]])


def _drop(path) -> None:
    import os
    try:
        os.remove(path)
        os.rmdir(os.path.dirname(path))
    except OSError:
        pass


@cb(r"^a:rstgo$", admin=True, keep=True, top=True)
async def restore_go(call, state):
    from pathlib import Path
    from .. import backup
    path = (await state.get_data()).get("path")
    if not path or not Path(path).exists():
        await state.clear()
        return await ui.alert(call, "Файл потерян — запустите /restore и пришлите базу ещё раз.")
    try:
        info = backup.restore_database(Path(path))
    except backup.RestoreError as exc:
        await state.clear()
        _drop(path)
        return await ui.show(call, f"{ui.head('warn', 'НЕ ВОССТАНОВЛЕНО')}\n{E('no')} {esc(str(exc))}", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    _drop(path)
    await state.clear()
    u = call.from_user
    services.upsert_user(u.id, u.username, u.full_name)   # администратора может не быть в присланной копии
    safety = f"\n{E('info')} Страховочная копия прежней базы: <code>{esc(info['safety'].name)}</code> (папка данных бота)." if info["safety"] else ""
    await ui.show(call, (f"{ui.head('ok', 'БАЗА ВОССТАНОВЛЕНА')}\n"
                         f"{E('profile')} Пользователей: <b>{info['users']}</b> · {E('card')} операций: <b>{info['tx']}</b>{safety}"),
                  [[ui.B("Админ-панель", ADM_HOME, icon="admin", style="success")]])


@cmd("backup", admin=True, top=True)
async def backup_cmd(message, state):
    from .. import backup
    ok = await backup.send_backup(message.from_user.id)
    if not ok:
        await ui.show(message, f"{E('warn')} <b>Не удалось отправить копию базы.</b>\nПричина: <code>{esc(backup.LAST_ERROR or 'неизвестна')}</code>",
                      [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    else:
        try:
            await app.bot.delete_message(chat_id=message.chat.id, message_id=message.message_id)
        except Exception:  # noqa: BLE001
            pass


@cmd("pay", admin=True)
async def pay_cmd(message, state):
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) < 4 or not parts[1].lstrip("-").isdigit() or parse_signed_amount(parts[2]) is None:
        return await ui.show(message, f"{E('info')} <b>Формат:</b> <code>/pay USER_ID СУММА причина</code>\nПример: <code>/pay 123456789 500 Бонус за турнир</code> (минус — списание).",
                             [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    uid, amount, reason = int(parts[1]), parse_signed_amount(parts[2]), parts[3][:200]
    if not services.get_user(uid):
        raise services.ServiceError("Пользователь не найден в базе.")
    new = services.adjust_balance(uid, amount, "admin", reason)
    services.log_event(uid, "payment", "Изменение баланса администратором", f"{amount:+g} ₽. {reason}")
    await ui.notify(uid, f"{ui.head('card', 'БАЛАНС ИЗМЕНЁН')}\n{'Начислено' if amount > 0 else 'Списано'}: <b>{money(abs(amount))}</b>\nПричина: {esc(reason)}\nБаланс: <b>{money(new)}</b>",
                    [[ui.B("Баланс", "b:home", icon="card", style="primary")]])
    await ui.show(message, f"{ui.head('ok', 'ОПЕРАЦИЯ ЗАПИСАНА')}\nПользователь <code>{uid}</code>: {amount:+g} ₽, баланс {money(new)}.", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])


@cmd("chatlink", admin=True)
async def chatlink_cmd(message, state):
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        return await ui.show(message, f"{E('info')} <b>Формат:</b> <code>/chatlink TEAM_ID https://t.me/…</code>", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    tid = int(parts[1])
    t = services.get_team(tid)
    if not t or t["status"] != "approved":
        raise services.ServiceError("Команда не найдена или ещё не одобрена. Одобрение — через админ-панель, там же вводится ссылка на чат.")
    link = services.set_team_chat_link(tid, parts[2])
    await ui.notify(t["owner_id"], f"{ui.head('link', 'ССЫЛКА НА ЧАТ ОБНОВЛЕНА')}\nЧат команды <b>{esc(t['name'])}</b>: {esc(link)}", [[ui.B("Чат команды", url=link, icon="chat", style="success")]])
    await ui.show(message, f"{ui.head('ok', 'ССЫЛКА СОХРАНЕНА')}\nКоманда <b>{esc(t['name'])}</b>: {esc(link)}. Капитан уведомлён.", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])


@cmd("match", admin=True)
async def match_cmd(message, state):
    body = (message.text or "").split(maxsplit=1)
    parts = [p.strip() for p in body[1].split("|")] if len(body) > 1 else []
    if len(parts) < 4 or not parts[0].isdigit() or not services.get_user(int(parts[0])):
        return await ui.show(message, f"{E('info')} <b>Формат:</b> <code>/match ID | Название | Соперник | Время</code>\nПример: <code>/match 123456789 | Четвертьфинал | Team X | 15.12 18:00</code>",
                             [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    uid = int(parts[0])
    mid = services.add_match(uid, parts[1], parts[2], parts[3])
    await ui.notify(uid, f"{ui.head('sword', 'НАЗНАЧЕН МАТЧ')}\n{E('trophy')} {esc(parts[1])}\n{E('team')} Соперник: {esc(parts[2])}\n{E('clock')} Время: {esc(parts[3])}",
                    [[ui.B("Мои матчи", "t:matches", icon="sword", style="primary")]])
    await ui.show(message, f"{ui.head('ok', 'МАТЧ ДОБАВЛЕН')}\nМатч <b>#{mid}</b> назначен игроку <code>{uid}</code>. Результат: <code>/matchres {mid} 2:1</code>.", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])


@cmd("matchres", admin=True)
async def matchres_cmd(message, state):
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        return await ui.show(message, f"{E('info')} <b>Формат:</b> <code>/matchres MATCH_ID результат</code>", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    m = services.set_match_result(int(parts[1]), parts[2][:60])
    await ui.notify(m["user_id"], f"{ui.head('sword', 'РЕЗУЛЬТАТ МАТЧА')}\n{esc(m['title'])}: <b>{esc(parts[2][:60])}</b>", [[ui.B("Мои матчи", "t:matches", icon="sword")]])
    await ui.show(message, f"{ui.head('ok', 'РЕЗУЛЬТАТ СОХРАНЁН')}\nМатч <b>#{m['id']}</b>: {esc(parts[2][:60])}.", [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])


# ───────────────────────── сообщения пользователю ─────────────────────────

@cb(r"^a:msg:(\d+)$", admin=True)
async def msg_user_start(call, state):
    uid = int(call.data.split(":")[2])
    u = services.get_user(uid)
    if not u:
        return await ui.alert(call, "Пользователь не найден.")
    await state.set_state("adm:msg_text")
    await state.update_data(uid=uid)
    await ui.show(call, f"{ui.head('mail', 'СООБЩЕНИЕ ПОЛЬЗОВАТЕЛЮ')}\n{user_label(u)}\n\n{E('note')} Отправьте текст — он придёт от имени администрации PERC.", [[cancel(f"a:user:{uid}")]])


@msg("adm:msg_text", admin=True)
async def msg_user_send(message, state):
    uid = (await state.get_data()).get("uid")
    text = (message.text or "").strip()
    if not text:
        return await ui.show(message, f"{ui.head('mail', 'СООБЩЕНИЕ ПОЛЬЗОВАТЕЛЮ')}\n{E('warn')} Нужен текст сообщением.", [[cancel(f'a:user:{uid}')]])
    sent = await ui.notify(uid, f"{ui.head('mail', 'СООБЩЕНИЕ ОТ АДМИНИСТРАЦИИ')}\n{esc(text[:3500])}",
                           [[ui.B("Ответить в поддержку", "s:new", icon="support", style="primary"), ui.home_btn("Меню")]])
    await state.clear()
    await ui.show(message, f"{ui.head('ok' if sent else 'warn', 'ОТПРАВЛЕНО' if sent else 'НЕ ДОСТАВЛЕНО')}\n" +
                  ("Сообщение доставлено." if sent else "Пользователь заблокировал бота или не запускал его."), [[ui.B("К пользователю", f"a:user:{uid}", icon="profile")]])


# ───────────────────────── поддержка (админ) ─────────────────────────

@cb(r"^a:tick:(\d+)$", admin=True)
async def tickets_list(call, state):
    total = services.count_tickets_admin("active")
    page = max(0, min(int(call.data.split(":")[2]), max(0, (total - 1) // PER)))
    items = services.list_tickets_admin("active", PER, page * PER)
    if not items:
        return await ui.show(call, f"{ui.head('support', 'ПОДДЕРЖКА')}\n{E('ok')} Активных обращений нет.", [[ui.back_btn(ADM_HOME, "Админ-панель")]])
    rows = [[ui.B(f"#{t['id']} · {t['full_name']} · {ui.status(t['status']).split(' ', 1)[1]}"[:56], f"a:tk:{t['id']}", icon="chat", style="primary" if t["status"] == "open" else None)] for t in items]
    pg = ui.pager("a:tick", page, total, PER)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn(ADM_HOME, "Админ-панель")])
    await ui.show(call, f"{ui.head('support', 'ПОДДЕРЖКА', f'Активных обращений: {total}')}\nВыберите обращение:", rows)


@cb(r"^a:tk:(\d+)$", admin=True)
async def ticket_view(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_ticket(tid)
    if not t:
        return await ui.alert(call, "Обращение не найдено.")
    from .support import _thread
    rows = []
    if t["status"] != "closed":
        rows.append([ui.B("Ответить", f"a:tkr:{tid}", icon="mail", style="success"), ui.B("Закрыть", f"a:tkc:{tid}", icon="ok")])
    rows.append([ui.B("Профиль", f"a:user:{t['user_id']}", icon="profile"), ui.back_btn("a:tick:0", "К списку")])
    await ui.show(call, clip(f"{ui.head('chat', f'ОБРАЩЕНИЕ #{tid}')}\n{user_label(services.get_user(t['user_id']))}\nСтатус: {ui.status(t['status'])}\n\n{_thread(tid)}", 3900), rows)


@cb(r"^a:tkr:(\d+)$", admin=True)
async def ticket_reply_start(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_ticket(tid)
    if not t or t["status"] == "closed":
        return await ui.alert(call, "Обращение закрыто или не найдено.")
    from .support import _thread
    await state.set_state("adm:tk_reply")
    await state.update_data(tid=tid)
    await ui.show(call, clip(f"{ui.head('mail', f'ОТВЕТ НА ОБРАЩЕНИЕ #{tid}')}\n{_thread(tid)}\n\n{E('note')} Отправьте ответ — он придёт пользователю.", 3900), [[cancel(f"a:tk:{tid}")]])


@msg("adm:tk_reply", admin=True)
async def ticket_reply_send(message, state):
    tid = (await state.get_data()).get("tid")
    t = services.admin_reply_ticket(tid, message.from_user.id, message.text or "")
    await state.clear()
    services.log_event(t["user_id"], "support", f"Ответ по обращению #{tid}", (message.text or "")[:120])
    await ui.notify(t["user_id"], f"{ui.head('support', f'ОТВЕТ ПОДДЕРЖКИ · #{tid}')}\n{esc((message.text or '')[:3500])}",
                    [[ui.B("Открыть обращение", f"s:view:{tid}", icon="chat", style="primary"), ui.home_btn("Меню")]])
    await sync_admin_cards("ticket", tid, f"{E('ok')} Обращение #{tid}: ответ отправил администратор{owner.signature(message.from_user)}.")
    await ui.show(message, f"{ui.head('ok', 'ОТВЕТ ОТПРАВЛЕН')}\nОбращение <b>#{tid}</b>: пользователь получил ответ.", [[ui.B("К обращениям", "a:tick:0", icon="support", style="primary")]])


@cb(r"^a:tkc:(\d+)$", admin=True)
async def ticket_close(call, state):
    tid = int(call.data.split(":")[2])
    t = services.close_ticket(tid)
    services.log_event(t["user_id"], "support", f"Обращение #{tid} закрыто", "Закрыто администратором.")
    await ui.notify(t["user_id"], f"{ui.head('ok', 'ОБРАЩЕНИЕ ЗАКРЫТО')}\nОбращение <b>#{tid}</b> закрыто администрацией. Если вопрос остался — создайте новое.",
                    [[ui.B("Поддержка", "s:home", icon="support")]])
    await sync_admin_cards("ticket", tid, f"{E('ok')} Обращение #{tid} закрыто.", skip=_me(call))
    await ui.show(call, f"{ui.head('ok', 'ОБРАЩЕНИЕ ЗАКРЫТО')}\nОбращение <b>#{tid}</b> закрыто, пользователь уведомлён.", [[ui.B("К обращениям", "a:tick:0", icon="support", style="primary")]])


# ───────────────────────── рассылка ─────────────────────────

async def _broadcast(text: str, rows=None) -> tuple[int, int]:
    sent = failed = 0
    for uid in services.all_user_ids():
        if await ui.notify(uid, text, rows) is not None:
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)
    return sent, failed


@cb(r"^a:bc$", admin=True)
async def bc_start(call, state):
    await state.set_state("adm:bc_text")
    await ui.show(call, f"{ui.head('megaphone', 'РАССЫЛКА')}\n{E('note')} Отправьте текст уведомления. Его получат все пользователи бота (<b>{len(services.all_user_ids())}</b>).\n"
                        "Поддерживается HTML: <code>&lt;b&gt;жирный&lt;/b&gt;</code>.", [[cancel()]])


@msg("adm:bc_text", admin=True)
async def bc_preview(message, state):
    text = (message.text or "").strip()
    if not text:
        return await ui.show(message, f"{ui.head('megaphone', 'РАССЫЛКА')}\n{E('warn')} Нужен текст.", [[cancel()]])
    await state.update_data(text=text)
    await ui.show(message, f"{ui.head('megaphone', 'ПРЕДПРОСМОТР РАССЫЛКИ')}\n{text}\n{ui.SEP}\nПолучателей: <b>{len(services.all_user_ids())}</b>. Отправить?",
                  [[ui.B("Отправить всем", "a:bcok", icon="ok", style="success")], [cancel()]])


@cb(r"^a:bcok$", admin=True, keep=True)
async def bc_send(call, state):
    text = (await state.get_data()).get("text")
    if not text:
        return await ui.alert(call, "Текст рассылки потерян. Начните заново.")
    await state.clear()
    await ui.toast(call, "Рассылка запущена…")
    sent, failed = await _broadcast(f"{ui.head('megaphone', 'ОБЪЯВЛЕНИЕ PERC')}\n{text}")
    await ui.show(call, f"{ui.head('ok', 'РАССЫЛКА ЗАВЕРШЕНА')}\nДоставлено: <b>{sent}</b> · не доставлено: <b>{failed}</b>.", [[ui.back_btn(ADM_HOME, "Админ-панель")]])


# ───────────────────────── premium-эмодзи ─────────────────────────

@cmd("emojis", admin=True)
async def emojis_cmd(message, state):
    pairs = list(getattr(emoji, "_last_pairs", []))
    resolved = sum(1 for n in emoji.ICONS if emoji.icon_id(n))
    lines = emoji.status_lines()
    await ui.show(message, (f"{ui.head('star', 'PREMIUM-ЭМОДЗИ')}\nНабор: <b>{esc(config.CUSTOM_EMOJI_SET)}</b>\nСопоставлено иконок: <b>{resolved}/{len(emoji.ICONS)}</b> "
                            f"(режим: {'включён' if emoji.is_enabled() else 'отключён'})\n\n"
                            f"{E('info')} Файлы ниже: полный список иконок и содержимое набора с настоящими custom_emoji_id. "
                            "Чтобы закрепить конкретный id, добавьте его в <code>emoji_ids.json</code> вида <code>{\"trophy\": \"5368…\"}</code> и перезапустите бота. "
                            "Команда /emojiid поможет узнать id любого emoji, которое вы пришлёте."), [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
    await app.bot.send_document(message.chat.id, _doc("perc_emoji_status.txt", "\n".join(lines)))
    if pairs:
        await app.bot.send_document(message.chat.id, _doc("emoji_pack.txt", "\n".join(f"{ch}\t{eid}" for ch, eid in pairs)))


def _doc(name: str, content: str):
    data = content.encode("utf-8")
    try:
        from aiogram.types import BufferedInputFile
        return BufferedInputFile(data, filename=name)
    except ImportError:
        return (name, data)


@cmd("emojiid", admin=True)
async def emojiid_cmd(message, state):
    await state.set_state("adm:emojiid")
    await ui.show(message, f"{ui.head('star', 'ID PREMIUM-ЭМОДЗИ')}\n{E('note')} Отправьте сообщение с premium-эмодзи из набора — я пришлю их custom_emoji_id.", [[cancel()]])


@msg("adm:emojiid", admin=True)
async def emojiid_read(message, state):
    ents = [e for e in (message.entities or []) if e.type == "custom_emoji"]
    if not ents:
        return await ui.show(message, f"{ui.head('star', 'ID PREMIUM-ЭМОДЗИ')}\n{E('warn')} В сообщении нет premium-эмодзи. Пришлите ещё раз.", [[cancel()]])
    txt = message.text or ""
    lines = []
    for e in ents[:30]:
        # offset/length считаются в UTF-16 единицах
        raw = txt.encode("utf-16-le")[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le", "ignore")
        lines.append(f"{esc(raw)} — <code>{e.custom_emoji_id}</code>")
    await state.clear()
    await ui.show(message, f"{ui.head('ok', 'НАЙДЕННЫЕ ID')}\n" + "\n".join(lines), [[ui.B("Админ-панель", ADM_HOME, icon="admin")]])
