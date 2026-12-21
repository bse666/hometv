"""SQLite storage for the media library."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id              INTEGER PRIMARY KEY,
    path            TEXT NOT NULL UNIQUE,
    root            TEXT NOT NULL,
    relpath         TEXT NOT NULL,
    size            INTEGER NOT NULL,
    mtime           REAL NOT NULL,
    title           TEXT NOT NULL,
    category        TEXT,
    tags            TEXT NOT NULL DEFAULT '[]',
    series          TEXT,
    season          INTEGER,
    episode         INTEGER,
    year            INTEGER,
    duration        REAL,
    width           INTEGER,
    height          INTEGER,
    display_aspect  REAL,
    aspect          TEXT,
    video_codec     TEXT,
    fps             REAL,
    color_primaries TEXT,
    color_transfer  TEXT,
    color_space     TEXT,
    color_range     TEXT,
    color_standard  TEXT,
    hdr             INTEGER NOT NULL DEFAULT 0,
    interlaced      INTEGER NOT NULL DEFAULT 0,
    audio_streams   TEXT,
    subtitle_streams TEXT,
    plot            TEXT,
    genres          TEXT,
    nfo_tags        TEXT,
    poster          TEXT,
    rating          REAL,
    certifications  TEXT,
    min_age         INTEGER,
    sidecar_sig     TEXT,
    bitrate_kbps    INTEGER,
    fingerprint     TEXT,
    error           TEXT,
    scanned_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS media_aspect ON media(aspect);
CREATE INDEX IF NOT EXISTS media_category ON media(category);
CREATE INDEX IF NOT EXISTS media_series ON media(series, season, episode);
CREATE TABLE IF NOT EXISTS requests (
    id       INTEGER PRIMARY KEY,
    channel  INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    start    REAL NOT NULL,
    created  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS requests_start ON requests(channel, start);
"""

COLUMNS = [
    "path", "root", "relpath", "size", "mtime", "title", "category", "tags",
    "series", "season", "episode", "year", "duration", "width", "height",
    "display_aspect", "aspect", "video_codec", "fps", "color_primaries",
    "color_transfer", "color_space", "color_range", "color_standard", "hdr",
    "interlaced", "audio_streams", "subtitle_streams", "plot", "genres", "nfo_tags", "poster", "rating", "certifications", "min_age",
    "sidecar_sig", "bitrate_kbps", "fingerprint", "error",
]

# Columns added after the first release: name -> SQL type.
_MIGRATIONS = {
    "interlaced": "INTEGER NOT NULL DEFAULT 0",
    "audio_streams": "TEXT",
    "subtitle_streams": "TEXT",
    "plot": "TEXT",
    "genres": "TEXT",
    "nfo_tags": "TEXT",
    "poster": "TEXT",
    "rating": "REAL",
    "certifications": "TEXT",
    "min_age": "INTEGER",
    "sidecar_sig": "TEXT",
    "bitrate_kbps": "INTEGER",
    "fingerprint": "TEXT",
}
# New columns the scanner fills on its own, without probing every file again.
_NO_REPROBE = {"fingerprint", "certifications", "min_age"}


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    have = {r["name"] for r in conn.execute("PRAGMA table_info(media)")}
    missing = [c for c in _MIGRATIONS if c not in have]
    if not missing:
        return
    with conn:
        for column in missing:
            conn.execute(f"ALTER TABLE media ADD COLUMN {column} {_MIGRATIONS[column]}")
        if set(missing) - _NO_REPROBE:
            # Force a re-probe so the new columns get filled.
            conn.execute("UPDATE media SET mtime = -1")


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    with conn:
        yield conn


def known_files(conn: sqlite3.Connection) -> dict[str, tuple[int, float]]:
    return {r["path"]: (r["size"], r["mtime"]) for r in conn.execute("SELECT path, size, mtime FROM media")}


def sidecar_signatures(conn: sqlite3.Connection) -> dict[str, str | None]:
    return {r["path"]: r["sidecar_sig"] for r in conn.execute("SELECT path, sidecar_sig FROM media")}


