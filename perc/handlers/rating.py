"""Рейтинги: отдельно игроки и команды."""
from __future__ import annotations

from .. import services, ui
from ..emoji import E
from ..routing import cb
from ..util import esc, money, uname

MEDALS = ["🥇", "🥈", "🥉"]


def _place(i: int) -> str:
    return MEDALS[i] if i < 3 else f"<b>{i + 1}.</b>"


@cb(r"^r:home$")
async def rating_home(call, state):
    uid = call.from_user.id
    pos = services.player_position(uid)
    team = services.user_team(uid)
    tpos = services.team_position(team["id"]) if team else None
    me = (f"{E('profile')} Ваше место среди игроков: <b>{pos}</b>" if pos
          else f"{E('profile')} Вы пока вне рейтинга игроков — он формируется по итогам турниров.")
    mt = ""
    if team:
        mt = (f"\n{E('team')} Место вашей команды «{esc(team['name'])}»: <b>{tpos}</b>" if tpos
              else f"\n{E('team')} Ваша команда «{esc(team['name'])}» пока вне рейтинга команд.")
    await ui.show(call, (
        f"{ui.head('rating', 'РЕЙТИНГ')}\n"
        "Два независимых рейтинга. Места определяются по победам, затем по призовым местам, заработку и числу турниров.\n\n"
        f"{me}{mt}\n\n{E('info')} Данные обновляются сразу после того, как администратор вносит итоги турнира."),
        [[ui.B("Рейтинг игроков", "r:p", icon="profile", style="primary"), ui.B("Рейтинг команд", "r:t", icon="team", style="primary")],
         [ui.home_btn()]])


@cb(r"^r:p$")
async def rating_players(call, state):
    uid = call.from_user.id
    top = services.top_players(15)
    if not top:
        body = (f"{E('info')} Рейтинг игроков пока пуст: он появится после первых завершённых турниров.\n"
                "Участвуйте в турнирах — победы и призовые места попадают сюда автоматически.")
    else:
        body = "\n".join(f"{_place(i)} <b>{esc(r['full_name'])}</b> {uname(r['username'])}\n"
                         f"      {E('rank')} {r['rank']} · {E('trophy')} {r['wins']} поб. · {E('game')} {r['tournaments']} турн. · {E('money')} {money(r['prize_total'])}"
                         for i, r in enumerate(top))
    pos = services.player_position(uid)
    foot = f"\n\n{E('pin')} Ваше место: <b>{pos}</b>" if pos else f"\n\n{E('pin')} Вы пока вне рейтинга — сыграйте в турнире."
    await ui.show(call, f"{ui.head('profile', 'РЕЙТИНГ ИГРОКОВ', 'Топ-15')}\n\n{body}{foot}",
                  [[ui.B("Рейтинг команд", "r:t", icon="team", style="primary")], [ui.back_btn("r:home", "Рейтинг"), ui.home_btn("Меню")]])


@cb(r"^r:t$")
async def rating_teams(call, state):
    uid = call.from_user.id
    top = services.top_teams(15)
    if not top:
        body = (f"{E('info')} Рейтинг команд пока пуст: команды появятся в нём после первых завершённых турниров.")
    else:
        body = "\n".join(f"{_place(i)} <b>{esc(r['name'])}</b>" + (f" [{esc(r['tag'])}]" if r["tag"] else "") +
                         f"\n      {E('trophy')} {r['wins']} поб. · {E('game')} {r['tournaments']} турн. · {E('team')} {r['members']} игр. · {E('money')} {money(r['prize_total'])}"
                         for i, r in enumerate(top))
    team = services.user_team(uid)
    foot = ""
    if team:
        p = services.team_position(team["id"])
        foot = f"\n\n{E('pin')} Ваша команда: " + (f"место <b>{p}</b>" if p else "пока вне рейтинга")
    await ui.show(call, f"{ui.head('team', 'РЕЙТИНГ КОМАНД', 'Топ-15')}\n\n{body}{foot}",
                  [[ui.B("Рейтинг игроков", "r:p", icon="profile", style="primary")], [ui.back_btn("r:home", "Рейтинг"), ui.home_btn("Меню")]])
