r"""Регистрация обработчиков и единая «охрана» (права, бан, подписки, FSM, ошибки).

Все хендлеры имеют вид ``async def handler(event, state)`` и регистрируются декораторами:

    @cb(r"^t:view:(\d+)$")               — callback-кнопка
    @cmd("start", public=True)           — команда
    @msg("team:name")                    — сообщение в состоянии FSM (имя состояния — строка)

Благодаря единому слою ``guard`` одни и те же проверки работают для всех экранов и покрываются тестами.
"""
from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from . import app, config, owner as own, roles, services, subs, ui
from .emoji import E
from .util import esc

log = logging.getLogger("perc.routing")

Handler = Callable[[Any, Any], Awaitable[None]]


@dataclass
class CbRoute:
    pattern: re.Pattern
    fn: Handler
    admin: bool
    public: bool
    keep: bool
    handler: Handler | None = None


@dataclass
class CmdRoute:
    names: tuple[str, ...]
    fn: Handler
    admin: bool
    public: bool
    handler: Handler | None = None


@dataclass
class MsgRoute:
    state: str | None
    fn: Handler
    admin: bool
    handler: Handler | None = None


PRECHECKOUT_ROUTES: list[Handler] = []
PAYMENT_ROUTES: list[Handler] = []
CB_ROUTES: list[CbRoute] = []
CMD_ROUTES: list[CmdRoute] = []
MSG_ROUTES: list[MsgRoute] = []
GROUP_MSG_ROUTES: list[Handler] = []                       # текстовые сообщения в группах (игровой чат)
GROUP_CB_ROUTES: list[tuple[re.Pattern, Handler]] = []     # кнопки под сообщениями в группах


def is_admin(uid: int) -> bool:
    return uid in config.ADMIN_IDS


def _is_callback(event) -> bool:
    return hasattr(event, "data") and hasattr(event, "message")


# ───────────────────────── экраны-блокировки ─────────────────────────

def gate_rows(missing: list[str] | None = None):
    return [
        [ui.B("Открыть канал", url=config.CHANNEL_URL, icon="megaphone", style="primary"),
         ui.B("Открыть чат", url=config.CHAT_URL, icon="chat", style="primary")],
        [ui.B("Проверить подписку", "sub:check", icon="refresh", style="success")],
    ]


def gate_text(missing: list[str], error: bool = False) -> str:
    ch = f"{E('no') if 'channel' in missing else E('ok')} Канал <b>{esc(config.CHANNEL)}</b> — " + \
         ("подписка не найдена" if "channel" in missing else "подписка подтверждена")
    ct = f"{E('no') if 'chat' in missing else E('ok')} Чат <b>{esc(config.CHAT)}</b> — " + \
         ("вас нет в участниках" if "chat" in missing else "вы в чате")
    text = (
        f"{ui.head('lock', 'ДОСТУП К PERC', 'Осталось выполнить условия доступа')}\n\n"
        "Чтобы пользоваться ботом — турнирами, командами, рейтингом и балансом, — нужно быть подписанным "
        "на наш канал и состоять в чате игроков.\n\n"
        f"{ch}\n{ct}\n\n"
        f"{E('info')} <b>Что делать дальше:</b>\n"
        "1. Нажмите кнопки ниже и подпишитесь / вступите.\n"
        "2. Вернитесь сюда и нажмите «Проверить подписку» — доступ откроется сразу, ваши данные и статистика сохранятся."
    )
    if error:
        text += (f"\n\n{E('warn')} Telegram не ответил при проверке. Это временно — нажмите «Проверить подписку» ещё раз.")
    return text


async def show_gate(event, missing: list[str], error: bool = False) -> None:
    await ui.show(event, gate_text(missing, error), gate_rows(missing), adopt=True)


async def _deny(event, text: str) -> None:
    if _is_callback(event):
        await ui.alert(event, text)
    else:
        await ui.show(event, f"{E('lock')} <b>Нет доступа</b>\n\n{esc(text)}",
                      [[ui.home_btn()]])


async def _fail(event, err: Exception | None, user_text: str) -> None:
    try:
        if _is_callback(event):
            await ui.alert(event, user_text)
        else:
            await ui.show(event, f"{E('warn')} <b>Что-то пошло не так</b>\n\n{esc(user_text)}", [[ui.home_btn()]])
    except Exception:  # noqa: BLE001
        log.exception("Не удалось показать сообщение об ошибке")


# ───────────────────────── единая охрана ─────────────────────────

