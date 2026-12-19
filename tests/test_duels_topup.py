"""Турнир 1v1 (оплата с баланса, окно записи по МСК, дубли, итоги, отмена) и пополнение (реквизиты за 5 минут, таймер, повторное зачисление)."""
import asyncio
import re
from datetime import datetime, timedelta

import pytest

from perc import db, duels, scheduler, services
from tests.test_flows import ADMIN, A, B, C, onboard, plain, run


def at(h, m=0):
    return datetime(2026, 12, 20, h, m, tzinfo=duels.MSK)


@pytest.fixture()
def clock(monkeypatch):
    box = {"now": at(17, 30)}
    monkeypatch.setattr(duels, "msk_now", lambda: box["now"])
    return box


async def admin_online(w):
    w.user(ADMIN, "Admin")
    w.subscribe(ADMIN)
    await w.say(ADMIN, "/admin")


async def join_flow(w, uid, nick, lane_label):
    await w.press(uid, "d:home")
    await w.press(uid, "d:join")
    if await w.state(uid).get_state() == "d:nick":
        await w.say(uid, nick)
    await w.click(uid, lane_label)
    await w.press(uid, "d:pay")


def test_duel_defaults(world, clock):
    d = duels.ensure_today()
    assert (d["fee"], d["prize"], d["slots"], d["open_time"], d["close_time"]) == (99, 800, 8, "17:00", "19:00")
    assert duels.phase(d) == "open"
    clock["now"] = at(16, 59)
    assert duels.phase(d) == "upcoming"
    clock["now"] = at(19, 0)
    assert duels.phase(d) == "closed"


def test_duel_join_pay_and_duplicates(world, clock):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, B, "Bob")
        # без денег: оплатить нельзя, предлагается пополнение
        await w.press(A, "d:home")
        assert "Взнос: 99" in plain(w.text(A)) and "0/8" in plain(w.text(A)) and "17:00–19:00 МСК" in plain(w.text(A))
        await w.press(A, "d:join")
        await w.say(A, "AliceNick")
        await w.click(A, "Золото")
        assert "Не хватает 99" in plain(w.text(A))
        assert any("Пополнить" in b[0] for b in w.buttons(w.ui_msg(A)))
        await w.press(A, "d:pay")
        assert any("Недостаточно" in (x[0] or "") or "средств" in (x[0] or "") for x in w.answers), w.answers
        assert duels.seats_taken(1) == 0
        # пополнили — платим
        services.adjust_balance(A, 150, "admin", "тест")
        await w.press(A, "d:lanes")
        await w.click(A, "Золото")
        await w.press(A, "d:pay")
        assert "ВЫ ЗАПИСАНЫ" in plain(w.text(A))
        assert services.get_user(A)["balance"] == 51
        assert duels.seats_taken(1) == 1
        # дубль: ни повторного списания, ни второй записи
        with pytest.raises(services.ServiceError):
            duels.join(1, A, "AliceNick", "Мид")
        assert services.get_user(A)["balance"] == 51
        await w.press(A, "d:join")
        assert any("уже зарегистрированы" in (x[0] or "") for x in w.answers)
        # отмена возвращает взнос, повторная отмена невозможна
        await w.press(A, "d:leave")
        await w.press(A, "d:leaveok")
        assert services.get_user(A)["balance"] == 150 and duels.seats_taken(1) == 0
        with pytest.raises(services.ServiceError):
            duels.leave(1, A)
        # после отмены можно записаться снова, ровно одна запись и один взнос
        duels.join(1, A, "AliceNick", "Золото")
        assert services.get_user(A)["balance"] == 51
        txs = db.rows("SELECT kind FROM transactions WHERE user_id=? AND kind LIKE 'duel%'", (A,))
        assert [t["kind"] for t in txs] == ["duel_fee", "duel_refund", "duel_fee"]
        # бот B с нулевым балансом не может записаться напрямую
        with pytest.raises(services.ServiceError):
            duels.join(1, B, "BobNick", "Мид")

    run(go())


