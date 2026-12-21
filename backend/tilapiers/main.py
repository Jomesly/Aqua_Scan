"""Application factory.

Run:  uvicorn tilapiers.main:app   (from backend/)
Nothing loads the model or touches the database at import time; startup happens
in the lifespan handler so tests can build isolated apps.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api import MAX_BACKUP_BYTES, MAX_PHOTO_BYTES, router
from .auth import Sessions
from .config import Settings
from .db import Database
from .services import Services

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

MULTIPART_OVERHEAD = 1024 * 1024
DEFAULT_MAX_BODY = 5 * 1024 * 1024


def _body_limit(path):
    """Largest request body a route accepts: photos 20 MB, a backup 2 GB, anything else 5 MB."""
    if path == "/api/restore":
        return MAX_BACKUP_BYTES + MULTIPART_OVERHEAD
    if (
        (path.startswith("/api/fish/") and "/photos/" in path)
        or path.endswith("/batch-photo")
        or (path.startswith("/api/rounds/") and path.endswith(("/capture", "/auto-photo")))
    ):
        return MAX_PHOTO_BYTES + MULTIPART_OVERHEAD
    return DEFAULT_MAX_BODY


class BodySizeLimit:
    """Reject an oversized body before FastAPI parses (and spools) the multipart form.

    A declared Content-Length over the limit gets 413 at once; a body that streams past the limit without one is
    cut off and answered with 413.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        limit = _body_limit(scope["path"])
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = True
            if too_big:
                return await self._reject(send)
        seen = 0
        exceeded = False
        replied = False

        async def limited_receive():
            nonlocal seen, exceeded
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    exceeded = True
                    raise _TooLarge()
            return message

        async def guarded_send(message):
            # The form parser turns the aborted stream into its own 400; answer 413 instead.
            nonlocal replied
            if exceeded:
                if not replied:
                    replied = True
                    await self._reject(send)
                return
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _TooLarge:
            if not replied:
                replied = True
                await self._reject(send)

    @staticmethod
    async def _reject(send):
        body = b'{"detail":"Upload is too large."}'
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


def create_app(settings=None, screener=None, segmenter=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        from .vision.screening import Screener

        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.db_path)
        services = Services(db, settings, screener or Screener(settings.yolo_weights), segmenter)
        from .seed import seed_base

        seed_base(services, demo=settings.demo)
        app.state.settings = settings
        app.state.services = services
        app.state.sessions = Sessions(settings.secret_key)
        yield
        db.close()

    app = FastAPI(title="Tilapiers", version="3.0.0", lifespan=lifespan)
    app.add_middleware(BodySizeLimit)
    app.include_router(router)

    dist = settings.frontend_dist
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return HTMLResponse("Not found", status_code=404)
        static = dist / path
        if path and static.is_file() and dist.resolve() in static.resolve().parents:
            return FileResponse(static)
        index = dist / "index.html"
        if index.exists():
            return FileResponse(index)
        return HTMLResponse(
            "<h1>Frontend not built</h1><p>Run <code>npm run build</code> in <code>frontend/</code>, "
            "or use the Vite dev server on port 5173.</p>")

    return app


app = create_app()
