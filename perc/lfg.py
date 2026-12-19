"""Поиск игроков: объявления капитанов (название, позиции, требования) для публикации в чате PERC."""
from __future__ import annotations

from . import config, services
from .db import execute, now, row, rows, scalar, tx
from .services import LANES, ServiceError


def get_post(pid: int):
    return row("SELECT * FROM lfg_posts WHERE id=?", (pid,))


def team_active_post(team_id: int):
    return row("SELECT * FROM lfg_posts WHERE team_id=? AND status='published' ORDER BY id DESC", (team_id,))


def check_title(text: str) -> str:
    text = (text or "").strip()
    if not 3 <= len(text) <= 60:
        raise ServiceError("Название объявления — от 3 до 60 символов, например «Ищем мидера в стак».")
    return text


def check_requirements(text: str) -> str:
    text = (text or "").strip()
    if text == "-":
        text = ""
    if len(text) > 500:
        raise ServiceError("Требования — не длиннее 500 символов.")
    return text


def captain_team(uid: int):
    team = services.user_team(uid)
    if not team or team["my_role"] != "captain":
        raise ServiceError("Объявление может создать только капитан одобренной команды.")
    return team


def create_post(uid: int, title: str, positions: list[str], requirements: str) -> int:
    team = captain_team(uid)
    title, requirements = check_title(title), check_requirements(requirements)
    pos = [p for p in LANES if p in positions]
    if not pos:
        raise ServiceError("Выберите хотя бы одну позицию.")
    if team_active_post(team["id"]):
        raise ServiceError("У команды уже есть опубликованное объявление. Закройте его, чтобы создать новое.")
    if services.team_member_count(team["id"]) >= config.TEAM_MAX_MEMBERS:
        raise ServiceError("Состав команды уже заполнен — набор не нужен.")
    if not team["recruitment"]:
        raise ServiceError("Набор в команду закрыт. Откройте набор в разделе «Моя команда» и попробуйте снова.")
    return execute("""INSERT INTO lfg_posts(team_id,author_id,title,positions,requirements,status,created_at)
                      VALUES(?,?,?,?,?,'published',?)""", (team["id"], uid, title, ", ".join(pos), requirements, now()))


def attach_message(pid: int, message_id: int) -> None:
    execute("UPDATE lfg_posts SET chat_message_id=? WHERE id=?", (message_id, pid))


def discard_post(pid: int) -> None:
    """Откат, если бот не смог опубликовать сообщение в чате."""
    execute("DELETE FROM lfg_posts WHERE id=? AND chat_message_id IS NULL", (pid,))


def close_post(pid: int, by_uid: int | None):
    with tx() as c:
        p = c.execute("SELECT * FROM lfg_posts WHERE id=?", (pid,)).fetchone()
        if not p:
            raise ServiceError("Объявление не найдено.")
        if by_uid is not None and p["author_id"] != by_uid:
            cap = services.team_captain(p["team_id"])
            if not cap or cap["user_id"] != by_uid:
                raise ServiceError("Закрыть объявление может только капитан.")
        if p["status"] != "published":
            raise ServiceError("Объявление уже закрыто.")
        c.execute("UPDATE lfg_posts SET status='closed', closed_at=? WHERE id=?", (now(), pid))
        return p


def list_posts(status: str | None, limit: int, offset: int):
    where, args = ("WHERE p.status=?", [status]) if status else ("", [])
    return rows(f"""SELECT p.*, t.name AS team_name FROM lfg_posts p LEFT JOIN teams t ON t.id=p.team_id
                    {where} ORDER BY p.id DESC LIMIT ? OFFSET ?""", (*args, limit, offset))


def count_posts(status: str | None = None) -> int:
    return scalar("SELECT COUNT(*) FROM lfg_posts" + (" WHERE status=?" if status else ""), (status,) if status else ())


