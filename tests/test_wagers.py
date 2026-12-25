"""Дуэль на деньги: ставки, судья-админ, выплата, возвраты, права."""
import pytest

from perc import services, wagers as wg
from tests.test_flows import ADMIN, onboard, plain, run

A, B, C = 3001, 3002, 3003
ADMIN2 = 1001


def bal(uid):
    return services.get_user(uid)["balance"]


@pytest.fixture()
def pl(world):
    for uid in (A, B, C):
        services.upsert_user(uid, f"u{uid}", f"Игрок{uid}")
        services.adjust_balance(uid, 1000, "admin", "тест")
    for uid in (ADMIN, ADMIN2):
        services.upsert_user(uid, f"adm{uid}", f"Админ{uid}")
    return world


# ───────────── логика ─────────────

def test_full_cycle_pays_winner_minus_fee(pl):
    wid = wg.create(A, 100, "Alpha")
    assert bal(A) == 900                                   # ставка удержана сразу
    wg.join(wid, B, "Beta")
    assert bal(B) == 900
    with pytest.raises(services.ServiceError):             # без судьи результат внести нельзя
        wg.finish(wid, ADMIN, A)
    wg.take(wid, ADMIN)
    w = wg.finish(wid, ADMIN, B)
    assert w["payout"] == 180 and bal(B) == 900 + 180 and bal(A) == 900
    with pytest.raises(services.ServiceError):             # повторная выплата невозможна
        wg.finish(wid, ADMIN, B)
    with pytest.raises(services.ServiceError):
        wg.cancel_by_admin(wid, ADMIN)
    assert bal(A) + bal(B) == 1980          # 2000 − банк 200 + выплата 180: комиссия 20 осталась у сервиса
    assert wg.stats()["fees"] == 20


def test_only_judge_decides_and_winner_must_be_player(pl):
    wid = wg.create(A, 100, "Alpha")
    wg.join(wid, B, "Beta")
    wg.take(wid, ADMIN)
    with pytest.raises(services.ServiceError):
        wg.take(wid, ADMIN2)                               # второй судья не нужен
    with pytest.raises(services.ServiceError):
        wg.finish(wid, ADMIN2, A)                          # чужой админ не вносит результат
    with pytest.raises(services.ServiceError):
        wg.finish(wid, ADMIN, C)                           # победитель — только из двух игроков
    assert bal(A) == 900 and bal(B) == 900 and bal(C) == 1000


def test_cancel_refunds_everyone_fully(pl):
    wid = wg.create(A, 100, "Alpha")
    wg.cancel_open(wid, A)
    assert bal(A) == 1000
    with pytest.raises(services.ServiceError):
        wg.cancel_open(wid, A)                             # второй раз вернуть нельзя
    wid = wg.create(A, 100, "Alpha")
    wg.join(wid, B, "Beta")
    wg.take(wid, ADMIN)
    wg.cancel_by_admin(wid, ADMIN, "тест")
    assert bal(A) == 1000 and bal(B) == 1000


def test_rules_of_entry(pl):
    wid = wg.create(A, 100, "Alpha")
    with pytest.raises(services.ServiceError):
        wg.create(A, 100, "Alpha")                         # один матч за раз
    with pytest.raises(services.ServiceError):
        wg.join(wid, A, "Alpha")                           # против себя нельзя
    wg.join(wid, B, "Beta")
    with pytest.raises(services.ServiceError):
        wg.join(wid, C, "Gamma")                           # вызов уже занят
    with pytest.raises(services.ServiceError):
        wg.create(C, 10, "Gamma")                          # ниже минимальной ставки
    with pytest.raises(services.ServiceError):
        wg.create(C, 999999, "Gamma")                      # выше максимальной
    services.adjust_balance(C, -990, "admin", "тест")
    with pytest.raises(services.ServiceError):
        wg.create(C, 100, "Gamma")                         # не хватает денег
    assert bal(C) == 10


def test_expiry_returns_stakes(pl, monkeypatch):
    wid = wg.create(A, 100, "Alpha")
    assert wg.expire() == []
    monkeypatch.setattr(wg, "OPEN_TTL", -1)
    assert [w["id"] for w in wg.expire()] == [wid] and bal(A) == 1000
    wid = wg.create(A, 100, "Alpha")
    wg.join(wid, B, "Beta")
    monkeypatch.setattr(wg, "JUDGE_TTL", -1)
    assert len(wg.expire()) == 1 and bal(A) == 1000 and bal(B) == 1000
    assert wg.expire() == []                               # повторно ничего не возвращается


