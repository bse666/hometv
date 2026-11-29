"""HTTP service: library API, channels, IPTV playlist, guide and streams."""

from __future__ import annotations

import asyncio
import html
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse

from . import __version__, channels as channels_mod, db
from .channels import Channel, ConfigError
from .config import Settings
from .i18n import Translator
from .iptv import logo_svg, m3u, xmltv
from .scanner import scan
from .schedule import Schedule
from .stream import OutputProfile, StreamManager

log = logging.getLogger(__name__)


@dataclass
class Lineup:
    channels: list[Channel]
    schedules: dict[int, Schedule]
    source: str  # "file" or "auto"
    error: str | None = None


class Registry:
    """Builds channels from library + config, rebuilding when either changes."""

    def __init__(self, conn, settings: Settings, t: Translator):
        self.conn = conn
        self.settings = settings
        self.t = t
        self.library_version = 0
        self._key = None
        self._lineup = Lineup([], {}, "auto")

    def _config_mtime(self) -> float | None:
        try:
            return self.settings.channels_file.stat().st_mtime
        except OSError:
            return None

    def lineup(self) -> Lineup:
        key = (self.library_version, self._config_mtime())
        if key != self._key:
            self._key = key
            media = db.list_media(self.conn)
            try:
                specs, source = channels_mod.load_specs(self.settings.channels_file, media, self.t)
                chans = channels_mod.build(specs, media)
                self._lineup = Lineup(chans, {c.number: Schedule(c) for c in chans}, source)
                log.info("lineup: %d channels (%s)", len(chans), source)
            except ConfigError as exc:
                # Keep the previous channels running, report the problem.
                log.error("channel config: %s", exc)
                self._lineup = Lineup(self._lineup.channels, self._lineup.schedules, "file", str(exc))
        return self._lineup


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    t = Translator(settings.language)
    conn = db.connect(settings.db_path)
    registry = Registry(conn, settings, t)
    audio_langs = tuple(a.strip().lower() for a in settings.audio_languages.split(",") if a.strip()) or tuple(t.list("audio_languages"))
    profile = OutputProfile(
        height=settings.output_height, fps=settings.output_fps, preset=settings.x264_preset,
        crf=settings.x264_crf, maxrate_kbps=settings.max_bitrate_kbps,
        audio_kbps=settings.audio_bitrate_kbps, audio_languages=audio_langs, threads=settings.encoder_threads,
    )
    streams = StreamManager(profile, settings.ffmpeg)
    state = {"last_scan": None, "scanning": 0}

    try:
        (settings.data_dir / "channels.example.yaml").write_text(channels_mod.EXAMPLE_CONFIG, encoding="utf-8")
    except OSError as exc:
        log.warning("could not write example channel config: %s", exc)

    async def run_scan() -> dict:
        # The scanner serialises runs itself; a manual scan during the
        # periodic one simply waits for it and then picks up any changes.
        state["scanning"] += 1
        try:
            result = await asyncio.to_thread(
                scan, conn, settings.media_dirs, ffprobe=settings.ffprobe, workers=settings.scan_workers
            )
            if result.added or result.updated or result.removed:
                registry.library_version += 1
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
        await streams.stop_all()
        conn.close()

    app = FastAPI(title="HomeTV", version=__version__, lifespan=lifespan)

    def base_url(request: Request) -> str:
        return settings.base_url or str(request.base_url).rstrip("/")

    def channel_or_404(number: int) -> tuple[Channel, Schedule]:
        lineup = registry.lineup()
        sched = lineup.schedules.get(number)
        if sched is None:
            raise HTTPException(404, f"no channel {number}")
        return sched.channel, sched

    def slot_json(slot, now: float) -> dict:
        it = slot.item
        return {
            "title": it.display_title, "series": it.series, "season": it.season, "episode": it.episode,
            "relpath": it.relpath, "start": slot.start, "end": slot.end, "plot": it.plot,
            "genres": list(it.genres), "poster": it.poster and (it.poster if it.poster.startswith("http") else f"/poster/{it.media_id}"),
            "position": round(slot.offset(now), 1), "duration": it.duration,
        }

    # --- health & library -------------------------------------------------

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

    # --- channels -----------------------------------------------------------

    @app.get("/api/channels")
    def list_channels() -> dict:
        lineup = registry.lineup()
        now = time.time()
        out = []
        for ch in lineup.channels:
            sched = lineup.schedules[ch.number]
            cs = streams.streams.get(ch.number)
            out.append({
                "number": ch.number, "name": ch.name, "format": ch.format, "order": ch.order,
                "group": ch.group, "videos": len(ch.items), "loop_hours": round(sched.cycle_length / 3600, 1),
                "now": slot_json(sched.at(now), now),
                "viewers": len(cs.viewers) if cs else 0,
            })
        return {"source": lineup.source, "error": lineup.error, "channels": out}

    @app.get("/api/channels/{number}/schedule")
    def channel_schedule(number: int, hours: float = Query(6, gt=0, le=168)) -> list[dict]:
        _, sched = channel_or_404(number)
        now = time.time()
        return [slot_json(s, now) for s in sched.between(now, now + hours * 3600)]

    # --- IPTV ---------------------------------------------------------------

    @app.get("/playlist.m3u")
    @app.get("/iptv.m3u")
    def playlist(request: Request) -> Response:
        return Response(m3u(registry.lineup().channels, base_url(request)), media_type="audio/x-mpegurl")

    @app.get("/epg.xml")
    def epg(request: Request) -> Response:
        lineup = registry.lineup()
        now = time.time()
        body = xmltv(list(lineup.schedules.values()), now - 3 * 3600, now + settings.epg_hours * 3600, t, base_url(request))
        return Response(body, media_type="application/xml")

    @app.get("/logo/{number:int}.svg")
    def logo(number: int) -> Response:
        ch, _ = channel_or_404(number)
        return Response(logo_svg(ch.number, ch.name), media_type="image/svg+xml",
                        headers={"Cache-Control": "max-age=3600"})

    @app.get("/poster/{media_id:int}")
    def poster(media_id: int) -> Response:
        m = db.get_media(conn, media_id)
        path = m and m.get("poster")
        if not path or path.startswith(("http://", "https://")):
            raise HTTPException(404, "no local poster")
        return FileResponse(path, headers={"Cache-Control": "max-age=86400"})

    @app.get("/stream/{number:int}.ts")
    @app.get("/stream/{number:int}")
    async def stream(number: int) -> StreamingResponse:
        ch, sched = channel_or_404(number)
        cs = streams.get(ch, sched)
        queue = cs.subscribe()

        async def body():
            try:
                while True:
                    chunk = await queue.get()
                    if chunk is None:
                        return
                    yield chunk
            finally:
                cs.unsubscribe(queue)

        return StreamingResponse(body(), media_type="video/mp2t", headers={"Cache-Control": "no-store"})

    # --- web page -----------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> str:
        return render_index(registry.lineup(), db.stats(conn), base_url(request), settings, t)

    return app


