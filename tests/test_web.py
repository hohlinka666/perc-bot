"""Mini App: подпись initData, права, подписки, казино через API (выигрыш — только алмазы), статика."""
import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from perc import casino, config, db, services
from perc.web import auth, server
from tests.test_flows import ADMIN, A, B

TOKEN = config.TOKEN


def hdr(uid, name="Игрок", **kw):
    return {"X-Init-Data": auth.sign({"id": uid, "first_name": name, "username": f"u{uid}"}, TOKEN, **kw)}


def call(coro_fn):
    async def go():
        async with TestClient(TestServer(server.build_app())) as c:
            return await coro_fn(c)
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(go())


# ───────────── подпись ─────────────

def test_auth_validate_signature_and_age():
    init = auth.sign({"id": 7, "first_name": "x"}, TOKEN)
    assert auth.validate(init, TOKEN)["id"] == 7
    with pytest.raises(auth.AuthError):
        auth.validate(init, "999:other")                               # чужой токен
    with pytest.raises(auth.AuthError):
        auth.validate(init.replace("%22id%22%3A7", "%22id%22%3A8"), TOKEN)   # подмена user_id
    with pytest.raises(auth.AuthError):
        auth.validate(auth.sign({"id": 7}, TOKEN, auth_date=int(time.time()) - 3 * 86400), TOKEN)   # устарел
    with pytest.raises(auth.AuthError):
        auth.validate("", TOKEN)


# ───────────── права и подписка ─────────────

def test_api_requires_signature_and_subscription(world):
    services.upsert_user(A, f"u{A}", "Alice")

    async def go(c):
        r = await c.get("/api/session")
        assert r.status == 401 and (await r.json())["code"] == "auth"
        r = await c.get("/api/session", headers={"X-Init-Data": "hash=abc"})
        assert r.status == 401
        r = await c.get("/api/me", headers=hdr(A))                      # не подписан на канал и чат
        j = await r.json()
        assert r.status == 403 and j["code"] == "subscribe" and "links" in j
        world.subscribe(A)
        r = await c.get("/api/me", headers=hdr(A))
        assert r.status == 200 and (await r.json())["user"]["id"] == A
    call(go)


def test_admin_endpoints_only_for_admins(world):
    services.upsert_user(A, f"u{A}", "Alice")
    world.subscribe(A)

    async def go(c):
        for path in ("/api/admin/summary", "/api/admin/prizes", "/api/admin/casino", "/api/admin/users"):
            r = await c.get(path, headers=hdr(A))
            assert r.status == 403, path
        for path, body in (("/api/admin/casino/set", {"key": "diamond_rate", "value": "1"}), (f"/api/admin/users/{A}/balance", {"amount": 999999})):
            r = await c.post(path, json=body, headers=hdr(A))
            assert r.status == 403, path
        assert services.get_user(A)["balance"] == 0 and casino.diamond_rate() == 3.0
        r = await c.get("/api/admin/summary", headers=hdr(ADMIN, "Admin"))
        assert r.status == 200 and (await r.json())["ok"]
        r = await c.post("/api/admin/casino/set", json={"key": "diamond_rate", "value": "2"}, headers=hdr(ADMIN, "Admin"))
        assert r.status == 200 and casino.diamond_rate() == 2.0
        r = await c.post("/api/admin/casino/set", json={"key": "nope", "value": "1"}, headers=hdr(ADMIN, "Admin"))
        assert r.status == 400
    call(go)


def test_banned_user_is_blocked(world):
    services.upsert_user(A, f"u{A}", "Alice")
    world.subscribe(A)
    services.set_banned(A, True)

    async def go(c):
        r = await c.get("/api/me", headers=hdr(A))
        assert r.status == 403 and (await r.json())["code"] == "banned"
    call(go)


# ───────────── казино: рубли только списываются, выигрыш — алмазы ─────────────

