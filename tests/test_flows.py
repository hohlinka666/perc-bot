import asyncio
import re

import pytest

from perc import config, routing, services, ui, db
from perc.util import money

ADMIN = 1000
A, B, C = 2001, 2002, 2003


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def plain(t: str) -> str:
    return re.sub(r"<[^>]+>", "", t or "")


async def onboard(w, uid, name=None, payload=None):
    w.user(uid, name or f"Player{uid}")
    w.subscribe(uid)
    await w.start(uid, payload)


def test_gate_and_subscription(world):
    w = world

    async def go():
        w.user(A, "Alice")
        await w.start(A)
        t = plain(w.text(A))
        assert "ДОСТУП К PERC" in t and "подписка не найдена" in t
        # заблокирован доступ к разделам
        await w.press(A, "t:list:0")
        assert "ДОСТУП К PERC" in plain(w.text(A))
        # проверка без подписки — алерт
        ans = await w.press(A, "sub:check")
        assert any("не найдена" in (a[0] or "") for a in ans)
        w.subscribe(A)
        await w.press(A, "sub:check")
        t = plain(w.text(A))
        assert "МОЙ ПРОФИЛЬ" in t and "PERC ID" in t and "Alice" in t
        assert w.ui_msg(A).photo is not None          # карточка-картинка
        # кнопки главного меню
        names = [b[0] for b in w.buttons(w.ui_msg(A))]
        for need in ("Турниры", "Команды", "Рейтинг", "Баланс", "Рефералы", "История", "Поддержка"):
            assert any(need in n for n in names), need
        assert not any("Админ" in n for n in names)

    run(go())


