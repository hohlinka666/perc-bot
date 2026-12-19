"""Ежедневная рулетка: бесплатная прокрутка (МСК), докрутка пакетами ×1/×5/×10 за баланс, шансы, бюджет, ввод ID, выдача."""
from collections import Counter
from datetime import datetime

import pytest

from perc import casino, db, duels, roulette, services
from perc.handlers import roulette as rh
from tests.test_flows import ADMIN, A, B, C, onboard, plain, run


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(rh, "SPIN_DELAY", 0)


@pytest.fixture()
def clock(monkeypatch):
    box = {"now": datetime(2026, 12, 20, 15, 0, tzinfo=duels.MSK)}
    monkeypatch.setattr(duels, "msk_now", lambda: box["now"])
    return box


def force_prize(monkeypatch, diamonds):
    monkeypatch.setattr(roulette, "_pick", lambda items, left: {"diamonds": diamonds, "weight": 1})


def user(uid, balance=0):
    services.upsert_user(uid, f"u{uid}", f"U{uid}")
    if balance:
        services.adjust_balance(uid, balance, "admin", "тест")


async def admin_online(w):
    w.user(ADMIN, "Admin")
    w.subscribe(ADMIN)
    await w.say(ADMIN, "/admin")


# ───────────── бесплатная прокрутка ─────────────

def test_default_table_sane(world):
    items = roulette.with_chances()
    assert abs(sum(p["chance"] for p in items) - 100) < 1e-9
    assert 0 < roulette.expected_diamonds() < roulette.price()      # алмазов в среднем меньше, чем стоит прокрутка


def test_parse_prizes_validation(world):
    ok = roulette.parse_prizes("0 | 60\n10 | 30\n50 💎 - 10%")
    assert [(p["diamonds"], p["weight"]) for p in ok] == [(0, 60), (10, 30), (50, 10)]
    for bad in ("", "abc", "0 | 50", "5 | 0", "5 | 10\n5 | 20", "5 | x", "\n".join(f"{i+1} | 1" for i in range(13)), "999999999 | 5"):
        with pytest.raises(services.ServiceError):
            roulette.parse_prizes(bad)


def test_one_free_spin_per_day_and_reset_at_midnight_msk(world, clock):
    user(A)
    assert roulette.spin(A)["day"] == "2026-12-20"
    with pytest.raises(services.ServiceError, match="уже использована"):
        roulette.spin(A)
    clock["now"] = datetime(2026, 12, 20, 23, 59, tzinfo=duels.MSK)
    with pytest.raises(services.ServiceError):
        roulette.spin(A)
    assert roulette.seconds_to_next_spin() == 60
    clock["now"] = datetime(2026, 12, 21, 0, 0, tzinfo=duels.MSK)
    assert roulette.spin(A)["day"] == "2026-12-21"
    user(B)
    assert roulette.spin(B)["day"] == "2026-12-21"


def test_unique_index_only_limits_free(world, clock):
    user(A)
    roulette.spin(A)
    with pytest.raises(Exception):
        db.execute("INSERT INTO roulette_spins(user_id,day,diamonds,status,kind,created_at) VALUES(?,?,?,?,?,?)",
                   (A, roulette.today(), 5, "need_id", "free", db.now()))
    db.execute("INSERT INTO roulette_spins(user_id,day,diamonds,status,kind,created_at) VALUES(?,?,?,?,?,?)",
               (A, roulette.today(), 0, "miss", "paid", db.now()))


def test_distribution_matches_table(world):
    items = [{"diamonds": 0, "weight": 70}, {"diamonds": 10, "weight": 30}]
    n = 20000
    cnt = Counter(roulette._pick(items, None)["diamonds"] for _ in range(n))
    assert abs(cnt[10] / n - 0.30) < 0.02