def test_fee_and_limits_settings(pl):
    assert wg.set_fee("5") == 5 and wg.prize(100, 5) == 190
    with pytest.raises(services.ServiceError):
        wg.set_fee("99")
    assert wg.set_limits("20 | 300") == (20, 300)
    with pytest.raises(services.ServiceError):
        wg.set_limits("300 | 20")
    wid = wg.create(A, 100, "Alpha")
    wg.set_fee("30")                                        # смена комиссии не задевает уже созданный вызов
    assert wg.get(wid)["fee_pct"] == 5


# ───────────── экраны ─────────────

def test_ui_flow_with_admin_judge(pl):
    w = pl

    async def go():
        for uid, name in ((A, "Alice"), (B, "Bob"), (ADMIN, "Root")):
            await onboard(w, uid, name)
        await w.press(A, "wg:home")
        assert "ДУЭЛЬ НА ДЕНЬГИ" in plain(w.text(A))
        await w.press(A, "wg:n:100")
        assert "ник" in plain(w.text(A)).lower()          # ника нет в профиле — бот спрашивает
        await w.say(A, "AlphaML")
        assert "СОЗДАТЬ ВЫЗОВ" in plain(w.text(A)) and "180" in plain(w.text(A))
        await w.press(A, "wg:c:100")
        assert "ВЫЗОВ СОЗДАН" in plain(w.text(A)) and bal(A) == 900
        # соперник видит вызов в списке и принимает
        await w.press(B, "wg:home")
        data, _ = w.find_button(w.ui_msg(B), "AlphaML")
        await w.press(B, data)
        await w.say(B, "BetaML")
        await w.press(B, "wg:y:1")
        assert bal(B) == 900
        assert "Соперник найден".upper() in plain(w.last(A).text).upper()
        card = next(m for m in w.bot.outbox if m.chat_id == ADMIN and "ДУЭЛЬ НА ДЕНЬГИ #1" in plain(m.text))
        assert "AlphaML" in plain(card.text) and "BetaML" in plain(card.text)
        # игрок не может нажать админские кнопки
        await w.press(A, "a:wgt:1")
        assert wg.get(1)["status"] == "matched"
        # админ берёт матч и пишет комнату
        await w.press(ADMIN, "a:wgt:1", card)
        assert wg.get(1)["judge_id"] == ADMIN
        assert "СУДЬЯ НАЗНАЧЕН" in plain(w.last(A).text) and "СУДЬЯ НАЗНАЧЕН" in plain(w.last(B).text)
        await w.press(ADMIN, "a:wgs:1")
        await w.say(ADMIN, "Комната 12345, пароль 777")
        assert "12345" in plain(w.last(A).text) and "12345" in plain(w.last(B).text)
        await w.press(A, "wg:r:1")
        assert "готов" in plain(w.last(ADMIN).text)
        # результат: подтверждение, потом выплата
        await w.press(ADMIN, "a:wgw:1:%d" % B)
        assert "ПОДТВЕРДИТЕ" in plain(w.text(ADMIN)) and bal(B) == 900
        await w.press(ADMIN, "a:wgy:1:%d" % B)
        assert bal(B) == 1080 and wg.get(1)["status"] == "done"
        assert "ПОБЕДА" in plain(w.last(B).text) and "МАТЧ ЗАВЕРШЁН" in plain(w.last(A).text)
        # повторное нажатие не платит второй раз
        await w.press(ADMIN, "a:wgy:1:%d" % B)
        assert bal(B) == 1080

    run(go())


def test_non_admin_cannot_open_admin_screens(pl):
    w = pl

    async def go():
        await onboard(w, A, "Alice")
        wg.create(A, 100, "Alpha")
        await w.press(A, "a:wg")
        assert "АДМИНКА" not in plain(w.text(A))
        await w.press(A, "a:wgf")
        assert wg.fee_pct() == wg.DEFAULT_FEE

    run(go())


def test_admin_hub_and_settings(pl):
    w = pl

    async def go():
        await onboard(w, ADMIN, "Root")
        await w.press(ADMIN, "a:wg")
        assert "ДУЭЛИ НА ДЕНЬГИ" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:wgf")
        await w.say(ADMIN, "12")
        assert wg.fee_pct() == 12
        await w.press(ADMIN, "a:wgo")
        assert not wg.is_enabled()
        with pytest.raises(services.ServiceError):
            wg.create(A, 100, "Alpha")

    run(go())


def test_scheduler_job_refunds_and_notifies(pl, monkeypatch):
    from perc import scheduler
    w = pl

    async def go():
        await onboard(w, A, "Alice")
        wid = wg.create(A, 100, "Alpha")
        monkeypatch.setattr(wg, "OPEN_TTL", -1)
        assert await scheduler.wagers_expire() == 1
        assert bal(A) == 1000 and wg.get(wid)["status"] == "cancelled"
        assert "ДУЭЛЬ ОТМЕНЕНА" in plain(w.last(A).text)

    run(go())
