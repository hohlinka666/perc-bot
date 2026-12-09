"""Рефералы: личная ссылка, приглашённые, статистика и награды (не путать с ссылками команд)."""
from __future__ import annotations

from urllib.parse import quote

from .. import app, config, services, ui
from ..emoji import E
from ..routing import cb
from ..util import d, esc, money, uname


def personal_link(uid: int) -> str:
    return f"https://t.me/{app.bot_username}?start=ref{uid}"


@cb(r"^ref:home$")
async def ref_home(call, state):
    uid = call.from_user.id
    st = services.referral_stats(uid)
    link = personal_link(uid)
    reward = (f"{E('gift')} За каждого приглашённого, который прошёл проверку подписок, вы получаете <b>{money(config.REF_BONUS)}</b> на баланс."
              if config.REF_BONUS > 0 else f"{E('gift')} Приглашённые игроки засчитываются в вашу статистику.")
    await ui.show(call, (
        f"{ui.head('link', 'РЕФЕРАЛЫ')}\n"
        f"{E('link')} <b>Ваша личная ссылка:</b>\n<code>{link}</code>\n\n"
        f"{reward}\n\n"
        f"{E('profile')} Приглашено: <b>{st['invited']}</b>  ·  {E('ok')} подтвердили подписки: <b>{st['confirmed']}</b>\n"
        f"{E('money')} Заработано на рефералах: <b>{money(st['earned'])}</b>\n\n"
        f"{E('info')} Награда начисляется один раз за каждого игрока. Эта ссылка — личная; она отличается от пригласительной ссылки команды "
        "(её можно получить в разделе «Команды» → «Моя команда»)."),
        [[ui.B("Поделиться ссылкой", url=f"https://t.me/share/url?url={quote(link)}&text={quote('Играй турниры PERC вместе со мной!')}", icon="megaphone", style="success")],
         [ui.B("Список приглашённых", "ref:list:0", icon="team", style="primary")],
         [ui.home_btn()]])


@cb(r"^ref:list:(\d+)$")
async def ref_list(call, state):
    uid = call.from_user.id
    per = 8
    total = services.referral_stats(uid)["invited"]
    page = max(0, min(int(call.data.split(":")[2]), max(0, (total - 1) // per)))
    items = services.referral_list(uid, per, page * per)
    if not items:
        body = f"{E('info')} Пока никто не зарегистрировался по вашей ссылке. Отправьте её друзьям — приглашённые появятся здесь."
    else:
        body = "\n".join(f"{E('ok') if r['ref_paid'] else E('clock')} <b>{esc(r['full_name'])}</b> {uname(r['username'])} · {d(r['created_at'])}"
                         + ("" if r["ref_paid"] else " · ждём подписки") for r in items)
    rows = []
    pg = ui.pager("ref:list", page, total, per)
    if pg:
        rows.append(pg)
    rows.append([ui.back_btn("ref:home", "Рефералы"), ui.home_btn("Меню")])
    await ui.show(call, f"{ui.head('team', 'ПРИГЛАШЁННЫЕ', f'Всего: {total}')}\n\n{body}", rows)
