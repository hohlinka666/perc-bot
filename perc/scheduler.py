"""Фоновые задачи бота: реквизиты по таймеру (5 минут) и уведомления о закрытии регистрации на турнир 1v1."""
from __future__ import annotations

import asyncio
import logging

from . import backup, config, duels, owner, services, ui
from .emoji import E
from .util import esc

log = logging.getLogger("perc.scheduler")
TICK_SECONDS = 15


async def topup_timer() -> int:
    """Заявки на пополнение без реквизитов дольше REQUISITES_WAIT секунд: бот выдаёт случайные реквизиты из пула."""
    from .handlers.admin import notify_admins
    from .handlers.admin_extra import deliver_requisites
    done = 0
    for p in services.due_topups():
        pick = services.pick_requisite()
        if pick is None:
            # выдать нечего — один раз предупреждаем админов, заявка остаётся ждать ручного ответа
            if services.mark_sla_alerted(p["id"]):
                await notify_admins("payalert", p["id"], (
                    f"{ui.head('warn', 'НЕТ РЕКВИЗИТОВ')}\nПо заявке <b>#{p['id']}</b> прошло больше {max(1, round(config.REQUISITES_WAIT / 60))} мин., "
                    "а пул реквизитов пуст — бот не смог выдать их автоматически. Отправьте реквизиты вручную и добавьте их в раздел «Реквизиты»."),
                    [[ui.B("Отправить реквизиты", f"a:rsend:{p['id']}", icon="card", style="success")]])
            continue
        try:
            await deliver_requisites(p["id"], pick[0], "auto")
            done += 1
        except services.ServiceError:
            pass   # администратор успел раньше — это нормально
    return done


async def duel_notices() -> int:
    """Регистрация на 1v1 закрылась: сообщаем администраторам состав и игрокам — что запись завершена."""
    from .handlers.admin import notify_admins
    n = 0
    for d in duels.due_close_notices():
        if not duels.mark_close_notified(d["id"]):
            continue
        players = duels.active_entries(d["id"])
        n += 1
        if not players:
            continue
        lines = "\n".join(f"{i}. <b>{esc(e['nick'])}</b> · {esc(e['lane'])}" for i, e in enumerate(players, 1))
        await notify_admins("duelclose", d["id"], (
            f"{ui.head('sword', 'ТУРНИР 1V1 · ЗАПИСЬ ЗАКРЫТА', d['day'])}\nУчастников: <b>{len(players)}/{d['slots']}</b>\n\n{lines}\n\n"
            f"{E('info')} Проведите матчи и внесите победителя — приз начислится автоматически."),
            [[ui.B("Открыть турнир", f"a:duel:{d['id']}", icon="sword", style="success")]])
        for e in players:
            await ui.notify(e["user_id"], (f"{ui.head('sword', 'ЗАПИСЬ ЗАКРЫТА')}\nРегистрация на турнир 1v1 · {d['day']} завершена. "
                                           f"Участников: <b>{len(players)}</b>.\n{E('info')} Организаторы свяжутся с вами для проведения матчей."),
                            [[ui.B("К турниру", "d:home", icon="sword", style="primary")]])
    return n


async def crypto_check() -> int:
    """Зачисляет оплаченные счета Crypto Bot."""
    from . import crypto
    from .handlers.crypto import notify_paid
    paid = await crypto.sync()
    for p in paid:
        await notify_paid(p)
    return len(paid)


async def chat_games_expire() -> int:
    """Возвращает ставки за вызовы без соперника и зависшие броски."""
    from . import minigames
    n = 0
    for g in minigames.expired():
        back = minigames.refund(g["id"])
        for uid, amount in back:
            await ui.notify(uid, f"Игра в чате не состоялась — ставка {amount:g} ₽ возвращена на баланс.")
        n += bool(back)
    return n


async def wagers_expire() -> int:
    """Дуэли на деньги: вызовы без соперника и матчи без судьи отменяются, ставки возвращаются."""
    from . import wagers
    n = 0
    for w in wagers.expire():
        n += 1
        why = "Соперник не нашёлся" if w["status"] == "open" else "Судья не пришёл вовремя"
        title = f"#{w['id']}"
        for uid in (w["creator_id"], w["opp_id"]):
            if uid:
                await ui.notify(uid, f"{ui.head('sword', 'ДУЭЛЬ ОТМЕНЕНА', title)}\n{E('card')} {why}: ставка {wagers.fmt(w['stake'])} ₽ вернулась на баланс.",
                                [[ui.B("Дуэли", "wg:home", icon="sword", style="primary")]])
    return n


async def run() -> None:
    """Бесконечный цикл; ошибка одной задачи не останавливает остальные."""
    log.info("Планировщик запущен (проверка каждые %s с)", TICK_SECONDS)
    while True:
        for job in (topup_timer, duel_notices, backup.daily_backup, crypto_check, chat_games_expire, wagers_expire):
            if job not in (backup.daily_backup, crypto_check, chat_games_expire, wagers_expire) and owner.paused():
                continue
            try:
                await job()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Сбой фоновой задачи %s", job.__name__)
        await asyncio.sleep(TICK_SECONDS)