def test_duel_window_slots_and_validation(world, clock):
    w = world

    async def go():
        for uid, n in ((A, "Alice"), (B, "Bob"), (C, "Carl")):
            await onboard(w, uid, n)
            services.adjust_balance(uid, 500, "admin", "тест")
        d = duels.ensure_today()
        clock["now"] = at(16, 0)
        with pytest.raises(services.ServiceError, match="ещё не началась"):
            duels.join(d["id"], A, "AliceNick", "Золото")
        clock["now"] = at(19, 1)
        with pytest.raises(services.ServiceError, match="закрыта"):
            duels.join(d["id"], A, "AliceNick", "Золото")
        assert services.get_user(A)["balance"] == 500
        clock["now"] = at(18, 0)
        with pytest.raises(services.ServiceError):
            duels.join(d["id"], A, "A", "Золото")                 # короткий ник
        with pytest.raises(services.ServiceError):
            duels.join(d["id"], A, "AliceNick", "Космос")          # неизвестная линия
        assert services.get_user(A)["balance"] == 500
        # лимит мест: 2 места -> третий не пройдёт и не теряет деньги
        db.execute("UPDATE duels SET slots=2 WHERE id=?", (d["id"],))
        duels.join(d["id"], A, "AliceNick", "золото")
        duels.join(d["id"], B, "BobNick", "mid")
        with pytest.raises(services.ServiceError, match="заняты"):
            duels.join(d["id"], C, "CarlNick", "Лес")
        assert services.get_user(C)["balance"] == 500
        assert duels.entry_of(d["id"], B)["lane"] == "Мид"

    run(go())


def test_duel_admin_results_cancel_dq(world, clock):
    w = world

    async def go():
        for uid, n in ((A, "Alice"), (B, "Bob"), (C, "Carl")):
            await onboard(w, uid, n)
            services.adjust_balance(uid, 300, "admin", "тест")
        await admin_online(w)
        d = duels.ensure_today()
        did = d["id"]
        for uid, nick, lane in ((A, "AliceNick", "Золото"), (B, "BobNick", "Мид"), (C, "CarlNick", "Лес")):
            duels.join(did, uid, nick, lane)
        # админка открывается и показывает турнир
        await w.press(ADMIN, "a:duels")
        assert "ТУРНИР 1V1" in plain(w.text(ADMIN)) and "3/8" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:dpl:%d" % did)
        assert "AliceNick" in plain(w.text(ADMIN)) and "CarlNick" in plain(w.text(ADMIN))
        # пока запись идёт, победителя внести нельзя
        await w.press(ADMIN, "a:dw:%d" % did)
        assert any("Закройте" in (x[0] or "") or "идёт" in (x[0] or "") for x in w.answers), w.answers
        await w.press(ADMIN, "a:dwinok:%d:%d" % (did, A))
        assert duels.get_duel(did)["status"] == "active"
        # дисквалификация Карла
        await w.press(ADMIN, "a:ddq:%d:%d" % (did, C))
        await w.say(ADMIN, "читы")
        assert duels.entry_of(did, C)["status"] == "dq"
        assert "читы" in plain(w.last(C).text) and services.get_user(C)["balance"] == 201
        with pytest.raises(services.ServiceError):
            duels.join(did, C, "CarlNick", "Лес")                  # дисквалифицированный не может записаться снова
        # закрываем регистрацию и вносим победителя
        await w.press(ADMIN, "a:dreg:%d:closed" % did)
        await w.press(ADMIN, "a:dw:%d" % did)
        labels = " ".join(b[0] for b in w.buttons(w.ui_msg(ADMIN)))
        assert "AliceNick" in labels and "BobNick" in labels and "CarlNick" not in labels
        await w.press(ADMIN, "a:dwin:%d:%d" % (did, B))
        await w.press(ADMIN, "a:dwinok:%d:%d" % (did, B))
        u = services.get_user(B)
        assert u["balance"] == 201 + 800 and (u["tournaments"], u["wins"], u["prize_total"]) == (1, 1, 800)
        assert services.get_user(A)["tournaments"] == 1 and services.get_user(A)["wins"] == 0
        assert services.get_user(C)["tournaments"] == 0
        assert "ВЫ ПОБЕДИЛИ" in plain(w.last(B).text) and "ИТОГИ" in plain(w.last(A).text)
        # повторно результат внести нельзя, деньги не начисляются второй раз
        with pytest.raises(services.ServiceError):
            duels.set_winner(did, B, ADMIN)
        assert services.get_user(B)["balance"] == 1001
        with pytest.raises(services.ServiceError):
            duels.cancel_duel(did, ADMIN)

    run(go())


def test_duel_cancel_refunds(world, clock):
    w = world

    async def go():
        for uid, n in ((A, "Alice"), (B, "Bob")):
            await onboard(w, uid, n)
            services.adjust_balance(uid, 200, "admin", "тест")
        await admin_online(w)
        did = duels.ensure_today()["id"]
        duels.join(did, A, "AliceNick", "Золото")
        duels.join(did, B, "BobNick", "Мид")
        assert services.get_user(A)["balance"] == 101
        await w.press(ADMIN, "a:dcx:%d" % did)
        await w.press(ADMIN, "a:dcxok:%d" % did)
        assert services.get_user(A)["balance"] == 200 and services.get_user(B)["balance"] == 200
        assert "ТУРНИР ОТМЕНЁН" in plain(w.last(A).text)
        with pytest.raises(services.ServiceError):
            duels.cancel_duel(did, ADMIN)                          # второй возврат невозможен
        assert services.get_user(A)["balance"] == 200

    run(go())


