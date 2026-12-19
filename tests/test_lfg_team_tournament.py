"""Поиск игроков (объявление капитана, предпросмотр, публикация в чат, «Вступить», заявки) и упрощённая командная регистрация на турнир."""
import pytest

from perc import config, db, lfg, services
from tests.test_flows import ADMIN, A, B, C, onboard, plain, run

D = 2004


async def team_with_captain(w):
    await onboard(w, A, "Alice")
    w.user(ADMIN, "Admin")
    w.subscribe(ADMIN)
    tid = services.create_team_request(A, "Night Wolves", "NW", "Серьёзная команда, ищем игроков на мид и роум.")
    services.resolve_team(tid, True, ADMIN, link="https://t.me/+NightWolvesChat")
    return tid


async def fill_profile_and_apply(w, uid, nick):
    await w.click(uid, "Подать заявку")
    await w.say(uid, nick)
    await w.click(uid, "Эпик")
    await w.click(uid, "Мифик")
    await w.click(uid, "Мид")
    await w.click(uid, "Готово")
    await w.click(uid, "Отправить заявку")


def test_lfg_post_publish_join_accept_decline_close(world):
    w = world

    async def go():
        await team_with_captain(w)
        # кнопка «Поиск игроков» есть в разделе команды у капитана
        await w.press(A, "tm:mine")
        assert any("Поиск игроков" in b[0] for b in w.buttons(w.ui_msg(A)))
        await w.press(A, "lfg:home")
        await w.press(A, "lfg:new")
        # название проверяется
        await w.say(A, "ab")
        assert "3 до 60" in plain(w.text(A))
        await w.say(A, "Ищем мидера в стак")
        # без позиций дальше нельзя
        await w.press(A, "lfg:posdone")
        assert any("хотя бы одну" in (x[0] or "") for x in w.answers)
        await w.press(A, "lfg:pos:2")                         # Мид
        await w.press(A, "lfg:pos:4")                         # Роум
        await w.press(A, "lfg:posdone")
        await w.say(A, "Ранг от Мифика, онлайн вечером")
        # предпросмотр: ничего ещё не опубликовано
        assert "ПРЕДПРОСМОТР" in plain(w.text(A))
        assert "Ищем мидера в стак" in plain(w.text(A)) and "Мид, Роум" in plain(w.text(A)) and "Ранг от Мифика" in plain(w.text(A))
        assert lfg.count_posts() == 0
        await w.press(A, "lfg:pub")
        post = lfg.get_post(1)
        assert post["status"] == "published" and post["chat_message_id"]
        chat_msg = next(m for m in w.bot.outbox if m.chat_id == config.CHAT)
        assert "Ищем мидера в стак" in plain(chat_msg.text)
        join_btn = [b for b in w.buttons(chat_msg) if "Вступить" in b[0]]
        assert join_btn and "start=lfg1" in join_btn[0][2]
        # второе объявление, пока первое открыто, создать нельзя
        await w.press(A, "lfg:new")
        assert any("уже есть опубликованное" in (x[0] or "") for x in w.answers)
        # Боб переходит по кнопке из чата: видит объявление и подаёт заявку
        await onboard(w, B, "Bob", payload="lfg1")
        assert "Ищем мидера в стак" in plain(w.text(B)) and "Идёт набор" in plain(w.text(B))
        await fill_profile_and_apply(w, B, "BobGame")
        cap_msg = w.last(A)
        assert "ЗАЯВКА В КОМАНДУ" in plain(cap_msg.text) and "BobGame" in plain(cap_msg.text)
        labels = " ".join(b[0] for b in w.buttons(cap_msg))
        assert "Принять" in labels and "Отклонить" in labels
        # Карл подаёт заявку, капитан отклоняет
        await onboard(w, C, "Carl", payload="lfg1")
        await fill_profile_and_apply(w, C, "CarlGame")
        carl_card = w.last(A)
        await w.click(A, "Отклонить", carl_card)
        assert "ЗАЯВКА ОТКЛОНЕНА" in plain(w.last(C).text)
        assert services.user_team(C) is None
        # капитан принимает Боба; Боб получает ссылку на чат
        await w.click(A, "Принять", cap_msg)
        assert services.user_team(B)["id"] == 1
        welcome = w.last(B)
        assert "ВЫ ПРИНЯТЫ" in plain(welcome.text) and "https://t.me/+NightWolvesChat" in plain(welcome.text)
        # капитан закрывает объявление: кнопка «Вступить» убирается, новые заявки не принимаются
        await w.press(A, "lfg:home")
        await w.press(A, "lfg:close:1")
        assert lfg.get_post(1)["status"] == "closed"
        await onboard(w, D, "Dan", payload="lfg1")
        assert "закрыт" in plain(w.text(D)) and not any("Подать заявку" in b[0] for b in w.buttons(w.ui_msg(D)))
        # не капитан не может закрывать/создавать
        await w.press(B, "lfg:new")
        assert any("только капитан" in (x[0] or "") for x in w.answers)

    run(go())