async def guard(fn: Handler, event, state, *, admin: bool, public: bool, keep: bool = False,
                is_cb: bool | None = None, upsert: bool = True, owner: bool = False, top: bool = False,
                paused_ok: bool = False) -> None:
    is_cb = _is_callback(event) if is_cb is None else is_cb
    u = event.from_user
    uid = u.id
    if is_cb:
        ui.reset_answered()
    token = own.set_actor(uid)
    try:
        if upsert:
            services.upsert_user(uid, u.username, u.full_name)
        if not paused_ok and own.blocked(uid):
            if state is not None:
                await state.clear()
            if is_cb:
                return await ui.alert(event, own.PAUSED_TEXT)
            return await ui.show(event, f"{E('clock')} {own.PAUSED_TEXT}")
        if owner and not own.is_owner(uid):      # чужим панель владельца не показываем вовсе
            if is_cb:
                return await _stale_callback(event, state)
            if state is not None:
                await state.clear()
            return await _fallback_message(event, state)
        if top and not own.is_top(uid):
            return await _deny(event, "Этот раздел вам недоступен.")
        if admin and not is_admin(uid):
            return await _deny(event, "Этот раздел доступен только администраторам.")
        if admin and not roles.allowed(roles.section_of(fn), uid):
            return await _deny(event, "Этим разделом управляет другой администратор.")
        if not public and not is_admin(uid):
            if services.is_banned(uid):
                return await _deny(event, "Ваш аккаунт ограничен администрацией PERC. "
                                          "Если это ошибка — напишите в чат @percmlbbchat.")
            try:
                ok, missing = await subs.check(uid)
            except subs.SubCheckError:
                if state is not None:
                    await state.clear()
                return await show_gate(event, [], error=True)
            if not ok:
                if state is not None:
                    await state.clear()
                return await show_gate(event, missing)
        if is_cb and not keep and state is not None:
            await state.clear()      # любое «навигационное» нажатие отменяет незаконченный ввод
        await fn(event, state)
    except services.ServiceError as exc:
        await _fail(event, exc, str(exc))
    except Exception as exc:  # noqa: BLE001
        log.exception("Ошибка в обработчике %s", getattr(fn, "__name__", fn))
        await _fail(event, exc, "Не удалось выполнить действие из-за внутренней ошибки. "
                                "Попробуйте ещё раз или откройте главное меню. Мы уже получили отчёт об ошибке.")
    finally:
        own.reset_actor(token)
        if is_cb and not ui.was_answered():
            try:
                await event.answer()
            except Exception:  # noqa: BLE001
                pass


# ───────────────────────── декораторы ─────────────────────────

def cb(pattern: str, *, admin: bool = False, public: bool = False, keep: bool = False, owner: bool = False, top: bool = False):
    def deco(fn: Handler) -> Handler:
        route = CbRoute(re.compile(pattern), fn, admin, public, keep)

        async def handler(call, state):
            await guard(fn, call, state, admin=admin, public=public, keep=keep, is_cb=True, owner=owner, top=top)

        route.handler = handler
        CB_ROUTES.append(route)
        return fn
    return deco


def cmd(*names: str, admin: bool = False, public: bool = False, upsert: bool = True, owner: bool = False, top: bool = False):
    def deco(fn: Handler) -> Handler:
        route = CmdRoute(names, fn, admin, public)

        async def handler(message, state):
            await guard(fn, message, state, admin=admin, public=public, is_cb=False, upsert=upsert, owner=owner, top=top)

        route.handler = handler
        CMD_ROUTES.append(route)
        return fn
    return deco


def group_msg(fn: Handler) -> Handler:
    """Обработчик текстового сообщения в группе. Свою проверку чата/бана/подписки делает сам (экраны «подпишитесь»
    в группе нельзя показывать редактированием «живого» сообщения, как в личке)."""
    GROUP_MSG_ROUTES.append(fn)
    return fn


def group_cb(pattern: str):
    def deco(fn: Handler) -> Handler:
        GROUP_CB_ROUTES.append((re.compile(pattern), fn))
        return fn
    return deco


def pre_checkout(fn):
    """Обработчик pre_checkout_query (нужно ответить за 10 секунд — без проверок подписки и FSM)."""
    PRECHECKOUT_ROUTES.append(fn)
    return fn