def test_duel_admin_settings_and_close_notice(world, clock):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        services.adjust_balance(A, 500, "admin", "тест")
        await admin_online(w)
        await w.press(ADMIN, "a:dset")
        await w.press(ADMIN, "a:dsk:fee")
        await w.say(ADMIN, "150")
        await w.press(ADMIN, "a:dsk:prize")
        await w.say(ADMIN, "1000")
        await w.press(ADMIN, "a:dsk:close")
        await w.say(ADMIN, "20:30")
        st = duels.settings()
        assert (st["fee"], st["prize"], st["close"]) == (150, 1000, "20:30")
        d = duels.ensure_today()
        assert (d["fee"], d["prize"], d["close_time"]) == (150, 1000, "20:30")      # на сегодня применилось, записей нет
        await w.press(ADMIN, "a:dsk:open")
        await w.say(ADMIN, "21:00")                                                 # открытие позже закрытия — отказ
        assert duels.settings()["open"] == "17:00"
        duels.join(d["id"], A, "AliceNick", "Золото")
        await w.press(ADMIN, "a:dsk:fee")
        await w.say(ADMIN, "50")
        assert duels.ensure_today()["fee"] == 150                                   # у турнира с участниками условия не меняются
        # уведомление о закрытии записи отправляется один раз
        assert await scheduler.duel_notices() == 0
        clock["now"] = at(20, 31)
        n_before = len(w.bot.outbox)
        assert await scheduler.duel_notices() == 1
        assert await scheduler.duel_notices() == 0
        sent = [m for m in w.bot.outbox[n_before:]]
        assert any(m.chat_id == ADMIN and "ЗАПИСЬ ЗАКРЫТА" in plain(m.text) for m in sent)
        assert any(m.chat_id == A and "ЗАПИСЬ ЗАКРЫТА" in plain(m.text) for m in sent)

    run(go())


# ───────────────────────── пополнение ─────────────────────────

async def make_topup(w, uid, amount):
    await w.press(uid, "b:topup")
    await w.say(uid, str(amount))
    return db.row("SELECT * FROM payment_requests WHERE user_id=? ORDER BY id DESC", (uid,))


