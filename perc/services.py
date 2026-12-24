"""Бизнес-логика PERC BOT (без Telegram): пользователи, деньги, команды, турниры, поддержка.

Все функции синхронные и атомарные (транзакции SQLite). Ошибки пользователя —
``ServiceError`` с готовым русским текстом.
"""
from __future__ import annotations

import re
import sqlite3
import time
from typing import Any

from . import config, owner
from .db import execute, now, row, rows, scalar, tx


class ServiceError(Exception):
    """Ошибка бизнес-логики; str(e) можно показывать пользователю."""


# ───────────────────────── справочники ─────────────────────────

RANKS = [
    ("PERC 1", 0, 0), ("PERC 2", 3, 1), ("PERC 3", 8, 3),
    ("PERC 4", 15, 6), ("PERC 5", 25, 11), ("PERC ELITE", 40, 20),
]

GAME_RANKS = ["Воин", "Элита", "Мастер", "Грандмастер", "Эпик", "Легенда",
              "Мифик", "Мифическая честь", "Мифический страж", "Мифическая слава", "Бессмертный"]

LANES = ["Золото", "Опыт", "Мид", "Лес", "Роум"]
_LANE_ALIASES = {
    "золото": "Золото", "золотая": "Золото", "gold": "Золото", "голд": "Золото", "gl": "Золото", "стрелок": "Золото",
    "опыт": "Опыт", "exp": "Опыт", "эксп": "Опыт", "опытная": "Опыт", "xp": "Опыт",
    "мид": "Мид", "mid": "Мид", "центр": "Мид", "маг": "Мид", "middle": "Мид",
    "лес": "Лес", "jungle": "Лес", "джангл": "Лес", "лесник": "Лес", "jg": "Лес", "jungler": "Лес",
    "роум": "Роум", "roam": "Роум", "роумер": "Роум", "саппорт": "Роум", "support": "Роум", "танк": "Роум",
}


def normalize_lane(text: str) -> str | None:
    return _LANE_ALIASES.get((text or "").strip().lower().strip(".,"))


def rank_for(tournaments: int, wins: int) -> str:
    current = RANKS[0][0]
    for name, need_t, need_w in RANKS:
        if (tournaments or 0) >= need_t and (wins or 0) >= need_w:
            current = name
    return current


def next_rank(tournaments: int, wins: int):
    """Следующий ранг (имя, нужно турниров, нужно побед) или None, если ранг максимальный."""
    cur = rank_for(tournaments, wins)
    names = [r[0] for r in RANKS]
    idx = names.index(cur)
    return RANKS[idx + 1] if idx + 1 < len(RANKS) else None


# ───────────────────────── пользователи ─────────────────────────

def get_user(uid: int) -> sqlite3.Row | None:
    return row("SELECT * FROM users WHERE user_id=?", (uid,))


def upsert_user(uid: int, username: str | None, full_name: str, referrer: int | None = None):
    """Создаёт пользователя или обновляет имя. Возвращает (row, is_new)."""
    with tx() as c:
        existing = c.execute("SELECT user_id FROM users WHERE user_id=?", (uid,)).fetchone()
        if existing:
            c.execute("UPDATE users SET username=?, full_name=?, last_seen=? WHERE user_id=?",
                      (username or "", full_name, now(), uid))
            is_new = False
        else:
            ref = None
            if referrer and referrer != uid:
                if c.execute("SELECT 1 FROM users WHERE user_id=?", (referrer,)).fetchone():
                    ref = referrer
            c.execute("""INSERT INTO users(user_id,username,full_name,referrer,created_at,last_seen)
                         VALUES(?,?,?,?,?,?)""", (uid, username or "", full_name, ref, now(), now()))
            is_new = True
        r = c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    return r, is_new


def find_user(query: str) -> sqlite3.Row | None:
    q = (query or "").strip()
    if not q:
        return None
    if re.fullmatch(r"\d{4,15}", q):
        return get_user(int(q))
    q = q.lstrip("@").lower()
    return row("SELECT * FROM users WHERE lower(username)=?", (q,))


def set_ui(uid: int, chat_id: int | None, message_id: int | None, is_photo: bool) -> None:
    execute("UPDATE users SET ui_chat=?, ui_message=?, ui_photo=? WHERE user_id=?",
            (chat_id, message_id, 1 if is_photo else 0, uid))


def is_banned(uid: int) -> bool:
    return bool(scalar("SELECT banned FROM users WHERE user_id=?", (uid,), 0))


def set_banned(uid: int, banned: bool) -> None:
    execute("UPDATE users SET banned=? WHERE user_id=?", (1 if banned else 0, uid))


def refresh_rank(uid: int) -> str:
    u = get_user(uid)
    if not u:
        return RANKS[0][0]
    rank = rank_for(u["tournaments"], u["wins"])
    if rank != u["rank"]:
        execute("UPDATE users SET rank=? WHERE user_id=?", (rank, uid))
    return rank


def log_event(uid: int, kind: str, title: str, text: str = "") -> None:
    execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
            (uid, kind, title, text, now()))


def confirm_subscription(uid: int) -> dict[str, Any] | None:
    """Вызывается, когда пользователь прошёл проверку подписок.

    Если пользователя пригласили по реферальной ссылке и награда ещё не выдана — засчитывает
    реферала и начисляет REF_BONUS пригласившему (строго один раз). Возвращает данные для уведомления.
    """
    with tx() as c:
        u = c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        if not u or not u["referrer"] or u["ref_paid"]:
            return None
        cur = c.execute("UPDATE users SET ref_paid=1 WHERE user_id=? AND ref_paid=0", (uid,))
        if cur.rowcount != 1:
            return None
        ref = u["referrer"]
        c.execute("UPDATE users SET referrals=referrals+1 WHERE user_id=?", (ref,))
        bonus = config.REF_BONUS
        if bonus > 0:
            _adjust(c, ref, bonus, "referral", f"Награда за приглашённого игрока {u['full_name']} (ID {uid})", ref=f"user:{uid}")
        c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
                  (ref, "referral", "Новый реферал",
                   f"По вашей ссылке зарегистрировался {u['full_name']}. Награда: {bonus:g} ₽.", now()))
        return {"referrer": ref, "bonus": bonus, "name": u["full_name"], "username": u["username"], "uid": uid}


def referral_list(uid: int, limit: int, offset: int):
    return rows("""SELECT user_id, full_name, username, created_at, ref_paid FROM users
                   WHERE referrer=? ORDER BY created_at DESC LIMIT ? OFFSET ?""", (uid, limit, offset))


def referral_stats(uid: int) -> dict[str, Any]:
    invited = scalar("SELECT COUNT(*) FROM users WHERE referrer=?", (uid,))
    confirmed = scalar("SELECT COUNT(*) FROM users WHERE referrer=? AND ref_paid=1", (uid,))
    earned = scalar("SELECT COALESCE(SUM(amount),0) FROM transactions WHERE user_id=? AND kind='referral'", (uid,), 0.0)
    return {"invited": invited, "confirmed": confirmed, "earned": earned}


# ───────────────────────── деньги ─────────────────────────

def _adjust(c: sqlite3.Connection, uid: int, amount: float, kind: str, reason: str, ref: str | None = None) -> float:
    amount = round(float(amount), 2)
    u = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
    if not u:
        raise ServiceError("Пользователь не найден в базе.")
    new_balance = round((u["balance"] or 0) + amount, 2)
    if new_balance < 0:
        raise ServiceError(f"Недостаточно средств: на балансе {u['balance']:.2f} ₽, списание {abs(amount):.2f} ₽.")
    c.execute("UPDATE users SET balance=? WHERE user_id=?", (new_balance, uid))
    c.execute("""INSERT INTO transactions(user_id,amount,reason,created_at,kind,balance_after,ref,by_owner)
                 VALUES(?,?,?,?,?,?,?,?)""", (uid, amount, reason, now(), kind, new_balance, ref, int(owner.acting_as_owner())))
    return new_balance


