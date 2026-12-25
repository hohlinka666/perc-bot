"""Магазин алмазов (общий баланс) и главные админы разделов."""
from types import SimpleNamespace

from perc import config, roles, services, shop, shopbot
from tests.fakes import FakeBot, FakeState
from tests.test_flows import A, ADMIN, onboard, plain, run

HEAD = 1001


def press(uid, data, state):
    async def answer(*a, **k):
        pass
    msg = SimpleNamespace(chat=SimpleNamespace(id=uid), message_id=1, photo=None)
    return shopbot.on_callback(SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, username="u", full_name="U"),
                                               message=msg, answer=answer), state)


def say(uid, text, state):
    return shopbot.on_message(SimpleNamespace(text=text, from_user=SimpleNamespace(id=uid, username="u", full_name="U"),
                                              chat=SimpleNamespace(id=uid)), state)


def test_shared_balance_buy_and_refund(world, monkeypatch):
    w = world
    bot = FakeBot()
    monkeypatch.setattr(shop, "bot", bot)
    monkeypatch.setattr(config, "SHOP_ADMIN_IDS", {HEAD})
    seen = lambda uid: "\n".join(plain(m.text) for m in bot.outbox if m.chat_id == uid)

    async def go():
        await onboard(w, A, "Alice")
        services.adjust_balance(A, 500, "admin", "test")
        st, adm = FakeState(), FakeState()
        await say(A, "/start", st)
        assert "МОЙ ПРОФИЛЬ" in seen(A) and "500" in seen(A)
        await press(A, "s:add", st)                      # игрок не может добавлять товары
        await say(A, "1 | 1", st)
        assert shop.items() == []
        await press(HEAD, "s:add", adm)
        await say(HEAD, "86 | 99\n172 | 190", adm)
        iid = shop.items()[0]["id"]
        await press(A, f"s:item:{iid}", st)
        await say(A, "123456789 (1234)", st)
        await press(A, "s:pay", st)
        await press(A, "s:pay", st)                      # двойное нажатие
        assert services.get_user(A)["balance"] == 401 and len(shop.open_orders()) == 1
        assert "ЗАКАЗ #1" in seen(HEAD) and "ЗАКАЗ #1" not in seen(ADMIN)
        await w.press(A, "b:home")                       # тот же баланс в основном боте
        assert "401" in plain(w.text(A))
        await press(HEAD, "s:rej:1", adm)
        await say(HEAD, "нет в наличии", adm)
        await press(HEAD, "s:done:1", adm)               # повторно обработать нельзя
        assert services.get_user(A)["balance"] == 500 and shop.order(1)["status"] == "rejected"

    run(go())


def test_section_heads(world, monkeypatch):
    w = world
    monkeypatch.setattr(config, "CASINO_ADMIN_IDS", {HEAD})
    monkeypatch.setattr(config, "TOURNEY_ADMIN_IDS", {ADMIN})

    async def go():
        await onboard(w, ADMIN, "Adm")
        await onboard(w, HEAD, "Head")
        for uid, casino_ok in ((HEAD, True), (ADMIN, False)):
            await w.say(uid, "/admin")
            names = " ".join(b[0] for b in w.buttons(w.ui_msg(uid)))
            assert ("Казино" in names) is casino_ok and ("Турниры" in names) is not casino_ok
        ans = await w.press(ADMIN, "a:cs")
        assert "другой администратор" in ans[0][0]
        ans = await w.press(HEAD, "a:tours:0")
        assert "другой администратор" in ans[0][0]
        assert roles.recipients("casino") == [HEAD] and roles.recipients("tourney") == [ADMIN]
        assert roles.recipients(None) == [ADMIN, HEAD]

    run(go())
