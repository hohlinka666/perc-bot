"""Веб-сервер Mini App: статика (perc/web/static) + REST API (perc.web.api) в одном процессе с ботом.

Запускается из main.py, если задан ``WEBAPP_URL`` (публичный https-адрес) — иначе веб-апп отключён.
Реверс-прокси (nginx, Caddy, Cloudflare Tunnel и т.п.) должен отдавать HTTPS на ``WEBAPP_URL`` и проксировать на ``WEBAPP_HOST:WEBAPP_PORT``.
"""
from __future__ import annotations

import logging
from pathlib import Path

from aiohttp import web

from .. import config
from . import api

log = logging.getLogger("perc.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Telegram встраивает Mini App во фрейм (веб-клиенты) и подгружает свой SDK; шрифты берём у Google Fonts.
CSP = ("default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors https://web.telegram.org https://webk.telegram.org https://webz.telegram.org https://*.telegram.org")


@web.middleware
async def security_headers(request: web.Request, handler):
    try:
        resp = await handler(request)
    except web.HTTPException as exc:
        resp = exc
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else "no-cache"
    if isinstance(resp, web.HTTPException):
        raise resp
    return resp


async def index(request: web.Request) -> web.StreamResponse:
    page = STATIC_DIR / "index.html"
    if not page.exists():
        return web.Response(text="PERC Mini App: интерфейс не найден (perc/web/static/index.html).", status=503)
    return web.FileResponse(page)


def build_app() -> web.Application:
    app = web.Application(middlewares=[security_headers, api.errors, api.authenticate], client_max_size=256 * 1024)
    api.setup(app.router)
    app.router.add_get("/", index)
    app.router.add_get("/healthz", lambda r: web.json_response({"ok": True}))
    app.router.add_static("/static", STATIC_DIR, follow_symlinks=False)
    return app


async def start() -> web.AppRunner:
    runner = web.AppRunner(build_app(), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, config.WEBAPP_HOST, config.WEBAPP_PORT)
    await site.start()
    log.info("Mini App: http://%s:%s → %s", config.WEBAPP_HOST, config.WEBAPP_PORT, config.WEBAPP_URL or "(WEBAPP_URL не задан)")
    return runner