def adjust_balance(uid: int, amount: float, kind: str, reason: str, ref: str | None = None) -> float:
    if abs(amount) > config.MAX_AMOUNT:
        raise ServiceError("Сумма слишком большая.")
    with tx() as c:
        return _adjust(c, uid, amount, kind, reason, ref)


def transactions(uid: int, limit: int, offset: int = 0):
    return rows("SELECT * FROM transactions WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?", (uid, limit, offset))


def transactions_count(uid: int) -> int:
    return scalar("SELECT COUNT(*) FROM transactions WHERE user_id=?", (uid,))


TOPUP_OPEN = ("pending", "details", "paid")   # статусы незавершённой заявки на пополнение


def create_payment_request(uid: int, kind: str, amount: float, details: str) -> int:
    if kind not in ("topup", "withdraw"):
        raise ServiceError("Неизвестный тип операции.")
    minimum = config.MIN_TOPUP if kind == "topup" else config.MIN_WITHDRAW
    if amount < minimum:
        raise ServiceError(f"Минимальная сумма — {minimum:g} ₽.")
    if amount > config.MAX_AMOUNT:
        raise ServiceError("Сумма превышает допустимый максимум.")
    with tx() as c:
        if kind == "topup":
            pending = c.execute("SELECT id FROM payment_requests WHERE user_id=? AND kind='topup' AND status IN ('pending','details','paid')",
                                (uid,)).fetchone()
        else:
            pending = c.execute("SELECT id FROM payment_requests WHERE user_id=? AND kind=? AND status='pending'",
                                (uid, kind)).fetchone()
        if pending:
            raise ServiceError(f"У вас уже есть незавершённая заявка #{pending['id']}. Завершите или отмените её, чтобы создать новую.")
        cur = c.execute("""INSERT INTO payment_requests(user_id,kind,amount,details,created_at)
                           VALUES(?,?,?,?,?)""", (uid, kind, amount, details, now()))
        rid = cur.lastrowid
        if kind == "withdraw":      # резервируем сумму сразу, чтобы нельзя было потратить дважды
            _adjust(c, uid, -amount, "withdraw_hold", f"Заявка на вывод #{rid} (резерв)", ref=f"pay:{rid}")
        return rid


def create_topup_request(uid: int, amount: float) -> int:
    """Заявка на пополнение: сначала сумма, затем администратор (или бот через REQUISITES_WAIT) присылает реквизиты."""
    return create_payment_request(uid, "topup", amount, "")


def get_payment(rid: int):
    return row("SELECT * FROM payment_requests WHERE id=?", (rid,))


def _check_owner_hidden(c: sqlite3.Connection, rid: int, admin_id: int | None) -> None:
    """Заявку, принятую владельцем, больше никто не может обработать."""
    p = c.execute("SELECT owner_hidden FROM payment_requests WHERE id=?", (rid,)).fetchone()
    if p and p["owner_hidden"] and not owner.is_owner(admin_id):
        raise ServiceError(f"Пользователь отменил заявку #{rid}.")


def send_requisites(rid: int, text: str, by: str, admin_id: int | None = None):
    """Реквизиты для оплаты. Срабатывает один раз: кто успел первым (админ или таймер), тот и отправил."""
    text = (text or "").strip()
    if len(text) < 5:
        raise ServiceError("Реквизиты слишком короткие — напишите номер карты/счёта и получателя.")
    if len(text) > 1500:
        raise ServiceError("Реквизиты слишком длинные — максимум 1500 символов.")
    who = f"{by}:{admin_id}" if admin_id else by
    with tx() as c:
        _check_owner_hidden(c, rid, admin_id)
        cur = c.execute("""UPDATE payment_requests SET status='details', requisites_text=?, requisites_at=?, requisites_by=?
                           WHERE id=? AND kind='topup' AND status='pending'""", (text, now(), who, rid))
        if cur.rowcount != 1:
            p = c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()
            if not p or p["kind"] != "topup":
                raise ServiceError("Заявка не найдена.")
            if p["status"] == "details" or p["status"] == "paid":
                raise ServiceError(f"Реквизиты по заявке #{rid} уже отправлены.")
            raise ServiceError(f"Заявка #{rid} уже обработана.")
        return c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()


def mark_topup_paid(rid: int, uid: int):
    """Пользователь сообщает об оплате. Возвращает (заявка, впервые_ли). Повторное нажатие безопасно."""
    with tx() as c:
        p = c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()
        if not p or p["user_id"] != uid or p["kind"] != "topup":
            raise ServiceError("Заявка не найдена.")
        if p["status"] == "paid":
            return p, False
        if p["status"] == "pending":
            raise ServiceError("Реквизиты ещё не получены — подождите сообщения с реквизитами.")
        if p["status"] != "details":
            raise ServiceError(f"Заявка #{rid} уже обработана.")
        c.execute("UPDATE payment_requests SET status='paid', paid_at=? WHERE id=? AND status='details'", (now(), rid))
        return c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone(), True


def save_topup_proof(rid: int, uid: int, text: str | None, file_id: str | None):
    with tx() as c:
        p = c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()
        if not p or p["user_id"] != uid or p["kind"] != "topup" or p["status"] != "paid":
            raise ServiceError("Заявка не найдена или уже обработана.")
        c.execute("UPDATE payment_requests SET proof_text=COALESCE(?,proof_text), proof_file=COALESCE(?,proof_file) WHERE id=?",
                  ((text or "")[:500] or None, file_id, rid))
        return c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()


def cancel_topup(rid: int, uid: int):
    with tx() as c:
        p = c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()
        if not p or p["user_id"] != uid or p["kind"] != "topup":
            raise ServiceError("Заявка не найдена.")
        if p["status"] == "paid":
            raise ServiceError("Вы уже отметили оплату — заявку проверяет администратор. Если нужна отмена, напишите в поддержку.")
        if p["status"] not in ("pending", "details"):
            raise ServiceError(f"Заявка #{rid} уже обработана.")
        c.execute("UPDATE payment_requests SET status='cancelled', admin_note='Отменена пользователем', decided_at=? WHERE id=?",
                  (now(), rid))
        return c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()


def due_topups(now_dt=None, wait: int | None = None):
    """Заявки, по которым администратор не прислал реквизиты за отведённое время."""
    from datetime import datetime, timedelta
    wait = config.REQUISITES_WAIT if wait is None else wait
    cutoff = ((now_dt or datetime.now()) - timedelta(seconds=wait)).isoformat(timespec="seconds")
    return rows("""SELECT * FROM payment_requests WHERE kind='topup' AND status='pending' AND created_at<=?
                   ORDER BY id""", (cutoff,))


def mark_sla_alerted(rid: int) -> bool:
    """True, если пометка поставлена впервые (чтобы предупредить админов о пустом пуле один раз)."""
    with tx() as c:
        cur = c.execute("UPDATE payment_requests SET sla_alerted=1 WHERE id=? AND sla_alerted=0", (rid,))
        return cur.rowcount == 1


def resolve_payment(rid: int, admin_id: int, approve: bool, note: str = ""):
    with tx() as c:
        _check_owner_hidden(c, rid, admin_id)
        p = c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()
        if not p:
            raise ServiceError("Заявка не найдена.")
        allowed = TOPUP_OPEN if p["kind"] == "topup" else ("pending",)
        if p["status"] not in allowed:
            raise ServiceError(f"Заявка #{rid} уже обработана.")
        marks = ",".join("?" * len(allowed))
        cur = c.execute(f"""UPDATE payment_requests SET status=?, admin_note=?, decided_at=?, decided_by=?
                            WHERE id=? AND status IN ({marks})""",
                        ("approved" if approve else "declined", note, now(), admin_id, rid, *allowed))
        if cur.rowcount != 1:
            raise ServiceError(f"Заявка #{rid} уже обработана.")
        if p["kind"] == "topup" and approve:
            # ref уникален для пополнений (частичный индекс) — второе зачисление по той же заявке невозможно
            try:
                _adjust(c, p["user_id"], p["amount"], "topup", f"Пополнение по заявке #{rid}", ref=f"pay:{rid}")
            except sqlite3.IntegrityError:
                raise ServiceError(f"По заявке #{rid} пополнение уже зачислено.")
        elif p["kind"] == "withdraw" and not approve:
            _adjust(c, p["user_id"], p["amount"], "refund", f"Возврат по отклонённой заявке на вывод #{rid}", ref=f"pay:{rid}")
        return c.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()


