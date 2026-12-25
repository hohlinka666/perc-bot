"""REST API веб-аппа. Вся бизнес-логика — те же функции ``services`` / ``duels`` / ``roulette`` / ``casino``, что и у бота,
поэтому правила (проверки, транзакции, защита от дублей) одинаковы в обоих интерфейсах.

Каждый запрос подписан Telegram (заголовок ``X-Init-Data``); права администратора берутся только из ``config.ADMIN_IDS``.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from aiohttp import web

from .. import app as appmod
from .. import casino, config, duels, owner, roles, roulette, services, stars, subs, ui
from ..services import ServiceError
from . import auth

log = logging.getLogger("perc.web")

PER = 20


# ───────────────────────── общие помощники ─────────────────────────

def _plain(v: Any) -> Any:
    if hasattr(v, "keys") and not isinstance(v, dict):
        return {k: _plain(v[k]) for k in v.keys()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


def ok(data: Any = None, status: int = 200) -> web.Response:
    return web.json_response(_plain({"ok": True, **(data or {})}), status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))


def fail(message: str, status: int = 400, **extra: Any) -> web.Response:
    return web.json_response({"ok": False, "error": message, **extra}, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def _int(v: Any, name: str = "значение") -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ServiceError(f"Некорректное {name}.") from None


def _num(v: Any) -> float:
    try:
        return float(str(v).replace(",", ".").replace(" ", ""))
    except ValueError:
        raise ServiceError("Нужно число.") from None


def _txt(v: Any, limit: int = 3000) -> str:
    return str(v or "").strip()[:limit]


def uid_of(request: web.Request) -> int:
    return request["uid"]


def need_admin(request: web.Request) -> int:
    if not request["admin"]:
        raise web.HTTPForbidden(text=json.dumps({"ok": False, "error": "Только для администраторов."}, ensure_ascii=False),
                                content_type="application/json")
    section = ("casino" if request.path.startswith(("/api/admin/casino", "/api/admin/prizes")) else
               "tourney" if request.path.startswith(("/api/admin/tournaments", "/api/admin/apps")) else None)
    if not roles.allowed(section, request["uid"]):
        raise web.HTTPForbidden(text=json.dumps({"ok": False, "error": "Этим разделом управляет другой администратор."}, ensure_ascii=False),
                                content_type="application/json")
    return request["uid"]


async def notify(uid: int, text: str) -> None:
    """Уведомление в Telegram (как у бота). Ошибки доставки не критичны."""
    await ui.notify(uid, text)


# ───────────────────────── middleware ─────────────────────────

PUBLIC = {"/api/ping"}


@web.middleware
async def errors(request: web.Request, handler):
    try:
        return await handler(request)
    except ServiceError as exc:
        return fail(str(exc))
    except auth.AuthError as exc:
        return fail(str(exc), 401, code="auth")
    except web.HTTPException as exc:
        if exc.content_type == "application/json":
            return exc
        if request.path.startswith("/api/"):
            return fail(exc.reason or "Ошибка", exc.status)
        raise
    except Exception:  # noqa: BLE001
        log.exception("API %s %s", request.method, request.path)
        return fail("Внутренняя ошибка. Попробуйте ещё раз.", 500)


@web.middleware
async def authenticate(request: web.Request, handler):
    if not request.path.startswith("/api/") or request.path in PUBLIC:
        return await handler(request)
    user = auth.validate(request.headers.get("X-Init-Data", ""))
    uid = int(user["id"])
    name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or user.get("username") or f"ID{uid}"
    start = ""
    try:
        start = dict(__import__("urllib.parse", fromlist=["parse_qsl"]).parse_qsl(request.headers.get("X-Init-Data", ""))).get("start_param", "")
    except Exception:  # noqa: BLE001
        pass
    ref = int(start[3:]) if start.startswith("ref") and start[3:].isdigit() else None
    _, is_new = services.upsert_user(uid, user.get("username"), name, ref)
    request["uid"], request["user"] = uid, user
    request["admin"] = uid in config.ADMIN_IDS
    if owner.blocked(uid):
        return fail(owner.PAUSED_TEXT, 503, code="paused")
    if services.is_banned(uid):
        return fail("Ваш аккаунт ограничен администрацией.", 403, code="banned")
    if not request["admin"] and request.path != "/api/session":
        try:
            good, missing = await subs.check(uid)
        except subs.SubCheckError:
            good, missing = True, []         # Telegram временно не ответил — не блокируем игрока
        if not good:
            return fail("Подпишитесь на канал и чат, чтобы пользоваться приложением.", 403, code="subscribe", missing=missing,
                        links={"channel": config.CHANNEL_URL, "chat": config.CHAT_URL})
        info = services.confirm_subscription(uid)
        if info:
            await notify(info["referrer"], f"🎁 По вашей ссылке зарегистрировался {info['name']}. Награда: {info['bonus']:g} ₽ на баланс.")
    token = owner.set_actor(uid)
    try:
        return await handler(request)
    finally:
        owner.reset_actor(token)


# ───────────────────────── профиль ─────────────────────────

def user_view(uid: int) -> dict:
    u = services.get_user(uid)
    prof = services.get_profile(uid)
    nxt = services.next_rank(u["tournaments"], u["wins"])
    team = services.user_team(uid)
    n_un, tot_un = roulette.unclaimed_total(uid)
    return {
        "id": uid, "name": u["full_name"], "username": u["username"], "rank": services.refresh_rank(uid), "balance": u["balance"],
        "tournaments": u["tournaments"], "wins": u["wins"], "prizes": u["prizes"], "prize_total": u["prize_total"],
        "referrals": u["referrals"], "created_at": u["created_at"], "position": services.player_position(uid),
        "next_rank": {"name": nxt[0], "tournaments": nxt[1], "wins": nxt[2]} if nxt else None,
        "profile": _plain(prof) if prof else None,
        "team": {"id": team["id"], "name": team["name"], "tag": team["tag"], "role": team["my_role"]} if team else None,
        "unclaimed": {"n": n_un, "diamonds": tot_un},
    }


def public_config() -> dict:
    return {"min_topup": config.MIN_TOPUP, "min_withdraw": config.MIN_WITHDRAW, "ref_bonus": config.REF_BONUS,
            "min_payout": config.ROULETTE_MIN_PAYOUT, "bot": appmod.bot_username, "channel_url": config.CHANNEL_URL, "chat_url": config.CHAT_URL,
            "lanes": services.LANES, "game_ranks": services.GAME_RANKS, "ranks": [r[0] for r in services.RANKS],
            "team_max": config.TEAM_MAX_MEMBERS, "team_min": config.TEAM_MIN_ROSTER}


async def session(request):
    uid = uid_of(request)
    return ok({"user": user_view(uid), "admin": request["admin"], "config": public_config()})


async def me(request):
    return ok({"user": user_view(uid_of(request)), "admin": request["admin"]})


async def save_profile(request):
    uid, d = uid_of(request), await body(request)
    lanes = [x for x in (services.normalize_lane(str(l)) for l in (d.get("lanes") or [])) if x]
    services.save_profile(uid, _txt(d.get("game_nick"), 24), _txt(d.get("current_rank"), 40), _txt(d.get("highest_rank"), 40), lanes)
    return ok({"user": user_view(uid)})


# ───────────────────────── турниры ─────────────────────────

def _tour(t, uid: int) -> dict:
    cnt = services.tournament_counts(t["id"])
    mine = services.user_active_app(t["id"], uid)
    lim = services.slot_limit(t)
    state = ("finished" if t["finished"] else "closed" if not t["reg_open"] else "full" if lim is not None and cnt["approved"] >= lim else "open")
    return {"id": t["id"], "title": t["title"], "description": t["description"], "date": t["date_text"], "format": t["format"],
            "slots": t["slots"], "slot_limit": lim, "prize": t["prize"], "rules": t["rules"], "state": state, "approved": cnt["approved"],
            "pending": cnt["pending"], "mine": {"id": mine["id"], "status": mine["status"], "team": mine["team_name"]} if mine else None}


async def tournaments(request):
    uid = uid_of(request)
    items = [_tour(t, uid) for t in services.list_tournaments(True, 50, 0)]
    team = services.user_team(uid)
    return ok({"items": items, "captain": bool(team and team["my_role"] == "captain")})


async def tournament(request):
    uid = uid_of(request)
    t = services.get_tournament(_int(request.match_info["id"]))
    if not t or not t["active"]:
        raise ServiceError("Турнир не найден.")
    return ok({"tournament": _tour(t, uid)})


async def tournament_apply(request):
    uid, d = uid_of(request), await body(request)
    tid = _int(request.match_info["id"])
    if d.get("kind") == "team":
        aid = services.register_team(tid, uid)
    else:
        lane = services.normalize_lane(str(d.get("lane") or ""))
        if not lane:
            raise ServiceError("Выберите игровую линию.")
        prof = services.get_profile(uid)
        rank = prof["current_rank"] if prof and prof["current_rank"] else "не указан"
        aid = services.register_solo(tid, uid, _txt(d.get("nick"), 24), lane, rank)
    a = services.get_application(aid)
    services.log_event(uid, "application", f"Заявка #{aid} на турнир «{a['tour_title']}»", f"{a['team_name']}. Статус: на рассмотрении.")
    from ..handlers.admin import notify_new_application
    await notify_new_application(aid)
    return ok({"application": aid, "tournament": _tour(services.get_tournament(tid), uid)})


async def my_applications(request):
    uid = uid_of(request)
    return ok({"items": services.user_applications(uid, 30)})


async def application_cancel(request):
    uid = uid_of(request)
    services.cancel_application(_int(request.match_info["id"]), uid)
    return ok()


# ───────────────────────── 1v1 ─────────────────────────

def _duel(uid: int) -> dict:
    st = duels.settings()
    d = duels.ensure_today()
    if d is None:
        return {"enabled": False, "settings": st}
    ph = duels.phase(d)
    ents = duels.entries(d["id"])
    mine = duels.entry_of(d["id"], uid)
    return {"enabled": True, "id": d["id"], "day": d["day"], "phase": ph, "label": duels.phase_label(d), "window": duels.window_text(d),
            "fee": d["fee"], "prize": d["prize"], "slots": d["slots"], "taken": duels.seats_taken(d["id"]),
            "entries": [{"nick": e["nick"], "lane": e["lane"], "status": e["status"], "mine": e["user_id"] == uid} for e in ents],
            "mine": {"status": mine["status"], "nick": mine["nick"], "lane": mine["lane"]} if mine else None,
            "winner": (services.get_user(d["winner_id"])["full_name"] if d["winner_id"] else None),
            "history": _plain(duels.user_duels(uid, 6))}


async def duel(request):
    return ok({"duel": _duel(uid_of(request))})


async def duel_join(request):
    uid, d = uid_of(request), await body(request)
    cur = duels.ensure_today()
    if cur is None:
        raise ServiceError("Ежедневные турниры сейчас отключены.")
    e = duels.join(cur["id"], uid, _txt(d.get("nick"), 24), str(d.get("lane") or ""))
    services.log_event(uid, "duel", "Запись на турнир 1v1", f"{cur['day']} · взнос {cur['fee']:g} ₽.")
    if duels.seats_taken(cur["id"]) >= cur["slots"]:
        from ..handlers.admin import notify_admins
        await notify_admins("duelfull", cur["id"], f"⚔️ <b>Турнир 1v1 · состав набран</b>\nНа турнир {cur['day']} записались все {cur['slots']} игроков.", None)
    return ok({"duel": _duel(uid), "user": user_view(uid)})


async def duel_leave(request):
    uid = uid_of(request)
    cur = duels.ensure_today()
    if cur is None:
        raise ServiceError("Турнир не найден.")
    duels.leave(cur["id"], uid)
    return ok({"duel": _duel(uid), "user": user_view(uid)})


# ───────────────────────── команды ─────────────────────────

def _team_row(t) -> dict:
    return {"id": t["id"], "name": t["name"], "tag": t["tag"], "description": t["description"], "recruitment": bool(t["recruitment"]),
            "members": t["members"] if "members" in t.keys() else services.team_member_count(t["id"]),
            "wins": t["wins"], "tournaments": t["tournaments"]}


def _member(m) -> dict:
    return {"id": m["user_id"], "name": m["full_name"], "username": m["username"], "role": m["role"], "nick": m["game_nick"],
            "rank": m["current_rank"], "best": m["highest_rank"], "lanes": m["lanes"]}


async def teams(request):
    only_open = request.query.get("open") == "1"
    page = max(0, _int(request.query.get("page", 0)))
    total = services.count_teams(only_open)
    return ok({"items": [_team_row(t) for t in services.search_teams(PER, page * PER, only_open)], "total": total, "page": page, "per": PER})


async def team_view(request):
    uid = uid_of(request)
    t = services.get_team(_int(request.match_info["id"]))
    if not t or t["status"] != "approved":
        raise ServiceError("Команда не найдена.")
    mine = services.user_team(uid)
    prof = services.get_profile(uid)
    return ok({"team": _team_row(t), "members": [_member(m) for m in services.team_members(t["id"])],
               "can_join": not mine and bool(t["recruitment"]) and bool(prof and prof["game_nick"]), "has_profile": bool(prof and prof["game_nick"]),
               "position": services.team_position(t["id"]), "chat_link": t["chat_link"] if mine and mine["id"] == t["id"] else None})


async def my_team(request):
    uid = uid_of(request)
    t = services.user_team(uid)
    if not t:
        pend = services.pending_team_of(uid)
        reqs = _plain(services.user_requests_overview(uid)["joins"])
        return ok({"team": None, "pending": _team_row(pend) if pend else None, "requests": reqs})
    cap = t["my_role"] == "captain"
    out = {"team": {**_team_row(t), "chat_link": t["chat_link"], "invite": f"https://t.me/{appmod.bot_username}?start=team{t['id']}",
                    "role": t["my_role"], "position": services.team_position(t["id"])},
           "members": [_member(m) for m in services.team_members(t["id"])]}
    if cap:
        out["requests"] = [{"id": r["id"], "user_id": r["user_id"], "name": r["full_name"], "username": r["username"], "profile": r["profile"]}
                           for r in services.pending_join_requests(t["id"])]
    return ok(out)


async def team_create(request):
    uid, d = uid_of(request), await body(request)
    tid = services.create_team_request(uid, _txt(d.get("name"), 32), _txt(d.get("tag"), 5), _txt(d.get("description"), 500))
    services.log_event(uid, "team", "Заявка на создание команды", f"#{tid}: {_txt(d.get('name'), 32)}")
    from ..handlers.admin import notify_new_team
    await notify_new_team(tid)
    return ok({"id": tid})


async def team_join(request):
    uid = uid_of(request)
    tid = _int(request.match_info["id"])
    rid = services.request_join(tid, uid)
    t = services.get_team(tid)
    services.log_event(uid, "team_request", f"Заявка в команду «{t['name']}»", f"Заявка #{rid} отправлена капитану.")
    cap = services.team_captain(tid)
    if cap:
        u = services.get_user(uid)
        req = services.get_join_request(rid)
        await notify(cap["user_id"], f"👥 <b>Новая заявка в «{ui_esc(t['name'])}»</b>\nИгрок: {ui_esc(u['full_name'])}\n\n{ui_esc(req['profile'])}\n\n"
                                     "Решение можно принять в приложении: «Команды → Моя команда».")
    return ok({"id": rid})


def ui_esc(v: Any) -> str:
    from ..util import esc
    return esc(v)


async def team_request_resolve(request):
    uid = uid_of(request)
    rid = _int(request.match_info["id"])
    approve = request.match_info["action"] == "accept"
    req, team = services.resolve_join(rid, uid, approve)
    if approve:
        services.log_event(req["user_id"], "team_request", f"Вы приняты в команду «{team['name']}»", f"Капитан одобрил заявку #{rid}.")
        link = team["chat_link"]
        await notify(req["user_id"], f"✅ <b>Вы приняты в команду «{ui_esc(team['name'])}»</b>\n" + (f"Чат команды: {ui_esc(link)}" if link else "Ссылку на чат пришлёт капитан."))
    else:
        services.log_event(req["user_id"], "team_request", f"Заявка в «{req['team_name']}» отклонена", f"Капитан отклонил заявку #{rid}.")
        await notify(req["user_id"], f"❌ <b>Заявка в «{ui_esc(req['team_name'])}» отклонена</b>\nВ каталоге есть другие команды, а свою можно создать самому.")
    return ok()


def _my_captain_team(uid: int):
    t = services.user_team(uid)
    if not t or t["my_role"] != "captain":
        raise ServiceError("Только капитан может это делать.")
    return t


async def team_kick(request):
    uid, d = uid_of(request), await body(request)
    t = _my_captain_team(uid)
    target = _int(d.get("user_id"), "ID игрока")
    services.kick_member(t["id"], uid, target)
    services.log_event(target, "team", f"Вас исключили из команды «{t['name']}»", "")
    await notify(target, f"Вас исключили из команды «{ui_esc(t['name'])}».")
    return ok()


async def team_leave(request):
    uid = uid_of(request)
    t = services.user_team(uid)
    if not t:
        raise ServiceError("Вы не состоите в команде.")
    services.leave_team(t["id"], uid)
    cap = services.team_captain(t["id"])
    if cap:
        await notify(cap["user_id"], f"Игрок {ui_esc(services.get_user(uid)['full_name'])} покинул команду «{ui_esc(t['name'])}».")
    return ok()


async def team_recruitment(request):
    uid = uid_of(request)
    t = _my_captain_team(uid)
    return ok({"recruitment": services.toggle_recruitment(t["id"], uid)})


async def team_disband(request):
    uid = uid_of(request)
    t = _my_captain_team(uid)
    team, ids = services.disband_team(t["id"], uid)
    for m in ids:
        if m != uid:
            await notify(m, f"Команда «{ui_esc(team['name'])}» распущена капитаном.")
    return ok()


# ───────────────────────── рейтинг ─────────────────────────

async def rating(request):
    uid = uid_of(request)
    if request.query.get("kind") == "teams":
        return ok({"items": [{**_plain(t), "place": i + 1} for i, t in enumerate(services.top_teams(30))]})
    items = [{**_plain(p), "place": i + 1, "me": p["user_id"] == uid} for i, p in enumerate(services.top_players(30))]
    return ok({"items": items, "my_place": services.player_position(uid)})


# ───────────────────────── баланс ─────────────────────────

def _open_topup(uid: int):
    return services.row("SELECT * FROM payment_requests WHERE user_id=? AND kind='topup' AND status IN ('pending','details','paid') ORDER BY id DESC", (uid,))


def _balance(uid: int) -> dict:
    u = services.get_user(uid)
    pw = services.row("SELECT * FROM payment_requests WHERE user_id=? AND kind='withdraw' AND status='pending'", (uid,))
    return {"balance": u["balance"], "topup": _plain(_open_topup(uid)), "withdraw": _plain(pw),
            "transactions": _plain(services.transactions(uid, 40)), "stars": {"enabled": stars.stars_enabled(), "rate": stars.rate()}}


async def balance(request):
    return ok(_balance(uid_of(request)))


async def topup_create(request):
    uid, d = uid_of(request), await body(request)
    amount = _num(d.get("amount"))
    rid = services.create_topup_request(uid, amount)
    services.log_event(uid, "payment", f"Заявка на пополнение #{rid}", f"Сумма {amount:g} ₽. Ожидает реквизитов.")
    from ..handlers.admin import notify_new_payment
    await notify_new_payment(rid)
    return ok(_balance(uid))


async def topup_paid(request):
    uid, d = uid_of(request), await body(request)
    rid = _int(request.match_info["id"])
    p, first = services.mark_topup_paid(rid, uid)
    if _txt(d.get("comment"), 500):
        services.save_topup_proof(rid, uid, _txt(d.get("comment"), 500), None)
    if first:
        services.log_event(uid, "payment", f"Оплата по заявке #{rid} отмечена", f"Сумма {p['amount']:g} ₽. Ждёт проверки.")
        from ..handlers.admin import refresh_pay_cards
        await refresh_pay_cards(rid, alert=True)
    return ok(_balance(uid))


async def topup_cancel(request):
    uid = uid_of(request)
    rid = _int(request.match_info["id"])
    services.cancel_topup(rid, uid)
    from ..handlers.admin import refresh_pay_cards
    await refresh_pay_cards(rid, final=f"Заявка #{rid} отменена пользователем.")
    return ok(_balance(uid))


async def withdraw_create(request):
    uid, d = uid_of(request), await body(request)
    amount = _num(d.get("amount"))
    details = _txt(d.get("details"), 500)
    if len(details) < 5:
        raise ServiceError("Укажите реквизиты для выплаты (карта или счёт и получатель).")
    rid = services.create_payment_request(uid, "withdraw", amount, details)
    services.log_event(uid, "payment", f"Заявка на вывод #{rid}", f"Сумма {amount:g} ₽ зарезервирована.")
    from ..handlers.admin import notify_new_payment
    await notify_new_payment(rid)
    return ok(_balance(uid))


# ───────────────────────── рефералы, история, поддержка ─────────────────────────

async def referrals(request):
    uid = uid_of(request)
    return ok({"stats": services.referral_stats(uid), "link": f"https://t.me/{appmod.bot_username}?start=ref{uid}", "bonus": config.REF_BONUS,
               "items": _plain(services.referral_list(uid, 50, 0))})


async def history(request):
    uid = uid_of(request)
    page = max(0, _int(request.query.get("page", 0)))
    return ok({"items": _plain(services.user_events(uid, PER, page * PER)), "total": services.user_events_count(uid), "page": page, "per": PER,
               "overview": _plain(services.user_requests_overview(uid)) if page == 0 else None})


def _support(uid: int) -> dict:
    act = services.active_ticket(uid)
    return {"active": _plain(act), "messages": _plain(services.ticket_messages(act["id"], 40)) if act else [],
            "tickets": _plain(services.user_tickets(uid, 8))}


async def support(request):
    uid = uid_of(request)
    out = _support(uid)
    tid = request.query.get("ticket")
    if tid:
        t = services.get_ticket(_int(tid))
        if t and t["user_id"] == uid:
            out["viewing"] = {"ticket": _plain(t), "messages": _plain(services.ticket_messages(t["id"], 60))}
    return ok(out)


async def support_send(request):
    uid, d = uid_of(request), await body(request)
    text = _txt(d.get("text"))
    tid, is_new = services.add_ticket_message(uid, text)
    services.log_event(uid, "support", f"Обращение #{tid}" + (" создано" if is_new else " дополнено"), text[:120])
    from ..handlers.admin import notify_ticket
    await notify_ticket(tid, text, is_new)
    return ok(_support(uid))


async def support_close(request):
    uid = uid_of(request)
    act = services.active_ticket(uid)
    if not act:
        raise ServiceError("Активного обращения нет.")
    services.close_ticket(act["id"], uid)
    return ok(_support(uid))


# ───────────────────────── казино ─────────────────────────

def _mines_state(uid: int):
    g = casino.active_mines(uid)
    return casino.mines_view(g) if g else None


def _roulette_state(uid: int) -> dict:
    s = roulette.today_spin(uid)
    return {"enabled": roulette.is_enabled(), "free_available": s is None and not roulette.fund_exhausted() and roulette.is_enabled(),
            "fund_exhausted": roulette.fund_exhausted(), "today": _plain(s), "left_text": roulette.left_text(),
            "can_buy": roulette.can_buy(uid), "price": roulette.price(), "packs": [{"n": n, "price": roulette.pack_price(n)} for n in roulette.PACKS],
            "prizes": [d for d in roulette.prize_amounts() if d > 0], "min_payout": config.ROULETTE_MIN_PAYOUT}


def _casino(uid: int) -> dict:
    lo, hi = casino.bet_limits()
    u = services.get_user(uid)
    n, total = roulette.unclaimed_total(uid)
    return {"balance": u["balance"], "min_bet": lo, "max_bet": hi, "presets": casino.presets(), "rate": casino.diamond_rate(),
            "max_win_diamonds": casino.to_diamonds(casino.max_win()),
            "coin": {"enabled": casino.is_enabled("coin"), "mult": casino.coin_mult()},
            "mines": {"enabled": casino.is_enabled("mines"), "count": casino.mines_count(), "ladder": casino.mult_ladder(6), "active": _mines_state(uid)},
            "roulette": _roulette_state(uid), "unclaimed": {"n": n, "diamonds": total}}


async def casino_state(request):
    return ok(_casino(uid_of(request)))


async def coin_play(request):
    uid, d = uid_of(request), await body(request)
    res = casino.coin_flip(uid, d.get("bet"), str(d.get("side")))
    return ok({"result": res, "casino": _casino(uid)})


async def mines_start(request):
    uid, d = uid_of(request), await body(request)
    casino.mines_start(uid, d.get("bet"))
    return ok({"casino": _casino(uid)})


async def mines_open(request):
    uid, d = uid_of(request), await body(request)
    g = casino.mines_open(uid, _int(d.get("id")), _int(d.get("cell")))
    return ok({"game": casino.mines_view(g), "casino": _casino(uid)})


async def mines_cashout(request):
    uid, d = uid_of(request), await body(request)
    g = casino.mines_cashout(uid, _int(d.get("id")))
    return ok({"game": casino.mines_view(g), "casino": _casino(uid)})


async def roulette_spin(request):
    uid = uid_of(request)
    s = roulette.spin(uid)
    return ok({"spins": [_plain(s)], "summary": roulette.summarize([s]), "casino": _casino(uid)})


async def roulette_buy(request):
    uid, d = uid_of(request), await body(request)
    n = _int(d.get("n"))
    if not roulette.can_buy(uid):
        raise ServiceError("Докрутка откроется после бесплатной прокрутки.")
    spins = roulette.buy_spins(uid, n)
    return ok({"spins": _plain(spins), "summary": roulette.summarize(spins), "casino": _casino(uid)})


async def roulette_claim(request):
    uid, d = uid_of(request), await body(request)
    cl = roulette.submit_id(uid, _txt(d.get("text"), 100))
    from ..handlers import admin as adm
    from ..handlers import roulette as rlh
    await adm.notify_admins("rlprize", cl["batch"], rlh.prize_card(cl), rlh.prize_rows(cl))
    return ok({"claim": _plain(cl), "casino": _casino(uid)})


async def roulette_my(request):
    uid = uid_of(request)
    return ok({"days": _plain(roulette.user_day_summary(uid, 10)), "spins": _plain(roulette.user_spins(uid, 15))})


# ───────────────────────── админка ─────────────────────────

async def adm_summary(request):
    need_admin(request)
    st = services.admin_stats()
    return ok({"stats": st, "counters": services.admin_counters(), "prizes_pending": roulette.count("pending"),
               "casino": {"coin": casino.stats("coin"), "mines": casino.stats("mines"), "roulette": roulette.stats()}})


def _pay_view(p) -> dict:
    d = _plain(p)
    u = services.get_user(p["user_id"])
    d["user"] = {"id": u["user_id"], "name": u["full_name"], "username": u["username"]} if u else None
    return d


async def adm_payments(request):
    need_admin(request)
    status = request.query.get("status", "open")
    items = services.list_payments_open(60, 0) if status == "open" else services.list_payments_admin(status, 60, 0)
    return ok({"items": [_pay_view(p) for p in items]})


async def adm_pay_requisites(request):
    aid, d = need_admin(request), await body(request)
    rid = _int(request.match_info["id"])
    text = _txt(d.get("text"), 1500)
    if not text:
        text = (services.pick_requisite() or {}) and services.pick_requisite()["text"] if services.pick_requisite() else ""
    services.send_requisites(rid, text, "admin", aid)
    from ..handlers.admin import refresh_pay_cards
    from ..handlers.balance import send_requisites_to_user
    await send_requisites_to_user(rid)
    await refresh_pay_cards(rid)
    return ok()


async def adm_pay_resolve(request):
    aid, d = need_admin(request), await body(request)
    rid = _int(request.match_info["id"])
    approve = request.match_info["action"] == "approve"
    reason = _txt(d.get("reason"), 300)
    p = services.resolve_payment(rid, aid, approve, "" if approve else reason)
    kind = "Пополнение" if p["kind"] == "topup" else "Вывод"
    from ..handlers.admin import refresh_pay_cards
    if approve:
        services.log_event(p["user_id"], "payment", f"{kind} #{rid} подтверждено", f"Сумма {p['amount']:g} ₽.")
        u = services.get_user(p["user_id"])
        await notify(p["user_id"], f"✅ <b>{kind} подтверждено</b>\nЗаявка #{rid} · {p['amount']:g} ₽\n"
                     + (f"Баланс: <b>{u['balance']:g} ₽</b>" if p["kind"] == "topup" else "Выплата отправлена по указанным реквизитам. Спасибо!"))
        await refresh_pay_cards(rid, final=f"✅ Заявка #{rid} подтверждена администратором.")
    else:
        services.log_event(p["user_id"], "payment", f"{kind} #{rid} отклонено", reason or "Без причины.")
        await notify(p["user_id"], f"❌ <b>{kind} отклонено</b>\nЗаявка #{rid} · {p['amount']:g} ₽\nПричина: {ui_esc(reason or 'не указана')}"
                     + ("\nЗарезервированная сумма вернулась на баланс." if p["kind"] == "withdraw" else ""))
        await refresh_pay_cards(rid, final=f"❌ Заявка #{rid} отклонена администратором.")
    return ok()


async def adm_teams(request):
    need_admin(request)
    items = services.list_teams_admin(request.query.get("status", "pending"), 60, 0)
    out = []
    for t in items:
        o = services.get_user(t["owner_id"])
        out.append({**_plain(t), "owner": {"id": o["user_id"], "name": o["full_name"], "username": o["username"]} if o else None})
    return ok({"items": out})


async def adm_team_resolve(request):
    aid, d = need_admin(request), await body(request)
    tid = _int(request.match_info["id"])
    approve = request.match_info["action"] == "approve"
    reason = _txt(d.get("reason"), 300)
    t = services.resolve_team(tid, approve, aid, link=_txt(d.get("link"), 300), reason=reason)
    from ..handlers.admin import sync_admin_cards
    if approve:
        from ..handlers.teams import invite_link
        services.log_event(t["owner_id"], "team", f"Команда «{t['name']}» одобрена", f"Чат: {t['chat_link']}")
        await notify(t["owner_id"], f"✅ <b>Команда одобрена</b>\n{ui_esc(t['name'])} [{ui_esc(t['tag'])}]\nЧат команды: {ui_esc(t['chat_link'])}\n"
                     f"Пригласительная ссылка для игроков:\n<code>{invite_link(tid)}</code>")
        await sync_admin_cards("team", tid, f"✅ Команда #{tid} одобрена администратором.")
    else:
        services.log_event(t["owner_id"], "team", f"Команда «{t['name']}» отклонена", reason or "Без указания причины.")
        await notify(t["owner_id"], f"❌ <b>Команда отклонена</b>\n{ui_esc(t['name'])}\nПричина: {ui_esc(reason or 'не указана')}")
        await sync_admin_cards("team", tid, f"❌ Команда #{tid} отклонена администратором.")
    return ok()


async def adm_apps(request):
    need_admin(request)
    items = services.list_apps_admin(request.query.get("status", "pending"), 60, 0)
    out = []
    for a in items:
        u = services.get_user(a["user_id"])
        out.append({**_plain(a), "user": {"id": u["user_id"], "name": u["full_name"], "username": u["username"]} if u else None,
                    "default_link": services.application_default_link(a["id"])})
    return ok({"items": out})


async def adm_app_resolve(request):
    aid, d = need_admin(request), await body(request)
    app_id = _int(request.match_info["id"])
    action = request.match_info["action"]
    reason = _txt(d.get("reason"), 300)
    from ..handlers.admin import sync_admin_cards
    if action == "approve":
        a = services.resolve_application(app_id, True, aid, link=_txt(d.get("link"), 300) or None)
        services.log_event(a["user_id"], "application", f"Заявка #{app_id} одобрена", f"Турнир «{a['tour_title']}». Чат: {a['team_chat']}")
        await notify(a["user_id"], f"✅ <b>Заявка одобрена</b>\nТурнир: {ui_esc(a['tour_title'])} · {ui_esc(a['tour_date'])}\n"
                     f"Участник: {ui_esc(a['team_name'])}\nЧат: {ui_esc(a['team_chat'])}")
        await sync_admin_cards("app", app_id, f"✅ Заявка #{app_id} одобрена администратором.")
    elif action == "decline":
        a = services.resolve_application(app_id, False, aid, reason=reason)
        services.log_event(a["user_id"], "application", f"Заявка #{app_id} отклонена", reason or "Без указания причины.")
        await notify(a["user_id"], f"❌ <b>Заявка отклонена</b>\nТурнир: {ui_esc(a['tour_title'])}\nУчастник: {ui_esc(a['team_name'])}\nПричина: {ui_esc(reason or 'не указана')}")
        await sync_admin_cards("app", app_id, f"❌ Заявка #{app_id} отклонена администратором.")
    else:
        raise ServiceError("Неизвестное действие.")
    return ok()


async def adm_prizes(request):
    need_admin(request)
    status = request.query.get("status", "pending")
    out = []
    for r in roulette.queue(status, 60, 0):
        cl = roulette.get_claim(r["batch"]) if r["batch"] else None
        out.append({**_plain(r), "game_id": cl["game_id"] if cl else None, "server_id": cl["server_id"] if cl else None})
    return ok({"items": out})


async def adm_prize_resolve(request):
    aid, d = need_admin(request), await body(request)
    batch = _int(request.match_info["batch"])
    action = request.match_info["action"]
    from ..handlers import admin as adm
    if action == "issued":
        before, after = roulette.mark_issued(batch, aid)
        text = f"✅ <b>Алмазы выданы</b>\n{after['total']} 💎 зачислены на аккаунт <code>{ui_esc(after['game_id'])}</code> ({ui_esc(after['server_id'])}). Приятной игры!"
        services.log_event(after["user_id"], "roulette", "Приз выдан", f"{after['total']} 💎")
        await notify(after["user_id"], text)
        await adm.sync_admin_cards("rlprize", batch, f"✅ Приз #{batch} выдан.")
    elif action == "decline":
        reason = _txt(d.get("reason"), 300) or "без указания причины"
        before, after = roulette.decline(batch, aid, reason)
        services.log_event(after["user_id"], "roulette", "Приз отклонён", reason)
        await notify(after["user_id"], f"❌ <b>Приз отклонён</b>\nЗаявка на {after['total']} 💎 отклонена.\nПричина: {ui_esc(reason)}")
        await adm.sync_admin_cards("rlprize", batch, f"❌ Приз #{batch} отклонён.")
    elif action == "reask":
        before, _ = roulette.request_id_again(batch, aid, "проверьте Game ID и Server ID")
        services.log_event(before["user_id"], "roulette", "Рулетка: уточните ID", "")
        await notify(before["user_id"], f"⚠️ <b>Уточните ID</b>\nНе удалось найти аккаунт <code>{ui_esc(before['game_id'])}</code> ({ui_esc(before['server_id'])}). "
                     f"Откройте приложение → Казино и отправьте ID заново — приз {before['total']} 💎 за вами.")
        await adm.sync_admin_cards("rlprize", batch, f"🔄 По призу #{batch} запрошен новый ID.")
    else:
        raise ServiceError("Неизвестное действие.")
    return ok()


async def adm_tickets(request):
    need_admin(request)
    out = []
    for t in services.list_tickets_admin(request.query.get("status", "active"), 60, 0):
        msgs = services.ticket_messages(t["id"], 30)
        out.append({**_plain(t), "messages": _plain(msgs)})
    return ok({"items": out})


async def adm_ticket_reply(request):
    aid, d = need_admin(request), await body(request)
    tid = _int(request.match_info["id"])
    text = _txt(d.get("text"))
    close = bool(d.get("close"))
    t = services.admin_reply_ticket(tid, aid, text, close)
    services.log_event(t["user_id"], "support", f"Ответ по обращению #{tid}", text[:120])
    await notify(t["user_id"], f"💬 <b>Ответ поддержки · обращение #{tid}</b>\n\n{ui_esc(text)}" + ("\n\nОбращение закрыто." if close else ""))
    from ..handlers.admin import sync_admin_cards
    if close:
        await sync_admin_cards("ticket", tid, f"Обращение #{tid} закрыто.")
    return ok()


async def adm_users(request):
    need_admin(request)
    q = (request.query.get("q") or "").strip()
    if q:
        u = services.find_user(q)
        items = [u] if u else []
    else:
        items = services.list_users(30, 0)
    return ok({"items": [{"id": u["user_id"], "name": u["full_name"], "username": u["username"], "balance": u["balance"], "rank": u["rank"],
                          "banned": bool(u["banned"]), "tournaments": u["tournaments"], "wins": u["wins"]} for u in items],
              "total": services.count_users()})


async def adm_user(request):
    need_admin(request)
    uid = _int(request.match_info["id"])
    u = services.get_user(uid)
    if not u:
        raise ServiceError("Игрок не найден.")
    return ok({"user": {**_plain(u), "profile": _plain(services.get_profile(uid))}, "transactions": _plain([t for t in services.transactions(uid, 15)
                                                                     if owner.is_owner(request["uid"]) or not t["by_owner"]]),
               "personal": casino.user_overrides().get(uid, {})})


async def adm_user_balance(request):
    aid, d = need_admin(request), await body(request)
    uid = _int(request.match_info["id"])
    amount = _num(d.get("amount"))
    reason = _txt(d.get("reason"), 200) or "Корректировка администратором"
    if not amount:
        raise ServiceError("Сумма не может быть нулевой.")
    bal = services.adjust_balance(uid, amount, "admin", reason, ref=None)
    services.log_event(uid, "balance", "Корректировка баланса", f"{amount:+g} ₽. {reason}")
    await notify(uid, f"{'➕' if amount > 0 else '➖'} <b>Баланс изменён</b>: {amount:+g} ₽\nПричина: {ui_esc(reason)}\nБаланс: <b>{bal:g} ₽</b>")
    return ok({"balance": bal})


async def adm_user_ban(request):
    need_admin(request)
    uid, d = _int(request.match_info["id"]), await body(request)
    if uid in config.ADMIN_IDS:
        raise ServiceError("Администратора нельзя заблокировать.")
    services.set_banned(uid, bool(d.get("banned")))
    return ok()


async def adm_tournaments(request):
    need_admin(request)
    out = []
    for t in services.list_tournaments(False, 40, 0):
        out.append({**_tour(t, 0), "active": bool(t["active"]), "reg_open": bool(t["reg_open"]), "finished": bool(t["finished"])})
    return ok({"items": out})


async def adm_tournament_create(request):
    need_admin(request)
    d = await body(request)
    title = _txt(d.get("title"), 80)
    if len(title) < 3:
        raise ServiceError("Название турнира — минимум 3 символа.")
    tid = services.create_tournament(title, _txt(d.get("description"), 1000), _txt(d.get("date"), 80), _txt(d.get("format"), 60),
                                     _txt(d.get("slots"), 30), _txt(d.get("prize"), 80), _txt(d.get("rules"), 1500), None)
    return ok({"id": tid})


async def adm_tournament_flag(request):
    need_admin(request)
    d = await body(request)
    services.set_tournament_flag(_int(request.match_info["id"]), str(d.get("field")), 1 if d.get("value") else 0)
    return ok()


CASINO_SETTERS = {
    "diamond_rate": casino.set_diamond_rate, "coin_chance": casino.set_coin_chance, "coin_mult": casino.set_coin_mult,
    "mines_luck": casino.set_mines_luck, "mines_edge": casino.set_mines_edge, "mines_count": casino.set_mines_count,
    "limits": casino.set_limits, "roulette_win_free": lambda t: roulette.set_win_chance(t, "free"),
    "roulette_win_paid": lambda t: roulette.set_win_chance(t, "paid"), "roulette_price": roulette.set_price, "roulette_budget": roulette.set_budget,
}


def _casino_admin() -> dict:
    lo, hi = casino.bet_limits()
    return {"diamond_rate": casino.diamond_rate(), "coin_chance": casino.coin_chance(), "coin_mult": casino.coin_mult(),
            "mines_luck": casino.mines_luck(), "mines_edge": casino.mines_edge(), "mines_count": casino.mines_count(),
            "limits": f"{casino.fmt(lo)} | {casino.fmt(hi)} | {casino.fmt(casino.max_win())}",
            "roulette_win_free": roulette.win_chance("free"), "roulette_win_paid": roulette.win_chance("paid"),
            "roulette_price": roulette.price(), "roulette_budget": roulette.daily_budget(),
            "enabled": {"coin": casino.is_enabled("coin"), "mines": casino.is_enabled("mines"), "roulette": roulette.is_enabled()},
            "stats": {"coin": casino.stats("coin"), "mines": casino.stats("mines"), "roulette": roulette.stats()}}


async def adm_casino(request):
    need_admin(request)
    return ok(_casino_admin())


async def adm_casino_set(request):
    need_admin(request)
    d = await body(request)
    fn = CASINO_SETTERS.get(str(d.get("key")))
    if not fn:
        raise ServiceError("Неизвестная настройка.")
    fn(str(d.get("value", "")))
    return ok(_casino_admin())


async def adm_casino_toggle(request):
    need_admin(request)
    d = await body(request)
    game = str(d.get("game"))
    if game == "roulette":
        roulette.toggle_enabled()
    elif game in ("coin", "mines"):
        casino.toggle(game)
    else:
        raise ServiceError("Неизвестная игра.")
    return ok(_casino_admin())


async def adm_casino_user(request):
    need_admin(request)
    d = await body(request)
    u = services.find_user(str(d.get("user", "")))
    if u is None:
        raise ServiceError("Игрок не найден — он должен хотя бы раз запустить бота.")
    kinds = casino.parse_kinds(str(d.get("game", "")))
    casino.set_user_override(u["user_id"], kinds, str(d.get("value", "")))
    return ok({"personal": casino.user_overrides().get(u["user_id"], {})})


def setup(router: web.UrlDispatcher) -> None:
    g, p = router.add_get, router.add_post
    g("/api/ping", lambda r: ok({"pong": True}))
    g("/api/session", session)
    g("/api/me", me)
    p("/api/profile", save_profile)
    g("/api/tournaments", tournaments)
    g("/api/tournaments/{id}", tournament)
    p("/api/tournaments/{id}/apply", tournament_apply)
    g("/api/my/applications", my_applications)
    p("/api/applications/{id}/cancel", application_cancel)
    g("/api/duel", duel)
    p("/api/duel/join", duel_join)
    p("/api/duel/leave", duel_leave)
    g("/api/teams", teams)
    g("/api/teams/{id}", team_view)
    p("/api/teams", team_create)
    p("/api/teams/{id}/join", team_join)
    g("/api/my/team", my_team)
    p("/api/my/team/requests/{id}/{action:(accept|decline)}", team_request_resolve)
    p("/api/my/team/kick", team_kick)
    p("/api/my/team/leave", team_leave)
    p("/api/my/team/recruitment", team_recruitment)
    p("/api/my/team/disband", team_disband)
    g("/api/rating", rating)
    g("/api/balance", balance)
    p("/api/balance/topup", topup_create)
    p("/api/balance/topup/{id}/paid", topup_paid)
    p("/api/balance/topup/{id}/cancel", topup_cancel)
    p("/api/balance/withdraw", withdraw_create)
    g("/api/referrals", referrals)
    g("/api/history", history)
    g("/api/support", support)
    p("/api/support", support_send)
    p("/api/support/close", support_close)
    g("/api/casino", casino_state)
    p("/api/casino/coin", coin_play)
    p("/api/casino/mines/start", mines_start)
    p("/api/casino/mines/open", mines_open)
    p("/api/casino/mines/cashout", mines_cashout)
    p("/api/roulette/spin", roulette_spin)
    p("/api/roulette/buy", roulette_buy)
    p("/api/roulette/claim", roulette_claim)
    g("/api/roulette/my", roulette_my)
    # админка
    g("/api/admin/summary", adm_summary)
    g("/api/admin/payments", adm_payments)
    p("/api/admin/payments/{id}/requisites", adm_pay_requisites)
    p("/api/admin/payments/{id}/{action:(approve|decline)}", adm_pay_resolve)
    g("/api/admin/teams", adm_teams)
    p("/api/admin/teams/{id}/{action:(approve|decline)}", adm_team_resolve)
    g("/api/admin/apps", adm_apps)
    p("/api/admin/apps/{id}/{action:(approve|decline)}", adm_app_resolve)
    g("/api/admin/prizes", adm_prizes)
    p("/api/admin/prizes/{batch}/{action:(issued|decline|reask)}", adm_prize_resolve)
    g("/api/admin/tickets", adm_tickets)
    p("/api/admin/tickets/{id}/reply", adm_ticket_reply)
    g("/api/admin/users", adm_users)
    g("/api/admin/users/{id}", adm_user)
    p("/api/admin/users/{id}/balance", adm_user_balance)
    p("/api/admin/users/{id}/ban", adm_user_ban)
    g("/api/admin/tournaments", adm_tournaments)
    p("/api/admin/tournaments", adm_tournament_create)
    p("/api/admin/tournaments/{id}/flag", adm_tournament_flag)
    g("/api/admin/casino", adm_casino)
    p("/api/admin/casino/set", adm_casino_set)
    p("/api/admin/casino/toggle", adm_casino_toggle)
    p("/api/admin/casino/user", adm_casino_user)
