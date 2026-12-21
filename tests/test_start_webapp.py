"""/start не должен молчать из-за кнопки Mini App: плохой WEBAPP_URL не ломает главное меню."""
import pytest

from perc import config, ui
from tests.test_flows import A, onboard, plain, run


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(ui, "_webapp_blocked", False)
    yield
    ui._webapp_blocked = False


def _has_webapp(markup) -> bool:
    if markup is None:
        return False
    grid = markup["inline_keyboard"] if isinstance(markup, dict) else markup.inline_keyboard
    return any((b.get("web_app") if isinstance(b, dict) else getattr(b, "web_app", None)) for row in grid for b in row)


def _telegram_rejects_webapp(world):
    """Имитация Telegram: сообщение с кнопкой Mini App отклоняется (как при неподходящем адресе)."""
    orig = world.bot._new

    def new(chat_id, text, markup, photo=None):
        if _has_webapp(markup):
            raise RuntimeError("Bad Request: BUTTON_URL_INVALID")
        return orig(chat_id, text, markup, photo)

    world.bot._new = new


def _menu_buttons(world, uid):
    return [b[0] for b in world.buttons(world.ui_msg(uid))]


def test_start_without_https_url_has_no_app_button(world, monkeypatch):
    monkeypatch.setattr(config, "WEBAPP_URL", "http://example.com")
    _telegram_rejects_webapp(world)

    async def go():
        await onboard(world, A, "Alice")
        assert "МОЙ ПРОФИЛЬ" in plain(world.text(A))
        assert not any("приложение" in t.lower() for t in _menu_buttons(world, A))
        assert any("Турниры" in t for t in _menu_buttons(world, A))

    run(go())


def test_start_survives_telegram_rejecting_webapp_button(world, monkeypatch):
    monkeypatch.setattr(config, "WEBAPP_URL", "https://bad.example")
    _telegram_rejects_webapp(world)

    async def go():
        await onboard(world, A, "Alice")
        assert "МОЙ ПРОФИЛЬ" in plain(world.text(A))                    # меню показано, хотя Telegram отклонил кнопку
        assert not any(_has_webapp(m.markup) for m in world.bot.outbox)
        assert ui._webapp_blocked is True                                # дальше кнопку не отправляем
        await world.say(A, "/start")
        assert "МОЙ ПРОФИЛЬ" in plain(world.text(A))
        assert not any("приложение" in t.lower() for t in _menu_buttons(world, A))

    run(go())


def test_start_shows_app_button_when_url_is_fine(world, monkeypatch):
    monkeypatch.setattr(config, "WEBAPP_URL", "https://good.example")

    async def go():
        await onboard(world, A, "Alice")
        assert any("приложение" in t.lower() for t in _menu_buttons(world, A))
        assert any(_has_webapp(m.markup) for m in world.bot.outbox)

    run(go())
