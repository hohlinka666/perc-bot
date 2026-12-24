"""Пополнение через Crypto Bot: автосчета (API подменён) и ручная проверка по ссылке."""
import pytest

from perc import config, crypto, scheduler, services
from tests.test_flows import A, ADMIN, onboard, plain, run


def test_auto_invoice_credits_once(world, monkeypatch):
    w = world
    monkeypatch.setattr(config, "CRYPTOBOT_TOKEN", "t")
    state = {"status": "active", "payload": None}

    async def fake(method, params):
        if method == "createInvoice":
            assert params["fiat"] == "RUB" and params["amount"] == "500.00"
            state["payload"] = params["payload"]
            return {"invoice_id": 7, "bot_invoice_url": "https://t.me/send?start=IVtest"}
        return {"items": [{"invoice_id": 7, "status": state["status"], "payload": state["payload"]}]}

    monkeypatch.setattr(crypto, "api", fake)

    async def go():
        await onboard(w, A, "Alice")
        await w.press(A, "b:home")
        await w.click(A, "Crypto Bot")
        await w.say(A, "500")
        assert w.find_button(w.ui_msg(A), "Оплатить")[1].endswith("IVtest")
        assert await scheduler.crypto_check() == 0
        state["status"] = "paid"
        assert await scheduler.crypto_check() == 1
        assert await scheduler.crypto_check() == 0
        assert services.get_user(A)["balance"] == 500

    run(go())


def test_manual_link_needs_confirmation(world, monkeypatch):
    w = world
    monkeypatch.setattr(config, "CRYPTOBOT_TOKEN", "")

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, ADMIN, "Admin")
        await w.press(A, "b:crypto")
        await w.say(A, "300")
        assert w.find_button(w.ui_msg(A), "Открыть Crypto Bot")[1] == config.CRYPTOBOT_LINK
        await w.click(A, "Я оплатил")
        await w.say(A, "чек 123")
        assert services.get_user(A)["balance"] == 0
        cid = services.row("SELECT id FROM crypto_payments")["id"]
        await w.press(A, f"cr:ok:{cid}")             # игрок сам себе зачислить не может
        assert services.get_user(A)["balance"] == 0
        await w.press(ADMIN, f"cr:ok:{cid}")
        assert services.get_user(A)["balance"] == 300
        with pytest.raises(services.ServiceError):
            crypto.approve(cid, ADMIN)

    run(go())


def test_only_owner_confirms_link_payments(world, monkeypatch):
    w = world
    monkeypatch.setattr(config, "CRYPTOBOT_TOKEN", "")
    monkeypatch.setattr(config, "OWNER_ID", 999)

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, ADMIN, "Admin")
        p = crypto.claim(A, 300, "чек", None)
        assert crypto.reviewers() == [999]
        await w.press(ADMIN, f"cr:ok:{p['id']}")
        assert services.get_user(A)["balance"] == 0

    run(go())