def test_budget_redirects_big_prizes_and_exhausts(world, clock, monkeypatch):
    items = [{"diamonds": 0, "weight": 10}, {"diamonds": 5, "weight": 10}, {"diamonds": 100, "weight": 80}]
    for _ in range(2000):
        assert roulette._pick(items, 20)["diamonds"] in (0, 5)
    only = [{"diamonds": 5, "weight": 1}, {"diamonds": 100, "weight": 99}]
    assert all(roulette._pick(only, 5)["diamonds"] == 5 for _ in range(200))

    roulette.save_prizes("0 | 1\n10 | 1")
    roulette.set_budget("20")
    force_prize(monkeypatch, 10)
    for uid in (A, B):
        user(uid)
        roulette.spin(uid)
    assert roulette.spent_today() == 20 and roulette.fund_left() == 0 and roulette.fund_exhausted()
    user(C)
    with pytest.raises(services.ServiceError, match="фонд"):
        roulette.spin(C)
    assert roulette.today_spin(C) is None            # бесплатная прокрутка не потрачена
    # отклонённый приз возвращает бюджет
    roulette.submit_id(A, "123456789 (1234)")
    batch = db.scalar("SELECT batch FROM roulette_spins WHERE user_id=?", (A,))
    roulette.decline(batch, ADMIN, "тест")
    assert roulette.fund_left() == 10


def test_disabled(world, clock):
    user(A, 100)
    roulette.toggle_enabled()
    with pytest.raises(services.ServiceError, match="пауз"):
        roulette.spin(A)
    with pytest.raises(services.ServiceError, match="пауз"):
        roulette.buy_spins(A, 1)


# ───────────── платные докрутки ─────────────

def test_buy_requires_free_first_and_valid_pack(world, clock, monkeypatch):
    force_prize(monkeypatch, 0)
    user(A, 1000)
    with pytest.raises(services.ServiceError, match="бесплатн"):
        roulette.buy_spins(A, 1)
    assert services.get_user(A)["balance"] == 1000
    roulette.spin(A)
    for bad in (0, 2, 3, 7, 11, -5):
        with pytest.raises(services.ServiceError, match="1, 5 или 10"):
            roulette.buy_spins(A, bad)
    assert services.get_user(A)["balance"] == 1000


@pytest.mark.parametrize("n,cost", [(1, 25), (5, 125), (10, 250)])
def test_buy_pack_charges_and_records(world, clock, monkeypatch, n, cost):
    force_prize(monkeypatch, 0)
    user(A, 1000)
    roulette.spin(A)
    spins = roulette.buy_spins(A, n)
    assert len(spins) == n and all(s["kind"] == "paid" for s in spins)
    assert services.get_user(A)["balance"] == 1000 - cost
    assert db.scalar("SELECT COUNT(*) FROM roulette_spins WHERE user_id=? AND kind='paid'", (A,)) == n
    assert db.scalar("SELECT amount FROM transactions WHERE kind='roulette' AND user_id=?", (A,)) == -cost
    st = roulette.stats()
    assert st["paid_today"] == n and st["revenue_today"] == cost


def test_buy_insufficient_funds_is_atomic(world, clock, monkeypatch):
    force_prize(monkeypatch, 5)
    user(A, 100)
    roulette.spin(A)
    with pytest.raises(services.ServiceError, match="Недостаточно"):
        roulette.buy_spins(A, 5)                    # нужно 125, есть 100
    assert services.get_user(A)["balance"] == 100
    assert db.scalar("SELECT COUNT(*) FROM roulette_spins WHERE user_id=? AND kind='paid'", (A,)) == 0
    roulette.buy_spins(A, 1)                        # а одну прокрутку потянуть можно
    assert services.get_user(A)["balance"] == 75


def test_paid_spins_ignore_daily_budget_and_can_buy_when_fund_empty(world, clock, monkeypatch):
    roulette.save_prizes("0 | 1\n10 | 1")
    roulette.set_budget("10")
    force_prize(monkeypatch, 10)
    user(A, 1000)
    user(B, 1000)
    roulette.spin(A)                                # фонд исчерпан
    assert roulette.fund_exhausted()
    spins = roulette.buy_spins(A, 5)                # платные не ограничены бюджетом
    assert sum(s["diamonds"] for s in spins) == 50
    assert roulette.spent_today() == 10             # бюджет считает только бесплатные
    # B не успел крутить бесплатно, но фонд пуст: докрутка открыта, бесплатная — нет
    assert roulette.can_buy(B)
    with pytest.raises(services.ServiceError, match="фонд"):
        roulette.spin(B)
    assert len(roulette.buy_spins(B, 1)) == 1


def test_summarize(world):
    sp = [{"diamonds": d} for d in (0, 0, 5, 5, 22)]
    assert roulette.summarize(sp) == {"n": 5, "misses": 2, "wins": {22: 1, 5: 2}, "total": 32}