def test_casino_via_api_pays_diamonds_not_rubles(world):
    services.upsert_user(A, f"u{A}", "Alice")
    world.subscribe(A)
    services.adjust_balance(A, 1000, "admin", "тест")
    casino.set_user_override(A, ["coin"], "100")
    casino.set_user_override(A, ["mines"], "300")

    async def go(c):
        h = hdr(A)
        r = await c.post("/api/casino/coin", json={"bet": 100, "side": "h"}, headers=h)
        j = await r.json()
        assert j["ok"] and j["result"]["win"] and j["result"]["diamonds"] == 63 and j["casino"]["balance"] == 900
        assert j["casino"]["unclaimed"] == {"n": 1, "diamonds": 63}
        r = await c.post("/api/casino/mines/start", json={"bet": 100}, headers=h)
        g = (await r.json())["casino"]["mines"]["active"]
        r = await c.post("/api/casino/mines/open", json={"id": g["id"], "cell": 0}, headers=h)
        r = await c.post("/api/casino/mines/cashout", json={"id": g["id"]}, headers=h)
        j = await r.json()
        assert j["game"]["status"] == "cashed" and j["game"]["diamonds"] >= 1 and j["casino"]["balance"] == 800   # рубли не вернулись
        r = await c.post("/api/roulette/claim", json={"text": "123456789 (1234)"}, headers=h)
        j = await r.json()
        assert j["ok"] and j["claim"]["total"] >= 63 + 1             # монета (63) + выигрыш минёра
        assert j["casino"]["unclaimed"]["n"] == 0
        r = await c.post("/api/casino/coin", json={"bet": 5, "side": "h"}, headers=h)          # ставка ниже минимума
        assert r.status == 400 and not (await r.json())["ok"]
        r = await c.post("/api/casino/coin", json={"bet": 10, "side": "x"}, headers=h)
        assert r.status == 400
    call(go)
    # ни одной положительной проводки в рублях от казино
    assert not db.rows("SELECT 1 FROM transactions WHERE user_id=? AND kind='casino' AND amount>0", (A,))


def test_api_errors_are_json_not_500(world):
    services.upsert_user(A, f"u{A}", "Alice")
    world.subscribe(A)

    async def go(c):
        for method, path, body in (("post", "/api/casino/mines/open", {"id": "abc", "cell": 1}), ("post", "/api/duel/join", {"nick": "x", "lane": "?"}),
                                   ("get", "/api/teams/99999", None), ("post", "/api/balance/topup", {"amount": "много"}), ("get", "/api/tournaments/xyz", None)):
            r = await getattr(c, method)(path, json=body, headers=hdr(A)) if body is not None else await c.get(path, headers=hdr(A))
            j = await r.json()
            assert r.status in (400, 404) and j["ok"] is False and j["error"], (path, r.status, j)
    call(go)


# ───────────── статика ─────────────

def test_static_index_and_security_headers(world):
    async def go(c):
        r = await c.get("/")
        assert r.status == 200 and "text/html" in r.headers["Content-Type"]
        assert "frame-ancestors" in r.headers["Content-Security-Policy"] and r.headers["X-Content-Type-Options"] == "nosniff"
        html = await r.text()
        import re
        for src in re.findall(r'src="(/static/[^"]+)"', html) + re.findall(r'href="(/static/[^"]+)"', html):
            assert (await c.get(src)).status == 200, src                 # все подключённые файлы существуют
        r = await c.get("/static/../../config.py")
        assert r.status in (403, 404)
        r = await c.get("/api/ping")
        assert r.headers["Cache-Control"] == "no-store"
    call(go)


# ───────────── тема оформления ─────────────

def test_theme_assets_are_served_and_wired():
    async def go(c):
        html = await (await c.get("/")).text()
        assert '/static/theme.js' in html and html.index('/static/theme.js') < html.index('/static/core.js')   # до отрисовки: без вспышки
        assert 'content="light dark"' in html
        css = await (await c.get("/static/app.css")).text()
        assert ':root[data-theme="dark"]' in css and 'color-scheme: dark' in css
        js = await (await c.get("/static/theme.js")).text()
        assert 'PERC_THEME' in js and "localStorage" in js and 'prefers-color-scheme' in js
        return True
    assert call(go)


def test_every_theme_token_has_a_dark_value():
    """Каждый цветовой токен светлой темы переопределён в тёмной (иначе на тёмном фоне останется светлый цвет)."""
    import re
    from pathlib import Path
    css = (Path(server.STATIC_DIR) / "app.css").read_text(encoding="utf-8")
    light = re.search(r":root \{(.*?)\n\}", css, re.S).group(1)
    dark = re.search(r':root\[data-theme="dark"\] \{(.*?)\n\}', css, re.S).group(1)
    tok = lambda block: set(re.findall(r"(--[\w-]+):\s*#|(--[\w-]+):\s*rgba", block))
    names = lambda block: {a or b for a, b in tok(block)}
    missing = names(light) - names(dark)
    assert not missing, f"нет тёмного значения: {sorted(missing)}"
    assert "var(--violet-deep)" not in css                 # старый токен удалён — не должно остаться ссылок