# ───────────────────────── настройки и пул реквизитов ─────────────────────────

def get_setting(key: str, default: str | None = None) -> str | None:
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return default if r is None else r["value"]


def set_setting(key: str, value: str) -> None:
    execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def add_requisite(title: str, text: str) -> int:
    title, text = (title or "").strip(), (text or "").strip()
    if not 2 <= len(title) <= 40:
        raise ServiceError("Название — от 2 до 40 символов (например, «Сбер Иван»).")
    if not 5 <= len(text) <= 1500:
        raise ServiceError("Текст реквизитов — от 5 до 1500 символов.")
    return execute("INSERT INTO requisites(title,text,active,created_at) VALUES(?,?,1,?)", (title, text, now()))


def list_requisites(only_active: bool = False):
    return rows("SELECT * FROM requisites" + (" WHERE active=1" if only_active else "") + " ORDER BY id")


def get_requisite(rid: int):
    return row("SELECT * FROM requisites WHERE id=?", (rid,))


def toggle_requisite(rid: int) -> bool:
    with tx() as c:
        r = c.execute("SELECT active FROM requisites WHERE id=?", (rid,)).fetchone()
        if not r:
            raise ServiceError("Реквизиты не найдены.")
        c.execute("UPDATE requisites SET active=? WHERE id=?", (0 if r["active"] else 1, rid))
        return not r["active"]


def delete_requisite(rid: int) -> None:
    execute("DELETE FROM requisites WHERE id=?", (rid,))


def pick_requisite():
    """Случайные реквизиты из активных; если пул пуст — запасной текст PAYMENT_INFO из .env. (текст, id) или None."""
    import random
    pool = list_requisites(True)
    if pool:
        r = random.choice(pool)
        execute("UPDATE requisites SET used=used+1 WHERE id=?", (r["id"],))
        return r["text"], r["id"]
    if config.PAYMENT_INFO:
        return config.PAYMENT_INFO, None
    return None


# ───────────────────────── команды ─────────────────────────

_CHAT_LINK_RE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(?:\+|joinchat/)?[\w\-]{4,}(?:/\d+)?/?$", re.I)


def validate_chat_link(text: str) -> str:
    link = (text or "").strip()
    if link.startswith("@") and re.fullmatch(r"@[A-Za-z][\w]{4,31}", link):
        return "https://t.me/" + link[1:]
    if link.startswith("tg://"):
        return link
    if _CHAT_LINK_RE.match(link):
        if not link.lower().startswith("http"):
            link = "https://" + link
        return link
    raise ServiceError("Это не похоже на ссылку на чат Telegram. Пришлите ссылку вида https://t.me/+AbCdEf… "
                       "или https://t.me/имя_чата.")


def get_team(tid: int):
    return row("SELECT * FROM teams WHERE id=?", (tid,))


def user_team(uid: int):
    """Команда, в которой состоит пользователь (одобренная)."""
    return row("""SELECT t.*, m.role AS my_role FROM team_members m
                  JOIN teams t ON t.id=m.team_id WHERE m.user_id=? AND t.status='approved'""", (uid,))


def pending_team_of(uid: int):
    return row("SELECT * FROM teams WHERE owner_id=? AND status='pending' ORDER BY id DESC", (uid,))


def team_members(tid: int):
    return rows("""SELECT m.user_id, m.role, m.joined_at, u.full_name, u.username, u.rank,
                          p.game_nick, p.current_rank, p.highest_rank, p.lanes
                   FROM team_members m
                   LEFT JOIN users u ON u.user_id=m.user_id
                   LEFT JOIN player_profiles p ON p.user_id=m.user_id
                   WHERE m.team_id=? ORDER BY CASE m.role WHEN 'captain' THEN 0 ELSE 1 END, m.joined_at""", (tid,))


def team_member_count(tid: int) -> int:
    return scalar("SELECT COUNT(*) FROM team_members WHERE team_id=?", (tid,))


def team_captain(tid: int):
    return row("SELECT user_id FROM team_members WHERE team_id=? AND role='captain'", (tid,))


_TAG_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9]{2,5}$")


def check_team_name(name: str) -> str:
    name = (name or "").strip()
    if not 3 <= len(name) <= 32:
        raise ServiceError("Название должно содержать от 3 до 32 символов.")
    if row("SELECT 1 FROM teams WHERE status IN ('pending','approved') AND lower(name)=lower(?)", (name,)):
        raise ServiceError("Команда с таким названием уже существует или ожидает одобрения. Придумайте другое название.")
    return name


def check_team_tag(tag: str) -> str:
    tag = (tag or "").strip().upper()
    if not _TAG_RE.match(tag):
        raise ServiceError("Тег — от 2 до 5 символов: только буквы и цифры, без пробелов (например, PERC).")
    if row("SELECT 1 FROM teams WHERE status IN ('pending','approved') AND upper(tag)=?", (tag,)):
        raise ServiceError("Такой тег уже занят. Выберите другой.")
    return tag


def create_team_request(uid: int, name: str, tag: str, description: str) -> int:
    name = (name or "").strip()
    tag = (tag or "").strip().upper()
    description = (description or "").strip()
    if not 3 <= len(name) <= 32:
        raise ServiceError("Название должно содержать от 3 до 32 символов.")
    if not _TAG_RE.match(tag):
        raise ServiceError("Тег — от 2 до 5 символов: только буквы и цифры, без пробелов (например, PERC).")
    if len(description) < 10:
        raise ServiceError("Описание слишком короткое — напишите хотя бы 10 символов: чем занимается команда, кого ищет.")
    if len(description) > 500:
        raise ServiceError("Описание слишком длинное — максимум 500 символов.")
    with tx() as c:
        if c.execute("SELECT 1 FROM team_members m JOIN teams t ON t.id=m.team_id "
                     "WHERE m.user_id=? AND t.status='approved'", (uid,)).fetchone():
            raise ServiceError("Вы уже состоите в команде. Чтобы создать новую, сначала покиньте текущую.")
        if c.execute("SELECT 1 FROM teams WHERE owner_id=? AND status='pending'", (uid,)).fetchone():
            raise ServiceError("У вас уже есть заявка на создание команды, она ожидает решения администратора.")
        if c.execute("SELECT 1 FROM teams WHERE status IN ('pending','approved') AND lower(name)=lower(?)", (name,)).fetchone():
            raise ServiceError("Команда с таким названием уже существует или ожидает одобрения. Придумайте другое название.")
        if c.execute("SELECT 1 FROM teams WHERE status IN ('pending','approved') AND upper(tag)=?", (tag,)).fetchone():
            raise ServiceError("Такой тег уже занят. Выберите другой.")
        cur = c.execute("""INSERT INTO teams(owner_id,name,tag,description,invite_code,status,recruitment,created_at)
                           VALUES(?,?,?,?,?,'pending',1,?)""",
                        (uid, name, tag, description, f"tmp{uid}_{time.time_ns()}", now()))
        tid = cur.lastrowid
        c.execute("UPDATE teams SET invite_code=? WHERE id=?", (f"team{tid}", tid))
        return tid


def resolve_team(tid: int, approve: bool, admin_id: int, link: str | None = None, reason: str = ""):
    """Решение администратора. Одобрение невозможно без ссылки на чат команды."""
    if approve:
        link = validate_chat_link(link or "")
    with tx() as c:
        t = c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()
        if not t:
            raise ServiceError("Команда не найдена.")
        if t["status"] != "pending":
            raise ServiceError(f"Заявка на команду «{t['name']}» уже обработана (статус: {t['status']}).")
        if approve:
            if c.execute("SELECT 1 FROM team_members WHERE user_id=?", (t["owner_id"],)).fetchone():
                raise ServiceError("Капитан уже вступил в другую команду — заявку одобрить нельзя. Отклоните её.")
            c.execute("""UPDATE teams SET status='approved', chat_link=?, decided_at=?, decided_by=?, recruitment=1
                         WHERE id=?""", (link, now(), admin_id, tid))
            c.execute("INSERT INTO team_members(team_id,user_id,role,joined_at) VALUES(?,?,?,?)",
                      (tid, t["owner_id"], "captain", now()))
        else:
            c.execute("UPDATE teams SET status='declined', decline_reason=?, decided_at=?, decided_by=? WHERE id=?",
                      (reason, now(), admin_id, tid))
        return c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()