# ───────────── ID и заявки ─────────────

def test_parse_game_id():
    for text in ("123456789 (1234)", "123456789 1234", "123456789/1234", "123456789, 1234", " 123456789(1234) "):
        assert roulette.parse_game_id(text) == ("123456789", "1234"), text
    for bad in ("", "abc", "12345 12", "123456789", "123456789 (12)", "1234567890123 1234"):
        with pytest.raises(services.ServiceError):
            roulette.parse_game_id(bad)


def test_one_id_covers_all_prizes_in_one_claim(world, clock, monkeypatch):
    force_prize(monkeypatch, 11)
    user(A, 1000)
    roulette.spin(A)
    roulette.buy_spins(A, 5)                        # 6 выигрышей по 11
    assert roulette.unclaimed_total(A) == (6, 66)
    cl = roulette.submit_id(A, "123456789 (1234)")
    assert (cl["n"], cl["total"], cl["status"]) == (6, 66, "pending")
    assert roulette.unclaimed_total(A) == (0, 0)
    assert roulette.count("pending") == 1
    with pytest.raises(services.ServiceError, match="нет"):
        roulette.submit_id(A, "123456789 (1234)")   # повторно нечего оформлять
    roulette.mark_issued(cl["batch"], ADMIN)
    assert roulette.stats()["issued_total"] == 66
    with pytest.raises(services.ServiceError, match="обработана"):
        roulette.mark_issued(cl["batch"], ADMIN)     # дважды выдать нельзя
    with pytest.raises(services.ServiceError, match="обработана"):
        roulette.decline(cl["batch"], ADMIN, "x")
    # новые выигрыши завтра оформляются отдельной заявкой
    clock["now"] = datetime(2026, 12, 21, 10, 0, tzinfo=duels.MSK)
    roulette.spin(A)
    cl2 = roulette.submit_id(A, "123456789 (1234)")
    assert cl2["batch"] != cl["batch"] and cl2["total"] == 11


def test_account_clash_between_players(world, clock, monkeypatch):
    force_prize(monkeypatch, 11)
    for uid in (A, B):
        user(uid)
        roulette.spin(uid)
    roulette.submit_id(A, "123456789 (1234)")
    with pytest.raises(services.ServiceError, match="владелец"):
        roulette.submit_id(B, "123456789 (1234)")
    roulette.submit_id(B, "987654321 (5678)")


def test_ask_id_again_returns_prizes_to_player(world, clock, monkeypatch):
    force_prize(monkeypatch, 11)
    user(A)
    roulette.spin(A)
    cl = roulette.submit_id(A, "123456789 (1234)")
    roulette.request_id_again(cl["batch"], ADMIN, "проверьте")
    assert roulette.unclaimed_total(A) == (1, 11) and roulette.count("pending") == 0
    roulette.submit_id(A, "123456789 (1235)")


def test_miss_has_no_claim(world, clock, monkeypatch):
    force_prize(monkeypatch, 0)
    user(A)
    assert roulette.spin(A)["status"] == "miss"
    with pytest.raises(services.ServiceError):
        roulette.submit_id(A, "123456789 1234")


def test_price_setting(world):
    assert roulette.price() == 25
    assert roulette.set_price("30") == 30 and roulette.pack_price(5) == 150
    for bad in ("0", "-1", "abc", ""):
        with pytest.raises(services.ServiceError):
            roulette.set_price(bad)


# ───────────── через кнопки ─────────────

