"""Конфигурация PERC BOT. Все значения читаются из .env / переменных окружения."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv()  # .env из текущей папки тоже подхватим


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else BASE_DIR / p


def _parse_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in raw.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.add(int(part))
        except ValueError:
            logging.warning("ADMIN_IDS: «%s» не является числом и пропущено", part)
    return ids


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS: set[int] = _parse_ids(os.getenv("ADMIN_IDS", ""))
# Главный администратор (владелец): один Telegram ID. Пусто — панель владельца отключена.
OWNER_ID: int = next(iter(_parse_ids(os.getenv("OWNER_ID", ""))), 0)
if OWNER_ID:
    ADMIN_IDS.add(OWNER_ID)
# Главные админы разделов (можно несколько через запятую). Пусто — разделом управляют все админы.
CASINO_ADMIN_IDS: set[int] = _parse_ids(os.getenv("CASINO_ADMIN_ID", ""))
TOURNEY_ADMIN_IDS: set[int] = _parse_ids(os.getenv("TOURNEY_ADMIN_ID", ""))
SHOP_ADMIN_IDS: set[int] = _parse_ids(os.getenv("SHOP_ADMIN_ID", ""))
ADMIN_IDS |= CASINO_ADMIN_IDS | TOURNEY_ADMIN_IDS      # главные по казино и турнирам — тоже админы основного бота
ENV_ADMIN_IDS = frozenset(ADMIN_IDS)
# Бот-магазин алмазов: токен второго бота из @BotFather. Пусто — магазин выключен.
SHOP_BOT_TOKEN = os.getenv("SHOP_BOT_TOKEN", "").strip()

CHANNEL = os.getenv("CHANNEL", "@moveperc").strip()
CHAT = os.getenv("CHAT", "@percmlbbchat").strip()


def tg_url(username: str) -> str:
    return "https://t.me/" + username.lstrip("@")


CHANNEL_URL = tg_url(CHANNEL)
CHAT_URL = tg_url(CHAT)

PROFILE_IMAGE = _path(os.getenv("PROFILE_IMAGE", "assets/profile.webp"))
DB_PATH = _path(os.getenv("DB_PATH", "perc.sqlite3"))
DATA_DIR = _path(os.getenv("DATA_DIR", "data"))
FONT_PATH = _path(os.getenv("FONT_PATH", "assets/fonts/DejaVuSans-Bold.ttf"))

CUSTOM_EMOJI_SET = os.getenv("CUSTOM_EMOJI_SET", "TgAndroidIcons").strip()
CUSTOM_EMOJI_MAP_FILE = _path(os.getenv("CUSTOM_EMOJI_MAP_FILE", "emoji_ids.json"))
PREMIUM_EMOJI = os.getenv("PREMIUM_EMOJI", "1").strip() not in ("0", "false", "no", "")

# Награда пригласившему (₽) — начисляется один раз, когда приглашённый прошёл проверку подписок.
REF_BONUS = _float("REF_BONUS", 10)
MIN_TOPUP = _float("MIN_TOPUP", 50)
MIN_WITHDRAW = _float("MIN_WITHDRAW", 100)
# Оплата Telegram Stars: курс (₽ за 1 ⭐) и минимум. Админ меняет их в панели («Звёзды и подарки»).
STARS_RATE = _float("STARS_RATE", 1.0)
STARS_MIN = int(_float("STARS_MIN", 10))
STARS_MAX = int(_float("STARS_MAX", 50000))
# Crypto Bot (@send): токен Crypto Pay (автозачисление) и/или общая ссылка на оплату (подтверждение вручную).
CRYPTOBOT_TOKEN = os.getenv("CRYPTOBOT_TOKEN", "").strip()
CRYPTOBOT_LINK = os.getenv("CRYPTOBOT_LINK", "https://t.me/send?start=IV3s4L3ASHfC").strip()
CRYPTOBOT_API = os.getenv("CRYPTOBOT_API", "https://pay.crypt.bot/api").strip().rstrip("/")
# Ежедневная резервная копия базы админам в Telegram (час по Москве). Вручную — командой /backup.
BACKUP_AUTO = os.getenv("BACKUP_AUTO", "1").strip() not in ("0", "false", "no", "")
BACKUP_HOUR = int(_float("BACKUP_HOUR", 4))
MAX_AMOUNT = _float("MAX_AMOUNT", 1_000_000)
# Текст с реквизитами для пополнения. Если пусто — реквизиты присылает администратор.
PAYMENT_INFO = os.getenv("PAYMENT_INFO", "").replace("\\n", "\n").strip()

TEAM_MAX_MEMBERS = int(_float("TEAM_MAX_MEMBERS", 7))
TEAM_MIN_ROSTER = int(_float("TEAM_MIN_ROSTER", 5))
SUB_CACHE_SECONDS = int(_float("SUB_CACHE_SECONDS", 60))

# Чат отзывов: сюда бот автоматически публикует отзывы (бот должен быть администратором).
REVIEWS_CHAT = os.getenv("REVIEWS_CHAT", "@percreviews").strip()

# Ежедневный турнир 1v1 (значения по умолчанию; администратор может менять их в панели).
DUEL_FEE = _float("DUEL_FEE", 99)
DUEL_PRIZE = _float("DUEL_PRIZE", 800)
DUEL_SLOTS = int(_float("DUEL_SLOTS", 8))
DUEL_OPEN = os.getenv("DUEL_OPEN", "17:00").strip()     # время МСК
DUEL_CLOSE = os.getenv("DUEL_CLOSE", "19:00").strip()   # время МСК

# Сколько секунд администратор может ответить реквизитами, прежде чем бот выдаст случайные из пула.
REQUISITES_WAIT = int(_float("REQUISITES_WAIT", 300))

# Ежедневная рулетка с алмазами Mobile Legends (дальше включается/настраивается в админ-панели).
ROULETTE_ENABLED = os.getenv("ROULETTE_ENABLED", "1").strip() not in ("0", "false", "no", "")
# Максимум алмазов, которые рулетка может разыграть за сутки (МСК). 0 — без ограничения.
ROULETTE_BUDGET = int(_float("ROULETTE_BUDGET", 500))
# Цена одной платной прокрутки (₽ с баланса бота). Пакеты: 1, 5 и 10 прокруток.
ROULETTE_PRICE = _float("ROULETTE_PRICE", 25)
# С какой суммы алмазов проводится вывод призов (показывается игрокам в рулетке).
ROULETTE_MIN_PAYOUT = int(_float("ROULETTE_MIN_PAYOUT", 35))

# Telegram Mini App (веб-апп). WEBAPP_URL — публичный HTTPS-адрес, на который реверс-прокси ведёт к WEBAPP_HOST:WEBAPP_PORT.
# Пусто — веб-апп отключён. Подробности — README, раздел «Веб-апп».
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
WEBAPP_HOST = os.getenv("WEBAPP_HOST", "0.0.0.0").strip()
WEBAPP_PORT = int(_float("WEBAPP_PORT", 8080))

# Игровой чат: в нём работают текстовые команды («Мой профиль», «рулетка», «орел 50», «минер 50»…).
# Через запятую можно указать @username и/или числовые id чатов (узнать id: админ пишет /chatid в нужном чате). Пусто — выключено.
# Бот должен быть АДМИНИСТРАТОРОМ чата (или у него выключен privacy mode в BotFather), иначе он не видит обычные сообщения.
GAME_CHAT = os.getenv("GAME_CHAT", "@perclud777").strip()
GAME_CHAT_USERNAMES: set[str] = set()
GAME_CHAT_IDS: set[int] = set()
for _tok in GAME_CHAT.replace(";", ",").replace(" ", ",").split(","):
    _tok = _tok.strip()
    if not _tok:
        continue
    if _tok.lstrip("-").isdigit():
        GAME_CHAT_IDS.add(int(_tok))
    else:
        GAME_CHAT_USERNAMES.add(_tok.lstrip("@").lower())
# Пауза между игровыми командами одного игрока (секунды) — защита чата от флуда.
GAME_COOLDOWN = _float("GAME_COOLDOWN", 2.0)

PAGE_SIZE = 6