def missing_fingerprints(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    return [(r["path"], r["size"]) for r in conn.execute("SELECT path, size FROM media WHERE fingerprint IS NULL")]


def set_fingerprint(conn: sqlite3.Connection, path: str, value: str | None) -> None:
    conn.execute("UPDATE media SET fingerprint = ? WHERE path = ?", (value or "", path))


def get_media(conn: sqlite3.Connection, media_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    return row_to_dict(row) if row else None


_LISTS = ("tags", "genres", "nfo_tags", "certifications")
_FLAGS = ("hdr", "interlaced")


def _encode(record: dict) -> dict:
    """Python values -> column values, for the keys that are there."""
    values = dict(record)
    for key in _LISTS:
        if key in values:
            values[key] = json.dumps(values[key] or [], ensure_ascii=False)
    for key in _FLAGS:
        if key in values:
            values[key] = int(bool(values[key]))
    for key in ("audio_streams", "subtitle_streams"):
        if values.get(key) is not None:
            values[key] = json.dumps(values[key])
    return values


def update_fields(conn: sqlite3.Connection, path: str, fields: dict) -> None:
    """Change some columns of a known file and leave the others alone."""
    values = {k: v for k, v in _encode(fields).items() if k in COLUMNS and k != "path"}
    sets = ", ".join(f"{c} = :{c}" for c in values)
    conn.execute(f"UPDATE media SET {sets}, scanned_at = datetime('now') WHERE path = :path", {**values, "path": path})


def subtitle_streams(conn: sqlite3.Connection, path: str) -> list[dict]:
    row = conn.execute("SELECT subtitle_streams FROM media WHERE path = ?", (path,)).fetchone()
    return json.loads(row[0]) if row and row[0] else []


def failed_paths(conn: sqlite3.Connection) -> set[str]:
    return {r["path"] for r in conn.execute("SELECT path FROM media WHERE error IS NOT NULL")}


def upsert(conn: sqlite3.Connection, record: dict) -> None:
    values = _encode({**dict.fromkeys(_LISTS + _FLAGS), **record})
    row = {c: values.get(c) for c in COLUMNS}
    placeholders = ", ".join(f":{c}" for c in COLUMNS)
    updates = ", ".join(f"{c}=excluded.{c}" for c in COLUMNS if c != "path")
    conn.execute(
        f"INSERT INTO media ({', '.join(COLUMNS)}) VALUES ({placeholders}) "
        f"ON CONFLICT(path) DO UPDATE SET {updates}, scanned_at=datetime('now')",
        row,
    )


def delete_paths(conn: sqlite3.Connection, paths: list[str]) -> None:
    conn.executemany("DELETE FROM media WHERE path = ?", [(p,) for p in paths])


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["tags"] = json.loads(d["tags"] or "[]")
    d["hdr"] = bool(d["hdr"])
    d["interlaced"] = bool(d.get("interlaced"))
    d["audio_streams"] = json.loads(d["audio_streams"]) if d.get("audio_streams") else []
    d["genres"] = json.loads(d["genres"]) if d.get("genres") else []
    d["nfo_tags"] = json.loads(d["nfo_tags"]) if d.get("nfo_tags") else []
    d["certifications"] = json.loads(d["certifications"]) if d.get("certifications") else []
    d["subtitle_streams"] = json.loads(d["subtitle_streams"]) if d.get("subtitle_streams") else []
    return d


def list_media(
    conn: sqlite3.Connection,
    *,
    aspect: str | None = None,
    category: str | None = None,
    include_errors: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict]:
    where, params = [], []
    if not include_errors:
        where.append("error IS NULL")
    if aspect:
        where.append("aspect = ?")
        params.append(aspect)
    if category:
        where.append("category = ?")
        params.append(category)
    sql = "SELECT * FROM media"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY category, series, season, episode, title"
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params += [limit, offset]
    return [row_to_dict(r) for r in conn.execute(sql, params)]


def stats(conn: sqlite3.Connection) -> dict:
    total = conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(duration), 0) secs FROM media WHERE error IS NULL"
    ).fetchone()
    errors = conn.execute("SELECT COUNT(*) FROM media WHERE error IS NOT NULL").fetchone()[0]

    def group(column: str) -> dict:
        return {
            (r[0] if r[0] is not None else "(none)"): r[1]
            for r in conn.execute(
                f"SELECT {column}, COUNT(*) FROM media WHERE error IS NULL GROUP BY {column} ORDER BY 2 DESC"
            )
        }

    def filled(column: str) -> int:
        return conn.execute(
            f"SELECT COUNT(*) FROM media WHERE error IS NULL AND COALESCE({column}, '[]') != '[]'").fetchone()[0]

    return {
        "files": total["n"],
        "hours": round(total["secs"] / 3600, 1),
        "errors": errors,
        "by_aspect": group("aspect"),
        "by_category": group("category"),
        "by_color_standard": group("color_standard"),
        "by_video_codec": group("video_codec"),
        "with_genre": filled("genres"),
        "with_certification": filled("certifications"),
        "hdr": conn.execute("SELECT COUNT(*) FROM media WHERE hdr = 1 AND error IS NULL").fetchone()[0],
    }


def list_requests(conn: sqlite3.Connection, since: float) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, channel, media_id, start FROM requests WHERE start >= ? ORDER BY start", (since - 6 * 3600,))]


def add_request(conn: sqlite3.Connection, channel: int, media_id: int, start: float) -> int:
    with conn:
        cur = conn.execute("INSERT INTO requests (channel, media_id, start) VALUES (?, ?, ?)", (channel, media_id, start))
    return int(cur.lastrowid)


def delete_request(conn: sqlite3.Connection, request_id: int) -> bool:
    with conn:
        return conn.execute("DELETE FROM requests WHERE id = ?", (request_id,)).rowcount > 0


def prune_requests(conn: sqlite3.Connection, before: float) -> None:
    with conn:
        conn.execute("DELETE FROM requests WHERE start < ?", (before - 6 * 3600,))
