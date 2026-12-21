"""Сквозная проверка игрового чата на НАСТОЯЩЕМ aiogram: фильтры группы, ответ реплаем, правка сообщения, кнопки минёра.

Сеть заменена поддельной сессией — запросы к Telegram записываются и не отправляются."""
import asyncio
import datetime

import pytest

pytest.importorskip("aiogram")

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from aiogram.types import CallbackQuery, Chat, ChatMemberMember, Message, Update, User, UserProfilePhotos  # noqa: E402

from perc import app, casino, config, routing, services  # noqa: E402
from perc.handlers import chatgames as cg  # noqa: E402


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name == "GetChatMember":
            return ChatMemberMember(status="member", user=User(id=method.user_id, is_bot=False, first_name="x"))
        if name in ("SendMessage", "SendPhoto"):
            return Message(message_id=900 + len(self.calls), date=datetime.datetime.now(), chat=Chat(id=method.chat_id, type="supergroup"),
                           text=getattr(method, "text", None))
        if name == "GetUserProfilePhotos":
            return UserProfilePhotos(total_count=0, photos=[])
        return True

    def sent(self, *names):
        return [c for c in self.calls if type(c).__name__ in names]


def test_group_commands_through_real_dispatcher(world, monkeypatch):
    monkeypatch.setattr(cg, "ROLL_DELAY", 0)
    monkeypatch.setattr(config, "GAME_COOLDOWN", 0.0)
    cg._last_cmd.clear()
    session = FakeSession()
    bot = Bot("123:test", session=session, default=DefaultBotProperties(parse_mode="HTML"))
    old = app.bot
    app.set_bot(bot, "perc_test_bot")
    try:
        dp = Dispatcher(storage=MemoryStorage())
        routing.install(dp)
        services.upsert_user(5, "pl", "Player")
        services.adjust_balance(5, 1000, "admin", "тест")
        group = Chat(id=-100777, type="supergroup", username="perclud777")
        other = Chat(id=-1, type="supergroup", username="other")
        user = User(id=5, is_bot=False, first_name="Player", username="pl")
        n = [0]

        def msg(text, chat=group):
            n[0] += 1
            return Update(update_id=n[0], message=Message(message_id=n[0], date=datetime.datetime.now(), chat=chat, from_user=user, text=text))

        async def go():
            for text in ("Мой профиль", "рулетка", "орел 50", "минер 25", "привет всем"):
                await dp.feed_update(bot, msg(text))
            await dp.feed_update(bot, msg("баланс", chat=other))                      # чужой чат — молчим
            g = casino.active_mines(5)
            press = Update(update_id=99, callback_query=CallbackQuery(
                id="1", from_user=user, chat_instance="x", data=f"gm:o:{g['id']}:0",
                message=Message(message_id=950, date=datetime.datetime.now(), chat=group, text="поле")))
            await dp.feed_update(bot, press)

        asyncio.get_event_loop_policy().new_event_loop().run_until_complete(go())
        sends = session.sent("SendMessage", "SendPhoto")
        assert {c.chat_id for c in sends} == {-100777}                                  # только игровой чат
        assert all(c.reply_parameters is not None for c in sends)                       # ответы реплаем на сообщение игрока
        assert any("МОЙ ПРОФИЛЬ" in (getattr(c, "text", None) or getattr(c, "caption", "")) for c in sends)
        assert len(session.sent("EditMessageText")) >= 3                                # рулетка, монета и нажатие клетки
        assert session.sent("AnswerCallbackQuery")
        assert casino.mines_view(casino.active_mines(5))["open"] == [0] or casino.active_mines(5) is None
    finally:
        app.set_bot(old, "perc_test_bot")
