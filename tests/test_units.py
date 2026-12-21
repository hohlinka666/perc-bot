import asyncio
import os
import re
import sqlite3

import pytest

from perc import card, config, db, emoji, services, ui
from perc.services import ServiceError
from perc.util import money, parse_amount, parse_signed_amount

OLD_SCHEMA = """
CREATE TABLE users(user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, referrer INTEGER, balance REAL DEFAULT 0,
 tournaments INTEGER DEFAULT 0, wins INTEGER DEFAULT 0, prizes INTEGER DEFAULT 0, prize_total REAL DEFAULT 0,
 rank TEXT DEFAULT 'PERC 1', referrals INTEGER DEFAULT 0, ui_chat INTEGER, ui_message INTEGER, created_at TEXT);
CREATE TABLE tournaments(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, description TEXT, date_text TEXT, format TEXT, slots TEXT, prize TEXT, rules TEXT, photo_id TEXT, active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE applications(id INTEGER PRIMARY KEY AUTOINCREMENT, tournament_id INTEGER, user_id INTEGER, team_name TEXT, roster TEXT, status TEXT DEFAULT 'pending', team_chat TEXT, created_at TEXT);
CREATE TABLE teams(id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER, name TEXT, description TEXT, invite_code TEXT UNIQUE, chat_link TEXT, status TEXT DEFAULT 'pending', recruitment INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE team_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER, user_id INTEGER, profile TEXT, status TEXT DEFAULT 'pending', created_at TEXT);
CREATE TABLE player_profiles(user_id INTEGER PRIMARY KEY, current_rank TEXT, highest_rank TEXT, stars INTEGER DEFAULT 0, lanes TEXT DEFAULT '');
CREATE TABLE transactions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount REAL, reason TEXT, created_at TEXT);
CREATE TABLE matches(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT, opponent TEXT, match_time TEXT, result TEXT);
"""


