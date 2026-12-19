"""Казино: орёл и решка, минёр, лимиты, личные подкрутки шансов и админ-экраны."""
import pytest

from perc import casino, db, roulette, services
from perc.handlers import casino as ch
from tests.test_flows import ADMIN, A, B, onboard, plain, run


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(ch, "FLIP_DELAY", 0)


def user(uid, balance=0):
    services.upsert_user(uid, f"u{uid}", f"U{uid}")
    if balance:
        services.adjust_balance(uid, balance, "admin", "тест")


def bal(uid):
    return services.get_user(uid)["balance"]


def prizes(uid, kind=None):
    """Невостребованные выигрыши игрока в алмазах (очередь призов общая с рулеткой)."""
    q = "SELECT * FROM roulette_spins WHERE user_id=? AND status='need_id' AND diamonds>0"
    return db.rows(q + (" AND kind=?" if kind else ""), (uid, kind) if kind else (uid,))


# ───────────── орёл и решка ─────────────

def test_coin_win_and_lose_are_atomic_and_recorded(world):
    user(A, 1000)
    casino.set_user_override(A, ["coin"], "100")
    r = casino.coin_flip(A, 100, "h")
    # деньги не возвращаются: рубли только списаны, выигрыш 190 ₽-эквивалента выдан алмазами (190 / 3 ₽ = 63 💎)
    assert r["win"] and r["result"] == "h" and r["payout"] == 190 and r["diamonds"] == 63 and bal(A) == 900
    assert [(x["kind"], x["diamonds"], x["status"]) for x in prizes(A)] == [("coin", 63, "need_id")]
    casino.set_user_override(A, ["coin"], "0.1")
    losses = 0
    for _ in range(20):
        r = casino.coin_flip(A, 10, "t")
        losses += not r["win"]
        assert r["result"] == ("t" if r["win"] else "h")
        assert r["diamonds"] == 0 or r["win"]
    assert losses >= 19
    assert bal(A) == 900 - 10 * 20                      # на баланс не вернулось ничего, ни при выигрыше, ни при проигрыше
    assert not db.rows("SELECT 1 FROM transactions WHERE user_id=? AND amount>0 AND kind='casino'", (A,))
    s = casino.stats("coin")
    assert s["n_total"] == 21 and abs(s["profit_total"] - (s["bets_total"] - s["paid_total"])) < 1e-9
    assert s["diamonds_total"] >= 63


def test_coin_validation_and_insufficient_funds(world):
    user(A, 50)
    for bad in (5, 501, "abc"):
        with pytest.raises(services.ServiceError):
            casino.coin_flip(A, bad, "h")
    with pytest.raises(services.ServiceError):
        casino.coin_flip(A, 100, "h")                     # не хватает денег
    assert bal(A) == 50 and casino.stats("coin")["n_total"] == 0      # ничего не списано и не записано
    with pytest.raises(services.ServiceError):
        casino.coin_flip(A, 10, "x")
    casino.toggle("coin")
    with pytest.raises(services.ServiceError):
        casino.coin_flip(A, 10, "h")


def test_coin_global_chance_distribution_and_max_win(world):
    casino.set_coin_chance("30")
    user(A, 100000)
    n, wins = 600, 0
    for _ in range(n):
        wins += casino.coin_flip(A, 10, "h")["win"]
    assert 0.2 < wins / n < 0.4
    casino.set_limits("10 | 500 | 600")
    casino.set_coin_mult("5")
    casino.set_user_override(A, ["coin"], "100")
    r = casino.coin_flip(A, 500, "h")
    assert r["payout"] == 600 and r["diamonds"] == 200              # выигрыш ограничен лимитом: 600 ₽ / 3 ₽ = 200 💎


def test_coin_settings_validation(world):
    for fn, bad in ((casino.set_coin_chance, "0"), (casino.set_coin_chance, "101"), (casino.set_coin_mult, "1"),
                    (casino.set_coin_mult, "abc"), (casino.set_limits, "10 | 5 | 100"), (casino.set_limits, "10 | 500 | 100"),
                    (casino.set_mines_edge, "60"), (casino.set_mines_count, "0"), (casino.set_mines_luck, "301")):
        with pytest.raises(services.ServiceError):
            fn(bad)
    assert casino.set_coin_mult("×2,5") == 2.5
    for bad in ("0", "0.05", "501", "abc", "-3"):
        with pytest.raises(services.ServiceError):
            casino.set_diamond_rate(bad)
    assert casino.set_diamond_rate("2,5") == 2.5 and casino.diamond_rate() == 2.5