def set_team_chat_link(tid: int, link: str) -> str:
    link = validate_chat_link(link)
    execute("UPDATE teams SET chat_link=? WHERE id=? AND status='approved'", (link, tid))
    return link


def request_join(tid: int, uid: int) -> int:
    with tx() as c:
        t = c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()
        if not t or t["status"] != "approved":
            raise ServiceError("Эта команда недоступна.")
        if c.execute("SELECT banned FROM users WHERE user_id=?", (uid,)).fetchone()["banned"]:
            raise ServiceError("Ваш аккаунт ограничен администрацией.")
        if c.execute("SELECT 1 FROM team_members WHERE user_id=?", (uid,)).fetchone():
            raise ServiceError("Вы уже состоите в команде. Чтобы вступить в другую, сначала покиньте текущую.")
        if c.execute("SELECT 1 FROM teams WHERE owner_id=? AND status='pending'", (uid,)).fetchone():
            raise ServiceError("Вы ожидаете одобрения собственной команды — подать заявку в другую пока нельзя.")
        if not t["recruitment"]:
            raise ServiceError(f"Набор в «{t['name']}» сейчас закрыт капитаном.")
        if c.execute("SELECT COUNT(*) n FROM team_members WHERE team_id=?", (tid,)).fetchone()["n"] >= config.TEAM_MAX_MEMBERS:
            raise ServiceError(f"В команде уже максимум игроков ({config.TEAM_MAX_MEMBERS}).")
        if c.execute("SELECT 1 FROM team_requests WHERE team_id=? AND user_id=? AND status='pending'", (tid, uid)).fetchone():
            raise ServiceError("Вы уже отправляли заявку в эту команду — она ожидает решения капитана.")
        prof = c.execute("SELECT * FROM player_profiles WHERE user_id=?", (uid,)).fetchone()
        if not prof or not prof["game_nick"]:
            raise ServiceError("Сначала заполните анкету игрока.")
        text = (f"Игровой ник: {prof['game_nick']}\nТекущий ранг: {prof['current_rank'] or 'не указан'}\n"
                f"Максимальный ранг: {prof['highest_rank'] or 'не указан'}\nЛинии: {prof['lanes'] or 'не указаны'}")
        cur = c.execute("INSERT INTO team_requests(team_id,user_id,profile,created_at) VALUES(?,?,?,?)",
                        (tid, uid, text, now()))
        return cur.lastrowid


def get_join_request(rid: int):
    return row("""SELECT tr.*, t.owner_id, t.name AS team_name, t.tag, t.chat_link, t.status AS team_status
                  FROM team_requests tr JOIN teams t ON t.id=tr.team_id WHERE tr.id=?""", (rid,))


def resolve_join(rid: int, captain_id: int, approve: bool):
    """Капитан принимает/отклоняет игрока. Возвращает (заявка, команда)."""
    with tx() as c:
        req = c.execute("""SELECT tr.*, t.owner_id, t.name AS team_name, t.tag, t.chat_link, t.status AS team_status
                           FROM team_requests tr JOIN teams t ON t.id=tr.team_id WHERE tr.id=?""", (rid,)).fetchone()
        if not req:
            raise ServiceError("Заявка не найдена.")
        cap = c.execute("SELECT 1 FROM team_members WHERE team_id=? AND user_id=? AND role='captain'",
                        (req["team_id"], captain_id)).fetchone()
        if not cap:
            raise ServiceError("Только капитан команды может рассматривать заявки.")
        if req["status"] != "pending":
            raise ServiceError("Эта заявка уже обработана.")
        if req["team_status"] != "approved":
            raise ServiceError("Команда больше не активна.")
        if not approve:
            c.execute("UPDATE team_requests SET status='declined', decided_at=?, decided_by=? WHERE id=?",
                      (now(), captain_id, rid))
            return req, None
        # проверки на момент принятия
        if c.execute("SELECT 1 FROM team_members WHERE user_id=?", (req["user_id"],)).fetchone():
            c.execute("UPDATE team_requests SET status='cancelled', decided_at=?, decided_by=? WHERE id=?",
                      (now(), captain_id, rid))
            raise ServiceError("Игрок уже вступил в другую команду — заявка аннулирована.")
        if c.execute("SELECT COUNT(*) n FROM team_members WHERE team_id=?", (req["team_id"],)).fetchone()["n"] >= config.TEAM_MAX_MEMBERS:
            raise ServiceError(f"В составе уже максимум игроков ({config.TEAM_MAX_MEMBERS}). Освободите место, чтобы принять игрока.")
        c.execute("INSERT INTO team_members(team_id,user_id,role,joined_at) VALUES(?,?,?,?)",
                  (req["team_id"], req["user_id"], "member", now()))
        c.execute("UPDATE team_requests SET status='approved', decided_at=?, decided_by=? WHERE id=?",
                  (now(), captain_id, rid))
        c.execute("""UPDATE team_requests SET status='cancelled', decided_at=? WHERE user_id=? AND status='pending'""",
                  (now(), req["user_id"]))
        team = c.execute("SELECT * FROM teams WHERE id=?", (req["team_id"],)).fetchone()
        return req, team


def pending_join_requests(tid: int):
    return rows("""SELECT tr.*, u.full_name, u.username FROM team_requests tr
                   LEFT JOIN users u ON u.user_id=tr.user_id
                   WHERE tr.team_id=? AND tr.status='pending' ORDER BY tr.id""", (tid,))


def kick_member(tid: int, captain_id: int, uid: int):
    with tx() as c:
        if not c.execute("SELECT 1 FROM team_members WHERE team_id=? AND user_id=? AND role='captain'", (tid, captain_id)).fetchone():
            raise ServiceError("Управлять составом может только капитан.")
        m = c.execute("SELECT role FROM team_members WHERE team_id=? AND user_id=?", (tid, uid)).fetchone()
        if not m:
            raise ServiceError("Этого игрока уже нет в составе.")
        if m["role"] == "captain":
            raise ServiceError("Капитана нельзя исключить. Чтобы закрыть команду, используйте «Распустить команду».")
        c.execute("DELETE FROM team_members WHERE team_id=? AND user_id=?", (tid, uid))
        return c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()


def leave_team(tid: int, uid: int):
    with tx() as c:
        m = c.execute("SELECT role FROM team_members WHERE team_id=? AND user_id=?", (tid, uid)).fetchone()
        if not m:
            raise ServiceError("Вы не состоите в этой команде.")
        if m["role"] == "captain":
            raise ServiceError("Капитан не может покинуть команду. Распустите её или попросите администратора помочь с передачей.")
        c.execute("DELETE FROM team_members WHERE team_id=? AND user_id=?", (tid, uid))
        return c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()


def disband_team(tid: int, by_uid: int, is_admin: bool = False):
    """Распускает команду. Возвращает (команда, [id бывших участников])."""
    with tx() as c:
        t = c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()
        if not t or t["status"] != "approved":
            raise ServiceError("Команда не найдена или уже распущена.")
        if not is_admin and not c.execute("SELECT 1 FROM team_members WHERE team_id=? AND user_id=? AND role='captain'", (tid, by_uid)).fetchone():
            raise ServiceError("Распустить команду может только капитан.")
        ids = [r["user_id"] for r in c.execute("SELECT user_id FROM team_members WHERE team_id=?", (tid,))]
        c.execute("DELETE FROM team_members WHERE team_id=?", (tid,))
        c.execute("UPDATE team_requests SET status='cancelled', decided_at=? WHERE team_id=? AND status='pending'", (now(), tid))
        c.execute("UPDATE teams SET status='disbanded', recruitment=0, decided_at=? WHERE id=?", (now(), tid))
        return t, ids


