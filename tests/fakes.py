"""Поддельный Telegram для сквозных тестов обработчиков (без aiogram и сети)."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from types import SimpleNamespace

from perc import routing, services, ui


class FakeState:
    def __init__(self):
        self.st = None
        self.data = {}

    async def get_state(self):
        return self.st

    async def set_state(self, s=None):
        self.st = s

    async def update_data(self, **kw):
        self.data.update(kw)

    async def get_data(self):
        return dict(self.data)

    async def clear(self):
        self.st, self.data = None, {}


@dataclass
class Msg:
    chat_id: int
    mid: int
    text: str = ""
    photo: object = None
    markup: object = None
    deleted: bool = False
    history: list = field(default_factory=list)


class FakeBot:
    def __init__(self):
        self.msgs: dict[tuple[int, int], Msg] = {}
        self.counter = 100
        self.members: dict[tuple[str, int], str] = {}
        self.blocked: set[int] = set()
        self.seen_buttons: list[tuple[str, str | None, str | None]] = []
        self.outbox: list[Msg] = []

    def _record(self, markup):
        for b in ui.iter_buttons(markup):
            self.seen_buttons.append(b)

    def _new(self, chat_id, text, markup, photo=None):
        if chat_id in self.blocked:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.counter += 1
        m = Msg(chat_id, self.counter, text, photo, markup)
        self.msgs[(chat_id, m.mid)] = m
        self.outbox.append(m)
        self._record(markup)
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=m.mid)

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, **kw):
        return self._new(chat_id, text, reply_markup)

    async def send_photo(self, chat_id, photo, caption=None, reply_markup=None, parse_mode=None, **kw):
        return self._new(chat_id, caption or "", reply_markup, photo=photo)

    async def send_invoice(self, chat_id, title, description, payload, currency, prices, **kw):
        self.invoices = getattr(self, "invoices", [])
        self.invoices.append({"chat_id": chat_id, "payload": payload, "currency": currency, "prices": prices})
        return self._new(chat_id, f"[invoice] {title}", None)

    async def send_document(self, chat_id, document, **kw):
        return self._new(chat_id, "[document]", None)

    async def edit_message_text(self, chat_id, message_id, text, reply_markup=None, parse_mode=None, **kw):
        m = self.msgs.get((chat_id, message_id))
        if not m or m.deleted:
            raise RuntimeError("Bad Request: message to edit not found")
        if m.photo is not None:
            raise RuntimeError("Bad Request: there is no text in the message to edit")
        if m.text == text and m.markup == reply_markup:
            raise RuntimeError("Bad Request: message is not modified")
        m.history.append(m.text)
        m.text, m.markup = text, reply_markup
        self._record(reply_markup)

    async def edit_message_media(self, chat_id, message_id, media, reply_markup=None, **kw):
        m = self.msgs.get((chat_id, message_id))
        if not m or m.deleted:
            raise RuntimeError("Bad Request: message to edit not found")
        if m.photo is None:
            raise RuntimeError("Bad Request: there is no media in the message to edit")
        cap = media["caption"] if isinstance(media, dict) else media.caption
        m.text, m.markup = cap, reply_markup
        self._record(reply_markup)

    async def delete_message(self, chat_id, message_id):
        m = self.msgs.get((chat_id, message_id))
        if m:
            m.deleted = True
            del self.msgs[(chat_id, message_id)]
        return True

    async def get_chat_member(self, chat, uid):
        st = self.members.get((chat, uid), "left")
        return SimpleNamespace(status=st)

    async def get_user_profile_photos(self, uid, limit=1):
        return SimpleNamespace(photos=[])

    async def get_sticker_set(self, name):
        return SimpleNamespace(stickers=[])

    async def get_file(self, file_id):
        return SimpleNamespace(file_path=file_id)

    async def download_file(self, file_path, destination=None, **kw):
        import shutil
        shutil.copy(file_path, destination)

    async def download(self, *a, **k):
        return None


class World:
    def __init__(self, bot: FakeBot):
        self.bot = bot
        self.states: dict[int, FakeState] = {}
        self.users: dict[int, SimpleNamespace] = {}
        self.mid = 5000

    def user(self, uid, name=None, username=None):
        u = SimpleNamespace(id=uid, username=username if username is not None else f"user{uid}", full_name=name or f"User {uid}")
        self.users[uid] = u
        self.states.setdefault(uid, FakeState())
        return u

    def subscribe(self, uid):
        from perc import config
        self.bot.members[(config.CHANNEL, uid)] = "member"
        self.bot.members[(config.CHAT, uid)] = "member"

    def state(self, uid):
        return self.states.setdefault(uid, FakeState())

    def ui_msg(self, uid) -> Msg | None:
        u = services.get_user(uid)
        if not u or not u["ui_message"]:
            return None
        return self.bot.msgs.get((u["ui_chat"], u["ui_message"]))

    def last(self, uid) -> Msg | None:
        """Последнее сообщение бота этому пользователю."""
        for m in reversed(self.bot.outbox):
            if m.chat_id == uid and (m.chat_id, m.mid) in self.bot.msgs:
                return m
        return None

    def text(self, uid) -> str:
        m = self.ui_msg(uid)
        return m.text if m else ""

    def buttons(self, msg: Msg | None):
        return ui.iter_buttons(msg.markup) if msg else []

    def find_button(self, msg: Msg | None, needle: str):
        for t, data, url in self.buttons(msg):
            if needle.lower() in t.lower():
                return data, url
        raise AssertionError(f"Кнопка «{needle}» не найдена. Есть: {[b[0] for b in self.buttons(msg)]}")

    async def press(self, uid, data, msg: Msg | None = None):
        msg = msg or self.ui_msg(uid)
        assert msg is not None, f"у {uid} нет экрана"
        user = self.users[uid]
        answers = []

        async def answer(text=None, show_alert=False, **kw):
            answers.append((text, show_alert))

        call = SimpleNamespace(
            data=data, from_user=user, answer=answer,
            message=SimpleNamespace(chat=SimpleNamespace(id=msg.chat_id), message_id=msg.mid, photo=msg.photo),
        )
        await routing.dispatch_callback(call, self.state(uid))
        self.answers = answers
        return answers

    async def click(self, uid, label, msg: Msg | None = None):
        msg = msg or self.ui_msg(uid)
        data, url = self.find_button(msg, label)
        assert data, f"кнопка «{label}» — ссылка, а не callback"
        return await self.press(uid, data, msg)

    async def say(self, uid, text, photo=None):
        self.mid += 1
        user = self.users[uid]
        m = SimpleNamespace(from_user=user, text=text, photo=photo, entities=None, chat=SimpleNamespace(id=uid, type="private"),
                            message_id=self.mid)
        self.bot.msgs[(uid, self.mid)] = Msg(uid, self.mid, text)
        await routing.dispatch_message(m, self.state(uid))
        return m

    async def start(self, uid, payload=None):
        return await self.say(uid, "/start" + (f" {payload}" if payload else ""))
