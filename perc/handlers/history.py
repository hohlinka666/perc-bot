"""История действий и заявок."""
from __future__ import annotations

from .. import services, ui
from ..emoji import E
from ..routing import cb
from ..util import dt, esc, money

ICON = {"application": "trophy", "team": "team", "team_request": "team", "payment": "card", "referral": "link",
        "result": "medal", "roulette": "diamond", "profile": "profile", "support": "support"}


@cb(r"^h:home:(\d+)$")
async def history_home(call, state):
    uid = call.from_user.id
    per = 8
    total = services.user_events_count(uid)
    page = max(0, min(int(call.data.split(":")[2]), max(0, (total - 1) // per)))
    ev = services.user_events(uid, per, page * per)
    if ev:
        body = "\n\n".join(f"{E(ICON.get(e['kind'], 'pin'))} <b>{esc(e['title'])}</b>\n     {esc(e['text'])}\n     {E('clock')} {dt(e['created_at'])}" for e in ev)
    else:
        body = (f"{E('info')} Действий пока нет. Здесь будут появляться ваши заявки на турниры и в команды, операции с балансом, "
                "результаты турниров и награды за рефералов.")
    rows = []
    pg = ui.pager("h:home", page, total, per)
    if pg:
        rows.append(pg)
    rows.append([ui.B("Мои заявки и статусы", "h:apps", icon="note", style="primary")])
    rows.append([ui.home_btn()])
    await ui.show(call, f"{ui.head('history', 'ИСТОРИЯ', f'Записей: {total}')}\n\n{body}", rows)


@cb(r"^h:apps$")
async def history_apps(call, state):
    uid = call.from_user.id
    ov = services.user_requests_overview(uid)
    parts, rows = [], []
    if ov["tournaments"]:
        parts.append(f"{E('trophy')} <b>Турниры</b>\n" + "\n".join(
            f"#{a['id']} · {esc(a['title'] or 'Турнир')} · {esc(a['team_name'])} — {ui.status(a['status'])}" for a in ov["tournaments"]))
        for a in ov["tournaments"][:4]:
            rows.append([ui.B(f"Заявка #{a['id']} · {a['title'] or 'Турнир'}"[:44], f"t:app:{a['id']}", icon="note")])
    if ov["teams_created"]:
        parts.append(f"{E('team')} <b>Создание команд</b>\n" + "\n".join(
            f"#{t['id']} · {esc(t['name'])} — {ui.status(t['status'])}" for t in ov["teams_created"]))
    if ov["joins"]:
        parts.append(f"{E('fire')} <b>Заявки в команды</b>\n" + "\n".join(
            f"#{j['id']} · {esc(j['name'])} — {ui.status(j['status'])}" for j in ov["joins"]))
    if ov["payments"]:
        parts.append(f"{E('card')} <b>Платежи</b>\n" + "\n".join(
            f"#{p['id']} · {'пополнение' if p['kind'] == 'topup' else 'вывод'} {money(p['amount'])} — {ui.status(p['status'])}" for p in ov["payments"]))
    tk = services.user_tickets(uid, 3)
    if tk:
        parts.append(f"{E('support')} <b>Обращения в поддержку</b>\n" + "\n".join(f"#{t['id']} — {ui.status(t['status'])}" for t in tk))
        rows.append([ui.B("Поддержка", "s:home", icon="support")])
    body = "\n\n".join(parts) if parts else (f"{E('info')} Заявок пока нет. Подайте заявку на турнир, вступите в команду или создайте свою — статусы появятся здесь.")
    rows.append([ui.back_btn("h:home:0", "История"), ui.home_btn("Меню")])
    await ui.show(call, f"{ui.head('note', 'МОИ ЗАЯВКИ', 'Статусы всех обращений')}\n\n{body}", rows)
