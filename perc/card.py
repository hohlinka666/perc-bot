"""Карточка профиля: шаблон assets/profile.webp + аватар, ник, PERC ID, ранг и счётчики из базы."""
from __future__ import annotations

import hashlib
import io
import logging
import time
import unicodedata
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # Pillow не установлен — бот работает, профиль показывается текстом
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]

from . import config
from .util import d

log = logging.getLogger("perc.card")

BG = (5, 4, 8)
WHITE = (242, 240, 248)
VIOLET = (177, 137, 219)
MUTED = (150, 142, 170)

_FONT_CANDIDATES = [
    config.FONT_PATH,
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/segoeuib.ttf"),
    Path("/Library/Fonts/Arial Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
]


def _font(size: int) -> ImageFont.ImageFont:
    for p in _FONT_CANDIDATES:
        try:
            if Path(p).exists():
                return ImageFont.truetype(str(p), size)
        except OSError:
            continue
    return ImageFont.load_default()


def clean_nick(name: str | None) -> str:
    """Убираем эмодзи и служебные символы, которые шрифт карточки не нарисует."""
    out = []
    for ch in name or "":
        cat = unicodedata.category(ch)
        if cat in ("So", "Cs", "Cf", "Co", "Cn", "Mn", "Me", "Cc"):
            continue
        out.append(ch)
    s = "".join(out).strip()
    return s or "Игрок PERC"


def _fit(draw: ImageDraw.ImageDraw, text: str, max_w: int, start: int, minimum: int = 22):
    size = start
    while size > minimum:
        f = _font(size)
        if draw.textlength(text, font=f) <= max_w:
            return f, text
        size -= 2
    f = _font(minimum)
    while text and draw.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return f, text + "…"


def _circle_avatar(avatar: bytes | None, diameter: int, initial: str) -> Image.Image:
    size = diameter * 3  # сглаживание
    if avatar:
        try:
            im = Image.open(io.BytesIO(avatar)).convert("RGB")
            side = min(im.size)
            left, top = (im.width - side) // 2, (im.height - side) // 2
            im = im.crop((left, top, left + side, top + side)).resize((size, size), Image.Resampling.LANCZOS)
        except Exception:  # noqa: BLE001
            avatar = None
    if not avatar:
        im = Image.new("RGB", (size, size), (38, 24, 66))
        dr = ImageDraw.Draw(im)
        f = _font(int(size * 0.5))
        ch = (initial or "P")[:1].upper()
        bb = dr.textbbox((0, 0), ch, font=f)
        dr.text(((size - (bb[2] - bb[0])) // 2 - bb[0], (size - (bb[3] - bb[1])) // 2 - bb[1]), ch, font=f, fill=VIOLET)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size))
    out.paste(im, (0, 0), mask)
    return out.resize((diameter, diameter), Image.Resampling.LANCZOS)


def _spaced(n) -> str:
    return f"{int(round(n or 0)):,}".replace(",", " ")


def _need_pil() -> None:
    if Image is None:
        raise RuntimeError("Pillow не установлен: pip install -r requirements.txt")


def render_card(u, rank: str, avatar: bytes | None = None) -> Path:
    """Рисует карточку профиля пользователя u (sqlite Row) и возвращает путь к JPEG."""
    _need_pil()
    nick = clean_nick(u["full_name"])
    values = (u["tournaments"], u["wins"], u["prizes"], round(u["prize_total"] or 0), u["referrals"])
    key = hashlib.md5(repr((nick, rank, values, u["created_at"], bool(avatar),
                            hashlib.md5(avatar).hexdigest() if avatar else "")).encode()).hexdigest()[:10]
    outdir = config.DATA_DIR / "cards"
    outdir.mkdir(parents=True, exist_ok=True)
    target = outdir / f"profile_{u['user_id']}_{key}.jpg"
    if target.exists():
        return target

    image = Image.open(config.PROFILE_IMAGE).convert("RGB")
    W = image.width
    k = W / 1254  # шаблон рассчитан на 1254 px
    S = lambda v: int(round(v * k))  # noqa: E731

    # шапка: аватар + ник + PERC ID + дата регистрации
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = S(46), S(54), S(800), S(250)
    c = S(22)
    od.polygon([(x0 + c, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1 - c), (x1 - c, y1), (x0 + c, y1), (x0, y1 - c), (x0, y0 + c)],
               fill=(6, 4, 12, 205), outline=(118, 92, 170, 255), width=max(2, S(2)))
    image = Image.alpha_composite(image.convert("RGBA"), overlay)
    av_d = S(132)
    av_x, av_y = S(70), S(86)
    ring = Image.new("RGBA", image.size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    rd.ellipse((av_x - S(6), av_y - S(6), av_x + av_d + S(6), av_y + av_d + S(6)), outline=(160, 120, 230, 255), width=max(3, S(4)))
    image = Image.alpha_composite(image, ring)
    image.alpha_composite(_circle_avatar(avatar, av_d, nick[:1]), (av_x, av_y))
    draw = ImageDraw.Draw(image)

    tx = av_x + av_d + S(34)
    max_w = x1 - tx - S(24)
    f_nick, nick_txt = _fit(draw, nick, max_w, S(48))
    draw.text((tx, S(84)), nick_txt, font=f_nick, fill=WHITE)
    draw.text((tx, S(150)), f"PERC ID  {u['user_id']}", font=_font(S(29)), fill=VIOLET)
    draw.text((tx, S(194)), f"В PERC с {d(u['created_at'])}", font=_font(S(25)), fill=MUTED)

    # ранг: закрываем старую подпись «PERC 1.» небольшой тёмной плашкой и пишем актуальный ранг
    cx = S(671)
    f_rank, rank_txt = _fit(draw, rank, S(230), S(43), S(26))
    bb = draw.textbbox((0, 0), rank_txt, font=f_rank)
    rw, rh = bb[2] - bb[0], bb[3] - bb[1]
    half = max(S(100), rw // 2 + S(12))
    draw.rectangle((cx - half, S(608), cx + half, S(664)), fill=BG)
    draw.text((cx - rw // 2 - bb[0], S(636) - rh // 2 - bb[1]), rank_txt, font=f_rank, fill=VIOLET)

    # счётчики: значение, x начала текста, строка/центр по вертикали
    cells = [
        (_spaced(values[0]), S(322), S(758), S(600)),
        (_spaced(values[1]), S(856), S(758), S(1130)),
        (_spaced(values[2]), S(322), S(928), S(600)),
        (_spaced(values[3]), S(856), S(928), S(1130)),
        (_spaced(values[4]), S(936), S(1096), S(1010)),
    ]
    for text, x, cy, right in cells:
        f, t = _fit(draw, text, right - x - S(8), S(55), S(28))
        bb = draw.textbbox((0, 0), t, font=f)
        tw = bb[2] - bb[0]
        draw.rectangle((x - S(8), cy - S(30), x + max(tw, S(44)) + S(10), cy + S(30)), fill=BG)
        draw.text((x - bb[0], cy - (bb[3] - bb[1]) // 2 - bb[1]), t, font=f, fill=WHITE)

    final = image.convert("RGB")
    final.save(target, quality=93)
    _cleanup(outdir, u["user_id"], target)
    return target


def _cleanup(outdir: Path, uid: int, keep: Path) -> None:
    for p in outdir.glob(f"profile_{uid}_*.jpg"):
        if p != keep:
            try:
                p.unlink()
            except OSError:
                pass


async def fetch_avatar(bot, uid: int) -> bytes | None:
    """Аватар пользователя (кэш 6 часов в data/avatars)."""
    cache = config.DATA_DIR / "avatars"
    cache.mkdir(parents=True, exist_ok=True)
    f = cache / f"{uid}.jpg"
    marker = cache / f"{uid}.none"
    if f.exists() and time.time() - f.stat().st_mtime < 6 * 3600:
        return f.read_bytes()
    if marker.exists() and time.time() - marker.stat().st_mtime < 3600:
        return None
    try:
        photos = await bot.get_user_profile_photos(uid, limit=1)
        if not photos or not photos.photos:
            marker.touch()
            return None
        sizes = photos.photos[0]
        pick = next((p for p in sizes if p.width >= 256), sizes[-1])
        buf = io.BytesIO()
        await bot.download(pick.file_id, destination=buf)
        data = buf.getvalue()
        f.write_bytes(data)
        return data
    except Exception as exc:  # noqa: BLE001
        log.info("Аватар %s недоступен: %s", uid, exc)
        return f.read_bytes() if f.exists() else None