def test_migration_keeps_old_data(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    con = sqlite3.connect(path)
    con.executescript(OLD_SCHEMA)
    con.execute("INSERT INTO users(user_id,username,full_name,referrer,balance,tournaments,wins,referrals,created_at) VALUES(1,'a','Alice',NULL,150,5,2,1,'2026-01-01T10:00:00')")
    con.execute("INSERT INTO users(user_id,username,full_name,referrer,created_at) VALUES(2,'b','Bob',1,'2026-01-02T10:00:00')")
    con.execute("INSERT INTO users(user_id,username,full_name,created_at) VALUES(3,'c','Carl','2026-01-03T10:00:00')")
    con.execute("INSERT INTO teams(owner_id,name,description,invite_code,chat_link,status,created_at) VALUES(1,'Wolves','desc','team1','https://t.me/x1234','approved','2026-01-01')")
    con.execute("INSERT INTO team_requests(team_id,user_id,profile,status,created_at) VALUES(1,2,'p','approved','2026-01-02')")
    con.execute("INSERT INTO team_requests(team_id,user_id,profile,status,created_at) VALUES(1,3,'p','pending','2026-01-02')")
    con.execute("INSERT INTO team_requests(team_id,user_id,profile,status,created_at) VALUES(1,3,'p','pending','2026-01-03')")  # дубль
    con.execute("INSERT INTO transactions(user_id,amount,reason,created_at) VALUES(1,150,'bonus','2026-01-01')")
    con.execute("INSERT INTO tournaments(title,description,date_text,format,slots,prize,rules,created_at) VALUES('Cup','d','1 Jan','5x5','8','100','r','2026')")
    con.execute("INSERT INTO applications(tournament_id,user_id,team_name,roster,status,created_at) VALUES(1,1,'Wolves','r','approved','2026')")
    con.commit(); con.close()
    monkeypatch.setattr(config, "DB_PATH", path)
    db.init_db()
    db.init_db()  # повторный запуск безопасен
    u = services.get_user(1)
    assert u["balance"] == 150 and u["tournaments"] == 5 and u["referrals"] == 1
    assert services.get_user(2)["ref_paid"] == 1          # реферал не будет оплачен повторно
    assert services.user_team(1)["my_role"] == "captain"
    assert services.user_team(2)["my_role"] == "member"
    assert db.scalar("SELECT COUNT(*) FROM team_requests WHERE status='pending'") == 1   # дубль удалён
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1
    a = services.get_application(1)
    assert a["kind"] == "team" and a["status"] == "approved"
    assert services.get_tournament(1)["reg_open"] == 1


def test_roster_parser():
    r = services.parse_roster("A1 — золото\nB2 - exp\nC3 | mid\nD4, лес\nE5 — Roam")
    assert [x[1] for x in r] == ["Золото", "Опыт", "Мид", "Лес", "Роум"]
    for bad in ("a — золото", "A1 — золото\nA1 — мид\nC3 | mid\nD4, лес\nE5 — Roam", "A1 золото\nB2\nC3\nD4\nE5"):
        with pytest.raises(ServiceError):
            services.parse_roster(bad)


@pytest.mark.parametrize("link,ok", [("https://t.me/+AbCdEfGh", True), ("t.me/joinchat/AbCdEfGh", True), ("@percteamchat", True),
                                     ("https://t.me/percteam", True), ("http://evil.com/t.me/x", False), ("hello", False), ("", False),
                                     ("https://t.me/", False)])
def test_chat_link_validation(link, ok):
    if ok:
        assert services.validate_chat_link(link).startswith(("https://t.me", "http://t.me", "tg://"))
    else:
        with pytest.raises(ServiceError):
            services.validate_chat_link(link)


def test_amount_parsers():
    assert parse_amount("1 500,50 ₽") == 1500.5 and parse_amount("abc") is None and parse_amount("-5") is None and parse_amount("0") is None
    assert parse_signed_amount("-200") == -200 and parse_signed_amount("+50") == 50 and parse_signed_amount("x") is None
    assert money(1250) == "1 250 ₽"


def test_ranks():
    assert services.rank_for(0, 0) == "PERC 1" and services.rank_for(40, 20) == "PERC ELITE" and services.rank_for(40, 0) == "PERC 1"
    assert services.next_rank(0, 0)[0] == "PERC 2" and services.next_rank(40, 20) is None


def test_emoji_resolution_and_fallback():
    emoji.set_enabled(True)
    emoji._ids.clear()
    assert emoji.E("trophy") == "🏆"                             # пока id нет — обычный эмодзи
    n = emoji.apply_pack([("🏆", "111"), ("👥", "222"), ("✅️", "333")])
    assert n >= 3
    assert emoji.E("trophy") == '<tg-emoji emoji-id="111">🏆</tg-emoji>'
    assert emoji.icon_id("team") == "222" and emoji.icon_id("ok") == "333"
    assert emoji.strip_custom(emoji.E("trophy")) == "🏆"
    # кнопка: id вместо эмодзи в подписи; запасной режим — эмодзи в подписи
    def first(markup):          # с настоящим aiogram — объект, без него — словарь
        btn = (markup["inline_keyboard"] if isinstance(markup, dict) else markup.inline_keyboard)[0][0]
        return btn if isinstance(btn, dict) else btn.model_dump(exclude_none=True)
    btn = first(ui.render([[ui.B("Турниры", "t:list:0", icon="trophy", style="primary")]]))
    assert btn["icon_custom_emoji_id"] == "111" and btn["text"] == "Турниры" and btn["style"] == "primary"
    b2 = first(ui.render([[ui.B("Турниры", "t:list:0", icon="trophy")]], icons=False))
    assert b2["text"] == "🏆 Турниры" and "icon_custom_emoji_id" not in b2
    emoji.set_enabled(False)
    assert emoji.E("trophy") == "🏆"
    emoji.set_enabled(True)
    with pytest.raises(KeyError):
        emoji.E("no_such_icon")


def test_all_E_names_exist():
    import pathlib
    names = set()
    for p in pathlib.Path(__file__).resolve().parent.parent.glob("perc/**/*.py"):
        names |= set(re.findall(r"\bE\(\s*['\"](\w+)['\"]\s*\)", p.read_text()))
        names |= set(re.findall(r"icon=['\"](\w+)['\"]", p.read_text()))
        names |= set(re.findall(r"ui\.head\(\s*['\"](\w+)['\"]", p.read_text()))
    assert names - set(emoji.ICONS) == set()


def test_premium_emoji_rejected_by_telegram_falls_back(world):
    w = world
    emoji.apply_pack([("🏆", "111")])
    calls = []
    orig = w.bot.send_message

    async def flaky(chat_id, text, **kw):
        calls.append(text)
        if "tg-emoji" in text:
            raise RuntimeError("Bad Request: can't parse entities: custom emoji not allowed")
        return await orig(chat_id, text, **kw)

    w.bot.send_message = flaky
    sent = asyncio.new_event_loop().run_until_complete(ui.send(5, f"Привет {emoji.E('trophy')}"))
    assert sent is not None and len(calls) == 2 and "tg-emoji" not in calls[1]


def test_card_renders_for_long_names_and_big_numbers(tmp_path):
    u = {"user_id": 7, "full_name": "Очень-очень длинное имя пользователя с эмодзи 😀🔥 которое не помещается", "tournaments": 123456, "wins": 99999,
         "prizes": 1000, "prize_total": 123456789, "referrals": 5000, "created_at": "2026-12-01T10:00:00"}
    p = card.render_card(u, "PERC ELITE", None)
    assert p.exists() and p.stat().st_size > 20000
    assert card.clean_nick("😀🔥") == "Игрок PERC"


def test_unique_constraints_prevent_duplicates(world):
    A = 3001
    services.upsert_user(A, "a", "A"); services.upsert_user(3002, "b", "B")
    tid = services.create_team_request(A, "Team One", "T1", "Описание команды ок")
    with pytest.raises(ServiceError):
        services.create_team_request(3002, "team one", "T2", "Описание команды ок")     # то же имя
    with pytest.raises(ServiceError):
        services.create_team_request(3002, "Team Two", "t1", "Описание команды ок")     # тот же тег
    with pytest.raises(ServiceError):
        services.create_team_request(A, "Team Three", "T3", "Описание команды ок")      # вторая заявка того же капитана
    services.resolve_team(tid, True, 1000, link="https://t.me/+Abcdefg")
    with pytest.raises(ServiceError):
        services.resolve_team(tid, True, 1000, link="https://t.me/+Abcdefg")           # повторное решение
    with pytest.raises(ServiceError):
        services.resolve_team(tid, True, 1000, link="")                                 # без ссылки
    services.save_profile(3002, "Bee", "Эпик", "Мифик", ["Золото"])
    rid = services.request_join(tid, 3002)
    with pytest.raises(ServiceError):
        services.request_join(tid, 3002)
    with pytest.raises(ServiceError):
        services.resolve_join(rid, 3002, True)                                           # не капитан
    services.resolve_join(rid, A, True)
    with pytest.raises(ServiceError):
        services.resolve_join(rid, A, True)
    with pytest.raises(ServiceError):
        services.request_join(tid, 3002)                                                 # уже в команде


def test_review_cooldown_early_check():
    import pytest
    from perc import reviews, services
    services.ensure_user(4242, "u", "User") if hasattr(services, "ensure_user") else None
    reviews.check_cooldown(4242)  # нет отзывов — можно
    reviews.create_review(4242, "Отличные турниры, всё чётко", True)
    with pytest.raises(services.ServiceError):
        reviews.check_cooldown(4242)


def test_backup_snapshot_is_valid_sqlite_copy(world):
    import sqlite3
    from perc import backup, db
    db.execute("INSERT INTO settings(key,value) VALUES('probe','42') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    p = backup.make_snapshot()
    try:
        c = sqlite3.connect(str(p))
        assert c.execute("SELECT value FROM settings WHERE key='probe'").fetchone()[0] == "42"
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        c.close()
    finally:
        p.unlink()


def test_backup_command_sends_file_to_admin_and_daily_once(world, monkeypatch):
    import asyncio
    from perc import backup, config
    from tests.test_flows import ADMIN, A, onboard, run
    sent = []

    async def fake_doc(chat_id, document, **kw):
        sent.append((chat_id, document, kw.get("caption")))

    async def go():
        await onboard(world, A, "Alice")
        world.user(ADMIN, "Admin")
        world.subscribe(ADMIN)
        world.bot.send_document = fake_doc
        await world.say(ADMIN, "/backup")
        assert sent and sent[0][0] == ADMIN and ".sqlite3" in getattr(sent[0][1], "filename", sent[0][1])
        # обычный пользователь копию получить не может
        n = len(sent)
        await world.say(A, "/backup")
        assert len(sent) == n
        # суточная копия: один раз в день
        monkeypatch.setattr(config, "BACKUP_HOUR", 0)
        sent.clear()
        assert await backup.daily_backup() == len(config.ADMIN_IDS)
        assert await backup.daily_backup() == 0

    run(go())
