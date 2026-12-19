"""Отзывы: пользователь пишет текст, выбирает публичную или анонимную публикацию; бот отправляет в чат отзывов."""
from __future__ import annotations

import logging

from .. import app, config, reviews, services, ui
from ..emoji import E
from ..routing import cb, msg
from ..util import esc, uname

log = logging.getLogger("perc.reviews")


def review_text(r, author) -> str:
    """Текст публикации в чате. Анонимные отзывы не содержат никаких данных автора."""
    if r["anonymous"]:
        sign = "— Анонимно"
    else:
        sign = f"— {esc(author['full_name'])}" + (f" ({uname(author['username'])})" if author["username"] else "")
    return f"{E('star')} <b>Отзыв о PERC</b>\n\n{esc(r['text'])}\n\n{sign}"


async def publish(rid: int) -> bool:
    """Отправляет отзыв в чат отзывов. При ошибке ставит статус failed и предупреждает админов."""
    r = reviews.get_review(rid)
    if not r or r["status"] not in ("pending", "failed"):
        return False
    text = review_text(r, services.get_user(r["user_id"]))
    try:
        sent = await ui.send(config.REVIEWS_CHAT, text)
    except Exception as exc:  # noqa: BLE001
        log.warning("Отзыв %s не отправлен в %s: %s", rid, config.REVIEWS_CHAT, exc)
        reviews.mark_failed(rid, str(exc))
        from .admin import notify_admins
        await notify_admins("revfail", rid, (f"{ui.head('warn', 'ОТЗЫВ НЕ ДОСТАВЛЕН')}\nОтзыв <b>#{rid}</b> не удалось отправить в чат "
                                             f"{esc(config.REVIEWS_CHAT)}: <code>{esc(str(exc)[:200])}</code>\n"
                                             "Добавьте бота в чат с правом писать сообщения и повторите отправку."),
                            [[ui.B("Открыть отзыв", f"a:revv:{rid}", icon="star", style="primary")]])
        return False
    reviews.mark_sent(rid, sent.message_id)
    return True


@cb(r"^rv:home$")
async def reviews_home(call, state):
    mine = reviews.user_reviews(call.from_user.id, 3)
    last = ""
    if mine:
        label = {"sent": "опубликован", "pending": "отправляется", "failed": "ожидает повторной отправки", "hidden": "скрыт модератором"}
        last = f"\n\n{E('history')} <b>Ваши последние отзывы</b>\n" + "\n".join(
            f"• #{r['id']} — {label.get(r['status'], r['status'])}, {'анонимно' if r['anonymous'] else 'публично'}" for r in mine)
    await ui.show(call, (
        f"{ui.head('star', 'ОТЗЫВЫ')}\nРасскажите, как вам PERC: турниры, организация, выплаты, бот. Ваше мнение помогает нам становиться лучше.\n\n"
        f"{E('info')} <b>Как это работает</b>\n1. Напишите отзыв (от {reviews.MIN_LEN} до {reviews.MAX_LEN} символов).\n"
        "2. Выберите: публично (с вашим именем) или анонимно.\n"
        f"3. Бот сам опубликует отзыв в чате {esc(config.REVIEWS_CHAT)}.\n\n"
        f"{E('lock')} В анонимных отзывах в чате нет имени и @username. Администрация видит автора только для защиты от спама.{last}"),
        [[ui.B("Написать отзыв", "rv:new", icon="edit", style="success")],
         [ui.B("Чат отзывов", url=config.tg_url(config.REVIEWS_CHAT), icon="chat"), ui.home_btn("Меню")]])


@cb(r"^rv:new$")
async def review_new(call, state):
    reviews.check_cooldown(call.from_user.id)
    await state.set_state("rv:text")
    await ui.show(call, (f"{ui.head('edit', 'НОВЫЙ ОТЗЫВ', 'Шаг 1 из 2')}\n{E('note')} Напишите отзыв <b>одним сообщением</b> "
                         f"({reviews.MIN_LEN}–{reviews.MAX_LEN} символов)."), [[ui.cancel_btn("rv:home")]])


@msg("rv:text")
async def review_text_input(message, state):
    try:
        text = reviews.check_text(message.text or "")
    except services.ServiceError as exc:
        return await ui.show(message, f"{ui.head('edit', 'НОВЫЙ ОТЗЫВ', 'Шаг 1 из 2')}\n{E('warn')} {esc(exc)}", [[ui.cancel_btn("rv:home")]])
    await state.update_data(text=text)
    await state.set_state("rv:mode")
    await ui.show(message, (f"{ui.head('edit', 'КАК ОПУБЛИКОВАТЬ?', 'Шаг 2 из 2')}\n{E('star')} <i>{esc(text[:600])}</i>\n\n"
                            f"{E('info')} <b>Публично</b> — в чате будут ваше имя и @username.\n"
                            f"<b>Анонимно</b> — в чате автора не видно."),
                  [[ui.B("Публично", "rv:send:pub", icon="profile", style="primary"), ui.B("Анонимно", "rv:send:anon", icon="lock", style="primary")],
                   [ui.cancel_btn("rv:home")]])


@cb(r"^rv:send:(pub|anon)$", keep=True)
async def review_send(call, state):
    data = await state.get_data()
    if not data.get("text"):
        return await ui.alert(call, "Текст отзыва потерян. Начните заново.")
    anonymous = call.data.endswith("anon")
    rid = reviews.create_review(call.from_user.id, data["text"], anonymous)
    await state.clear()
    ok = await publish(rid)
    services.log_event(call.from_user.id, "review", f"Отзыв #{rid}", "Анонимно." if anonymous else "Публично.")
    tail = (f"{E('ok')} Отзыв опубликован в чате {esc(config.REVIEWS_CHAT)}." if ok else
            f"{E('clock')} Отзыв сохранён и будет опубликован, как только администраторы наладят доставку в чат.")
    await ui.show(call, f"{ui.head('ok', 'СПАСИБО ЗА ОТЗЫВ')}\n{tail}\n{E('lock') if anonymous else E('profile')} Автор: <b>{'скрыт' if anonymous else 'указан'}</b>.",
                  [[ui.B("Чат отзывов", url=config.tg_url(config.REVIEWS_CHAT), icon="chat")], [ui.home_btn()]])