def test_full_flow_free_then_packs_then_claim(world, clock, monkeypatch):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await admin_online(w)
        services.adjust_balance(A, 400, "admin", "тест")
        assert any("казино" in b[0].lower() for b in w.buttons(w.ui_msg(A)))
        await w.press(A, "rl:home")
        t = plain(w.text(A))
        assert "доступна" in t and "Можно выиграть" in t and "275" in t
        assert "Шанс" not in t and "%" not in t                        # шансы игроку не показываются
        names = [b[0] for b in w.buttons(w.ui_msg(A))]
        assert not any(n.startswith("×") for n in names)            # докрутка закрыта до бесплатной
        await w.press(A, "rl:buy:5")
        assert any("откроется после бесплатной" in (x[0] or "") for x in w.answers)
        # бесплатная
        force_prize(monkeypatch, 0)
        await w.press(A, "rl:spin")
        assert "без приза" in plain(w.text(A))
        await w.press(A, "rl:spin")
        assert any("уже использована" in (x[0] or "") for x in w.answers)
        await w.press(A, "rl:home")
        names = [b[0] for b in w.buttons(w.ui_msg(A))]
        assert any("×1" in n and "25" in n for n in names) and any("×5" in n and "125" in n for n in names) and any("×10" in n and "250" in n for n in names)
        # ×1 — сразу, без подтверждения
        force_prize(monkeypatch, 5)
        await w.press(A, "rl:buy:1")
        assert "ВЫИГРЫШ" in plain(w.text(A)) and "5 алмазов" in plain(w.text(A))
        assert services.get_user(A)["balance"] == 375
        # ×5 — через подтверждение
        await w.press(A, "rl:home")
        await w.press(A, "rl:buy:5")
        assert "ПОДТВЕРДИТЕ" in plain(w.text(A)) and "125" in plain(w.text(A))
        assert services.get_user(A)["balance"] == 375                # пока не списано
        await w.press(A, "rl:go:5")
        t = plain(w.text(A))
        assert "ВЫИГРЫШ" in t and "5 💎 × 5" in t and "25 алмазов" in t
        assert services.get_user(A)["balance"] == 250
        # ×10 хватает ровно
        await w.press(A, "rl:home")
        await w.press(A, "rl:buy:10")
        await w.press(A, "rl:go:10")
        assert services.get_user(A)["balance"] == 0
        # денег нет: подтверждения нет, есть пополнение
        await w.press(A, "rl:home")
        assert any("Пополнить" in b[0] for b in w.buttons(w.ui_msg(A)))
        await w.press(A, "rl:buy:5")
        assert "Не хватает" in plain(w.text(A))
        await w.press(A, "rl:go:5")
        assert any("Недостаточно" in (x[0] or "") for x in w.answers)
        # ID один раз на всё
        n, total = roulette.unclaimed_total(A)
        assert (n, total) == (16, 80)
        await w.press(A, "rl:claim")
        assert await w.state(A).get_state() == "rl:gid"
        await w.say(A, "привет")
        assert "ПРОВЕРЬТЕ ID" in plain(w.text(A))
        await w.say(A, "123456789 (1234)")
        assert "ЗАЯВКА ОТПРАВЛЕНА" in plain(w.text(A)) and "80" in plain(w.text(A))
        card = w.last(ADMIN)
        assert "ПРИЗ РУЛЕТКИ" in plain(card.text) and "80 алмазов" in plain(card.text) and "123456789" in plain(card.text)
        batch = db.scalar("SELECT batch FROM roulette_spins WHERE user_id=? AND batch IS NOT NULL LIMIT 1", (A,))
        # админка
        await w.press(ADMIN, "a:rl")
        assert "РУЛЕТКА · АДМИНКА" in plain(w.text(ADMIN)) and "Заявки на выдачу (1)" in " ".join(b[0] for b in w.buttons(w.ui_msg(ADMIN)))
        assert "Выручка" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:rlq:pending:0")
        await w.press(ADMIN, f"a:rlv:{batch}")
        await w.press(ADMIN, f"a:rly:{batch}")
        assert roulette.count("issued") == 1
        note = plain(w.last(A).text)
        assert "АЛМАЗЫ ВЫДАНЫ" in note and "80" in note
        await w.press(ADMIN, f"a:rly:{batch}")
        assert any("обработана" in (x[0] or "") for x in w.answers)
        await w.press(A, "rl:my")
        assert "прокр." in plain(w.text(A))

    run(go())


def test_miss_and_claim_later(world, clock, monkeypatch):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        clock["now"] = datetime(2026, 12, 21, 12, 0, tzinfo=duels.MSK)
        force_prize(monkeypatch, 5)
        await w.press(A, "rl:home")
        await w.press(A, "rl:spin")
        await w.click(A, "Крутить ещё")
        assert any("Получить 5" in b[0] for b in w.buttons(w.ui_msg(A)))
        await w.click(A, "Получить 5")
        assert await w.state(A).get_state() == "rl:gid"

    run(go())


