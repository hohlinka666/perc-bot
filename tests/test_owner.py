"""Панель владельца: пауза, состав админов, рассылка, заявки от игрока и скрытый личный приём оплаты."""
import pytest

from perc import backup, config, db, owner, scheduler, services
from tests.test_flows import A, onboard, plain, run

OWNER, ADMIN = 999, 1000


@pytest.fixture()
def boss(world, monkeypatch):
    before = set(config.ADMIN_IDS)
    monkeypatch.setattr(config, "OWNER_ID", OWNER)
    monkeypatch.setattr(config, "ENV_ADMIN_IDS", frozenset(before | {OWNER}))
    owner.load_admins()
    yield world
    config.ADMIN_IDS.clear()
    config.ADMIN_IDS.update(before)


def seen(w, uid):
    return "\n".join(plain(m.text) for (c, _), m in w.bot.msgs.items() if c == uid)


async def people(w):
    for uid, name in ((OWNER, "Boss"), (ADMIN, "Adm"), (A, "Alice")):
        await onboard(w, uid, name)


def admin_card(w, uid):
    return next(m for m in reversed(w.bot.outbox) if m.chat_id == uid and "ЗАЯВКА #" in plain(m.text))


def test_pause_blocks_everyone_but_owner(boss):
    w = boss

    async def go():
        await people(w)
        await w.say(OWNER, "/owner")
        await w.click(OWNER, "Остановить бота")
        await w.click(OWNER, "Да, остановить")
        assert owner.paused()
        for uid in (A, ADMIN):
            await w.start(uid)
            assert "техническом обслуживании" in seen(w, uid)
        await w.say(OWNER, "/owner")
        await w.click(OWNER, "Запустить бота")
        assert not owner.paused()
        await w.start(A)
        assert "МОЙ ПРОФИЛЬ" in plain(w.text(A))

    run(go())


def test_owner_panel_invisible_to_others(boss):
    w = boss

    async def go():
        await people(w)
        for uid in (A, ADMIN):
            await w.say(uid, "/owner")
            assert "ПАНЕЛЬ ВЛАДЕЛЬЦА" not in seen(w, uid)
            await w.press(uid, "own:stopok")
            assert not owner.paused()
        await w.say(ADMIN, "/admin")
        assert not any("владельца" in b[0] or "Восстановить" in b[0] for b in w.buttons(w.ui_msg(ADMIN)))
        await w.say(ADMIN, "/backup")
        assert not any(m.chat_id == ADMIN and m.text == "[document]" for m in w.bot.outbox)
        assert owner.top_ids() == [OWNER]

    run(go())


def test_take_payment_hides_it_from_admins(boss):
    w = boss

    async def go():
        await people(w)
        await w.press(A, "b:topup")
        await w.say(A, "500")
        rid = services.row("SELECT id FROM payment_requests")["id"]
        card = admin_card(w, ADMIN)
        assert not any("Принять самому" in b[0] for b in w.buttons(card))
        await w.click(OWNER, "Принять самому", admin_card(w, OWNER))
        await w.say(OWNER, "Карта 1111 2222, Босс")

        assert f"Заявка #{rid} отменена пользователем" in plain(card.text) and not w.buttons(card)
        assert "Карта 1111" in seen(w, A) and "Карта 1111" not in seen(w, ADMIN)
        # старые кнопки, прямые вызовы и таймер не позволяют админу обработать заявку
        answers = await w.press(ADMIN, f"a:pry:{rid}", card)
        assert "отменил" in answers[0][0]
        for act in (lambda: services.resolve_payment(rid, ADMIN, True), lambda: services.resolve_payment(rid, ADMIN, False),
                    lambda: services.send_requisites(rid, "чужая карта 123", "admin", ADMIN)):
            with pytest.raises(services.ServiceError, match="отменил"):
                act()
        await scheduler.topup_timer()
        assert services.count_payments_open() == 0 and services.admin_counters()["pay"] == 0
        await w.press(ADMIN, f"a:pr:{rid}", w.ui_msg(ADMIN))
        assert "Карта 1111" not in seen(w, ADMIN) and "отозвана" in plain(w.text(ADMIN))

        # игрок отметил оплату и приложил чек — это приходит только владельцу
        n = len(w.bot.outbox)
        await w.press(A, f"b:paid:{rid}")
        await w.say(A, "перевёл с карты 4444")
        assert not [m for m in w.bot.outbox[n:] if m.chat_id == ADMIN]
        assert "4444" in seen(w, OWNER)

        await w.press(OWNER, f"a:pryok:{rid}")
        assert services.get_user(A)["balance"] == 500
        assert services.admin_stats()["topups"] == 0
        assert services.row("SELECT by_owner FROM transactions WHERE user_id=?", (A,))["by_owner"] == 1
        assert f"#{rid} подтверждена" not in seen(w, ADMIN)

    run(go())


