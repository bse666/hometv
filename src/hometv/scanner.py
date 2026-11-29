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


def _build_record(path: Path, root: Path, size: int, mtime: float, ffprobe: str) -> dict:
    rel = path.relative_to(root)
    record = {
        "path": str(path),
        "root": str(root),
        "relpath": rel.as_posix(),
        "size": size,
        "mtime": mtime,
        **parse_path(rel).__dict__,
    }
    try:
        record.update(probe(path, ffprobe=ffprobe).as_dict())
        record["error"] = None
    except ProbeError as exc:
        record["error"] = str(exc)[:500]
    return record


_scan_lock = threading.Lock()


def scan(conn: sqlite3.Connection, roots: list[Path], *, ffprobe: str = "ffprobe", workers: int = 4) -> ScanResult:
    """Probe new and changed files, drop vanished ones. Only one scan runs at a time."""
    with _scan_lock:
        return _scan(conn, roots, ffprobe=ffprobe, workers=workers)


def _scan(conn: sqlite3.Connection, roots: list[Path], *, ffprobe: str, workers: int) -> ScanResult:
    result = ScanResult()
    known = db.known_files(conn)
    seen: set[str] = set()
    todo: list[tuple[Path, Path, int, float]] = []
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
            if known.get(key) == (st.st_size, st.st_mtime):
                result.unchanged += 1
                continue
            todo.append((path, root, st.st_size, st.st_mtime))
        # An empty root usually means a share that is not mounted right now.
        if found_here:
            reachable_roots.append(str(root))
        else:
            log.warning("no videos found in %s, keeping its library entries", root)

    def work(item):
        return _build_record(*item, ffprobe=ffprobe)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for record in pool.map(work, todo):
            with db.transaction(conn):
                db.upsert(conn, record)
            if record["path"] in known:
                result.updated += 1
            else:
                result.added += 1
            if record["error"]:
                result.failed += 1
                log.warning("could not read %s: %s", record["path"], record["error"])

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