def test_lfg_publish_failure_is_rolled_back(world, monkeypatch):
    w = world

    async def go():
        await team_with_captain(w)

        async def boom(chat_id, *a, **k):
            if chat_id == config.CHAT:
                raise RuntimeError("Forbidden: bot is not a member of the chat")
            return await orig(chat_id, *a, **k)

        from perc import ui
        orig = ui.send
        monkeypatch.setattr(ui, "send", boom)
        await w.press(A, "lfg:new")
        await w.say(A, "Ищем мидера в стак")
        await w.press(A, "lfg:pos:2")
        await w.press(A, "lfg:posdone")
        await w.click(A, "Без требований")
        await w.press(A, "lfg:pub")
        assert lfg.count_posts() == 0                        # объявление не осталось «висеть» без сообщения в чате
        assert any("не смог опубликовать" in (x[0] or "") for x in w.answers)

    run(go())


def test_team_tournament_registration_is_simple(world):
    w = world

    async def go():
        await team_with_captain(w)
        tid = services.create_tournament("Winter Cup", "Большой турнир", "20 декабря", "5×5", "8 команд", "10 000 ₽", "Правила", None)
        await w.press(A, "t:view:%d" % tid)
        await w.press(A, "t:join:%d" % tid)
        await w.press(A, "t:jteam:%d" % tid)
        # никаких вводов: состав подтягивается из команды, сценарий не ждёт текста
        assert await w.state(A).get_state() in (None, "")
        text = plain(w.text(A))
        assert "Ничего вводить не нужно" in text and "Alice" in text
        # в команде меньше 5 человек — это только предупреждение, заявку отправить можно
        assert "1 из 5" in text
        await w.press(A, "t:cfm:team:%d" % tid)
        assert "ЗАЯВКА ОТПРАВЛЕНА" in plain(w.text(A))
        card = w.last(ADMIN)
        assert "ЗАЯВКА НА ТУРНИР" in plain(card.text) and "Alice" in plain(card.text)
        # повторная заявка той же команды невозможна
        await w.press(A, "t:jteam:%d" % tid)
        await w.press(A, "t:cfm:team:%d" % tid)
        assert db.scalar("SELECT COUNT(*) FROM applications WHERE tournament_id=?", (tid,)) == 1
        # админ одобряет — у команды уже есть чат, ссылку вводить не нужно, капитан получает её
        await w.press(ADMIN, "a:aok:1", card)
        note = w.last(A)
        assert "ЗАЯВКА ОДОБРЕНА" in plain(note.text) and "https://t.me/+NightWolvesChat" in plain(note.text)

    run(go())


def test_solo_tournament_needs_only_nick_and_lane(world):
    w = world

    async def go():
        await onboard(w, B, "Bob")
        w.user(ADMIN, "Admin")
        w.subscribe(ADMIN)
        tid = services.create_tournament("Cup", "d", "20 декабря", "1v1", "16", "1000 ₽", "r", None)
        await w.press(B, "t:jsolo:%d" % tid)
        await w.say(B, "BobNick")
        await w.click(B, "Мид")
        assert "Ранг в игре" in plain(w.text(B))              # ранг подставляется сам, вводить его не нужно
        await w.press(B, "t:cfm:solo")
        assert "ЗАЯВКА ОТПРАВЛЕНА" in plain(w.text(B))

    run(go())


def test_disqualify_team_application_blocks_reapply(world):
    w = world

    async def go():
        await team_with_captain(w)
        tid = services.create_tournament("Cup", "Описание турнира", "20 декабря", "5×5", "8 команд", "10 000 ₽", "Правила", None)
        aid = services.register_team(tid, A)
        services.resolve_application(aid, True, ADMIN)           # чат команды подставляется сам
        a = services.disqualify_application(aid, ADMIN, "нарушение правил")
        assert a["status"] == "disqualified" and a["dq_reason"] == "нарушение правил"
        with pytest.raises(services.ServiceError):
            services.disqualify_application(aid, ADMIN, "повтор")   # дважды нельзя
        with pytest.raises(services.ServiceError):
            services.register_team(tid, A)                          # дисквалифицированным заявка недоступна

    run(go())


def test_no_technical_prefixes_in_texts():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent / "perc"
    for p in root.rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        assert "PERC |" not in src and "PERC | " not in src, p