def test_diamond_conversion_and_rate(world):
    assert casino.diamond_rate() == 3.0
    assert casino.to_diamonds(190) == 63 and casino.to_diamonds(0) == 0
    assert casino.to_diamonds(1) == 1                                # любая победа даёт минимум 1 💎
    casino.set_diamond_rate("2")
    assert casino.to_diamonds(190) == 95
    user(A, 1000)
    casino.set_user_override(A, ["coin"], "100")
    assert casino.coin_flip(A, 100, "h")["diamonds"] == 95          # новый курс действует на новые игры


# ───────────── минёр ─────────────

def test_mines_multipliers():
    assert casino.mult(0, 3, 0) == 1.0
    assert casino.mult(1, 3, 0) == round(25 / 22, 2)
    assert casino.mult(1, 3, 5) == round(25 / 22 * 0.95, 2)
    assert casino.mult(22, 3, 0) == round(2300.0, 2)               # C(25,3): честный коэффициент полного прохождения


def test_mines_cashout_flow(world):
    user(A, 1000)
    casino.set_user_override(A, ["mines"], "300")                  # безопасные клетки всегда
    g = casino.mines_start(A, 100)
    assert bal(A) == 900 and g["status"] == "active"
    with pytest.raises(services.ServiceError):
        casino.mines_start(A, 100)                                 # одна активная игра
    with pytest.raises(services.ServiceError):
        casino.mines_cashout(A, g["id"])                           # нельзя забрать без открытых клеток
    for cell in (0, 1, 2):
        g = casino.mines_open(A, g["id"], cell)
    assert casino.mines_open(A, g["id"], 2)["status"] == "active"  # повторное нажатие ничего не ломает
    v = casino.mines_view(g)
    assert v["open"] == [0, 1, 2] and v["mult"] == casino.mult(3, 3, 5)
    g = casino.mines_cashout(A, g["id"])
    v = casino.mines_view(g)
    pay = round(100 * casino.mult(3, 3, 5), 2)
    assert g["status"] == "cashed" and bal(A) == 900                  # рубли не возвращаются
    assert g["payout"] == pay and g["diamonds"] == casino.to_diamonds(pay) == v["diamonds"]
    assert [(x["kind"], x["diamonds"]) for x in prizes(A)] == [("mines", casino.to_diamonds(pay))]
    assert len(v["mines"]) == 3 and not set(v["mines"]) & set(v["open"])
    with pytest.raises(services.ServiceError):
        casino.mines_cashout(A, g["id"])                           # выплата не дублируется
    assert len(prizes(A, "mines")) == 1
    with pytest.raises(services.ServiceError):
        casino.mines_open(A, g["id"], 5)


def test_mines_loss(world):
    user(A, 1000)
    casino.set_user_override(A, ["mines"], "1")                   # почти всегда мина
    for _ in range(50):
        g = casino.mines_start(A, 10)
        g = casino.mines_open(A, g["id"], 7)
        if g["status"] == "lost":
            break
    v = casino.mines_view(g)
    assert g["status"] == "lost" and 7 in v["mines"] and len(v["mines"]) == 3 and v["boom"] == 7
    assert casino.active_mines(A) is None and g["payout"] == 0 and g["diamonds"] == 0
    assert prizes(A) == []                                         # проигрыш алмазов не даёт


def test_mines_full_clear_and_max_win_autocash(world):
    user(A, 100000)
    casino.set_user_override(A, ["mines"], "300")
    casino.set_mines_count("10")
    g = casino.mines_start(A, 100)
    for cell in range(15):                                         # 25 - 10 = 15 безопасных клеток
        g = casino.mines_open(A, g["id"], cell)
        if g["status"] != "active":
            break
    assert g["status"] == "cashed" and g["payout"] <= casino.max_win()
    casino.set_limits("10 | 100 | 150")
    casino.set_mines_count("3")
    g = casino.mines_start(A, 100)
    for cell in range(10):
        g = casino.mines_open(A, g["id"], cell)
        if g["status"] != "active":
            break
    assert g["status"] == "cashed" and g["payout"] == 150 and g["diamonds"] == 50   # лимит выигрыша: 150 ₽ → 50 💎


def test_mines_settings_frozen_per_game(world):
    user(A, 1000)
    casino.set_user_override(A, ["mines"], "300")
    g = casino.mines_start(A, 100)
    casino.set_mines_count("9")
    casino.set_mines_edge("40")
    g = casino.mines_open(A, g["id"], 0)
    assert casino.mines_view(g)["m"] == 3 and casino.mines_view(g)["mult"] == casino.mult(1, 3, 5)


