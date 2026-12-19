"""Восстановление базы из файла: /restore → документ → проверка → подтверждение."""
import shutil
import sqlite3
from types import SimpleNamespace

from perc import backup, config, db, routing, services
from tests.test_flows import ADMIN, A, B, onboard, plain, run


def send_file(w, uid, path, name="perc-test.sqlite3"):
    w.mid += 1
    doc = SimpleNamespace(file_id=str(path), file_name=name, file_size=path.stat().st_size)
    m = SimpleNamespace(from_user=w.users[uid], text=None, document=doc, entities=None,
                        chat=SimpleNamespace(id=uid, type="private"), message_id=w.mid)
    return routing.dispatch_message(m, w.state(uid))


def test_restore_flow_replaces_data(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        services.adjust_balance(A, 500, "admin", "тест")
        snap = backup.make_snapshot()                      # «копия до сбоя»
        # после «пересборки контейнера» данные другие
        services.adjust_balance(A, -500, "admin", "потеряно")
        await onboard(w, B, "Bob")
        w.user(ADMIN, "Admin"); w.subscribe(ADMIN)
        await w.say(ADMIN, "/admin")
        assert any("Восстановить" in b[0] for b in w.buttons(w.ui_msg(ADMIN)))
        await w.click(ADMIN, "Восстановить")
        assert await w.state(ADMIN).get_state() == "adm:restore"
        # текст вместо файла
        await w.say(ADMIN, "привет")
        assert "НУЖЕН ФАЙЛ" in plain(w.text(ADMIN))
        # мусор вместо базы
        junk = snap.parent / "junk.sqlite3"
        junk.write_bytes(b"not a database at all")
        await send_file(w, ADMIN, junk)
        assert "ФАЙЛ НЕ ПОДХОДИТ" in plain(w.text(ADMIN)) and "не файл базы" in plain(w.text(ADMIN))
        # чужая SQLite без таблиц PERC
        other = snap.parent / "other.sqlite3"
        c = sqlite3.connect(other); c.execute("CREATE TABLE x(a)"); c.commit(); c.close()
        await send_file(w, ADMIN, other)
        assert "нет таблиц PERC" in plain(w.text(ADMIN))
        # настоящая копия
        await send_file(w, ADMIN, snap)
        t = plain(w.text(ADMIN))
        assert "ПОДТВЕРДИТЕ" in t and "Пользователей: 1" in t and "500" in t
        assert services.get_user(B) is not None            # пока ничего не заменено
        await w.click(ADMIN, "Заменить базу")
        assert "БАЗА ВОССТАНОВЛЕНА" in plain(w.text(ADMIN))
        assert services.get_user(A)["balance"] == 500
        assert services.get_user(B) is None                # Боба в копии не было
        safety = list(config.DATA_DIR.glob("pre_restore_*.sqlite3"))
        assert len(safety) == 1
        c = sqlite3.connect(safety[0]); assert c.execute("SELECT COUNT(*) FROM users WHERE user_id=?", (B,)).fetchone()[0] == 1; c.close()
        shutil.rmtree(snap.parent, ignore_errors=True)

    run(go())


def test_restore_old_version_gets_migrated(world, tmp_path):
    old = tmp_path / "old.sqlite3"
    c = sqlite3.connect(old)
    c.executescript("""CREATE TABLE users(user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, referrer INTEGER, balance REAL DEFAULT 0);
        CREATE TABLE transactions(id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, reason TEXT, created_at TEXT);
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO users(user_id,username,full_name,balance) VALUES(7,"old","Old",42);""")
    c.commit(); c.close()
    backup.restore_database(old)
    assert services.get_user(7)["balance"] == 42
    assert db.scalar("SELECT COUNT(*) FROM roulette_spins") == 0     # новые таблицы добавлены
    db.row("SELECT banned FROM users WHERE user_id=7")                # новые колонки добавлены


def test_restore_is_admin_only(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await w.say(A, "/restore")
        assert await w.state(A).get_state() != "adm:restore"
        await w.press(A, "a:rstgo")
        assert "БАЗА ВОССТАНОВЛЕНА" not in plain(w.text(A))

    run(go())
