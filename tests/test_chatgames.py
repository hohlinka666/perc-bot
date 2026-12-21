"""Игровой чат (@perclud777): «Мой профиль», рулетка, орёл/решка, минёр — текстовыми командами в группе."""
from types import SimpleNamespace

import pytest

from perc import casino, config, db, roulette, routing, services, ui
from perc.handlers import chatgames as cg
from tests.fakes import Msg
from tests.test_flows import ADMIN, A, B, onboard, plain, run

GROUP = -100777
CHAT = SimpleNamespace(id=GROUP, type="supergroup", username="perclud777")
OTHER = SimpleNamespace(id=-100999, type="supergroup", username="somewhere_else")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(cg, "ROLL_DELAY", 0)
    monkeypatch.setattr(config, "GAME_COOLDOWN", 0.0)
    cg._last_cmd.clear()


def player(w, uid, balance=0, subscribed=True):
    w.user(uid, f"Игрок{uid}")
    services.upsert_user(uid, f"u{uid}", f"Игрок{uid}")
    if subscribed:
        w.subscribe(uid)
    if balance:
        services.adjust_balance(uid, balance, "admin", "тест")


async def say(w, uid, text, chat=CHAT):
    w.mid += 1
    m = SimpleNamespace(from_user=w.users[uid], text=text, chat=chat, message_id=w.mid, sender_chat=None)
    await routing.dispatch_message(m, w.state(uid))
    return m


def sent(w, chat_id=GROUP):
    """Сообщения бота в группе (актуальный текст после редактирования)."""
    return [m for m in w.bot.outbox if m.chat_id == chat_id and (m.chat_id, m.mid) in w.bot.msgs]


def last(w):
    return sent(w)[-1]


async def tap(w, uid, msg: Msg, data):
    answers = []

    async def answer(text=None, show_alert=False, **kw):
        answers.append((text, show_alert))

    call = SimpleNamespace(data=data, from_user=w.users[uid], answer=answer,
                           message=SimpleNamespace(chat=CHAT, message_id=msg.mid, photo=None))
    await routing.dispatch_callback(call, w.state(uid))
    return answers


def bal(uid):
    return services.get_user(uid)["balance"]


# ───────────── разбор команд ─────────────

@pytest.mark.parametrize("text,expected", [
    ("Мой профиль", ("profile", [])), ("/profile@perc_bot", ("profile", [])), ("баланс!", ("balance", [])),
    ("РУЛЕТКА", ("roulette", [])), ("рулетка 5", ("roulette", ["5"])), ("Рулетка x10", ("roulette", ["10"])),
    ("орёл 50", ("coin", ["h", "50"])), ("Решка 100р", ("coin", ["t", "100р"])), ("орел все", ("coin", ["h", "все"])),
    ("монетка решка 10", ("coin", ["t", "10"])), ("минер", ("mines", [])), ("Минёр 25₽", ("mines", ["25₽"])),
    ("топ", ("top", [])), ("рейтинг", ("rating", [])), ("казино", ("help", [])),
])
def test_parse_commands(text, expected):
    assert cg.parse(text, "perc_bot") == expected


@pytest.mark.parametrize("text", ["привет", "решка", "орел", "орел или решка?", "рулетка 7", "рулетка это круто", "минер игра",
                                  "кто видел мой профиль вчера", "", "х" * 80])
def test_ordinary_chat_is_not_a_command(text):
    assert cg.parse(text, "perc_bot") is None


# ───────────── какой чат ─────────────

def test_only_configured_chat_answers(world):
    player(world, A, 500)
    run(say(world, A, "Мой профиль", chat=OTHER))
    run(say(world, A, "баланс", chat=SimpleNamespace(id=A, type="private", username=None)))
    assert not [m for m in world.bot.outbox if m.chat_id in (OTHER.id, GROUP)]
    run(say(world, A, "баланс"))
    assert "500" in plain(last(world).text)


def test_chat_id_config_and_chatid_command(world, monkeypatch):
    monkeypatch.setattr(config, "GAME_CHAT_IDS", {-5})
    player(world, A, 100)
    run(say(world, A, "баланс", chat=SimpleNamespace(id=-5, type="group", username=None)))
    assert sent(world, -5)
    player(world, ADMIN)
    run(say(world, A, "/chatid"))
    assert not [m for m in sent(world) if "ID этого чата" in m.text]          # не админ — молчим
    run(say(world, ADMIN, "/chatid"))
    assert "ID этого чата" in last(world).text and str(GROUP) in last(world).text


# ───────────── допуск ─────────────