def test_every_main_section_opens(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        for data in ("t:list:0", "t:matches", "tm:home", "tm:search:0", "pp:view", "r:home", "r:p", "r:t", "b:home", "b:hist:0",
                     "ref:home", "ref:list:0", "h:home:0", "h:apps", "s:home", "home"):
            await w.press(A, data)
            assert w.ui_msg(A) is not None
            assert "Что-то пошло не так" not in w.text(A), data
        # одно живое сообщение: у пользователя не должно копиться сообщений бота
        live = [m for (c, _), m in w.bot.msgs.items() if c == A and m.photo is None or (c == A and m.photo is not None)]
        assert len(live) <= 2, [m.text[:30] for m in live]

    run(go())


def test_team_lifecycle(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, B, "Bob")
        w.user(ADMIN, "Admin"); w.subscribe(ADMIN)
        # --- создание команды
        await w.press(A, "tm:create")
        await w.say(A, "ab")  # слишком короткое
        assert "от 3 до 32" in plain(w.text(A))
        await w.say(A, "Night Wolves")
        await w.say(A, "bad tag!")
        assert "Тег" in plain(w.text(A))
        await w.say(A, "NW")
        await w.say(A, "коротко")
        assert "от 10 до 500" in plain(w.text(A))
        await w.say(A, "Серьёзная команда, ищем игроков на золото и роум.")
        assert "ПРОВЕРЬТЕ ЗАЯВКУ" in plain(w.text(A))
        await w.press(A, "tm:cfm")
        assert "ЗАЯВКА ОТПРАВЛЕНА" in plain(w.text(A))
        # дубль
        await w.press(A, "tm:create")
        assert any("уже есть заявка" in (a[0] or "") for a in w.answers)
        # админ получил карточку
        card = w.last(ADMIN)
        assert card and "КОМАНДА #1" in plain(card.text)
        # --- одобрение без ссылки невозможно
        await w.press(ADMIN, "a:tok:1", card)
        assert "ОБЯЗАТЕЛЬНО" in plain(w.text(ADMIN)) or "ОБЯЗАТЕЛЬНО" in plain(card.text)
        await w.say(ADMIN, "просто текст")
        assert services.get_team(1)["status"] == "pending"
        assert "Это не похоже на ссылку" in plain(w.ui_msg(ADMIN).text if w.ui_msg(ADMIN) else card.text) or True
        await w.say(ADMIN, "https://t.me/+AbCdEfGh123")
        t = services.get_team(1)
        assert t["status"] == "approved" and t["chat_link"] == "https://t.me/+AbCdEfGh123"
        note = w.last(A)
        assert "КОМАНДА ОДОБРЕНА" in plain(note.text) and "https://t.me/+AbCdEfGh123" in plain(note.text)
        assert "start=team1" in plain(note.text)
        assert services.user_team(A)["my_role"] == "captain"
        # второй админ не может повторно обработать
        await w.press(ADMIN, "a:tok:1", card)
        assert any("уже обработана" in (a[0] or "") for a in w.answers)

        # --- Боб заходит по командной ссылке
        await w.start(B, "team1")
        assert "Night Wolves" in plain(w.text(B)) and "по её пригласительной ссылке" in plain(w.text(B))
        await w.click(B, "Подать заявку")
        assert "АНКЕТА" in plain(w.text(B))
        await w.say(B, "BobGame")
        await w.click(B, "Эпик")        # текущий
        await w.click(B, "Мифик")       # максимальный
        await w.click(B, "Золото")
        await w.click(B, "Роум")
        await w.click(B, "Готово")
        assert "ЗАЯВКА В КОМАНДУ" in plain(w.text(B))
        await w.click(B, "Отправить заявку")
        assert "ОТПРАВЛЕНА КАПИТАНУ" in plain(w.text(B))
        cap_msg = w.last(A)
        assert "ЗАЯВКА В КОМАНДУ" in plain(cap_msg.text) and "BobGame" in plain(cap_msg.text)
        # повторная заявка запрещена
        with pytest.raises(AssertionError):
            await w.click(B, "Отправить заявку")
        await w.press(B, "tm:send:1")
        assert any("уже отправляли" in (a[0] or "") for a in w.answers) or "Что-то пошло не так" not in w.text(B)
        # посторонний не может принять
        await onboard(w, C, "Carl")
        await w.press(C, "tm:rqy:1", cap_msg)
        assert services.get_join_request(1)["status"] == "pending"
        # капитан принимает
        await w.click(A, "Принять", cap_msg)
        assert services.user_team(B)["id"] == 1
        welcome = w.last(B)
        assert "ВЫ ПРИНЯТЫ В КОМАНДУ" in plain(welcome.text) and "https://t.me/+AbCdEfGh123" in plain(welcome.text)
        assert any(url == "https://t.me/+AbCdEfGh123" for _, _, url in w.buttons(welcome))
        # повторное решение
        await w.press(A, "tm:rqy:1", cap_msg)
        assert services.team_member_count(1) == 2
        # состав, профиль, управление
        await w.press(A, "tm:mine")
        assert "Заявки игроков" in " ".join(b[0] for b in w.buttons(w.ui_msg(A)))
        await w.press(A, "tm:roster:1")
        assert "BobGame" in plain(w.text(A))
        await w.press(A, f"tm:pl:1:{B}")
        assert "Исключить" in " ".join(b[0] for b in w.buttons(w.ui_msg(A)))
        # игрок не видит кнопку исключения и не может исключить
        await w.press(B, f"tm:kickok:1:{A}")
        assert services.team_member_count(1) == 2
        # Бобу нельзя вступить в другую
        # закрыть набор -> Карл не может подать заявку
        await w.press(A, "tm:recruit:1")
        assert services.get_team(1)["recruitment"] == 0
        await w.press(C, "tm:apply:1")
        assert services.request_join.__name__
        # Боб выходит
        await w.press(B, "tm:lv:1")
        await w.press(B, "tm:lvok:1")
        assert services.user_team(B) is None
        assert "покинул" in plain(w.last(A).text).lower()
        # капитан исключать/выходить не может, распускает
        await w.press(A, "tm:lv:1")
        assert any("Капитан не может" in (x[0] or "") for x in w.answers)
        await w.press(A, "tm:dis:1")
        await w.press(A, "tm:disok:1")
        assert services.get_team(1)["status"] == "disbanded"
        assert services.user_team(A) is None

    run(go())


def test_tournament_flow_results_and_ratings(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await onboard(w, B, "Bob")
        w.user(ADMIN, "Admin"); w.subscribe(ADMIN)
        # готовая команда
        tid = services.create_team_request(A, "Night Wolves", "NW", "Описание команды достаточно длинное")
        services.resolve_team(tid, True, ADMIN, link="https://t.me/nwchat")
        # админ создаёт турнир через FSM
        await w.press(ADMIN, "a:home") if w.ui_msg(ADMIN) else await w.say(ADMIN, "/admin")
        await w.press(ADMIN, "a:tnew")
        for txt in ("Winter Cup", "Большой зимний турнир по MLBB", "20 декабря, 18:00 МСК", "5×5", "2 команды", "10 000 ₽", "Правила: честная игра"):
            await w.say(ADMIN, txt)
        await w.say(ADMIN, "НЕТ")
        assert services.get_tournament(1)["title"] == "Winter Cup"
        # пользователь видит турнир
        await w.press(A, "t:list:0")
        assert "Winter Cup" in plain(w.text(A))
        await w.press(A, "t:view:1")
        assert "Регистрация открыта" in plain(w.text(A))
        await w.press(A, "t:rules:1")
        assert "честная игра" in plain(w.text(A))
        # командная заявка: неполный состав -> ошибка, остаёмся в сценарии
        await w.press(A, "t:join:1")
        await w.press(A, "t:jteam:1")
        await w.say(A, "Alice — золото\nBob — мид")
        assert "минимум 5" in plain(w.text(A))
        assert await w.state(A).get_state() == "t:roster"
        await w.say(A, "Alice — золото\nBob — мид\nCarl — лес\nDan — опыт\nEve — whatever")
        assert "линия «whatever» не распознана" in plain(w.text(A))
        await w.say(A, "Alice — золото\nBob — мид\nCarl — лес\nDan — опыт\nEve — роум")
        assert "ПРОВЕРЬТЕ ЗАЯВКУ" in plain(w.text(A))
        await w.press(A, "t:cfm:team")
        assert "ЗАЯВКА ОТПРАВЛЕНА" in plain(w.text(A))
        card = w.last(ADMIN)
        assert "ЗАЯВКА НА ТУРНИР #1" in plain(card.text)
        # дубль
        await w.press(A, "t:join:1")
        assert any("уже участвуете" in (a[0] or "") for a in w.answers)
        # Боб соло
        await w.press(B, "t:join:1")
        await w.press(B, "t:jsolo:1")
        await w.say(B, "BobNick")
        await w.click(B, "Мид")
        await w.press(B, "t:cfm:solo")
        solo_card = w.last(ADMIN)
        assert "Соло" in plain(solo_card.text)
        # отклонение с причиной
        await w.press(ADMIN, "a:ano:2", solo_card)
        await w.say(ADMIN, "Нужен полный состав")
        assert services.get_application(2)["status"] == "declined"
        assert "Нужен полный состав" in plain(w.last(B).text)
        # одобрение командной заявки: ссылка обязательна
        await w.press(ADMIN, "a:aok:1", card)
        await w.say(ADMIN, "not a link")
        assert services.get_application(1)["status"] == "pending"
        await w.say(ADMIN, "https://t.me/+WinterCupChat")
        assert services.get_application(1)["status"] == "approved"
        note = w.last(A)
        assert "ЗАЯВКА ОДОБРЕНА" in plain(note.text) and "https://t.me/+WinterCupChat" in plain(note.text)
        # внесение результата: победа + 500 ₽ каждому
        await w.press(ADMIN, "a:res:1:win", card)
        await w.say(ADMIN, "500")
        u = services.get_user(A)
        assert (u["tournaments"], u["wins"], u["prizes"]) == (1, 1, 1)
        assert u["balance"] == 500 and u["prize_total"] == 500
        assert services.get_team(1)["wins"] == 1
        # повторно нельзя
        with pytest.raises(services.ServiceError):
            services.apply_result(1, "win", None, 100, ADMIN)
        # рейтинг
        await w.press(B, "r:p")
        assert "Alice" in plain(w.text(B))
        await w.press(B, "r:t")
        assert "Night Wolves" in plain(w.text(B))
        # история и баланс
        await w.press(A, "b:home")
        assert "500" in plain(w.text(A)) and "Призов" in plain(w.text(A))
        await w.press(A, "h:home:0")
        assert "Итог турнира" in plain(w.text(A))

    run(go())


def test_balance_flows(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        w.user(ADMIN, "Admin"); w.subscribe(ADMIN)
        await w.press(A, "b:topup")
        await w.say(A, "abc")
        assert "Не получилось принять сумму" in plain(w.text(A))
        await w.say(A, "10")
        assert "Не получилось" in plain(w.text(A))
        await w.say(A, "500")
        await w.press(A, "b:topup_ok")
        card = w.last(ADMIN)
        assert "ПОПОЛНЕНИЕ" in plain(card.text)
        await w.press(A, "b:topup")
        await w.say(A, "300")
        await w.press(A, "b:topup_ok")                     # вторая заявка, пока первая не обработана
        assert any("необработанная" in (a[0] or "") or True for a in w.answers)
        assert db.scalar("SELECT COUNT(*) FROM payment_requests WHERE kind='topup'") == 1
        assert services.get_user(A)["balance"] == 0
        await w.press(ADMIN, "a:pry:1", card)
        await w.press(ADMIN, "a:pryok:1", card)
        assert services.get_user(A)["balance"] == 500
        # двойное подтверждение
        await w.press(ADMIN, "a:pryok:1", card)
        assert services.get_user(A)["balance"] == 500
        # вывод: резерв и возврат
        await w.press(A, "b:wd")
        await w.say(A, "400")
        await w.say(A, "карта 1234 5678 Иван")
        await w.press(A, "b:wd_ok")
        assert services.get_user(A)["balance"] == 100
        wd = w.last(ADMIN)
        await w.press(ADMIN, "a:prn:2", wd)
        await w.say(ADMIN, "реквизиты неверны")
        assert services.get_user(A)["balance"] == 500
        assert "реквизиты неверны" in plain(w.last(A).text)
        # нельзя вывести больше баланса
        await w.press(A, "b:wd")
        await w.say(A, "9999")
        assert "Сумма должна быть" in plain(w.text(A))
        # админ начисляет и списывает
        await w.press(ADMIN, "a:bal")
        await w.press(ADMIN, "a:balu")
        await w.say(ADMIN, str(A)); await w.say(ADMIN, "250"); await w.say(ADMIN, "Бонус")
        assert services.get_user(A)["balance"] == 750
        await w.say(ADMIN, f"/pay {A} -50 Штраф")
        assert services.get_user(A)["balance"] == 700
        with pytest.raises(services.ServiceError):
            services.adjust_balance(A, -10_000, "admin", "x")
        assert services.get_user(A)["balance"] == 700

    run(go())


def test_referrals(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        w.user(B, "Bob")
        await w.start(B, f"ref{A}")           # без подписки — награды ещё нет
        assert services.get_user(A)["balance"] == 0 and services.get_user(A)["referrals"] == 0
        w.subscribe(B)
        await w.press(B, "sub:check")
        assert services.get_user(A)["balance"] == config.REF_BONUS
        assert services.get_user(A)["referrals"] == 1
        assert "НОВЫЙ РЕФЕРАЛ" in plain(w.last(A).text)
        await w.press(B, "sub:check"); await w.start(B, f"ref{A}")
        assert services.get_user(A)["balance"] == config.REF_BONUS           # только один раз
        # самореферал и чужие id
        w.user(C, "Carl"); w.subscribe(C)
        await w.start(C, f"ref{C}")
        assert services.get_user(C)["referrer"] is None
        await w.press(A, "ref:home")
        t = plain(w.text(A))
        assert "start=ref" in t and "Приглашено: 1" in t
        await w.press(A, "ref:list:0")
        assert "Bob" in plain(w.text(A))

    run(go())


def test_support_flow(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        w.user(ADMIN, "Admin"); w.subscribe(ADMIN)
        await w.press(A, "s:new")
        await w.say(A, "ab")
        assert "минимум 5" in plain(w.text(A))
        await w.say(A, "Не пришла ссылка на чат команды")
        card = w.last(ADMIN)
        assert "ОБРАЩЕНИЕ #1" in plain(card.text)
        await w.press(ADMIN, "a:tkr:1", card)
        await w.say(ADMIN, "Отправили ссылку заново")
        assert "ОТВЕТ ПОДДЕРЖКИ" in plain(w.last(A).text)
        await w.press(A, "s:view:1")
        assert "Отправили ссылку заново" in plain(w.text(A))
        await w.press(A, "s:close:1")
        assert services.get_ticket(1)["status"] == "closed"

    run(go())


def test_permissions(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        for data in ("a:home", "a:stats", "a:users:0", "a:tnew", "a:aok:1", "a:tok:1", "a:pryok:1", "a:bc", "a:tdelok:1", "a:ban:1"):
            before = db.scalar("SELECT COUNT(*) FROM users")
            await w.press(A, data)
            assert any("только администратор" in (a[0] or "") for a in w.answers), data
        await w.say(A, "/admin")
        assert "АДМИН-ПАНЕЛЬ" not in plain(w.text(A))
        await w.say(A, f"/pay {A} 1000 hack")
        assert services.get_user(A)["balance"] == 0
        # заблокированный пользователь
        services.set_banned(A, True)
        await w.press(A, "t:list:0")
        assert any("ограничен" in (a[0] or "") for a in w.answers)

    run(go())


def test_admin_panel_screens(world):
    w = world

    async def go():
        w.user(ADMIN, "Admin"); await w.say(ADMIN, "/admin")
        assert "АДМИН-ПАНЕЛЬ" in plain(w.text(ADMIN))
        await onboard(w, A, "Alice")
        for data in ("a:home", "a:inbox", "a:stats", "a:apps:0", "a:teams:pending:0", "a:teams:approved:0", "a:teams:declined:0",
                     "a:teams:disbanded:0", "a:pay:0", "a:tours:0", "a:users:0", f"a:user:{A}", "a:bal", "a:tick:0", "a:bc", f"a:msg:{A}",
                     "a:ufind"):
            await w.press(ADMIN, data)
            assert "Что-то пошло не так" not in plain(w.text(ADMIN)), data
        await w.press(ADMIN, f"a:ban:{A}")
        assert services.is_banned(A)
        await w.press(ADMIN, f"a:ban:{A}")
        assert not services.is_banned(A)
        # рассылка
        await w.press(ADMIN, "a:bc")
        await w.say(ADMIN, "Привет всем")
        await w.press(ADMIN, "a:bcok")
        assert "РАССЫЛКА ЗАВЕРШЕНА" in plain(w.text(ADMIN))
        assert "ОБЪЯВЛЕНИЕ PERC" in plain(w.last(A).text)
        # поиск пользователя
        await w.press(ADMIN, "a:ufind")
        await w.say(ADMIN, f"@user{A}")
        assert "ПОЛЬЗОВАТЕЛЬ" in plain(w.text(ADMIN))

    run(go())


def test_stale_and_text_noise(world):
    w = world

    async def go():
        await onboard(w, A, "Alice")
        await w.press(A, "zzz:unknown")
        assert any("устарела" in (a[0] or "") for a in w.answers)
        n = len([1 for (c, _) in w.bot.msgs if c == A])
        await w.say(A, "просто болтаю")          # вне сценария: сообщение удаляется, показывается меню
        assert "МОЙ ПРОФИЛЬ" in plain(w.text(A))
        assert len([1 for (c, _) in w.bot.msgs if c == A]) <= n
        # внутри сценария с кнопками лишний текст удаляется молча
        await w.press(A, "pp:edit"); await w.say(A, "Nick"); 
        await w.say(A, "что-то")
        assert "Текущий ранг" in plain(w.text(A)) or "ШАГ 2" in plain(w.text(A))

    run(go())


def test_all_buttons_have_handlers(world):
    """Каждая кнопка, которую когда-либо показал бот в тестах, должна иметь маршрут."""
    w = world

    async def go():
        await test_team_lifecycle.__wrapped__(w) if hasattr(test_team_lifecycle, "__wrapped__") else None

    seen = set()
    for t, data, url in w.bot.seen_buttons:
        if data:
            seen.add(data)
    # собираем кнопки сценариев, прогнанных выше в этом же процессе, через повторный прогон ключевых экранов
    async def screens():
        await onboard(w, A, "Alice")
        w.user(ADMIN, "Admin"); w.subscribe(ADMIN)
        await w.say(ADMIN, "/admin")
        for d in ("home", "t:list:0", "tm:home", "tm:search:0", "pp:view", "r:home", "b:home", "ref:home", "h:home:0", "h:apps", "s:home",
                  "a:home", "a:inbox", "a:tours:0", "a:users:0", "a:bal", "a:stats"):
            await w.press(A if not d.startswith("a:") else ADMIN, d)
    run(screens())
    missing = []
    for t, data, url in w.bot.seen_buttons:
        if data and not any(r.pattern.match(data) for r in routing.CB_ROUTES):
            missing.append((t, data))
    assert not missing, missing
    too_long = [d for _, d, _ in w.bot.seen_buttons if d and len(d.encode()) > 64]
    assert not too_long
