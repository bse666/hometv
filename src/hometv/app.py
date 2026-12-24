"""HTTP service: library API, channels, IPTV playlist, guide and streams."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import yaml
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

from . import __version__, certification, channels as channels_mod, db, duplicates, logbuffer, qr, security, transcode, vlc
from .channels import Channel, ConfigError
from .config import Settings
from .address import AddressBook, is_loopback
from .editor import render_editor
from .guide import guide_data, render_guide, render_requests, window_start
from .i18n import Translator
from .iptv import logo_svg, m3u, xmltv
from .metadata import IMAGE_EXTS
from .scanner import scan, wait_idle
from .search import LibraryIndex
from .requests import RequestConflict, RequestError, RequestSchedule, RequestStore
from .schedule import BlockSchedule, Schedule, coordinate, make_schedule
from .teletext import Teletext
from .stream import OutputProfile, StreamManager, detect_hwaccel, has_filter

log = logging.getLogger(__name__)

# The app icon (retro TV): favicon, web page header, README.
APP_ICON = (Path(__file__).parent / "static" / "icon.svg").read_bytes()


@dataclass
class Lineup:
    channels: list[Channel]
    schedules: dict[int, Schedule]
    source: str  # "file" or "auto"
    error: str | None = None


class Registry:
    """Builds channels from library + config, rebuilding when either changes."""

    def __init__(self, conn, settings: Settings, t: Translator, requests: RequestStore | None = None):
        self.conn = conn
        self.requests = requests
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

    def _schedules(self, chans: list[Channel]) -> dict:
        base = {c.number: make_schedule(c) for c in chans}
        coordinate(list(base.values()))  # no video on two channels at once
        return {n: RequestSchedule(s, self.requests) if s.channel.requests and self.requests else s
                for n, s in base.items()}

    def _config_text(self) -> str | None:
        try:
            return self.settings.channels_file.read_text(encoding="utf-8")
        except OSError:
            return None

    def lineup(self) -> Lineup:
        key = (self.library_version, self._config_mtime())
        if key != self._key:
            self._key = key
            media = db.list_media(self.conn)
            try:
                specs, source = channels_mod.load_specs(self.settings.channels_file, media, self.t)
                chans = channels_mod.build(specs, media, self.t("effects.off_air"))
                transcode.attach(chans, self._config_text() if source == "file" else None)
                self._lineup = Lineup(chans, self._schedules(chans), source)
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
    search_index = LibraryIndex()
    requests = RequestStore(conn)
    requests.prune()
    registry = Registry(conn, settings, t, requests)
    audio_langs = tuple(a.strip().lower() for a in settings.audio_languages.split(",") if a.strip()) or tuple(t.list("audio_languages"))
    profile = OutputProfile(
        height=settings.output_height, fps=settings.output_fps, preset=settings.x264_preset,
        crf=settings.x264_crf, maxrate_kbps=settings.max_bitrate_kbps,
        audio_kbps=settings.audio_bitrate_kbps, audio_languages=audio_langs, threads=settings.encoder_threads,
        subtitle_languages=channels_mod._languages(settings.subtitle_languages, "HOMETV_SUBTITLE_LANGUAGES"),
        osd_seconds=settings.osd_seconds, hwaccel="none", hw_device=settings.hw_device,
        transcode=settings.transcode if settings.transcode in transcode.MODES else "auto",
        copy_above_height=settings.auto_copy_above_height,
    )
    streams = StreamManager(profile, settings.ffmpeg)
    streams.teletext = Teletext(lambda: list(registry.lineup().schedules.values()), t)
    logs = logbuffer.install()
    addresses = AddressBook(settings.data_dir, settings.base_url)
    state = {"last_scan": None, "scanning": 0}
    media_roots = {Path(os.path.abspath(r)) for r in settings.media_dirs} | {r.resolve() for r in settings.media_dirs}

    try:
        (settings.data_dir / "channels.example.yaml").write_text(channels_mod.EXAMPLE_CONFIG, encoding="utf-8")
    except OSError as exc:
        log.warning("could not write example channel config: %s", exc)

    async def run_scan(refresh_metadata: bool = False) -> dict:
        # The scanner serialises runs itself; a manual scan during the
        # periodic one simply waits for it and then picks up any changes.
        state["scanning"] += 1
        # Files are stored one by one, so a scan that fails halfway has
        # changed the library as well.
        changed = True
        try:
            result = await asyncio.to_thread(
                scan, conn, settings.media_dirs, ffprobe=settings.ffprobe, workers=settings.scan_workers,
                refresh_metadata=refresh_metadata,
            )
            changed = bool(result.added or result.updated or result.removed)
            state["last_scan"] = result.as_dict()
            return state["last_scan"]
        finally:
            if changed:
                registry.library_version += 1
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
        hw = await asyncio.to_thread(detect_hwaccel, settings.ffmpeg, settings.hwaccel, settings.hw_device)
        streams.profile = replace(streams.profile, hwaccel=hw)
        task = asyncio.create_task(scan_loop())
        yield
        task.cancel()
        await streams.stop_all()
        # Cancelling does not stop a scan already running in its worker
        # thread; closing the connection under it crashes SQLite (segfault).
        if await asyncio.to_thread(wait_idle, 30):
            conn.close()
        else:
            log.warning("library scan still running at shutdown; leaving the database open")

    app = FastAPI(title="HomeTV", version=__version__, lifespan=lifespan)
    app.add_middleware(
        security.GuardMiddleware,
        allowed_hosts=lambda: security.allowed_from(settings.allowed_hosts, addresses.env_url, addresses.saved),
    )

    def base_url(request: Request) -> str:
        return addresses.resolve(request.headers, str(request.base_url))[0]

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
            "genres": list(it.genres), "certifications": list(it.certifications), "poster": it.poster and (it.poster if it.poster.startswith("http") else f"/poster/{it.media_id}"),
            "position": round(slot.offset(now), 1), "duration": it.duration,
        }

    # --- health & library -------------------------------------------------

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    def full_stats() -> dict:
        found = duplicates.groups(db.list_media(conn))
        return {**db.stats(conn), "duplicates": sum(len(g) - 1 for g in found)}

    @app.get("/api/library/stats")
    def library_stats() -> dict:
        return {**full_stats(), "scanning": state["scanning"] > 0, "last_scan": state["last_scan"]}

    @app.get("/api/library/duplicates")
    def library_duplicates() -> list[dict]:
        """Copies of the same video; the first path of each group is the one channels play."""
        return [
            {"title": g[0]["title"], "series": g[0].get("series"), "season": g[0].get("season"),
             "episode": g[0].get("episode"), "year": g[0].get("year"),
             "copies": [{"id": m["id"], "relpath": m["relpath"], "height": m.get("height"),
                         "duration": m.get("duration"), "size": m.get("size")} for m in g]}
            for g in duplicates.groups(db.list_media(conn))
        ]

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
    async def trigger_scan(
        metadata: bool = Query(False, description="read all .nfo files again, even unchanged ones"),
    ) -> dict:
        return await run_scan(refresh_metadata=metadata)

    @app.get("/api/library/values")
    def library_values() -> dict:
        """Genres, age ratings, codecs, ... in the library, for picking rule values."""
        values = channels_mod.rule_values(db.list_media(conn))
        for v in values["certification"]:
            v["hint"] = certification.describe(v["value"], t)
        return values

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
                "now": slot_json(sched.program_at(now), now),
                "viewers": len(cs.viewers) if cs else 0,
                "resume": ch.resume,
                "blocks": [{"name": b.name, "time": b.label, "videos": len(b.items), "order": b.order} for b in ch.blocks],
                "block_now": sched.current_block(now) if hasattr(sched, "current_block") else 0,
                "requests": ch.requests,
            })
        return {"source": lineup.source, "error": lineup.error, "channels": out}

    @app.get("/api/channels/{number}/schedule")
    def channel_schedule(number: int, hours: float = Query(6, gt=0, le=168)) -> list[dict]:
        _, sched = channel_or_404(number)
        now = time.time()
        return [slot_json(s, now) for s in sched.programs(now, now + hours * 3600)]

    # --- IPTV ---------------------------------------------------------------

    def m3u_response(chans: list[Channel], request: Request, filename: str | None) -> Response:
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else None
        return Response(m3u(chans, base_url(request)), media_type=vlc.PLAYLIST_TYPE, headers=headers)

    @app.get("/playlist.m3u")
    @app.get("/iptv.m3u")
    def playlist(request: Request, download: bool = False) -> Response:
        """The channel list; ``download`` makes a browser save it instead of showing it."""
        return m3u_response(registry.lineup().channels, request, "hometv.m3u" if download else None)

    @app.get("/stream/{number:int}.m3u")
    def channel_playlist(number: int, request: Request) -> Response:
        """A channel list with just this channel, for opening it in a player."""
        ch, _ = channel_or_404(number)
        return m3u_response([ch], request, f"hometv-{number}.m3u")

    @app.get("/epg.xml")
    def epg(request: Request) -> Response:
        lineup = registry.lineup()
        now = time.time()
        body = xmltv(list(lineup.schedules.values()), now - 3 * 3600, now + settings.epg_hours * 3600, t, base_url(request))
        return Response(body, media_type="application/xml")

    @app.get("/icon.svg")
    def icon() -> Response:
        return Response(APP_ICON, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})

    @app.get("/vlc.svg")
    def vlc_icon() -> Response:
        return Response(vlc.ICON, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> RedirectResponse:
        return RedirectResponse("/icon.svg", status_code=301)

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
        # Only image files inside a media folder, whatever the database says.
        # (Symlinks inside a media folder may point elsewhere, as the scanner
        # follows them too; ".." is normalised away first.)
        local = Path(os.path.normpath(os.path.abspath(path)))
        if local.suffix.lower() not in IMAGE_EXTS or not any(local.is_relative_to(r) for r in media_roots) \
                or not local.is_file():
            raise HTTPException(404, "no local poster")
        return FileResponse(local, headers={"Cache-Control": "max-age=86400"})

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

    # --- status, logs, channel editor --------------------------------------

    def status() -> dict:
        return {
            "version": __version__,
            "encoder": "libx264 (CPU)" if streams.profile.hwaccel == "none"
            else f"h264_{streams.profile.hwaccel.split('-')[0]} (GPU{', low power' if streams.profile.hwaccel.endswith('-lp') else ''})",
            "hdr_tonemapping": has_filter(settings.ffmpeg, "zscale") and has_filter(settings.ffmpeg, "tonemap"),
            "language": t.lang,
            "transcode_default": streams.profile.transcode,
            "copy_above_height": streams.profile.copy_above_height,
            "active_channels": [
                {"number": n, "viewers": len(cs.viewers), "playing": cs.current.item.relpath if cs.current else None,
                 "mode": cs.current_decision.label if cs.current_decision else None,
                 "mode_reason": cs.current_decision.reason if cs.current_decision else None,
                 "last_error": cs.last_error}
                for n, cs in sorted(streams.streams.items()) if cs.running
            ],
        }

    @app.get("/api/status")
    def api_status() -> dict:
        return status()

    @app.get("/api/logs")
    def api_logs(level: str = "INFO", limit: int = Query(200, ge=1, le=1000)) -> list[dict]:
        return logs.tail(limit, level)

    def preview(text: str) -> dict:
        try:
            specs = channels_mod.parse_config(text, lambda n: t("channel.default_name", number=n))
        except ConfigError as exc:
            return {"ok": False, "error": str(exc), "channels": []}
        media = db.list_media(conn)
        chans = channels_mod.build(specs, media, t("effects.off_air"))
        try:
            tc = transcode.attach(chans, text)
        except ConfigError as exc:
            return {"ok": False, "error": str(exc), "channels": []}
        built = {c.number for c in chans}
        out = [{
            "number": c.number, "name": c.name, "format": c.format, "type": c.type,
            "videos": 0 if c.type == "teletext" else len(c.items),
            "hours": round(sum(i.duration for i in c.items) / 3600, 1),
            "sample": [i.display_title for i in c.items[:8]],
            "blocks": [{"name": b.name, "time": b.label, "videos": len(b.items)} for b in c.blocks],
            "transcode": transcode.summary(c, default_mode=streams.profile.transcode,
                                           copy_above_height=streams.profile.copy_above_height),
        } for c in chans]
        empty = [{"number": sp.number, "name": sp.name, "videos": 0, "hours": 0, "sample": []}
                 for sp in specs if sp.number not in built]
        return {"ok": True, "error": None, "channels": sorted(out + empty, key=lambda c: c["number"]),
                "profiles": sorted(tc.profiles)}

    @app.get("/api/channels/config")
    def get_config() -> dict:
        f = settings.channels_file
        exists = f.is_file()
        return {"exists": exists, "path": str(f),
                "text": f.read_text(encoding="utf-8") if exists else channels_mod.EXAMPLE_CONFIG}

    @app.post("/api/channels/parse")
    def parse_yaml(text: str = Body(..., media_type="text/plain")) -> dict:
        """YAML -> JSON for the form editor."""
        try:
            data = yaml.safe_load(text) or {}
            if not isinstance(data, dict):
                raise ValueError("top level must be a mapping with 'channels'")
            security.check_size(data)
        except (yaml.YAMLError, ValueError) as exc:
            return {"ok": False, "error": str(exc), "data": None}
        return {"ok": True, "error": None, "data": data}

    @app.post("/api/channels/dump")
    def dump_yaml(data: dict = Body(...)) -> dict:
        """JSON from the form editor -> YAML text."""
        return {"text": yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=100)}

    @app.post("/api/channels/preview")
    def post_preview(text: str = Body(..., media_type="text/plain")) -> dict:
        return preview(text)

    @app.put("/api/channels/config")
    def put_config(text: str = Body(..., media_type="text/plain")) -> dict:
        result = preview(text)
        if not result["ok"]:
            raise HTTPException(422, result["error"])
        f = settings.channels_file
        tmp = f.with_suffix(".yaml.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(f)  # atomic, so a half-written file is never read
        log.info("channel configuration saved (%d channels)", len(result["channels"]))
        return result

    # --- web pages ----------------------------------------------------------

    @app.get("/api/address")
    def get_address(request: Request) -> dict:
        url, source = addresses.resolve(request.headers, str(request.base_url))
        return {"base_url": url, "source": source, "loopback": is_loopback(url), "saved": addresses.saved}

    @app.put("/api/address")
    def put_address(request: Request, body: dict = Body(...)) -> dict:
        try:
            addresses.save(str(body.get("base_url") or ""))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return get_address(request)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, log_level: str = Query("INFO", alias="log")) -> str:
        url, source = addresses.resolve(request.headers, str(request.base_url))
        return render_index(registry.lineup(), {**full_stats(), "last_scan": state["last_scan"]}, url, settings, t,
                            status(), logs.tail(60, log_level), log_level.upper(), address_source=source)

    @app.get("/guide", response_class=HTMLResponse)
    def guide_page(request: Request, offset: float = Query(0, ge=-48, le=168), hours: float = Query(6, ge=1, le=24)) -> str:
        return render_guide(list(registry.lineup().schedules.values()), t, STYLE, time.time(), offset, hours,
                            base_url=base_url(request))

    @app.get("/api/guide")
    def guide_json(offset: float = Query(0, ge=-48, le=168), hours: float = Query(6, ge=1, le=24)) -> dict:
        from .schedule import local_zone
        now, tz = time.time(), local_zone()
        start = window_start(now, offset, tz)
        return {"start": start, "end": start + hours * 3600, "now": now,
                "channels": guide_data(sorted(registry.lineup().schedules.values(), key=lambda s: s.channel.number),
                                       start, start + hours * 3600, now, tz)}

    # --- requests -------------------------------------------------------------

    @app.get("/api/library/search")
    def library_search(q: str = Query(..., min_length=1, max_length=100)) -> list[dict]:
        search_index.refresh(conn)
        return [{"id": m["id"], "title": channels_mod.Item.from_row(m).display_title, "relpath": m["relpath"],
                 "minutes": round((m.get("duration") or 0) / 60), "year": m.get("year")}
                for m in search_index.search(q)]

    @app.get("/api/requests")
    def list_requests() -> dict:
        lineup = registry.lineup()
        return {"channels": [{"number": c.number, "name": c.name} for c in lineup.channels if c.requests],
                "requests": [q.as_dict() for q in requests.all()]}

    @app.post("/api/requests")
    def add_request(body: dict = Body(...)) -> dict:
        try:
            number, media_id = int(body["channel"]), int(body["media_id"])
            start = float(body.get("start") or time.time())
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, "channel, media_id and start are needed") from exc
        ch, _ = channel_or_404(number)
        if not ch.requests:
            raise HTTPException(422, f"channel {number} does not take requests")
        try:
            req = requests.add(number, media_id, start)
        except RequestConflict:  # offer the next free start alongside the error
            if (hint := requests.suggest(number, media_id, max(start, time.time()))) is not None:
                title, suggested = hint
                return JSONResponse({"detail": f"overlaps with {title}", "suggested_start": suggested}, status_code=409)
            raise HTTPException(409, "the time is taken") from None
        except RequestError as exc:
            raise HTTPException(409, str(exc)) from exc
        log.info("request: %s on channel %s at %s", req.item.relpath, number, time.strftime("%H:%M", time.localtime(req.start)))
        if (cs := streams.streams.get(number)) is not None:
            cs.reschedule()
        return req.as_dict()

    @app.delete("/api/requests/{request_id:int}")
    def delete_request(request_id: int) -> dict:
        found = [q for q in requests.all() if q.id == request_id]
        if not requests.delete(request_id):
            raise HTTPException(404, "no such request")
        if found and (cs := streams.streams.get(found[0].channel)) is not None:
            cs.reschedule()
        return {"deleted": request_id}

    @app.get("/requests", response_class=HTMLResponse)
    def requests_page(request: Request) -> str:
        return render_requests(t, STYLE, base_url(request))

    @app.get("/channels/edit", response_class=HTMLResponse)
    def editor() -> str:
        return render_editor(t, STYLE)

    return app


STYLE = """<link rel="icon" type="image/svg+xml" href="/icon.svg"><link rel="apple-touch-icon" href="/icon.svg">
<style>
:root{color-scheme:light dark;--fg:#1d1d1f;--muted:#6e6e73;--bg:#fafafa;--card:#fff;--line:#e5e5ea;--accent:#c2410c}
@media (prefers-color-scheme:dark){:root{--fg:#f5f5f7;--muted:#a1a1a6;--bg:#111;--card:#1c1c1e;--line:#2c2c2e;--accent:#fb923c}}
body{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:var(--bg);color:var(--fg)}
main{max-width:1000px;margin:0 auto;padding:32px 20px}h1{margin:0;font-size:28px}.appicon{width:1.2em;height:1.2em;vertical-align:-.22em}h2{font-size:18px;margin:32px 0 12px}
.muted{color:var(--muted);font-size:13px}table{width:100%;border-collapse:collapse;background:var(--card);border-radius:12px;overflow:hidden}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12px;color:var(--muted);font-weight:600}
td.num img{width:48px;height:36px;display:block}a{color:var(--accent)}code{font-size:13px;background:var(--line);padding:1px 5px;border-radius:4px}
.bar{height:4px;background:var(--line);border-radius:2px;margin:6px 0 2px;max-width:260px}.bar span{display:block;height:100%;background:var(--accent);border-radius:2px}
summary{cursor:pointer}#qr svg{max-width:100%;height:auto;border-radius:8px}.links a{margin-right:16px}.error{color:#dc2626;font-weight:600}button{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer}
pre{white-space:pre-wrap;font:12px/1.5 ui-monospace,Menlo,Consolas,monospace;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;max-height:420px;overflow:auto}
.lvl-WARNING{color:#d97706}.lvl-ERROR,.lvl-CRITICAL{color:#dc2626}.ok{color:#16a34a;font-weight:600}
textarea{width:100%;min-height:420px;box-sizing:border-box;font:13px/1.5 ui-monospace,Menlo,Consolas,monospace;background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:12px;padding:12px}
.row{display:flex;gap:8px;align-items:center;margin:12px 0}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;margin:8px 0}
</style>"""


def render_index(lineup: Lineup, stats: dict, base: str, settings: Settings, t: Translator,
                 status: dict | None = None, log_lines: list[dict] | None = None, log_level: str = "INFO",
                 address_source: str = "request") -> str:
    e = html.escape
    now = time.time()
    rows = []
    for ch in lineup.channels:
        sched = lineup.schedules[ch.number]
        cur = sched.program_at(now)
        nxt = sched.program_at(cur.end + 0.001)
        pct = 100 * (now - cur.start) / max(cur.end - cur.start, 1)
        left = round((cur.end - now) / 60)
        block_note = ""
        if hasattr(sched, "current_block"):
            n = sched.current_block(now)
            if n:
                b = ch.blocks[n - 1]
                block_note = f"<div class=muted>▸ {e(b.name or t('ui.block'))} {e(b.label)}</div>"
        rows.append(
            f"<tr><td class=num><img src='/logo/{ch.number}.svg' alt=''></td><td><b>{e(ch.name)}</b>"
            f"<div class=muted>{len(ch.items)} {e(t('ui.videos'))} · {e(ch.format)}</div>{block_note}</td>"
            f"<td><a {vlc.attributes(ch.number, base)} title='{e(t('ui.vlc.channel', name=ch.name))}'>▶ {e(cur.item.display_title)}</a><div class=bar><span style='width:{pct:.0f}%'></span></div>"
            f"<div class=muted>{e(t('ui.remaining', minutes=left))}</div></td>"
            f"<td class=muted>{e(nxt.item.display_title)}</td>"
            f"<td>{vlc.channel_link(ch.number, ch.name, base, t)} "
            f"<a href='/stream/{ch.number}.ts'>{e(t('ui.watch'))}</a></td></tr>"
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
    summary = e(t("ui.library_summary", files=stats["files"], hours=stats["hours"], errors=stats["errors"]))
    if stats.get("duplicates"):
        summary += f' · <a href="/api/library/duplicates">{e(t("ui.duplicates", count=stats["duplicates"]))}</a>'
    details = e(t("ui.library_details", genres=stats["with_genre"], ratings=stats["with_certification"]))
    unreadable = (stats.get("last_scan") or {}).get("nfo_unreadable")
    nfo_warning = f"<p class=error>{e(t('ui.nfo_unreadable', count=unreadable))}</p>" if unreadable else ""
    status = status or {}
    active = status.get("active_channels") or []
    active_html = "".join(
        f"<li>{c['number']}: {e(c['playing'] or '')} · {e(t('ui.viewers', count=c['viewers']))}"
        + (f" · <span class=muted>{e(t('ui.mode_' + c['mode'].split(':')[0]))}"
           f"{e(' (' + c['mode'].split(':', 1)[1] + ')') if ':' in c['mode'] else ''}</span>" if c.get("mode") else "")
        + (f" <span class=error>{e(c['last_error'])}</span>" if c.get("last_error") else "") + "</li>"
        for c in active
    ) or f"<li class=muted>{e(t('ui.no_active'))}</li>"
    status_html = (
        f"<h2>{e(t('ui.status'))}</h2><p>{e(t('ui.encoder'))}: <b>{e(status.get('encoder', ''))}</b> · "
        f"{e(t('ui.hdr'))}: {'✓' if status.get('hdr_tonemapping') else '✗'} · "
        f"{e(t('ui.transcode_default'))}: <b>{e(t('ui.mode_' + status.get('transcode_default', 'auto')))}</b></p>"
        f"<ul>{active_html}</ul>"
        if status else ""
    )
    warn = is_loopback(base) and address_source != "env"
    address_html = (
        (f"<p class=error>{e(t('ui.address.loopback'))}</p>" if warn else "")
        + f"<form class=row onsubmit=\"fetch('/api/address',{{method:'PUT',headers:{{'Content-Type':'application/json'}},"
        f"body:JSON.stringify({{base_url:this.u.value}})}}).then(r=>r.ok?location.reload():r.json().then(d=>alert(d.detail)));return false\">"
        f"<label for=u>{e(t('ui.address.label'))}</label>"
        f"<input id=u name=u size=34 value='{e(base)}' {'disabled' if address_source == 'env' else ''}>"
        + (f"<button>{e(t('ui.address.save'))}</button>" if address_source != "env" else "")
        + f"<span class=muted>{e(t('ui.address.source_' + address_source))}</span></form>"
    )
    log_html = "\n".join(
        f"<span class='lvl-{e(r['level'])}'>{e(logbuffer.format_time(r['time']))} {e(r['level']):<7} {e(r['message'])}</span>"
        for r in reversed(log_lines or [])
    ) or e(t("ui.logs_empty"))
    return f"""<!doctype html>
<html lang="{e(t.lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="30"><title>{e(t('ui.title'))}</title>
{STYLE}{vlc.SCRIPT}</head><body><main>
<h1><img class=appicon src="/icon.svg" alt=""> {e(t('ui.title'))}</h1><div class=muted>{e(t('ui.subtitle'))}</div>
<h2>{e(t('ui.setup'))}</h2>
{address_html}
<p class=links><a href="/playlist.m3u">{e(t('ui.playlist'))}</a> <code>{e(base)}/playlist.m3u</code> {vlc.playlist_link(base, t)}</p>
<p class=links><a href="/epg.xml">{e(t('ui.guide'))}</a> <code>{e(base)}/epg.xml</code></p>
<p class=links><a href="/guide">📅 {e(t('ui.guide_page.title'))}</a> <a href="/requests">⭐ {e(t('ui.requests.title'))}</a></p>
{qr.panel(base, '/', t)}
<h2>{e(t('ui.channels'))}</h2>{error}{table}<p class=muted>{source}</p>
<p><a href="/channels/edit">{e(t('ui.edit_channels'))}</a></p>
<h2>{e(t('ui.library'))}</h2><p>{summary}<br><span class=muted>{details}</span></p>{nfo_warning}
<div class=row><form method=post action="/api/library/scan" onsubmit="fetch(this.action,{{method:'POST'}}).then(()=>location.reload());return false">
<button>{e(t('ui.scan'))}</button></form>
<form method=post action="/api/library/scan?metadata=true" onsubmit="fetch(this.action,{{method:'POST'}}).then(()=>location.reload());return false">
<button title="{e(t('ui.scan_metadata_help'))}">{e(t('ui.scan_metadata'))}</button></form></div>
{status_html}
<h2>{e(t('ui.logs'))}</h2>
<p class=links><a href="/?log=INFO">{e(t('ui.logs_all'))}</a> <a href="/?log=WARNING">{e(t('ui.logs_problems'))}</a></p>
<pre>{log_html}</pre>
<p class=muted>HomeTV {__version__}</p>
</main></body></html>"""