def payment(fn: Handler) -> Handler:
    """Обработчик successful_payment. Деньги уже списаны, поэтому бан и подписки не проверяются — платёж зачисляется всегда."""
    async def handler(message, state):
        await guard(fn, message, state, admin=False, public=True, is_cb=False, paused_ok=True)

    handler.__name__ = fn.__name__
    PAYMENT_ROUTES.append(handler)
    return fn


def msg(state_name: str | None, *, admin: bool = False, owner: bool = False, top: bool = False):
    def deco(fn: Handler) -> Handler:
        route = MsgRoute(state_name, fn, admin)

        async def handler(message, state):
            await guard(fn, message, state, admin=admin, public=False, is_cb=False, owner=owner, top=top)

        route.handler = handler
        MSG_ROUTES.append(route)
        return fn
    return deco


def _group_message(fn: Handler) -> Handler:
    async def handler(message, state):
        u = message.from_user
        if u is not None and own.blocked(u.id):
            return
        await fn(message, state)
    return handler


def _group_callback(fn: Handler) -> Handler:
    async def handler(call, state):
        if own.blocked(call.from_user.id):
            return await ui.alert(call, own.PAUSED_TEXT)
        await fn(call, state)
    return handler


# ───────────────────────── подключение к aiogram ─────────────────────────

def install(dp) -> None:
    """Регистрирует все маршруты в диспетчере aiogram (порядок важен: команды → состояния → запасные)."""
    from aiogram import F, Router
    from aiogram.filters import Command, StateFilter

    router = Router(name="perc")
    private = F.chat.type == "private"
    for pf in PRECHECKOUT_ROUTES:
        router.pre_checkout_query.register(pf)
    for pay in PAYMENT_ROUTES:
        router.message.register(pay, F.successful_payment)
    for cr in CMD_ROUTES:
        router.message.register(cr.handler, Command(*cr.names), private)
    for mr in MSG_ROUTES:
        if mr.state is not None:
            router.message.register(mr.handler, StateFilter(mr.state), private)

    async def fallback_message(message, state):
        await guard(_fallback_message, message, state, admin=False, public=False, is_cb=False)

    groups = F.chat.type.in_({"group", "supergroup"})
    for gf in GROUP_MSG_ROUTES:
        router.message.register(_group_message(gf), groups, F.text)
    router.message.register(fallback_message, private)

    def make_filter(p: re.Pattern):
        def f(call):
            return bool(getattr(call, "data", None) and p.match(call.data))
        return f

    for br in CB_ROUTES:
        router.callback_query.register(br.handler, make_filter(br.pattern))

    for pat, gfn in GROUP_CB_ROUTES:
        router.callback_query.register(_group_callback(gfn), make_filter(pat))

    async def stale(call, state):
        await guard(_stale_callback, call, state, admin=False, public=True, is_cb=True)

    router.callback_query.register(stale)
    dp.include_router(router)


async def _fallback_message(message, state) -> None:
    """Сообщение вне сценария. Если идёт шаг с кнопками — молча удаляем лишний текст; иначе открываем главное меню."""
    from .handlers.profile import open_home
    if state is not None and await state.get_state():
        try:
            await app.bot.delete_message(chat_id=message.chat.id, message_id=message.message_id)
        except Exception:  # noqa: BLE001
            pass
        return
    await open_home(message)


async def _stale_callback(call, state) -> None:
    await ui.alert(call, "Эта кнопка устарела. Откройте главное меню командой /start.")


# ───────────────────────── диспетчеризация для тестов ─────────────────────────

async def dispatch_callback(call, state) -> None:
    for pat, gfn in GROUP_CB_ROUTES:
        if pat.match(call.data or ""):
            return await _group_callback(gfn)(call, state)
    for br in CB_ROUTES:
        if br.pattern.match(call.data or ""):
            return await br.handler(call, state)
    await functools.partial(guard, _stale_callback, call, state, admin=False, public=True, is_cb=True)()


async def dispatch_message(message, state) -> None:
    text = message.text or ""
    if getattr(getattr(message, "chat", None), "type", "private") in ("group", "supergroup"):
        for gf in GROUP_MSG_ROUTES:
            await _group_message(gf)(message, state)
        return
    if text.startswith("/"):
        name = text[1:].split()[0].split("@")[0].lower()
        for cr in CMD_ROUTES:
            if name in cr.names:
                return await cr.handler(message, state)
    cur = await state.get_state()
    if cur:
        for mr in MSG_ROUTES:
            if mr.state == cur:
                return await mr.handler(message, state)
    await guard(_fallback_message, message, state, admin=False, public=False, is_cb=False)