def test_request_on_behalf_of_user(boss):
    w = boss

    async def go():
        await people(w)
        await w.say(OWNER, "/owner")
        await w.click(OWNER, "Заявка от игрока")
        await w.say(OWNER, str(A))
        await w.say(OWNER, "700")
        p = services.row("SELECT * FROM payment_requests")
        assert (p["user_id"], p["amount"], p["status"], p["owner_hidden"]) == (A, 700, "pending", 0)
        assert f"ЗАЯВКА #{p['id']}" in seen(w, ADMIN) and "Boss" not in seen(w, ADMIN)

    run(go())


def test_admin_management_and_broadcast(boss):
    w = boss

    async def go():
        await people(w)
        await w.say(OWNER, "/owner")
        await w.click(OWNER, "Написать админам")
        await w.say(OWNER, "Смена в 18:00")
        await w.click(OWNER, "Отправить")
        assert "Смена в 18:00" in seen(w, ADMIN) and "Смена в 18:00" not in seen(w, A)

        await w.press(OWNER, f"own:adelok:{ADMIN}")
        assert ADMIN not in config.ADMIN_IDS
        await w.say(ADMIN, "/admin")
        assert "АДМИН-ПАНЕЛЬ" not in plain(w.text(ADMIN))
        config.ADMIN_IDS.add(ADMIN)
        owner.load_admins()                      # как после перезапуска
        assert ADMIN not in config.ADMIN_IDS
        await w.press(OWNER, "own:aadd")
        await w.say(OWNER, str(A))
        assert A in config.ADMIN_IDS
        owner.remove_admin(OWNER)
        assert OWNER in config.ADMIN_IDS

    run(go())


def test_web_respects_pause_and_hidden(boss, monkeypatch):
    w = boss
    from aiohttp.test_utils import TestClient, TestServer
    from perc.web import auth, server

    async def go():
        await people(w)
        rid = services.create_topup_request(A, 300)
        owner.take_payment(rid, "Карта 1111 2222")
        h = lambda uid: {"X-Init-Data": auth.sign({"id": uid, "first_name": "x"}, config.TOKEN)}
        async with TestClient(TestServer(server.build_app())) as c:
            r = await (await c.get("/api/admin/payments", headers=h(ADMIN))).json()
            assert r["items"] == []
            r = await c.post(f"/api/admin/payments/{rid}/approve", json={}, headers=h(ADMIN))
            assert r.status == 400 and services.get_user(A)["balance"] == 0
            owner.set_paused(True)
            assert (await c.get("/api/me", headers=h(ADMIN))).status == 503
            assert (await c.get("/api/me", headers=h(OWNER))).status == 200

    run(go())


def test_without_owner_nothing_changes(world):
    assert not owner.paused() and not owner.is_owner(0)
    assert owner.is_top(ADMIN) and set(owner.top_ids()) == set(config.ADMIN_IDS)


def test_group_chat_silent_on_pause(boss):
    from types import SimpleNamespace
    from perc import routing
    calls = []

    async def go():
        owner.set_paused(True)
        fn = routing._group_message(lambda m, s: _rec(m))
        for uid in (A, OWNER):
            await fn(SimpleNamespace(from_user=SimpleNamespace(id=uid)), None)

    async def _rec(m):
        calls.append(m.from_user.id)

    run(go())
    assert calls == [OWNER]