def render_index(lineup: Lineup, stats: dict, base: str, settings: Settings, t: Translator) -> str:
    e = html.escape
    now = time.time()
    rows = []
    for ch in lineup.channels:
        sched = lineup.schedules[ch.number]
        cur = sched.at(now)
        nxt = sched.at(cur.end + 0.001)
        pct = 100 * cur.offset(now) / max(cur.item.duration, 1)
        left = round((cur.end - now) / 60)
        rows.append(
            f"<tr><td class=num><img src='/logo/{ch.number}.svg' alt=''></td><td><b>{e(ch.name)}</b>"
            f"<div class=muted>{len(ch.items)} {e(t('ui.videos'))} · {e(ch.format)}</div></td>"
            f"<td>{e(cur.item.display_title)}<div class=bar><span style='width:{pct:.0f}%'></span></div>"
            f"<div class=muted>{e(t('ui.remaining', minutes=left))}</div></td>"
            f"<td class=muted>{e(nxt.item.display_title)}</td>"
            f"<td><a href='/stream/{ch.number}.ts'>{e(t('ui.watch'))}</a></td></tr>"
        )
    table = (
        f"<table><thead><tr><th>{e(t('ui.number'))}</th><th>{e(t('ui.name'))}</th><th>{e(t('ui.now'))}</th>"
        f"<th>{e(t('ui.next'))}</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        if rows else f"<p>{e(t('ui.no_channels'))}</p>"
    )
    cfg = settings.channels_file
    source = (
        t("ui.config_source_file", path=f"<code>{e(str(cfg))}</code>") if lineup.source == "file"
        else t("ui.config_source_auto", example=f"<code>{e(str(cfg.with_name('channels.example.yaml')))}</code>",
               path=f"<code>{e(str(cfg))}</code>")
    )
    error = f"<p class=error>{e(t('ui.config_error', error=lineup.error))}</p>" if lineup.error else ""
    summary = t("ui.library_summary", files=stats["files"], hours=stats["hours"], errors=stats["errors"])
    return f"""<!doctype html>
<html lang="{e(t.lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="30"><title>{e(t('ui.title'))}</title>
<style>
:root{{color-scheme:light dark;--fg:#1d1d1f;--muted:#6e6e73;--bg:#fafafa;--card:#fff;--line:#e5e5ea;--accent:#c2410c}}
@media (prefers-color-scheme:dark){{:root{{--fg:#f5f5f7;--muted:#a1a1a6;--bg:#111;--card:#1c1c1e;--line:#2c2c2e;--accent:#fb923c}}}}
body{{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:var(--bg);color:var(--fg)}}
main{{max-width:1000px;margin:0 auto;padding:32px 20px}}h1{{margin:0;font-size:28px}}h2{{font-size:18px;margin:32px 0 12px}}
.muted{{color:var(--muted);font-size:13px}}table{{width:100%;border-collapse:collapse;background:var(--card);border-radius:12px;overflow:hidden}}
th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}}th{{font-size:12px;color:var(--muted);font-weight:600}}
td.num img{{width:48px;height:36px;display:block}}a{{color:var(--accent)}}code{{font-size:13px;background:var(--line);padding:1px 5px;border-radius:4px}}
.bar{{height:4px;background:var(--line);border-radius:2px;margin:6px 0 2px;max-width:260px}}.bar span{{display:block;height:100%;background:var(--accent);border-radius:2px}}
.links a{{margin-right:16px}}.error{{color:#dc2626;font-weight:600}}button{{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer}}
</style></head><body><main>
<h1>📺 {e(t('ui.title'))}</h1><div class=muted>{e(t('ui.subtitle'))}</div>
<h2>{e(t('ui.setup'))}</h2>
<p class=links><a href="/playlist.m3u">{e(t('ui.playlist'))}</a> <code>{e(base)}/playlist.m3u</code></p>
<p class=links><a href="/epg.xml">{e(t('ui.guide'))}</a> <code>{e(base)}/epg.xml</code></p>
<h2>{e(t('ui.channels'))}</h2>{error}{table}<p class=muted>{source}</p>
<h2>{e(t('ui.library'))}</h2><p>{e(summary)}</p>
<form method=post action="/api/library/scan" onsubmit="fetch(this.action,{{method:'POST'}}).then(()=>location.reload());return false">
<button>{e(t('ui.scan'))}</button></form>
<p class=muted>HomeTV {__version__}</p>
</main></body></html>"""
