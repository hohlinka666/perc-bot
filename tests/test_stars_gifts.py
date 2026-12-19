"""Оплата звёздами (автозачисление, защита от дублей) и подарки/NFT (профиль задаёт админ, зачисление вручную)."""
from types import SimpleNamespace

import pytest

from perc import db, routing, services, stars
from tests.test_flows import ADMIN, A, onboard, plain, run


def pay_msg(uid, user, n, rub, charge="ch1"):
    sp = SimpleNamespace(currency="XTR", total_amount=n, invoice_payload=f"stars:{n}:{rub}", telegram_payment_charge_id=charge)
    return SimpleNamespace(from_user=user, successful_payment=sp, text=None, photo=None, chat=SimpleNamespace(id=uid, type="private"), message_id=999)


async def deliver_payment(w, uid, n, rub, charge="ch1"):
    await routing.PAYMENT_ROUTES[0](pay_msg(uid, w.users[uid], n, rub, charge), w.state(uid))


def test_stars_invoice_and_single_credit(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        stars.set_rate("1.5")
        await w.press(A, "b:home")
        await w.click(A, "Оплатить звёздами")
        assert "1 ⭐ = 1.5 ₽" in plain(w.text(A))
        await w.press(A, "st:buy:100")
        inv = w.bot.invoices[-1]
        assert inv["currency"] == "XTR" and inv["prices"][0]["amount"] == 100 and inv["payload"] == "stars:100:150.0"
        await deliver_payment(w, A, 100, 150.0)
        assert services.get_user(A)["balance"] == 150.0
        await deliver_payment(w, A, 100, 150.0)                      # повторная доставка того же платежа
        assert services.get_user(A)["balance"] == 150.0
        assert db.scalar("SELECT COUNT(*) FROM star_payments") == 1
        # своё количество и проверка минимума
        await w.press(A, "b:stars")
        await w.say(A, "3")
        assert "Минимум" in plain(w.text(A))
        await w.say(A, "40")
        assert w.bot.invoices[-1]["prices"][0]["amount"] == 40

    run(go())


def test_stars_precheckout_and_disabled(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        res = {}

        async def answer(ok, error_message=None):
            res["ok"], res["err"] = ok, error_message

        q = SimpleNamespace(invoice_payload="stars:100:100.0", currency="XTR", total_amount=100, from_user=w.users[A], answer=answer)
        await routing.PRECHECKOUT_ROUTES[0](q)
        assert res["ok"] is True
        q.total_amount = 5                                          # сумма не совпадает со счётом
        await routing.PRECHECKOUT_ROUTES[0](q)
        assert res["ok"] is False
        stars.toggle("stars")
        q.total_amount = 100
        await routing.PRECHECKOUT_ROUTES[0](q)
        assert res["ok"] is False
        await w.press(A, "b:stars")
        assert any("отключена" in (x[0] or "") for x in w.answers)

    run(go())


def test_gift_flow_admin_profile_and_credit(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        w.user(ADMIN, "Admin")
        w.subscribe(ADMIN)
        # профиль не задан — раздел недоступен
        await w.press(A, "b:home")
        await w.press(A, "b:gifts")
        assert any("не настроен" in (x[0] or "") for x in w.answers)
        # админ задаёт профиль
        await w.say(ADMIN, "/admin")
        await w.click(ADMIN, "Звёзды и подарки")
        assert "не задан" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:sgp")
        await w.say(ADMIN, "not a profile!")
        assert "Отправьте профиль" in plain(w.text(ADMIN))
        await w.say(ADMIN, "https://t.me/perc_gifts")
        assert stars.gift_profile() == "@perc_gifts"
        # пользователь видит профиль и подаёт заявку
        await w.press(A, "b:gifts")
        assert "@perc_gifts" in plain(w.text(A))
        await w.press(A, "gf:new")
        await w.say(A, "x")
        assert "Опишите подарок" in plain(w.text(A))
        await w.say(A, "https://t.me/nft/PlushPepe-1234")
        card = w.last(ADMIN)
        assert "ПОДАРОК #1" in plain(card.text) and "PlushPepe" in plain(card.text)
        # повторная заявка, пока первая на проверке, невозможна
        await w.press(A, "b:gifts")
        assert not any("Я отправил" in b[0] for b in w.buttons(w.ui_msg(A)))
        # админ зачисляет
        await w.press(ADMIN, "a:gok:1", card)
        await w.say(ADMIN, "abc")
        assert services.get_user(A)["balance"] == 0
        await w.say(ADMIN, "1 200")
        assert services.get_user(A)["balance"] == 1200
        assert "ПОДАРОК ЗАЧИСЛЕН" in plain(w.last(A).text)
        with pytest.raises(services.ServiceError):
            stars.resolve_gift(1, ADMIN, True, 500)                  # второй раз не зачисляется
        assert services.get_user(A)["balance"] == 1200

    run(go())


def test_gift_decline_and_toggle(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        w.user(ADMIN, "Admin")
        w.subscribe(ADMIN)
        stars.set_gift_profile("@perc_gifts")
        gid = stars.create_gift(A, "обычный подарок", None)
        g = stars.resolve_gift(gid, ADMIN, False, note="не нашли подарок")
        assert g["status"] == "declined" and services.get_user(A)["balance"] == 0
        stars.toggle("gifts")
        with pytest.raises(services.ServiceError):
            stars.create_gift(A, "ещё подарок", None)

    run(go())
