"""HTTP service. Step 1 offers the library API; IPTV endpoints follow."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query

from . import __version__, db
from .config import Settings
from .scanner import scan

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    conn = db.connect(settings.db_path)
    state = {"last_scan": None, "scanning": 0}

    async def run_scan() -> dict:
        # The scanner serialises runs itself; a manual scan during the
        # periodic one simply waits for it and then picks up any changes.
        state["scanning"] += 1
        try:
            result = await asyncio.to_thread(
                scan, conn, settings.media_dirs, ffprobe=settings.ffprobe, workers=settings.scan_workers
            )
            state["last_scan"] = result.as_dict()
            return state["last_scan"]
        finally:
            state["scanning"] -= 1

    async def scan_loop() -> None:
        while True:
            try:
                await run_scan()
            except Exception:  # keep the service up whatever a scan hits
                log.exception("library scan failed")
            if settings.scan_interval_minutes <= 0:
                return
            await asyncio.sleep(settings.scan_interval_minutes * 60)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(scan_loop())
        yield
        task.cancel()
        conn.close()

    app = FastAPI(title="HomeTV", version=__version__, lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/api/library/stats")
    def library_stats() -> dict:
        return {**db.stats(conn), "scanning": state["scanning"] > 0, "last_scan": state["last_scan"]}

    @app.get("/api/library")
    def library(
        aspect: str | None = Query(None, pattern="^(4:3|16:9)$"),
        category: str | None = None,
        errors: bool = False,
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
    ) -> list[dict]:
        return db.list_media(conn, aspect=aspect, category=category, include_errors=errors, limit=limit, offset=offset)

    @app.post("/api/library/scan")
    async def trigger_scan() -> dict:
        return await run_scan()

    return app