def test_unsubscribed_and_banned_cannot_play(world):
    player(world, A, 500, subscribed=False)
    run(say(world, A, "рулетка"))
    assert "подпишитесь" in plain(last(world).text) and roulette.today_spin(A) is None
    run(say(world, A, "орел 50"))
    assert bal(A) == 500
    world.subscribe(A)
    services.set_banned(A, True)
    run(say(world, A, "орел 50"))
    assert "ограничен" in plain(last(world).text) and bal(A) == 500


def test_bots_and_anonymous_admins_are_ignored(world):
    player(world, A, 500)
    w = world
    w.mid += 1
    bot_user = SimpleNamespace(id=777, username="b", full_name="b", is_bot=True)
    run(routing.dispatch_message(SimpleNamespace(from_user=bot_user, text="баланс", chat=CHAT, message_id=w.mid, sender_chat=None), w.state(A)))
    run(routing.dispatch_message(SimpleNamespace(from_user=w.users[A], text="баланс", chat=CHAT, message_id=w.mid, sender_chat=SimpleNamespace(id=-1)), w.state(A)))
    assert not sent(w)


def test_cooldown_blocks_spam(world, monkeypatch):
    monkeypatch.setattr(config, "GAME_COOLDOWN", 60.0)
    player(world, A, 500)
    casino.set_user_override(A, ["coin"], "0.1")
    run(say(world, A, "орел 10"))
    run(say(world, A, "орел 10"))
    assert bal(A) == 490                                  # вторая ставка в паузе не прошла


# ───────────── профиль, баланс, топ ─────────────

def test_profile_balance_top(world):
    player(world, A, 250)
    run(say(world, A, "Мой профиль"))
    txt = plain(last(world).text)
    assert "МОЙ ПРОФИЛЬ" in txt and "Игрок2001" in txt and "250" in txt and "Казино: игр 0" in txt
    assert any(u for _, _, u in ui.iter_buttons(last(world).markup) if u and "perc_test_bot" in u)      # кнопка «Открыть в боте»
    run(say(world, A, "баланс"))
    assert "250" in plain(last(world).text)
    run(say(world, A, "топ"))
    assert "Победителей пока нет" in plain(last(world).text)
    casino.set_user_override(A, ["coin"], "100")
    run(say(world, A, "орел 100"))
    run(say(world, A, "топ"))
    assert "Игрок2001" in plain(last(world).text) and "63 💎" in plain(last(world).text)
    run(say(world, A, "рейтинг"))
    assert "пуст" in plain(last(world).text)
    run(say(world, A, "казино"))
    assert "Минер 50" in plain(last(world).text)


# ───────────── рулетка ─────────────

def test_roulette_free_then_paid(world):
    player(world, A, 1000)
    casino.set_user_override(A, ["free"], "100")
    run(say(world, A, "рулетка"))
    s = roulette.today_spin(A)
    assert s is not None and s["diamonds"] > 0 and s["status"] == "need_id"
    assert "выпало" in plain(last(world).text) and f"{s['diamonds']} 💎" in plain(last(world).text)
    assert any(u and "start=casino" in u for _, _, u in ui.iter_buttons(last(world).markup))          # кнопка «Получить»
    run(say(world, A, "рулетка"))
    assert "уже использована" in plain(last(world).text) and "рулетка 5" in plain(last(world).text)
    before = bal(A)
    run(say(world, A, "рулетка 5"))
    assert bal(A) == before - roulette.pack_price(5)
    assert len(db.rows("SELECT 1 FROM roulette_spins WHERE user_id=? AND kind='paid'", (A,))) == 5


def test_paid_roulette_requires_free_first_and_funds(world):
    player(world, A, 1000)
    run(say(world, A, "рулетка 5"))
    assert "сначала" in plain(last(world).text) and bal(A) == 1000
    player(world, B, 0)
    run(say(world, B, "рулетка"))                        # бесплатная
    run(say(world, B, "рулетка 1"))
    assert "Недостаточно" in plain(last(world).text)


# ───────────── орёл и решка ─────────────

def test_coin_win_and_loss_in_chat(world):
    player(world, A, 1000)
    casino.set_user_override(A, ["coin"], "100")
    run(say(world, A, "орёл 100"))
    assert bal(A) == 900 and "выигрывает" in plain(last(world).text) and "63 💎" in plain(last(world).text)
    assert [(p["kind"], p["diamonds"]) for p in db.rows("SELECT * FROM roulette_spins WHERE user_id=?", (A,))] == [("coin", 63)]
    casino.set_user_override(A, ["coin"], "0.1")
    run(say(world, A, "решка 50р"))
    assert bal(A) == 850 and "не угадали" in plain(last(world).text)
    run(say(world, A, "орел все"))                          # «все» — но не больше максимальной ставки
    assert bal(A) == 850 - min(500, 850)