def test_mines_cannot_touch_foreign_game(world):
    user(A, 1000)
    user(B, 1000)
    g = casino.mines_start(A, 50)
    with pytest.raises(services.ServiceError):
        casino.mines_open(B, g["id"], 0)
    with pytest.raises(services.ServiceError):
        casino.mines_cashout(B, g["id"])


# ───────────── подкрутка шансов ─────────────

def test_personal_chances_parse_and_reset(world):
    assert casino.parse_kinds("ежедн") == ["free"] and casino.parse_kinds("Плат") == ["paid"]
    assert casino.parse_kinds("Орёл") == ["coin"] and casino.parse_kinds("минёр") == ["mines"]
    assert casino.parse_kinds("все") == list(casino.KINDS)
    with pytest.raises(services.ServiceError):
        casino.parse_kinds("покер")
    casino.set_user_override(A, ["free", "mines"], "100")
    assert casino.user_override(A, "free") == 100.0 and casino.user_override(A, "mines") == 100.0
    with pytest.raises(services.ServiceError):
        casino.set_user_override(A, ["free", "mines"], "250")      # 250 допустимо только для минёра — ничего не записывается
    assert casino.user_override(A, "free") == 100.0
    casino.set_user_override(A, ["free"], "сброс")
    assert casino.user_override(A, "free") is None and casino.user_override(A, "mines") == 100.0
    casino.set_user_override(A, list(casino.KINDS), "сброс")
    assert casino.user_overrides() == {}


# ───────────── экраны ─────────────