def test_topup_manual_requisites_and_no_double_credit(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await admin_online(w)
        # сумма проверяется
        await w.press(A, "b:topup")
        await w.say(A, "abc")
        assert "Не получилось принять сумму" in plain(w.text(A))
        await w.say(A, "10")
        assert "Не получилось принять сумму" in plain(w.text(A))
        await w.say(A, "500")
        p = db.row("SELECT * FROM payment_requests WHERE user_id=?", (A,))
        assert p["amount"] == 500 and p["status"] == "pending"
        assert "5 мин" in plain(w.text(A))
        card = w.last(ADMIN)
        assert "ПОПОЛНЕНИЕ" in plain(card.text) and "500" in plain(card.text)
        # вторая заявка, пока первая открыта, невозможна
        await w.press(A, "b:topup")
        assert "ЗАЯВКА #%d" % p["id"] in plain(w.text(A))
        assert db.scalar("SELECT COUNT(*) FROM payment_requests WHERE user_id=?", (A,)) == 1
        # админ отправляет реквизиты вручную
        await w.press(ADMIN, "a:rsend:%d" % p["id"], card)
        await w.say(ADMIN, "Сбербанк 2202 0000 0000 0000 Иван И.")
        assert services.get_payment(p["id"])["status"] == "details"
        assert "2202 0000 0000 0000" in plain(w.last(A).text) and "Я оплатил" in " ".join(b[0] for b in w.buttons(w.last(A)))
        # второй админ/таймер уже не могут отправить реквизиты повторно
        with pytest.raises(services.ServiceError):
            services.send_requisites(p["id"], "другие реквизиты", "auto")
        # пользователь платит; повторное нажатие безопасно
        await w.press(A, "b:paid:%d" % p["id"])
        await w.press(A, "b:paid:%d" % p["id"])
        assert services.get_payment(p["id"])["status"] == "paid"
        assert services.get_user(A)["balance"] == 0               # без подтверждения админа деньги не зачисляются
        await w.press(ADMIN, "a:pry:%d" % p["id"])
        await w.press(ADMIN, "a:pryok:%d" % p["id"])
        assert services.get_user(A)["balance"] == 500
        # повторное подтверждение/зачисление невозможно
        await w.press(ADMIN, "a:pryok:%d" % p["id"])
        assert any("уже обработана" in (x[0] or "") for x in w.answers), w.answers
        with pytest.raises(services.ServiceError):
            services.resolve_payment(p["id"], ADMIN, True)
        assert services.get_user(A)["balance"] == 500
        assert db.scalar("SELECT COUNT(*) FROM transactions WHERE user_id=? AND kind='topup'", (A,)) == 1
        # можно создать новую заявку после завершения прошлой
        p2 = await make_topup(w, A, 100)
        assert p2["id"] != p["id"] and p2["status"] == "pending"

    run(go())


def test_topup_timer_gives_random_requisites(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, B, "Bob")
        await admin_online(w)
        pa = await make_topup(w, A, 300)
        # прошло меньше 5 минут: ничего не происходит
        assert await scheduler.topup_timer() == 0
        assert services.get_payment(pa["id"])["status"] == "pending"
        # прошло 6 минут, пул пуст: админам один раз приходит предупреждение, заявка остаётся
        old = (datetime.now() - timedelta(minutes=6)).isoformat(timespec="seconds")
        db.execute("UPDATE payment_requests SET created_at=? WHERE id=?", (old, pa["id"]))
        n0 = len(w.bot.outbox)
        assert await scheduler.topup_timer() == 0
        assert await scheduler.topup_timer() == 0
        alerts = [m for m in w.bot.outbox[n0:] if m.chat_id == ADMIN and "НЕТ РЕКВИЗИТОВ" in plain(m.text)]
        assert len(alerts) == 1
        assert services.get_payment(pa["id"])["status"] == "pending"
        # добавляем реквизиты через админку (две записи, одну выключаем)
        await w.press(ADMIN, "a:req")
        await w.press(ADMIN, "a:radd")
        await w.say(ADMIN, "Сбер Иван")
        await w.say(ADMIN, "Сбербанк 2202 1111 1111 1111 Иван И.")
        await w.press(ADMIN, "a:radd")
        await w.say(ADMIN, "Тинькофф Пётр")
        await w.say(ADMIN, "Тинькофф 5536 2222 2222 2222 Пётр П.")
        off = services.list_requisites()[1]["id"]
        await w.press(ADMIN, "a:rtog:%d" % off)
        assert [r["active"] for r in services.list_requisites()] == [1, 0]
        # теперь таймер выдаёт реквизиты из пула — только активные
        assert await scheduler.topup_timer() == 1
        p = services.get_payment(pa["id"])
        assert p["status"] == "details" and p["requisites_by"] == "auto"
        assert "2202 1111 1111 1111" in plain(w.last(A).text) and "5536" not in plain(w.last(A).text)
        assert await scheduler.topup_timer() == 0                 # повторно не выдаёт
        assert services.list_requisites()[0]["used"] == 1
        # админ после таймера отправить реквизиты уже не может
        await w.press(ADMIN, "a:rsend:%d" % pa["id"])
        assert any("уже отправлены" in (x[0] or "") for x in w.answers), w.answers
        # а если админ успел первым — таймер ничего не ломает
        pb = await make_topup(w, B, 200)
        services.send_requisites(pb["id"], "Реквизиты админа 1234 5678", "admin", ADMIN)
        db.execute("UPDATE payment_requests SET created_at=? WHERE id=?", (old, pb["id"]))
        assert await scheduler.topup_timer() == 0
        assert services.get_payment(pb["id"])["requisites_by"].startswith("admin")

    run(go())


def test_topup_decline_and_cancel(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await admin_online(w)
        p = await make_topup(w, A, 200)
        await w.press(A, "b:tcx:%d" % p["id"])
        await w.press(A, "b:tcxok:%d" % p["id"])
        assert services.get_payment(p["id"])["status"] == "cancelled"
        p = await make_topup(w, A, 250)
        services.send_requisites(p["id"], "Реквизиты 1111 2222", "admin", ADMIN)
        await w.press(ADMIN, "a:prn:%d" % p["id"])
        await w.say(ADMIN, "Платёж не найден")
        assert services.get_payment(p["id"])["status"] == "declined"
        assert "Платёж не найден" in plain(w.last(A).text) and services.get_user(A)["balance"] == 0
        with pytest.raises(services.ServiceError):
            services.resolve_payment(p["id"], ADMIN, True)         # отклонённую нельзя зачислить
        assert services.get_user(A)["balance"] == 0

    run(go())


def test_admin_extra_screens_open(world, clock):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await admin_online(w)
        for d in ("a:home", "a:duels", "a:dset", "a:duell:0", "a:req", "a:lfg:0", "a:rev:0", "a:pay:0"):
            await w.press(ADMIN, d)
        await w.press(A, "rv:home")
        assert "ОТЗЫВЫ" in plain(w.text(A))
        names = [b[0] for b in w.buttons(w.ui_msg(A))]
        await w.press(A, "home")
        assert any("Отзывы" in b[0] for b in w.buttons(w.ui_msg(A)))

    run(go())
