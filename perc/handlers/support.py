"""Поддержка: обращения пользователей к администрации."""
from __future__ import annotations

from .. import config, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import dt, esc


def _thread(tid: int) -> str:
    return "\n\n".join(f"{E('support') if m['from_admin'] else E('profile')} <b>{'Администратор' if m['from_admin'] else 'Вы'}</b> · {dt(m['created_at'])}\n{esc(m['text'])}"
                       for m in services.ticket_messages(tid))


@cb(r"^s:home$")
async def support_home(call, state):
    uid = call.from_user.id
    active = services.active_ticket(uid)
    tickets = services.user_tickets(uid, 4)
    status = (f"{E('pin')} Активное обращение: <b>#{active['id']}</b> — {ui.status(active['status'])}" if active
              else f"{E('ok')} Активных обращений нет.")
    rows = [[ui.B("Написать в поддержку" if not active else "Дописать в обращение", "s:new", icon="mail", style="success")]]
    for t in tickets:
        rows.append([ui.B(f"Обращение #{t['id']} · {ui.status(t['status']).split(' ', 1)[1]}"[:44], f"s:view:{t['id']}", icon="chat")])
    rows.append([ui.B("Чат игроков", url=config.CHAT_URL, icon="chat"), ui.home_btn("Меню")])
    await ui.show(call, (
        f"{ui.head('support', 'ПОДДЕРЖКА')}\n{status}\n\n"
        "Здесь можно обратиться к администрации PERC: проблемы с регистрацией, заявками, командой, балансом или турниром.\n\n"
        f"{E('info')} <b>Как это работает</b>\n"
        "1. Нажмите «Написать в поддержку» и подробно опишите ситуацию: что делали, что ожидали, что произошло.\n"
        "2. Обращение получит администратор, ответ придёт сюда уведомлением.\n"
        "3. Одно обращение — один диалог: новые сообщения дописываются в него."), rows)


@cb(r"^s:new$")
async def support_new(call, state):
    active = services.active_ticket(call.from_user.id)
    await state.set_state("s:text")
    extra = f"\n\n{E('pin')} Сообщение будет добавлено в обращение <b>#{active['id']}</b>." if active else ""
    await ui.show(call, (f"{ui.head('mail', 'ОБРАЩЕНИЕ В ПОДДЕРЖКУ')}\n{E('note')} Отправьте <b>одним сообщением</b> суть вопроса "
                         f"(от 5 до 3000 символов). Укажите номер заявки или название команды, если вопрос о них.{extra}"),
                  [[ui.cancel_btn("s:home")]])


@msg("s:text")
async def support_text(message, state):
    from .admin import notify_ticket
    try:
        tid, is_new = services.add_ticket_message(message.from_user.id, message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('mail', 'ОБРАЩЕНИЕ В ПОДДЕРЖКУ')}\n{E('warn')} {esc(exc)}", [[ui.cancel_btn("s:home")]])
    await state.clear()
    services.log_event(message.from_user.id, "support", f"Обращение #{tid}" + (" создано" if is_new else " дополнено"), (message.text or "")[:120])
    await notify_ticket(tid, message.text or "", is_new)
    await ui.show(message, (
        f"{ui.head('ok', 'ОБРАЩЕНИЕ ОТПРАВЛЕНО')}\n{E('pin')} Обращение: <b>#{tid}</b> ({'новое' if is_new else 'сообщение добавлено'})\n"
        f"{E('clock')} Статус: <b>ожидает ответа</b>\n\n{E('info')} Администратор ответит в этом боте — мы пришлём уведомление."),
        [[ui.B("Открыть обращение", f"s:view:{tid}", icon="chat", style="primary")], [ui.home_btn()]])


@cb(r"^s:view:(\d+)$")
async def support_view(call, state):
    tid = int(call.data.split(":")[2])
    t = services.get_ticket(tid)
    if not t or t["user_id"] != call.from_user.id:
        return await ui.alert(call, "Обращение не найдено.")
    rows = []
    if t["status"] != "closed":
        rows.append([ui.B("Дописать", "s:new", icon="mail", style="success"), ui.B("Закрыть обращение", f"s:close:{tid}", icon="ok", style="danger")])
    rows.append([ui.back_btn("s:home", "Поддержка"), ui.home_btn("Меню")])
    await ui.show(call, f"{ui.head('chat', f'ОБРАЩЕНИЕ #{tid}')}\nСтатус: {ui.status(t['status'])} · создано {dt(t['created_at'])}\n\n{_thread(tid)}", rows)


@cb(r"^s:close:(\d+)$")
async def support_close(call, state):
    tid = int(call.data.split(":")[2])
    services.close_ticket(tid, call.from_user.id)
    services.log_event(call.from_user.id, "support", f"Обращение #{tid} закрыто", "Закрыто пользователем.")
    await ui.show(call, f"{ui.head('ok', 'ОБРАЩЕНИЕ ЗАКРЫТО')}\nОбращение <b>#{tid}</b> закрыто. Если вопрос появится снова — создайте новое.",
                  [[ui.B("Поддержка", "s:home", icon="support", style="primary")], [ui.home_btn()]])