def toggle_recruitment(tid: int, captain_id: int) -> bool:
    with tx() as c:
        if not c.execute("SELECT 1 FROM team_members WHERE team_id=? AND user_id=? AND role='captain'", (tid, captain_id)).fetchone():
            raise ServiceError("Только капитан может менять набор.")
        cur = c.execute("SELECT recruitment FROM teams WHERE id=?", (tid,)).fetchone()["recruitment"]
        new = 0 if cur else 1
        c.execute("UPDATE teams SET recruitment=? WHERE id=?", (new, tid))
        return bool(new)


def search_teams(limit: int, offset: int, only_open: bool = False):
    extra = " AND t.recruitment=1" if only_open else ""
    return rows(f"""SELECT t.*, (SELECT COUNT(*) FROM team_members m WHERE m.team_id=t.id) AS members
                    FROM teams t WHERE t.status='approved'{extra} ORDER BY t.id DESC LIMIT ? OFFSET ?""", (limit, offset))


def count_teams(only_open: bool = False) -> int:
    extra = " AND recruitment=1" if only_open else ""
    return scalar(f"SELECT COUNT(*) FROM teams WHERE status='approved'{extra}")


# ───────────────────────── анкета игрока ─────────────────────────

def get_profile(uid: int):
    return row("SELECT * FROM player_profiles WHERE user_id=?", (uid,))


def save_profile(uid: int, game_nick: str, current_rank: str, highest_rank: str, lanes: list[str]) -> None:
    game_nick = (game_nick or "").strip()
    if not 2 <= len(game_nick) <= 24:
        raise ServiceError("Игровой ник — от 2 до 24 символов.")
    if not lanes:
        raise ServiceError("Выберите хотя бы одну игровую линию.")
    with tx() as c:
        c.execute("""INSERT INTO player_profiles(user_id,game_nick,current_rank,highest_rank,lanes,updated_at)
                     VALUES(?,?,?,?,?,?)
                     ON CONFLICT(user_id) DO UPDATE SET game_nick=excluded.game_nick,
                       current_rank=excluded.current_rank, highest_rank=excluded.highest_rank,
                       lanes=excluded.lanes, updated_at=excluded.updated_at""",
                  (uid, game_nick, current_rank, highest_rank, ", ".join(lanes), now()))


# ───────────────────────── турниры ─────────────────────────

def create_tournament(title, description, date_text, fmt, slots, prize, rules, photo_id) -> int:
    return execute("""INSERT INTO tournaments(title,description,date_text,format,slots,prize,rules,photo_id,created_at,active,reg_open)
                      VALUES(?,?,?,?,?,?,?,?,?,1,1)""",
                   (title, description, date_text, fmt, slots, prize, rules, photo_id, now()))


def get_tournament(tid: int):
    return row("SELECT * FROM tournaments WHERE id=?", (tid,))


