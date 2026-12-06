"""Find copies of the same video under different paths.

Two library entries count as the same video when

* their files are byte-identical as far as a quick fingerprint can tell
  (same size, same bytes at the start, middle and end), or
* they are the same episode (same series, season and episode number) or
  the same film (same title and year), and their running times differ by
  at most 3 % (at least 90 seconds). That catches the same episode as
  ``.mkv`` and ``.mp4`` or in two resolutions, without any ``.nfo`` files:
  series, episode numbers, titles and years come from folder and file
  names when nothing else is there.

Copies share a ``content_id`` (the smallest media id of the group). A
channel plays one copy of each (the best picture), and the schedule uses
the id to keep the same video off two channels at the same time.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

CHUNK = 64 * 1024


def fingerprint(path: Path | str, size: int | None = None) -> str | None:
    """Cheap content fingerprint: file size plus 64 KiB from start, middle and end."""
    try:
        with open(path, "rb") as fh:
            if size is None:
                fh.seek(0, 2)
                size = fh.tell()
            h = hashlib.sha1(str(size).encode())
            for pos in sorted({0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)}):
                fh.seek(pos)
                h.update(fh.read(CHUNK))
            return h.hexdigest()
    except OSError:
        return None


def _norm(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").casefold()
    return re.sub(r"[^0-9a-z]+", "", "".join(c for c in text if not unicodedata.combining(c)))


def _same_length(a: dict, b: dict) -> bool:
    da, db = a.get("duration") or 0, b.get("duration") or 0
    return abs(da - db) <= max(90.0, 0.03 * max(da, db))


def _title_key(m: dict) -> tuple | None:
    if m.get("kind", "program") != "program":
        return None
    series = _norm(m.get("series"))
    if series and m.get("season") is not None and m.get("episode") is not None:
        return ("episode", series, int(m["season"]), int(m["episode"]))
    title = _norm(m.get("title"))
    if not series and title and m.get("year"):
        return ("film", title, int(m["year"]))
    return None


def _quality(m: dict):
    """Best copy first: taller picture, higher bitrate, then the shorter path."""
    return (-(m.get("height") or 0), -(m.get("bitrate_kbps") or 0), len(m.get("relpath") or ""), m["id"])


def groups(media: list[dict]) -> list[list[dict]]:
    """Groups of two or more copies of the same video, best copy first."""
    parent = {m["id"]: m["id"] for m in media}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_print: dict[str, int] = {}
    by_title: dict[tuple, list[dict]] = {}
    for m in media:
        fp = m.get("fingerprint")
        if fp:
            if fp in by_print:
                union(by_print[fp], m["id"])
            else:
                by_print[fp] = m["id"]
        key = _title_key(m)
        if key:
            for other in by_title.setdefault(key, []):
                if _same_length(m, other):
                    union(other["id"], m["id"])
            by_title[key].append(m)
    out: dict[int, list[dict]] = {}
    for m in media:
        out.setdefault(find(m["id"]), []).append(m)
    return sorted((sorted(g, key=_quality) for g in out.values() if len(g) > 1), key=lambda g: g[0]["id"])


def mark_duplicates(media: list[dict]) -> list[dict]:
    """Copies of the rows with ``content_id`` set (same id for the same video)."""
    content = {}
    for g in groups(media):
        cid = min(m["id"] for m in g)
        for m in g:
            content[m["id"]] = cid
    return [{**m, "content_id": content.get(m["id"], m["id"])} for m in media]


def one_copy_each(rows: list[dict]) -> list[dict]:
    """Keep the best copy of every video (rows must carry ``content_id``)."""
    best: dict[int, dict] = {}
    for m in rows:
        cid = m.get("content_id", m["id"])
        if cid not in best or _quality(m) < _quality(best[cid]):
            best[cid] = m
    keep = {id(m) for m in best.values()}
    return [m for m in rows if id(m) in keep]
