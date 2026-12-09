import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="perc_test_")
os.environ["DB_PATH"] = str(Path(_tmp) / "t.sqlite3")
os.environ["DATA_DIR"] = str(Path(_tmp) / "data")
os.environ["ADMIN_IDS"] = "1000,1001"
os.environ["BOT_TOKEN"] = "123:test"
os.environ["REF_BONUS"] = "10"

import pytest  # noqa: E402

from perc import app, config, db, emoji, routing, subs  # noqa: E402
from perc import handlers  # noqa: E402,F401
from tests.fakes import FakeBot, World  # noqa: E402


@pytest.fixture()
def world():
    if config.DB_PATH.exists():
        for ext in ("", "-wal", "-shm"):
            try:
                os.remove(str(config.DB_PATH) + ext)
            except FileNotFoundError:
                pass
    db.init_db()
    subs._cache.clear()
    emoji._ids.clear()
    emoji.set_enabled(True)
    bot = FakeBot()
    app.set_bot(bot, "perc_test_bot")
    w = World(bot)
    yield w