def list_tournaments(active_only: bool, limit: int, offset: int):
    where = "WHERE active=1" if active_only else ""
    return rows(f"SELECT * FROM tournaments {where} ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))


def count_tournaments(active_only: bool) -> int:
    return scalar("SELECT COUNT(*) FROM tournaments" + (" WHERE active=1" if active_only else ""))


def slot_limit(t) -> int | None:
    m = re.search(r"\d+", t["slots"] or "")
    return int(m.group()) if m else None


def tournament_counts(tid: int) -> dict[str, int]:
    return {
        "pending": scalar("SELECT COUNT(*) FROM applications WHERE tournament_id=? AND status='pending'", (tid,)),
        "approved": scalar("SELECT COUNT(*) FROM applications WHERE tournament_id=? AND status='approved'", (tid,)),
    }


def _check_open(c: sqlite3.Connection, tid: int):
    t = c.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if not t or not t["active"]:
        raise ServiceError("Этот турнир недоступен.")
    if t["finished"]:
        raise ServiceError("Турнир уже завершён.")
    if not t["reg_open"]:
        raise ServiceError("Регистрация на этот турнир закрыта.")
    lim = slot_limit(t)
    if lim is not None:
        approved = c.execute("SELECT COUNT(*) n FROM applications WHERE tournament_id=? AND status='approved'", (tid,)).fetchone()["n"]
        if approved >= lim:
            raise ServiceError(f"Все места на турнире заняты ({approved}/{lim}).")
    return t


def parse_roster(text: str) -> list[tuple[str, str]]:
    """Строки вида «Ник — линия» → [(ник, линия)]. Подробные ошибки по строкам."""
    lines = [ln.strip() for ln in (text or "").replace("\r", "").split("\n") if ln.strip()]
    if len(lines) < config.TEAM_MIN_ROSTER:
        raise ServiceError(f"Нужно минимум {config.TEAM_MIN_ROSTER} игроков — вы прислали {len(lines)}. "
                           "Каждый игрок — с новой строки в формате «Ник — линия».")
    if len(lines) > config.TEAM_MAX_MEMBERS:
        raise ServiceError(f"Слишком много игроков: максимум {config.TEAM_MAX_MEMBERS} (основа и запасные).")
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    problems: list[str] = []
    for i, ln in enumerate(lines, 1):
        parts = [p.strip() for p in re.split(r"\s+[—–-]\s+|\s*[|;]\s*|\s*—\s*|\s*–\s*", ln, maxsplit=1) if p.strip()]
        if len(parts) != 2:
            parts = [p for p in re.split(r"\s*,\s*", ln, maxsplit=1) if p.strip()]
        if len(parts) != 2:
            problems.append(f"строка {i}: не найден разделитель между ником и линией")
            continue
        nick, lane_raw = parts[0], parts[1]
        lane = normalize_lane(lane_raw)
        if not 2 <= len(nick) <= 24:
            problems.append(f"строка {i}: ник «{nick[:30]}» должен быть от 2 до 24 символов")
        elif not lane:
            problems.append(f"строка {i}: линия «{lane_raw[:20]}» не распознана (допустимо: {', '.join(LANES)})")
        elif nick.lower() in seen:
            problems.append(f"строка {i}: ник «{nick}» указан дважды")
        else:
            seen.add(nick.lower())
            result.append((nick, lane))
    if problems:
        raise ServiceError("Исправьте состав:\n• " + "\n• ".join(problems[:6]))
    return result


def _user_in_active_app(c: sqlite3.Connection, tid: int, uid: int):
    return c.execute("""SELECT a.id, a.status, a.team_name FROM applications a
                        WHERE a.tournament_id=? AND a.status IN ('pending','approved','disqualified')
                          AND (a.user_id=? OR a.id IN (SELECT app_id FROM application_members WHERE user_id=?))""",
                     (tid, uid, uid)).fetchone()


def auto_roster(team_id: int) -> list[tuple[str, str]]:
    """Состав для заявки берём из команды: ник из анкеты (или имя в Telegram) и первая линия из анкеты."""
    out: list[tuple[str, str]] = []
    for m in team_members(team_id):
        nick = (m["game_nick"] or m["full_name"] or f"ID{m['user_id']}").strip()
        lane = ((m["lanes"] or "").split(",")[0].strip()) or "—"
        out.append((nick, lane))
    return out


def register_team(tid: int, uid: int, roster_text: str | None = None) -> int:
    """Командная заявка. Без roster_text состав берётся из команды автоматически — вводить ничего не нужно."""
    roster = parse_roster(roster_text) if roster_text else None
    with tx() as c:
        _check_open(c, tid)
        team = c.execute("""SELECT t.* FROM team_members m JOIN teams t ON t.id=m.team_id
                            WHERE m.user_id=? AND m.role='captain' AND t.status='approved'""", (uid,)).fetchone()
        if not team:
            raise ServiceError("Подавать командную заявку может только капитан одобренной команды.")
        if c.execute("SELECT 1 FROM applications WHERE tournament_id=? AND team_id=? AND status IN ('pending','approved')",
                     (tid, team["id"])).fetchone():
            raise ServiceError("Ваша команда уже подала заявку на этот турнир.")
        members = [r["user_id"] for r in c.execute("SELECT user_id FROM team_members WHERE team_id=?", (team["id"],))]
        for m in members:
            clash = _user_in_active_app(c, tid, m)
            if clash:
                who = "Вы" if m == uid else f"Игрок команды (ID {m})"
                raise ServiceError(f"{who} уже участвует в заявке #{clash['id']} на этот турнир.")
        if roster is None:
            roster = auto_roster(team["id"])
        roster_str = "\n".join(f"{n} — {l}" for n, l in roster)
        name = f"{team['name']} [{team['tag']}]" if team["tag"] else team["name"]
        cur = c.execute("""INSERT INTO applications(tournament_id,user_id,team_name,roster,status,created_at,kind,team_id)
                           VALUES(?,?,?,?,'pending',?,'team',?)""", (tid, uid, name, roster_str, now(), team["id"]))
        aid = cur.lastrowid
        for m in members:
            c.execute("INSERT OR IGNORE INTO application_members(app_id,user_id) VALUES(?,?)", (aid, m))
        return aid


def register_solo(tid: int, uid: int, nick: str, lane: str, rank_text: str) -> int:
    nick = (nick or "").strip()
    if not 2 <= len(nick) <= 24:
        raise ServiceError("Игровой ник — от 2 до 24 символов.")
    with tx() as c:
        _check_open(c, tid)
        clash = _user_in_active_app(c, tid, uid)
        if clash:
            if clash["status"] == "disqualified":
                raise ServiceError(f"Вы дисквалифицированы с этого турнира (заявка #{clash['id']}).")
            raise ServiceError(f"Вы уже участвуете в заявке #{clash['id']} на этот турнир.")
        cur = c.execute("""INSERT INTO applications(tournament_id,user_id,team_name,roster,status,created_at,kind,nick,lane,rank_text)
                           VALUES(?,?,?,?,'pending',?,'solo',?,?,?)""",
                        (tid, uid, f"Соло · {nick}", f"{nick} — {lane}", now(), nick, lane, rank_text))
        aid = cur.lastrowid
        c.execute("INSERT OR IGNORE INTO application_members(app_id,user_id) VALUES(?,?)", (aid, uid))
        return aid


def get_application(aid: int):
    return row("""SELECT a.*, t.title AS tour_title, t.date_text AS tour_date, u.full_name AS user_name, u.username AS user_username
                  FROM applications a LEFT JOIN tournaments t ON t.id=a.tournament_id
                  LEFT JOIN users u ON u.user_id=a.user_id WHERE a.id=?""", (aid,))


def resolve_application(aid: int, approve: bool, admin_id: int, link: str | None = None, reason: str = ""):
    """Одобрение: у команды с готовым чатом ссылка берётся из команды, иначе её вводит администратор."""
    if approve:
        if not (link or "").strip():
            link = application_default_link(aid) or ""
        link = validate_chat_link(link)
    with tx() as c:
        a = c.execute("SELECT * FROM applications WHERE id=?", (aid,)).fetchone()
        if not a:
            raise ServiceError("Заявка не найдена.")
        if a["status"] != "pending":
            raise ServiceError(f"Заявка #{aid} уже обработана (статус: {a['status']}).")
        if approve:
            t = c.execute("SELECT * FROM tournaments WHERE id=?", (a["tournament_id"],)).fetchone()
            lim = slot_limit(t) if t else None
            if lim is not None:
                n = c.execute("SELECT COUNT(*) n FROM applications WHERE tournament_id=? AND status='approved'", (a["tournament_id"],)).fetchone()["n"]
                if n >= lim:
                    raise ServiceError(f"Лимит участников ({lim}) уже достигнут — одобрить нельзя.")
            c.execute("UPDATE applications SET status='approved', team_chat=?, decided_at=?, decided_by=? WHERE id=?",
                      (link, now(), admin_id, aid))
        else:
            c.execute("UPDATE applications SET status='declined', decline_reason=?, decided_at=?, decided_by=? WHERE id=?",
                      (reason, now(), admin_id, aid))
    return get_application(aid)


def application_default_link(aid: int) -> str | None:
    """Ссылка на чат уже созданной команды (если заявка командная и чат у команды задан)."""
    r = row("""SELECT t.chat_link FROM applications a JOIN teams t ON t.id=a.team_id
               WHERE a.id=? AND a.team_id IS NOT NULL AND t.chat_link IS NOT NULL AND t.chat_link<>''""", (aid,))
    return r["chat_link"] if r else None


def disqualify_application(aid: int, admin_id: int, reason: str = ""):
    """Дисквалификация заявки (всех игроков состава). Возможна до внесения итогов."""
    with tx() as c:
        a = c.execute("SELECT * FROM applications WHERE id=?", (aid,)).fetchone()
        if not a:
            raise ServiceError("Заявка не найдена.")
        if a["status"] == "disqualified":
            raise ServiceError(f"Заявка #{aid} уже дисквалифицирована.")
        if a["status"] not in ("pending", "approved"):
            raise ServiceError(f"Дисквалифицировать можно только активную заявку (сейчас: {a['status']}).")
        if a["result_applied"]:
            raise ServiceError("Итог по заявке уже внесён — дисквалификация невозможна.")
        c.execute("UPDATE applications SET status='disqualified', dq_reason=?, dq_at=?, decided_by=? WHERE id=?",
                  ((reason or "")[:300], now(), admin_id, aid))
    return get_application(aid)


def cancel_application(aid: int, uid: int):
    with tx() as c:
        a = c.execute("SELECT * FROM applications WHERE id=?", (aid,)).fetchone()
        if not a or a["user_id"] != uid:
            raise ServiceError("Заявка не найдена.")
        if a["status"] != "pending":
            raise ServiceError("Отозвать можно только заявку, ожидающую решения.")
        c.execute("UPDATE applications SET status='cancelled', decided_at=? WHERE id=?", (now(), aid))
    return get_application(aid)


def application_participants(aid: int) -> list[int]:
    return [r["user_id"] for r in rows("SELECT user_id FROM application_members WHERE app_id=?", (aid,))]


def apply_result(aid: int, kind: str, place: int | None, prize_each: float, admin_id: int) -> dict[str, Any]:
    """Фиксирует итог заявки и обновляет статистику игроков, команды и баланс.

    kind: participated | prize | win. Повторное применение запрещено.
    """
    if kind not in ("participated", "prize", "win"):
        raise ServiceError("Неизвестный результат.")
    prize_each = round(float(prize_each or 0), 2)
    if prize_each < 0 or prize_each > config.MAX_AMOUNT:
        raise ServiceError("Некорректная сумма приза.")
    with tx() as c:
        a = c.execute("SELECT * FROM applications WHERE id=?", (aid,)).fetchone()
        if not a:
            raise ServiceError("Заявка не найдена.")
        if a["status"] != "approved":
            raise ServiceError("Результат можно внести только для одобренной заявки.")
        if a["result_applied"]:
            raise ServiceError("Результат по этой заявке уже внесён.")
        players = [r["user_id"] for r in c.execute("SELECT user_id FROM application_members WHERE app_id=?", (aid,))]
        if not players:
            players = [a["user_id"]]
        t = c.execute("SELECT title FROM tournaments WHERE id=?", (a["tournament_id"],)).fetchone()
        title = t["title"] if t else f"турнир #{a['tournament_id']}"
        label = {"win": "Победа", "prize": f"Призовое место{f' ({place})' if place else ''}", "participated": "Участие"}[kind]
        if kind == "win" and not place:
            place = 1
        for uid in players:
            wins = 1 if kind == "win" else 0
            prizes = 1 if kind in ("win", "prize") else 0
            c.execute("""UPDATE users SET tournaments=tournaments+1, wins=wins+?, prizes=prizes+?, prize_total=prize_total+?
                         WHERE user_id=?""", (wins, prizes, prize_each, uid))
            if prize_each > 0:
                _adjust(c, uid, prize_each, "prize", f"Приз: {title} — {label}", ref=f"app:{aid}")
            c.execute("INSERT INTO events(user_id,kind,title,text,created_at) VALUES(?,?,?,?,?)",
                      (uid, "result", f"Итог турнира «{title}»",
                       f"{label}." + (f" Начислен приз {prize_each:g} ₽." if prize_each > 0 else ""), now()))
            u = c.execute("SELECT tournaments,wins FROM users WHERE user_id=?", (uid,)).fetchone()
            c.execute("UPDATE users SET rank=? WHERE user_id=?", (rank_for(u["tournaments"], u["wins"]), uid))
        if a["team_id"]:
            c.execute("""UPDATE teams SET tournaments=tournaments+1, wins=wins+?, prize_total=prize_total+? WHERE id=?""",
                      (1 if kind == "win" else 0, prize_each * len(players), a["team_id"]))
        c.execute("UPDATE applications SET result=?, place=?, prize_each=?, result_applied=1 WHERE id=?",
                  (kind, place, prize_each, aid))
        return {"players": players, "title": title, "label": label, "prize_each": prize_each, "app": a}


def set_tournament_flag(tid: int, field: str, value: int) -> None:
    if field not in ("active", "reg_open", "finished"):
        raise ServiceError("Недопустимое поле.")
    execute(f"UPDATE tournaments SET {field}=? WHERE id=?", (value, tid))


def delete_tournament(tid: int) -> list[int]:
    """Удаляет турнир; возвращает id пользователей с ожидающими заявками (их нужно уведомить)."""
    with tx() as c:
        users = [r["user_id"] for r in c.execute(
            "SELECT DISTINCT user_id FROM applications WHERE tournament_id=? AND status IN ('pending','approved')", (tid,))]
        app_ids = [r["id"] for r in c.execute("SELECT id FROM applications WHERE tournament_id=?", (tid,))]
        for a in app_ids:
            c.execute("DELETE FROM application_members WHERE app_id=?", (a,))
        c.execute("DELETE FROM applications WHERE tournament_id=?", (tid,))
        c.execute("DELETE FROM tournaments WHERE id=?", (tid,))
        return users


def user_applications(uid: int, limit: int = 10):
    return rows("""SELECT a.id, a.team_name, a.status, a.kind, a.result, a.created_at, a.team_chat, t.title
                   FROM applications a LEFT JOIN tournaments t ON t.id=a.tournament_id
                   WHERE a.user_id=? OR a.id IN (SELECT app_id FROM application_members WHERE user_id=?)
                   ORDER BY a.id DESC LIMIT ?""", (uid, uid, limit))


def tournament_applications(tid: int, limit: int, offset: int):
    return rows("""SELECT a.*, u.full_name AS user_name, u.username AS user_username FROM applications a
                   LEFT JOIN users u ON u.user_id=a.user_id
                   WHERE a.tournament_id=? ORDER BY CASE a.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, a.id DESC
                   LIMIT ? OFFSET ?""", (tid, limit, offset))


# ───────────────────────── матчи ─────────────────────────

def add_match(uid: int, title: str, opponent: str, match_time: str) -> int:
    return execute("INSERT INTO matches(user_id,title,opponent,match_time,result) VALUES(?,?,?,?,NULL)",
                   (uid, title, opponent, match_time))


def user_matches(uid: int, limit: int = 10):
    return rows("SELECT * FROM matches WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))


def set_match_result(mid: int, result: str):
    m = row("SELECT * FROM matches WHERE id=?", (mid,))
    if not m:
        raise ServiceError("Матч не найден.")
    execute("UPDATE matches SET result=? WHERE id=?", (result, mid))
    return m


# ───────────────────────── рейтинг ─────────────────────────

def top_players(limit: int):
    return rows("""SELECT user_id, full_name, username, rank, wins, tournaments, prizes, prize_total FROM users
                   WHERE (tournaments>0 OR wins>0) AND banned=0
                   ORDER BY wins DESC, prizes DESC, prize_total DESC, tournaments DESC, user_id LIMIT ?""", (limit,))


def player_position(uid: int) -> int | None:
    ids = [r["user_id"] for r in rows("""SELECT user_id FROM users WHERE (tournaments>0 OR wins>0) AND banned=0
                   ORDER BY wins DESC, prizes DESC, prize_total DESC, tournaments DESC, user_id""")]
    return ids.index(uid) + 1 if uid in ids else None


def top_teams(limit: int):
    return rows("""SELECT t.id, t.name, t.tag, t.wins, t.tournaments, t.prize_total,
                          (SELECT COUNT(*) FROM team_members m WHERE m.team_id=t.id) AS members
                   FROM teams t WHERE t.status='approved' AND t.tournaments>0
                   ORDER BY t.wins DESC, t.prize_total DESC, t.tournaments DESC, t.id LIMIT ?""", (limit,))


def team_position(tid: int) -> int | None:
    ids = [r["id"] for r in rows("""SELECT id FROM teams WHERE status='approved' AND tournaments>0
                   ORDER BY wins DESC, prize_total DESC, tournaments DESC, id""")]
    return ids.index(tid) + 1 if tid in ids else None


# ───────────────────────── история ─────────────────────────

def user_events(uid: int, limit: int, offset: int):
    return rows("SELECT * FROM events WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?", (uid, limit, offset))


def user_events_count(uid: int) -> int:
    return scalar("SELECT COUNT(*) FROM events WHERE user_id=?", (uid,))


def user_requests_overview(uid: int) -> dict[str, list]:
    return {
        "tournaments": list(user_applications(uid, 8)),
        "teams_created": list(rows("SELECT id,name,tag,status,created_at FROM teams WHERE owner_id=? ORDER BY id DESC LIMIT 5", (uid,))),
        "joins": list(rows("""SELECT tr.id, tr.status, tr.created_at, t.name FROM team_requests tr
                              JOIN teams t ON t.id=tr.team_id WHERE tr.user_id=? ORDER BY tr.id DESC LIMIT 6""", (uid,))),
        "payments": list(rows("SELECT id,kind,amount,status,created_at FROM payment_requests WHERE user_id=? ORDER BY id DESC LIMIT 5", (uid,))),
    }


# ───────────────────────── поддержка ─────────────────────────

def active_ticket(uid: int):
    return row("SELECT * FROM tickets WHERE user_id=? AND status IN ('open','answered') ORDER BY id DESC", (uid,))


def add_ticket_message(uid: int, text: str) -> tuple[int, bool]:
    """Сообщение пользователя: дописывается в активное обращение или создаёт новое. (id, is_new)."""
    text = (text or "").strip()
    if len(text) < 5:
        raise ServiceError("Опишите вопрос подробнее — минимум 5 символов.")
    if len(text) > 3000:
        raise ServiceError("Сообщение слишком длинное — максимум 3000 символов.")
    with tx() as c:
        t = c.execute("SELECT * FROM tickets WHERE user_id=? AND status IN ('open','answered') ORDER BY id DESC", (uid,)).fetchone()
        is_new = t is None
        if is_new:
            cur = c.execute("INSERT INTO tickets(user_id,status,created_at,updated_at) VALUES(?,?,?,?)", (uid, "open", now(), now()))
            tid = cur.lastrowid
        else:
            tid = t["id"]
            c.execute("UPDATE tickets SET status='open', updated_at=? WHERE id=?", (now(), tid))
        c.execute("INSERT INTO ticket_messages(ticket_id,from_admin,sender_id,text,created_at) VALUES(?,0,?,?,?)",
                  (tid, uid, text, now()))
        return tid, is_new


def admin_reply_ticket(tid: int, admin_id: int, text: str, close: bool = False):
    text = (text or "").strip()
    if not text:
        raise ServiceError("Ответ не может быть пустым.")
    with tx() as c:
        t = c.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if not t:
            raise ServiceError("Обращение не найдено.")
        if t["status"] == "closed":
            raise ServiceError("Обращение уже закрыто.")
        c.execute("INSERT INTO ticket_messages(ticket_id,from_admin,sender_id,text,created_at) VALUES(?,1,?,?,?)",
                  (tid, admin_id, text, now()))
        c.execute("UPDATE tickets SET status=?, updated_at=? WHERE id=?", ("closed" if close else "answered", now(), tid))
        return t


def close_ticket(tid: int, by_uid: int | None = None):
    with tx() as c:
        t = c.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if not t or (by_uid is not None and t["user_id"] != by_uid):
            raise ServiceError("Обращение не найдено.")
        if t["status"] == "closed":
            raise ServiceError("Обращение уже закрыто.")
        c.execute("UPDATE tickets SET status='closed', updated_at=? WHERE id=?", (now(), tid))
        return t


def get_ticket(tid: int):
    return row("""SELECT t.*, u.full_name, u.username FROM tickets t LEFT JOIN users u ON u.user_id=t.user_id WHERE t.id=?""", (tid,))


def ticket_messages(tid: int, limit: int = 8):
    r = rows("SELECT * FROM ticket_messages WHERE ticket_id=? ORDER BY id DESC LIMIT ?", (tid, limit))
    return list(reversed(r))


def user_tickets(uid: int, limit: int = 5):
    return rows("SELECT * FROM tickets WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))


# ───────────────────────── админ-сводки ─────────────────────────

def admin_counters() -> dict[str, int]:
    return {
        "apps": scalar("SELECT COUNT(*) FROM applications WHERE status='pending'"),
        "teams": scalar("SELECT COUNT(*) FROM teams WHERE status='pending'"),
        "pay": scalar("SELECT COUNT(*) FROM payment_requests WHERE status IN ('pending','paid') AND owner_hidden=0"),
        "tickets": scalar("SELECT COUNT(*) FROM tickets WHERE status='open'"),
    }


def admin_stats() -> dict[str, Any]:
    day = now()[:10]
    return {
        "users": scalar("SELECT COUNT(*) FROM users"),
        "users_today": scalar("SELECT COUNT(*) FROM users WHERE substr(created_at,1,10)=?", (day,)),
        "banned": scalar("SELECT COUNT(*) FROM users WHERE banned=1"),
        "teams_ok": scalar("SELECT COUNT(*) FROM teams WHERE status='approved'"),
        "teams_pending": scalar("SELECT COUNT(*) FROM teams WHERE status='pending'"),
        "members": scalar("SELECT COUNT(*) FROM team_members"),
        "tours_active": scalar("SELECT COUNT(*) FROM tournaments WHERE active=1 AND finished=0"),
        "tours_total": scalar("SELECT COUNT(*) FROM tournaments"),
        "apps_pending": scalar("SELECT COUNT(*) FROM applications WHERE status='pending'"),
        "apps_ok": scalar("SELECT COUNT(*) FROM applications WHERE status='approved'"),
        "balance_total": scalar("SELECT COALESCE(SUM(balance),0) FROM users", default=0.0),
        "prizes_total": scalar("SELECT COALESCE(SUM(prize_total),0) FROM users", default=0.0),
        "topups": scalar("SELECT COALESCE(SUM(amount),0) FROM payment_requests WHERE kind='topup' AND status='approved' AND owner_hidden=0", default=0.0),
        "withdrawn": scalar("SELECT COALESCE(SUM(amount),0) FROM payment_requests WHERE kind='withdraw' AND status='approved'", default=0.0),
        "referrals": scalar("SELECT COALESCE(SUM(referrals),0) FROM users"),
        "pay_pending": scalar("SELECT COUNT(*) FROM payment_requests WHERE status IN ('pending','paid') AND owner_hidden=0"),
        "tickets_open": scalar("SELECT COUNT(*) FROM tickets WHERE status='open'"),
    }


def list_users(limit: int, offset: int):
    return rows("SELECT * FROM users ORDER BY created_at DESC, user_id DESC LIMIT ? OFFSET ?", (limit, offset))


def count_users() -> int:
    return scalar("SELECT COUNT(*) FROM users")


def all_user_ids() -> list[int]:
    return [r["user_id"] for r in rows("SELECT user_id FROM users WHERE banned=0")]


def list_teams_admin(status: str | None, limit: int, offset: int):
    if status:
        return rows("SELECT * FROM teams WHERE status=? ORDER BY id DESC LIMIT ? OFFSET ?", (status, limit, offset))
    return rows("SELECT * FROM teams ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))


def count_teams_admin(status: str | None) -> int:
    if status:
        return scalar("SELECT COUNT(*) FROM teams WHERE status=?", (status,))
    return scalar("SELECT COUNT(*) FROM teams")


def list_apps_admin(status: str, limit: int, offset: int):
    return rows("""SELECT a.*, t.title AS tour_title FROM applications a
                   LEFT JOIN tournaments t ON t.id=a.tournament_id WHERE a.status=? ORDER BY a.id DESC LIMIT ? OFFSET ?""",
                (status, limit, offset))


def count_apps_admin(status: str) -> int:
    return scalar("SELECT COUNT(*) FROM applications WHERE status=?", (status,))


def list_payments_admin(status: str, limit: int, offset: int):
    return rows("""SELECT p.*, u.full_name, u.username FROM payment_requests p LEFT JOIN users u ON u.user_id=p.user_id
                   WHERE p.status=? AND p.owner_hidden=0 ORDER BY p.id DESC LIMIT ? OFFSET ?""", (status, limit, offset))


def list_payments_open(limit: int, offset: int):
    """Платежи, требующие действия администратора: ждут реквизитов, оплату или вывод."""
    return rows("""SELECT p.*, u.full_name, u.username FROM payment_requests p LEFT JOIN users u ON u.user_id=p.user_id
                   WHERE p.status IN ('pending','paid') AND p.owner_hidden=0 ORDER BY p.id DESC LIMIT ? OFFSET ?""", (limit, offset))


def count_payments_open() -> int:
    return scalar("SELECT COUNT(*) FROM payment_requests WHERE status IN ('pending','paid') AND owner_hidden=0")


def count_payments_admin(status: str) -> int:
    return scalar("SELECT COUNT(*) FROM payment_requests WHERE status=? AND owner_hidden=0", (status,))


def list_tickets_admin(status: str, limit: int, offset: int):
    if status == "active":
        return rows("""SELECT t.*, u.full_name, u.username FROM tickets t LEFT JOIN users u ON u.user_id=t.user_id
                       WHERE t.status IN ('open','answered') ORDER BY CASE t.status WHEN 'open' THEN 0 ELSE 1 END, t.id DESC LIMIT ? OFFSET ?""", (limit, offset))
    return rows("""SELECT t.*, u.full_name, u.username FROM tickets t LEFT JOIN users u ON u.user_id=t.user_id
                   WHERE t.status=? ORDER BY t.id DESC LIMIT ? OFFSET ?""", (status, limit, offset))


def count_tickets_admin(status: str) -> int:
    if status == "active":
        return scalar("SELECT COUNT(*) FROM tickets WHERE status IN ('open','answered')")
    return scalar("SELECT COUNT(*) FROM tickets WHERE status=?", (status,))


# ───────────────────────── сообщения админов (синхронизация карточек) ─────────────────────────

def remember_admin_msg(kind: str, ref_id: int, chat_id: int, message_id: int) -> None:
    execute("INSERT INTO admin_msgs(kind,ref_id,chat_id,message_id) VALUES(?,?,?,?)", (kind, ref_id, chat_id, message_id))


def admin_msgs(kind: str, ref_id: int):
    return rows("SELECT * FROM admin_msgs WHERE kind=? AND ref_id=?", (kind, ref_id))


def forget_admin_msgs(kind: str, ref_id: int) -> None:
    execute("DELETE FROM admin_msgs WHERE kind=? AND ref_id=?", (kind, ref_id))


def user_active_app(tid: int, uid: int):
    """Актуальная (ожидающая/одобренная) заявка пользователя на турнир — личная или командная."""
    return row("""SELECT a.* FROM applications a
                  WHERE a.tournament_id=? AND a.status IN ('pending','approved','disqualified')
                    AND (a.user_id=? OR a.id IN (SELECT app_id FROM application_members WHERE user_id=?))
                  ORDER BY a.id DESC""", (tid, uid, uid))