def test_admin_decline_and_ask_again(world, clock, monkeypatch):
    w = world
    force_prize(monkeypatch, 11)

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, B, "Bob")
        await admin_online(w)
        for uid, gid in ((A, "123456789 (1234)"), (B, "222222222 (4321)")):
            await w.press(uid, "rl:home")
            await w.press(uid, "rl:spin")
            await w.press(uid, "rl:claim")
            await w.say(uid, gid)
        ba = db.scalar("SELECT batch FROM roulette_spins WHERE user_id=?", (A,))
        bb = db.scalar("SELECT batch FROM roulette_spins WHERE user_id=?", (B,))
        await w.press(ADMIN, f"a:rlr:{ba}")
        assert roulette.unclaimed_total(A) == (1, 11)
        assert "УТОЧНИТЕ ID" in plain(w.last(A).text)
        await w.press(A, "rl:claim")
        await w.say(A, "123456789 (1235)")
        assert roulette.count("pending") == 2
        await w.press(ADMIN, f"a:rln:{bb}")
        await w.say(ADMIN, "подозрение на мультиаккаунт")
        assert roulette.count("declined") == 1
        assert "подозрение на мультиаккаунт" in plain(w.last(B).text)

    run(go())


def test_admin_settings_screens(world, clock):
    w = world

    async def go():
        await admin_online(w)
        await w.press(ADMIN, "a:rl")
        await w.press(ADMIN, "a:rlp")
        await w.say(ADMIN, "ерунда")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, "0 | 80\n7 | 20")
        assert [(p["diamonds"], p["chance"]) for p in roulette.with_chances()] == [(0, 80.0), (7, 20.0)]
        await w.press(ADMIN, "a:rlc")
        await w.say(ADMIN, "abc")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, "30")
        assert roulette.price() == 30
        await w.press(ADMIN, "a:rlb")
        await w.say(ADMIN, "-5")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, "150")
        assert roulette.daily_budget() == 150
        await w.press(ADMIN, "a:rlt")
        assert not roulette.is_enabled()
        await onboard(w, A, "Alice")
        await w.press(A, "rl:home")
        assert "на паузе" in plain(w.text(A))
        await w.press(A, "a:rl")
        assert "РУЛЕТКА · АДМИНКА" not in plain(w.text(A))
        for st in ("pending", "need_id", "issued", "declined"):
            await w.press(ADMIN, f"a:rlq:{st}:0")

    run(go())


def test_win_chance_setting_and_distribution(world):
    assert roulette.win_chance() == 50.0
    assert roulette.set_win_chance("20 %") == 20.0
    assert roulette.set_win_chance("12,5") == 12.5
    for bad in ("", "abc", "0", "101", "-5", "0,01"):
        with pytest.raises(services.ServiceError):
            roulette.set_win_chance(bad)
    roulette.set_win_chance("25")
    ch = {p["diamonds"]: p["chance"] for p in roulette.with_chances()}
    assert abs(ch[0] - 75) < 1e-9 and abs(sum(ch.values()) - 100) < 1e-9
    assert abs(ch[5] / (100 - ch[0]) - 0.56) < 1e-9                 # доли призов между собой не меняются
    n, items = 40_000, roulette.prizes()
    wins = sum(1 for _ in range(n) if roulette._pick(items, None)["diamonds"] > 0)
    assert abs(wins / n - 0.25) < 0.01
    roulette.set_win_chance("100")
    assert all(p["diamonds"] > 0 for p in roulette.prizes())


def test_prize_table_edit_keeps_win_chance_unless_zero_row(world):
    roulette.set_win_chance("30")
    roulette.save_prizes("10 | 1\n20 | 3")
    assert roulette.win_chance() == 30.0
    assert roulette.prize_amounts() == [10, 20]
    roulette.save_prizes("0 | 60\n10 | 20\n20 | 20")             # строка «0» по-прежнему задаёт шанс победы
    assert abs(roulette.win_chance() - 40.0) < 1e-6


def test_legacy_table_with_zero_row_keeps_its_odds(world):
    from perc.services import set_setting
    set_setting("roulette_prizes", '[{"diamonds":0,"weight":80},{"diamonds":7,"weight":20}]')
    assert abs(roulette.win_chance() - 20.0) < 1e-9
    assert [(p["diamonds"], p["chance"]) for p in roulette.with_chances()] == [(0, 80.0), (7, 20.0)]


