"""Кейсы, батлы и мини-игры чата: деньги, выплаты, возвраты, защита от чужих нажатий."""
import time
from types import SimpleNamespace

import pytest

from perc import app, casino, config, minigames as mg, scheduler, services
from perc.handlers import chatgames, minigames as handlers
from tests.test_chatgames import A, bal, last, player, run, say, sent, tap
from tests.test_flows import plain

B = A + 1


@pytest.fixture()
def game(world, monkeypatch):
    monkeypatch.setattr(config, "GAME_COOLDOWN", 0.0)
    monkeypatch.setattr(chatgames, "ROLL_DELAY", 0)
    monkeypatch.setattr(handlers, "DICE_DELAY", 0)
    values = []

    async def send_dice(chat_id, emoji, **kw):
        return SimpleNamespace(dice=SimpleNamespace(value=values.pop(0)))

    app.bot.send_dice = send_dice
    player(world, A, 500)
    player(world, B, 500)
    world.dice = values
    return world


def won(uid):
    return int(services.scalar("SELECT COALESCE(SUM(diamonds),0) FROM roulette_spins WHERE user_id=?", (uid,)))


def test_case_odds_are_sane():
    for cid, (_, _, items) in mg.CASES.items():
        assert sum(w for _, w in items) == 1000
        assert 0.75 < mg.return_pct(cid) < 0.97, (cid, mg.return_pct(cid))


def test_solo_dice_pays_and_charges(game):
    game.dice += [6, 1]
    run(say(game, A, "кубик 50 6"))
    assert bal(A) == 450 and won(A) == mg.diamonds(275)
    run(say(game, A, "слоты 50"))
    assert bal(A) == 400 and won(A) == mg.diamonds(275) + mg.diamonds(500)


def test_failed_throw_refunds(game):
    async def broken(**kw):
        raise RuntimeError("telegram")

    app.bot.send_dice = broken
    run(say(game, A, "дартс 50"))
    assert bal(A) == 500 and not services.row("SELECT 1 FROM casino_games")


def test_personal_override_not_applied(game):
    casino.set_user_override(A, ["coin", "mines"], "100")
    game.dice.append(1)
    run(say(game, A, "баскет 50"))
    assert bal(A) == 450 and won(A) == 0


def test_duel(game):
    run(say(game, A, "дуэль 100"))
    invite = last(game)
    gid = services.row("SELECT id FROM casino_games")["id"]
    assert bal(A) == 400
    run(tap(game, A, invite, f"du:j:{gid}"))            # сам с собой нельзя
    run(tap(game, B, invite, f"du:x:{gid}"))            # чужой не отменит
    assert bal(B) == 500 and bal(A) == 400
    game.dice += [5, 2]
    run(tap(game, B, invite, f"du:j:{gid}"))
    assert (bal(A), bal(B), won(A), won(B)) == (400, 400, mg.diamonds(190), 0)
    run(tap(game, B, invite, f"du:j:{gid}"))
    assert bal(B) == 400


def test_battle_winner_takes_all(game, monkeypatch):
    drops = iter([2, 30])
    monkeypatch.setattr(mg, "_roll", lambda cid: next(drops))
    run(say(game, A, "батл 2"))
    gid = services.row("SELECT id FROM casino_games")["id"]
    run(tap(game, B, last(game), f"bt:j:{gid}"))
    assert (bal(A), bal(B), won(A), won(B)) == (401, 401, 0, 32)


def test_unanswered_invite_expires(game, monkeypatch):
    run(say(game, A, "батл 1"))
    assert bal(A) == 471
    later = time.time() + mg.PVP_TTL + 1
    monkeypatch.setattr(mg.time, "time", lambda: later)
    assert run(scheduler.chat_games_expire()) == 1
    assert bal(A) == 500 and run(scheduler.chat_games_expire()) == 0


def test_cases_and_chatter(game):
    run(say(game, A, "кейсы"))
    assert "Новичок" in plain(last(game).text)
    run(say(game, A, "кейс 1"))
    assert bal(A) == 471
    n = len(sent(game))
    for text in ("футбол", "кубик", "батл", "дуэль завтра"):
        run(say(game, A, text))
    assert len(sent(game)) == n


def test_personal_case_luck_shifts_single_opens_only(game):
    casino.set_user_override(A, ["case"], "1000")
    casino.set_user_override(B, ["case"], "1")
    n, edge = 400, mg.diamonds(mg.CASES[1][1])      # «выигрышное» — не меньше цены кейса (×1.0)
    good = lambda uid: sum(1 for _ in range(n) if mg._roll(1, uid) >= edge)
    base = sum(1 for _ in range(n) if mg._roll(1) >= edge)
    assert good(A) > base + n * 0.3          # удача 1000 — почти всегда выигрышные выпадения
    assert good(B) < base                      # удача 1 — почти всегда «ниже цены»
    assert casino.user_override(A, "case") == 1000.0
    casino.set_user_override(A, ["case"], "сброс")
    assert casino.user_override(A, "case") is None


def test_battle_and_duel_ignore_personal_luck(game, monkeypatch):
    casino.set_user_override(A, ["case"], "1000")
    seen = []
    orig = mg._roll
    monkeypatch.setattr(mg, "_roll", lambda cid, uid=None: seen.append(uid) or orig(cid, uid))
    gid = mg.start_battle(A, 1)
    mg.join_battle(gid, B)
    assert seen == [None, None]               # в батле удача не применяется
    mg.open_case(A, 1)
    assert seen[-1] == A                      # а в одиночном открытии — применяется


def test_admin_parses_case_kind():
    assert casino.parse_kinds("кейс") == ["case"] and casino.parse_kinds("кейсы") == ["case"]
    with pytest.raises(services.ServiceError):
        casino.parse_pct("1001", "case")
