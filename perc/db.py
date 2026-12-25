"""SQLite: подключение, схема и безопасные миграции (старые данные сохраняются)."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterable, Iterator

from . import config


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(str(config.DB_PATH), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    return con


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """Транзакция: commit при успехе, rollback при ошибке, соединение всегда закрывается."""
    con = connect()
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def rows(sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
    with tx() as c:
        return c.execute(sql, tuple(args)).fetchall()


def row(sql: str, args: Iterable[Any] = ()) -> sqlite3.Row | None:
    with tx() as c:
        return c.execute(sql, tuple(args)).fetchone()


def scalar(sql: str, args: Iterable[Any] = (), default: Any = 0) -> Any:
    r = row(sql, args)
    return default if r is None or r[0] is None else r[0]


def execute(sql: str, args: Iterable[Any] = ()) -> int:
    with tx() as c:
        return c.execute(sql, tuple(args)).lastrowid or 0


# ───────────────────────── схема ─────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT,
  referrer INTEGER, balance REAL DEFAULT 0, tournaments INTEGER DEFAULT 0,
  wins INTEGER DEFAULT 0, prizes INTEGER DEFAULT 0, prize_total REAL DEFAULT 0,
  rank TEXT DEFAULT 'PERC 1', referrals INTEGER DEFAULT 0, ui_chat INTEGER,
  ui_message INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS tournaments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, description TEXT,
  date_text TEXT, format TEXT, slots TEXT, prize TEXT, rules TEXT,
  photo_id TEXT, active INTEGER DEFAULT 1, created_at TEXT
);
CREATE TABLE IF NOT EXISTS applications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, tournament_id INTEGER, user_id INTEGER,
  team_name TEXT, roster TEXT, status TEXT DEFAULT 'pending',
  team_chat TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS teams(
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER, name TEXT,
  description TEXT, invite_code TEXT UNIQUE, chat_link TEXT,
  status TEXT DEFAULT 'pending', recruitment INTEGER DEFAULT 1,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS team_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER, user_id INTEGER,
  profile TEXT, status TEXT DEFAULT 'pending', created_at TEXT
);
CREATE TABLE IF NOT EXISTS player_profiles(
  user_id INTEGER PRIMARY KEY, current_rank TEXT, highest_rank TEXT,
  stars INTEGER DEFAULT 0, lanes TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS transactions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount REAL,
  reason TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS matches(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT,
  opponent TEXT, match_time TEXT, result TEXT
);
CREATE TABLE IF NOT EXISTS team_members(
  team_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role TEXT DEFAULT 'member',
  joined_at TEXT, PRIMARY KEY(team_id, user_id)
);
CREATE TABLE IF NOT EXISTS application_members(
  app_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY(app_id, user_id)
);
CREATE TABLE IF NOT EXISTS payment_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, amount REAL,
  details TEXT, status TEXT DEFAULT 'pending', admin_note TEXT,
  created_at TEXT, decided_at TEXT, decided_by INTEGER
);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, status TEXT DEFAULT 'open',
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS ticket_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER, from_admin INTEGER DEFAULT 0,
  sender_id INTEGER, text TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, title TEXT,
  text TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS admin_msgs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, ref_id INTEGER,
  chat_id INTEGER, message_id INTEGER
);
CREATE TABLE IF NOT EXISTS star_payments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, stars INTEGER, rub REAL,
  charge_id TEXT UNIQUE, created_at TEXT
);
CREATE TABLE IF NOT EXISTS gift_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, description TEXT, proof_file_id TEXT,
  status TEXT DEFAULT 'pending', amount REAL, admin_id INTEGER, note TEXT,
  created_at TEXT, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS crypto_payments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount REAL, status TEXT, invoice_id INTEGER, pay_url TEXT,
  proof_text TEXT, proof_file TEXT, created_at TEXT, decided_at TEXT, decided_by INTEGER
);
CREATE TABLE IF NOT EXISTS shop_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, price REAL, active INTEGER DEFAULT 1, created_at TEXT
);
CREATE TABLE IF NOT EXISTS shop_orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT, price REAL, game_id TEXT, server_id TEXT,
  status TEXT DEFAULT 'new', note TEXT, admin_id INTEGER, created_at TEXT, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS owner_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS requisites(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, text TEXT, active INTEGER DEFAULT 1,
  used INTEGER DEFAULT 0, created_at TEXT
);
CREATE TABLE IF NOT EXISTS duels(
  id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT UNIQUE, status TEXT DEFAULT 'active',
  fee REAL, prize REAL, slots INTEGER, open_time TEXT, close_time TEXT,
  reg_override TEXT, winner_id INTEGER, created_at TEXT, finished_at TEXT,
  notified_close INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS duel_entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT, duel_id INTEGER, user_id INTEGER, nick TEXT, lane TEXT,
  status TEXT DEFAULT 'paid', fee REAL, dq_reason TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS lfg_posts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER, author_id INTEGER, title TEXT,
  positions TEXT, requirements TEXT, status TEXT DEFAULT 'published',
  chat_message_id INTEGER, created_at TEXT, closed_at TEXT
);
CREATE TABLE IF NOT EXISTS roulette_spins(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, day TEXT NOT NULL, diamonds INTEGER DEFAULT 0,
  status TEXT DEFAULT 'miss', game_id TEXT, server_id TEXT, admin_id INTEGER, note TEXT,
  created_at TEXT, claimed_at TEXT, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS casino_games(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, game TEXT NOT NULL, bet REAL NOT NULL,
  status TEXT DEFAULT 'active', payout REAL DEFAULT 0, state TEXT, created_at TEXT, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS wagers(
  id INTEGER PRIMARY KEY AUTOINCREMENT, creator_id INTEGER, opp_id INTEGER, stake REAL, fee_pct REAL DEFAULT 0,
  status TEXT DEFAULT 'open', creator_nick TEXT, opp_nick TEXT, judge_id INTEGER, winner_id INTEGER,
  creator_ready INTEGER DEFAULT 0, opp_ready INTEGER DEFAULT 0, payout REAL DEFAULT 0, note TEXT,
  created_at TEXT, matched_at TEXT, judged_at TEXT, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, text TEXT, anonymous INTEGER DEFAULT 0,
  status TEXT DEFAULT 'pending', chat_message_id INTEGER, error TEXT, created_at TEXT
);
"""