def test_admin_win_chance_screen(world, clock):
    w = world

    async def go():
        await admin_online(w)
        await w.press(ADMIN, "a:rl")
        assert "ежедневная 50%" in plain(w.text(ADMIN)) and "платная 60%" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:rlw")
        assert "Ежедневная" in [x[0] for x in w.buttons(w.ui_msg(ADMIN))][0]
        await w.press(ADMIN, "a:rlw:free")
        await w.say(ADMIN, "много")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, "37")
        assert roulette.win_chance("free") == 37.0 and roulette.win_chance("paid") == 60.0
        await w.press(ADMIN, "a:rlw:paid")
        await w.say(ADMIN, "80,5")
        assert roulette.win_chance("paid") == 80.5 and roulette.win_chance("free") == 37.0
        await w.press(ADMIN, "a:rl")
        assert "ежедневная 37%" in plain(w.text(ADMIN)) and "платная 80.5%" in plain(w.text(ADMIN))
        await onboard(w, A, "Alice")
        await w.press(A, "rl:home")
        assert "37" not in plain(w.text(A)) and "80" not in plain(w.text(A)) and "%" not in plain(w.text(A))

    run(go())


def test_free_and_paid_chances_are_separate(world, clock):
    assert roulette.win_chance("free") == 50.0 and roulette.win_chance("paid") == 60.0     # платная щедрее по умолчанию
    roulette.set_win_chance("20", "free")
    roulette.set_win_chance("90", "paid")
    assert roulette.win_chance("free") == 20.0 and roulette.win_chance("paid") == 90.0
    assert roulette.expected_diamonds(kind="paid") > roulette.expected_diamonds(kind="free")
    user(A, 1000)
    casino.set_user_override(A, ["paid"], "100")           # личная подкрутка платной не трогает ежедневную
    assert roulette.user_win_chance(A, "paid") == 100.0 and roulette.user_win_chance(A, "free") == 20.0
    casino.set_user_override(A, ["free"], "100")
    assert roulette.spin(A)["diamonds"] > 0                # бесплатная использует личный шанс ежедневной
    assert all(s["diamonds"] > 0 for s in roulette.buy_spins(A, 10))   # платные — личный шанс платной
    casino.set_user_override(A, ["free", "paid"], "сброс")
    assert roulette.user_win_chance(A, "free") == 20.0 and roulette.user_win_chance(A, "paid") == 90.0


def test_legacy_personal_chance_is_migrated(world):
    from perc.services import set_setting
    set_setting("roulette_user_chances", '{"%d": 77}' % A)
    assert roulette.user_win_chance(A, "free") == 77.0 and roulette.user_win_chance(A, "paid") == 77.0
    assert casino.user_override(A, "coin") is None


def test_payout_notice_shown_to_players(world, clock):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await w.press(A, "rl:home")
        assert "от 35" in plain(w.text(A))
        await w.press(A, "rl:spin")
        assert "от 35" in plain(w.text(A)) and "Вам выпало" in plain(w.text(A)) or "без приза" in plain(w.text(A))

    run(go())


def test_old_roulette_schema_is_migrated(world):
    """База со старой версии рулетки (одна прокрутка в сутки, без kind/batch) обновляется без потери данных."""
    with db.tx() as c:
        c.execute("DROP TABLE roulette_spins")
        c.execute("""CREATE TABLE roulette_spins(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, day TEXT NOT NULL,
                     diamonds INTEGER DEFAULT 0, status TEXT DEFAULT 'miss', game_id TEXT, server_id TEXT, admin_id INTEGER, note TEXT,
                     created_at TEXT, claimed_at TEXT, decided_at TEXT)""")
        c.execute("CREATE UNIQUE INDEX ux_roulette_user_day ON roulette_spins(user_id, day)")
        c.execute("INSERT INTO roulette_spins(user_id,day,diamonds,status) VALUES(1,'2026-12-19',5,'issued')")
    db.init_db()
    assert db.scalar("SELECT kind FROM roulette_spins") == "free"
    db.execute("INSERT INTO roulette_spins(user_id,day,diamonds,status,kind) VALUES(1,'2026-12-19',0,'miss','paid')")   # старый уникальный индекс снят
