"""Walk the media folders and keep the library table in sync."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import db
from .duplicates import fingerprint
from .metadata import Folders, external_subtitles, find_sidecars, read_metadata
from .naming import parse_path
from .probe import ProbeError, probe

log = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg", ".mpeg", ".m2ts",
    ".ts", ".vob", ".webm", ".flv", ".ogv", ".divx", ".3gp",
}


@dataclass
class ScanResult:
    found: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    failed: int = 0
    nfo_unreadable: int = 0  # .nfo files without read permission

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def iter_videos(root: Path):
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        # Skip hidden folders such as .trash or .@__thumb (Synology/QNAP).
        dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "@")))
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            if Path(name).suffix.lower() in VIDEO_EXTENSIONS:
                yield Path(dirpath) / name


def _describe(path: Path, root: Path, sidecars) -> dict:
    """Everything known without opening the video: path, .nfo files, artwork."""
    rel = path.relative_to(root)
    record = {"path": str(path), "root": str(root), "relpath": rel.as_posix(), **parse_path(rel).__dict__}
    record["sidecar_sig"] = sidecars.signature()
    md = read_metadata(sidecars)
    # NFO values win over what the file name suggests.
    for key in ("title", "series", "season", "episode", "year"):
        value = getattr(md, key)
        if value is not None:
            record[key] = value
    record.update(plot=md.plot, genres=md.genres, poster=md.poster, rating=md.rating, nfo_tags=md.tags,
                  certifications=md.certifications, min_age=md.min_age)
    return record


def _build_record(path: Path, root: Path, size: int, mtime: float, ffprobe: str, sidecars) -> dict:
    record = _describe(path, root, sidecars)
    record.update(size=size, mtime=mtime, fingerprint=fingerprint(path, size) or "")
    try:
        record.update(probe(path, ffprobe=ffprobe).as_dict())
        record["subtitle_streams"] = (record.get("subtitle_streams") or []) + external_subtitles(path, sidecars.subtitles)
        record["error"] = None
    except ProbeError as exc:
        record["error"] = str(exc)[:500]
    return record


_scan_lock = threading.Lock()


def wait_idle(timeout: float) -> bool:
    """Wait until no scan is running (e.g. before closing the database)."""
    if _scan_lock.acquire(timeout=timeout):
        _scan_lock.release()
        return True
    return False


def scan(conn: sqlite3.Connection, roots: list[Path], *, ffprobe: str = "ffprobe", workers: int = 4,
         refresh_metadata: bool = False) -> ScanResult:
    """Probe new and changed files, drop vanished ones. Only one scan runs at a time.

    When only .nfo files, artwork or subtitles changed, just these are read
    again, not the video. ``refresh_metadata`` does that for every video.
    """
    with _scan_lock:
        return _scan(conn, roots, ffprobe=ffprobe, workers=workers, refresh_metadata=refresh_metadata)


def _guarded(func, item):
    """One odd file must not end the scan for all the others."""
    try:
        return func(item)
    except Exception as exc:
        log.warning("could not scan %s: %s", item[0], exc)
        return None


_BATCH = 200


def _refresh(conn: sqlite3.Connection, todo: list[tuple], workers: int, result: ScanResult) -> None:
    """Read .nfo files, artwork and subtitle files again without probing the videos."""
    log.info("reading the details of %d videos again (.nfo files, artwork, subtitles)", len(todo))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in range(0, len(todo), _BATCH):
            batch = todo[i:i + _BATCH]
            records = list(pool.map(lambda item: _guarded(lambda it: _describe(it[0], it[1], it[4]), item), batch))
            with db.transaction(conn):
                for (path, _, _, _, sidecars), record in zip(batch, records):
                    if record is None:
                        result.failed += 1
                        continue
                    embedded = [s for s in db.subtitle_streams(conn, str(path)) if not s.get("external")]
                    record["subtitle_streams"] = embedded + external_subtitles(path, sidecars.subtitles)
                    db.update_fields(conn, str(path), record)
                    result.updated += 1


def _scan(conn: sqlite3.Connection, roots: list[Path], *, ffprobe: str, workers: int, refresh_metadata: bool) -> ScanResult:
    result = ScanResult()
    known = db.known_files(conn)
    signatures = db.sidecar_signatures(conn)
    failed_before = db.failed_paths(conn)
    folders = Folders()
    unreadable: set[Path] = set()
    seen: set[str] = set()
    todo: list[tuple] = []
    refresh: list[tuple] = []
    reachable_roots: list[str] = []

    for root in roots:
        root = root.resolve()
        if not root.is_dir():
            log.warning("media folder %s does not exist, skipping", root)
            continue
        found_here = 0
        for path in iter_videos(root):
            try:
                st = path.stat()
            except OSError:
                continue
            key = str(path)
            seen.add(key)
            found_here += 1
            result.found += 1
            sidecars = find_sidecars(path, root, folders)
            unreadable.update(sidecars.unreadable())
            item = (path, root, st.st_size, st.st_mtime, sidecars)
            same_video = known.get(key) == (st.st_size, st.st_mtime)
            same_details = signatures.get(key) == sidecars.signature()
            if same_video and same_details and not refresh_metadata:
                result.unchanged += 1
            elif same_video and key not in failed_before:
                refresh.append(item)
            else:
                todo.append(item)
        # An empty root usually means a share that is not mounted right now.
        if found_here:
            reachable_roots.append(str(root))
        else:
            log.warning("no videos found in %s, keeping its library entries", root)

    result.nfo_unreadable = len(unreadable)
    if unreadable:
        log.warning("%d .nfo files cannot be read, check the permissions, e.g. %s", len(unreadable), min(unreadable))
    if refresh:
        _refresh(conn, refresh, workers, result)

    def work(item):
        path, root_, size, mtime, sidecars = item
        return _build_record(path, root_, size, mtime, ffprobe, sidecars)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for item, record in zip(todo, pool.map(lambda item: _guarded(work, item), todo)):
            if record is None:
                result.failed += 1
                continue
            try:
                with db.transaction(conn):
                    db.upsert(conn, record)
            except (sqlite3.Error, ValueError, OverflowError) as exc:  # e.g. a file name that is not valid text
                result.failed += 1
                log.warning("could not store %a: %s", str(item[0]), exc)
                continue
            if record["path"] in known:
                result.updated += 1
            else:
                result.added += 1
            if record["error"]:
                result.failed += 1
                log.warning("could not read %s: %s", record["path"], record["error"])

    # Libraries from before duplicate detection: fingerprint without re-probing.
    missing = [(p, size) for p, size in db.missing_fingerprints(conn) if p in seen]
    if missing:
        log.info("fingerprinting %d files for duplicate detection", len(missing))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            prints = list(pool.map(lambda ps: fingerprint(ps[0], ps[1]), missing))
        with db.transaction(conn):
            for (p, _), fp in zip(missing, prints):
                db.set_fingerprint(conn, p, fp)

    # Only forget files below roots that still hold videos, so a missing
    # or unmounted share does not wipe the library.
    gone = [
        p for p in known
        if p not in seen and any(p.startswith(r.rstrip(os.sep) + os.sep) for r in reachable_roots)
    ]
    if gone:
        with db.transaction(conn):
            db.delete_paths(conn, gone)
    result.removed = len(gone)
    log.info("scan finished: %s", result.as_dict())
    return result