def test_coin_validation_messages(world):
    player(world, A, 100)
    run(say(world, A, "орел 5"))
    assert "Ставка — от" in plain(last(world).text) and bal(A) == 100
    run(say(world, A, "орел 500"))
    assert bal(A) == 100                                  # 500 > баланса: «не хватает», деньги не тронуты
    assert "Недостаточно" in plain(last(world).text)
    casino.toggle("coin")
    run(say(world, A, "орел 50"))
    assert "на паузе" in plain(last(world).text) and bal(A) == 100


# ───────────── минёр ─────────────

def test_mines_board_owner_only_and_cashout(world):
    player(world, A, 1000)
    player(world, B, 1000)
    casino.set_user_override(A, ["mines"], "100")
    run(say(world, A, "минер 100"))
    board = last(world)
    cells = [b for b in ui.iter_buttons(board.markup) if b[1] and b[1].startswith("gm:o:")]
    assert len(cells) == 25 and bal(A) == 900
    # чужая кнопка
    ans = run(tap(world, B, board, cells[0][1]))
    assert "не ваша игра" in ans[0][0] and bal(B) == 1000
    assert casino.mines_view(casino.active_mines(A))["open"] == []
    # открыть клетку своей игры
    run(tap(world, A, board, cells[0][1]))
    g = casino.active_mines(A)
    assert casino.mines_view(g)["open"] == [0] and "Забрать" in " ".join(t for t, _, _ in ui.iter_buttons(board.markup))
    # повторное нажатие на открытую клетку не ломается
    run(tap(world, A, board, "gm:x"))
    # забрать выигрыш: ставка на баланс не возвращается, приз — алмазы
    cash = [d for t, d, _ in ui.iter_buttons(board.markup) if d and d.startswith("gm:c:")][0]
    run(tap(world, A, board, cash))
    assert casino.active_mines(A) is None and bal(A) == 900
    assert "Забрал" in plain(board.text) and "💎" in plain(board.text)
    assert db.rows("SELECT * FROM roulette_spins WHERE user_id=? AND kind='mines'", (A,))
    # старые кнопки завершённой игры
    ans = run(tap(world, A, board, cells[1][1]))
    assert "завершена" in ans[0][0]


def test_mines_explosion_and_resend_board(world):
    player(world, A, 1000)
    casino.set_user_override(A, ["mines"], "1")           # минимум удачи — взрываемся почти наверняка
    run(say(world, A, "минер 50"))
    board = last(world)
    run(say(world, A, "минер"))                           # «минер» без ставки — поле присылается заново
    again = last(world)
    assert again.mid != board.mid and len([b for b in ui.iter_buttons(again.markup) if b[1] and b[1].startswith("gm:o:")]) == 25
    run(say(world, A, "минер 50"))
    assert "незавершённая" in plain(last(world).text)       # вторую игру одновременно начать нельзя
    cell = [b[1] for b in ui.iter_buttons(board.markup) if b[1].startswith("gm:o:")][3]
    for _ in range(40):
        run(tap(world, A, board, cell))
        if casino.active_mines(A) is None:
            break
    assert casino.active_mines(A) is None and "Мина" in plain(board.text) and bal(A) == 950
    assert not db.rows("SELECT 1 FROM roulette_spins WHERE user_id=? AND kind='mines'", (A,))


def test_mines_button_in_wrong_chat_is_stale(world):
    player(world, A, 1000)
    run(say(world, A, "минер 50"))
    board = last(world)
    answers = []

    async def answer(text=None, show_alert=False, **kw):
        answers.append(text)

    call = SimpleNamespace(data=[b[1] for b in ui.iter_buttons(board.markup) if b[1].startswith("gm:o:")][0], from_user=world.users[A], answer=answer,
                           message=SimpleNamespace(chat=OTHER, message_id=board.mid, photo=None))
    run(routing.dispatch_callback(call, world.state(A)))
    assert answers and "устарела" in answers[0] and casino.mines_view(casino.active_mines(A))["open"] == []


# ───────────── ссылка из чата в бота ─────────────

def test_start_casino_payload_opens_casino_hub(world):
    run(onboard(world, A, payload="casino"))
    assert "КАЗИНО" in plain(world.text(A))