def test_player_screens_coin_and_mines(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        services.adjust_balance(A, 500, "admin", "тест")
        casino.set_user_override(A, ["coin"], "100")
        casino.set_user_override(A, ["mines"], "300")
        await w.press(A, "cs:home")
        t = plain(w.text(A))
        assert "КАЗИНО" in t and "%" not in t
        await w.press(A, "cf:home")
        t = plain(w.text(A))
        assert "×1.9" in t and "%" not in t and "алмаз" in t and "1 💎 = 3 ₽" in t
        await w.press(A, "cf:b:50")
        assert "Выберите сторону" in plain(w.text(A)) and "31 💎" in plain(w.text(A))      # 95 ₽ / 3 = 31
        await w.press(A, "cf:go:50:h")
        t = plain(w.text(A))
        assert "ВЫИГРЫШ" in t and "31 💎" in t and "Game ID" in t and bal(A) == 450      # рубли списаны, не возвращены
        assert any(b[1] == "rl:claim" for b in w.buttons(w.ui_msg(A)))
        await w.press(A, "rl:claim")                               # дальше — обычная выдача, как у рулетки
        await w.say(A, "123456789 (1234)")
        assert db.scalar("SELECT SUM(diamonds) FROM roulette_spins WHERE user_id=? AND status='pending' AND kind='coin'", (A,)) == 31
        assert roulette.count("pending") == 1                      # админу уходит обычная заявка на выдачу алмазов
        await w.press(A, "cf:b:5")                                 # ниже минимальной ставки
        assert any("от 10" in (x[0] or "") for x in w.answers)
        await w.press(A, "cf:cb")
        await w.say(A, "1")
        assert "ПРОВЕРЬТЕ СТАВКУ" in plain(w.text(A))
        await w.say(A, "25")
        assert "Выберите сторону" in plain(w.text(A)) and "25" in plain(w.text(A))
        # минёр
        await w.press(A, "mn:home")
        t = plain(w.text(A))
        assert "МИНЁР" in t and "×" in t and "%" not in t
        await w.press(A, "mn:b:100")
        await w.press(A, "mn:s:100")
        g = casino.active_mines(A)
        assert bal(A) == 350 and g
        btns = [b[1] for b in w.buttons(w.ui_msg(A))]
        assert f"mn:o:{g['id']}:12" in btns
        await w.press(A, f"mn:o:{g['id']}:12")
        assert "💎 · ×" in " ".join(b[0] for b in w.buttons(w.ui_msg(A))) and "₽ · ×" not in " ".join(b[0] for b in w.buttons(w.ui_msg(A)))
        await w.press(A, f"mn:c:{g['id']}")
        assert "ВЫИГРЫШ" in plain(w.text(A)) and "💎" in plain(w.text(A)) and casino.active_mines(A) is None
        assert bal(A) == 350                                       # после кэшаута рубли не прибавились
        await w.press(A, "mn:home")
        assert "МИНЁР" in plain(w.text(A))

    run(go())


def test_admin_casino_screens(world):
    w = world

    async def go():
        w.user(ADMIN, "Admin")
        w.subscribe(ADMIN)
        await w.say(ADMIN, "/admin")
        assert any("Казино" in b[0] for b in w.buttons(w.ui_msg(ADMIN)))
        await w.press(ADMIN, "a:cs")
        assert "КАЗИНО · АДМИНКА" in plain(w.text(ADMIN))
        # орёл и решка
        await w.press(ADMIN, "a:cf")
        assert "50%" in plain(w.text(ADMIN)) and "95.0%" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:cfc")
        await w.say(ADMIN, "ерунда")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, "40")
        assert casino.coin_chance() == 40.0
        await w.press(ADMIN, "a:cfm")
        await w.say(ADMIN, "2")
        assert casino.coin_mult() == 2.0
        await w.press(ADMIN, "a:cft")
        assert not casino.is_enabled("coin")
        # минёр
        await w.press(ADMIN, "a:mn")
        for code, val in (("a:mnl", "90"), ("a:mne", "8"), ("a:mnc", "5")):
            await w.press(ADMIN, code)
            await w.say(ADMIN, val)
        assert (casino.mines_luck(), casino.mines_edge(), casino.mines_count()) == (90.0, 8.0, 5)
        await w.press(ADMIN, "a:mnt")
        assert not casino.is_enabled("mines")
        # лимиты
        await w.press(ADMIN, "a:cl")
        await w.say(ADMIN, "20 | 300 | 3000")
        assert casino.bet_limits() == (20.0, 300.0) and casino.max_win() == 3000.0
        # курс алмаза
        await w.press(ADMIN, "a:cr")
        await w.say(ADMIN, "ерунда")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, "2,5")
        assert casino.diamond_rate() == 2.5 and "1 💎 = 2.5 ₽" in plain(w.text(ADMIN))
        await w.press(ADMIN, "a:cs")
        assert "1 💎 = 2.5 ₽" in plain(w.text(ADMIN)) and "= 1200 💎" in plain(w.text(ADMIN))
        # личная подкрутка
        await onboard(w, A, "Alice")
        await w.press(ADMIN, "a:cu")
        await w.say(ADMIN, "нет такого | плат | 100")
        assert "ОШИБКА" in plain(w.text(ADMIN))
        await w.say(ADMIN, f"{A} | плат | 100")
        assert casino.user_override(A, "paid") == 100.0 and casino.user_override(A, "free") is None
        await w.press(ADMIN, "a:cu")
        await w.say(ADMIN, f"{A} | минёр | 150")
        assert casino.user_override(A, "mines") == 150.0
        await w.press(ADMIN, "a:cu")
        await w.say(ADMIN, f"{A} | 50")
        assert [casino.user_override(A, k) for k in ("free", "paid", "coin")] == [50.0] * 3
        await w.press(ADMIN, "a:cu")
        assert f"ID {A}" in plain(w.text(ADMIN))
        await w.say(ADMIN, f"{A} | сброс")
        assert casino.user_overrides() == {}
        # игрок не видит админку
        await w.press(A, "a:cs")
        assert "КАЗИНО · АДМИНКА" not in plain(w.text(A))
        # на паузе у игроков
        await w.press(A, "cf:home")
        assert "на паузе" in plain(w.text(A))
        await w.press(A, "mn:home")
        assert "на паузе" in plain(w.text(A))

    run(go())


def test_old_database_gets_casino_table(world):
    assert db.scalar("SELECT COUNT(*) FROM casino_games") == 0


def test_casino_wins_reach_admin_queue_and_my_spins(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        w.user(ADMIN, "Admin")
        w.subscribe(ADMIN)
        services.adjust_balance(A, 500, "admin", "тест")
        casino.set_user_override(A, ["coin"], "100")
        await w.press(A, "cf:go:100:h")
        await w.press(A, "rl:my")
        t = plain(w.text(A))
        assert "казино: 1 выигр." in t and "63 💎" in t and "0 прокр." not in t       # не считается прокруткой рулетки
        await w.press(A, "rl:claim")
        await w.say(A, "123456789 (1234)")
        await w.say(ADMIN, "/admin")
        await w.press(ADMIN, "a:rlq:pending:0")
        assert "63 💎" in " ".join(b[0] for b in w.buttons(w.ui_msg(ADMIN)))
        st = roulette.stats()
        assert st["spins_today"] == 0 and st["wins_today"] == 0                       # статистика рулетки не смешана с казино
        await w.press(ADMIN, "a:cf")
        assert "выпало 63 💎" in plain(w.text(ADMIN))

    run(go())


def test_old_casino_table_gets_diamonds_column(world):
    cols = {r["name"] for r in db.rows("PRAGMA table_info(casino_games)")}
    assert "diamonds" in cols