# Колонки, которые добавляются к уже существующим таблицам (старые данные не трогаются).
NEW_COLUMNS: dict[str, dict[str, str]] = {
    "users": {
        "ui_photo": "INTEGER DEFAULT 0",
        "ref_paid": "INTEGER DEFAULT 0",
        "banned": "INTEGER DEFAULT 0",
        "last_seen": "TEXT",
    },
    "tournaments": {"reg_open": "INTEGER DEFAULT 1", "finished": "INTEGER DEFAULT 0"},
    "payment_requests": {
        "requisites_text": "TEXT", "requisites_at": "TEXT", "requisites_by": "TEXT",
        "owner_hidden": "INTEGER DEFAULT 0", "paid_at": "TEXT", "proof_text": "TEXT", "proof_file": "TEXT", "sla_alerted": "INTEGER DEFAULT 0",
    },
    "applications": {
        "kind": "TEXT DEFAULT 'team'", "team_id": "INTEGER", "decline_reason": "TEXT",
        "decided_at": "TEXT", "decided_by": "INTEGER", "result": "TEXT DEFAULT ''",
        "place": "INTEGER", "prize_each": "REAL DEFAULT 0", "result_applied": "INTEGER DEFAULT 0",
        "nick": "TEXT", "lane": "TEXT", "rank_text": "TEXT", "dq_reason": "TEXT", "dq_at": "TEXT",
    },
    "teams": {
        "tag": "TEXT", "wins": "INTEGER DEFAULT 0", "tournaments": "INTEGER DEFAULT 0",
        "prize_total": "REAL DEFAULT 0", "decline_reason": "TEXT",
        "decided_at": "TEXT", "decided_by": "INTEGER",
    },
    "team_requests": {"decided_at": "TEXT", "decided_by": "INTEGER"},
    "player_profiles": {"game_nick": "TEXT", "updated_at": "TEXT"},
    "roulette_spins": {"kind": "TEXT DEFAULT 'free'", "price": "REAL DEFAULT 0", "batch": "INTEGER"},
    "casino_games": {"diamonds": "INTEGER DEFAULT 0"},
    "transactions": {"kind": "TEXT DEFAULT 'admin'", "balance_after": "REAL", "ref": "TEXT", "by_owner": "INTEGER DEFAULT 0"},
}

INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_team_members_user ON team_members(user_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_team_req_pending ON team_requests(team_id, user_id) WHERE status='pending'",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_app_members ON application_members(app_id, user_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_pending ON payment_requests(user_id, kind) WHERE status='pending'",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_topup_open ON payment_requests(user_id) "
    "WHERE kind='topup' AND status IN ('pending','details','paid')",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_tx_topup_ref ON transactions(ref) WHERE kind='topup'",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_tx_crypto_ref ON transactions(ref) WHERE kind='crypto'",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_tx_stars_ref ON transactions(ref) WHERE kind IN ('stars','gift')",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_gift_pending ON gift_requests(user_id) WHERE status='pending'",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_duel_entry ON duel_entries(duel_id, user_id) WHERE status IN ('paid','dq')",
    "CREATE INDEX IF NOT EXISTS ix_duel_entries ON duel_entries(duel_id, status)",
    "DROP INDEX IF EXISTS ux_roulette_user_day",          # раньше была одна прокрутка в сутки, теперь есть платные
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_roulette_free_day ON roulette_spins(user_id, day) WHERE kind='free'",
    "CREATE INDEX IF NOT EXISTS ix_roulette_batch ON roulette_spins(batch)",
    "CREATE INDEX IF NOT EXISTS ix_wagers_status ON wagers(status, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_roulette_day ON roulette_spins(day, status)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_casino_active ON casino_games(user_id, game) WHERE status='active'",
    "CREATE INDEX IF NOT EXISTS ix_casino_game ON casino_games(game, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_lfg_team ON lfg_posts(team_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_events_user ON events(user_id, id)",
    "CREATE INDEX IF NOT EXISTS ix_tx_user ON transactions(user_id, id)",
    "CREATE INDEX IF NOT EXISTS ix_apps_user ON applications(user_id, id)",
    "CREATE INDEX IF NOT EXISTS ix_apps_tour ON applications(tournament_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_users_ref ON users(referrer)",
]


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}


def _table_exists(con: sqlite3.Connection, table: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tx() as c:
        had_members = _table_exists(c, "team_members")
        had_users = _table_exists(c, "users")
        c.executescript(SCHEMA)
        added: dict[str, set[str]] = {}
        for table, cols in NEW_COLUMNS.items():
            existing = _columns(c, table)
            for col, decl in cols.items():
                if col not in existing:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    added.setdefault(table, set()).add(col)

        # Уже зарегистрированным пользователям рефералы уже были засчитаны старой версией.
        if had_users and "ref_paid" in added.get("users", set()):
            c.execute("UPDATE users SET ref_paid=1 WHERE referrer IS NOT NULL")
        # Старые заявки считаем командными, а транзакции — административными.
        c.execute("UPDATE applications SET kind='team' WHERE kind IS NULL")
        c.execute("UPDATE transactions SET kind='admin' WHERE kind IS NULL")

        # Первый запуск версии с составами: наполняем team_members из старых данных.
        if not had_members:
            ts = now()
            for t in c.execute("SELECT id, owner_id FROM teams WHERE status='approved' ORDER BY id").fetchall():
                c.execute("""INSERT INTO team_members(team_id,user_id,role,joined_at)
                             SELECT ?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM team_members WHERE user_id=?)""",
                          (t["id"], t["owner_id"], "captain", ts, t["owner_id"]))
            for r in c.execute("""SELECT tr.team_id, tr.user_id FROM team_requests tr
                                  JOIN teams t ON t.id=tr.team_id
                                  WHERE tr.status='approved' AND t.status='approved' ORDER BY tr.id""").fetchall():
                c.execute("""INSERT INTO team_members(team_id,user_id,role,joined_at)
                             SELECT ?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM team_members WHERE user_id=?)""",
                          (r["team_id"], r["user_id"], "member", ts, r["user_id"]))
        # Подчищаем возможные дубли ожидающих заявок от старой версии перед созданием уникальных индексов.
        c.execute("""DELETE FROM team_requests WHERE status='pending' AND id NOT IN
                     (SELECT MIN(id) FROM team_requests WHERE status='pending' GROUP BY team_id, user_id)""")
        # Приглашённым командам без кода ссылки — задаём.
        c.execute("UPDATE teams SET invite_code='team'||id WHERE invite_code IS NULL OR invite_code=''")
        for stmt in INDEXES:
            try:
                c.execute(stmt)
            except sqlite3.IntegrityError:
                # В старых данных возможны конфликты (например, игрок в двух командах) — индекс пропускаем.
                pass
