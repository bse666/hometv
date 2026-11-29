"""Derive titles, series and episode numbers from file paths.

Expected (but not required) layout below a media root::

    Serien/Star Trek/Staffel 1/Star Trek - S01E02 - Titel.mkv
    Filme/Science-Fiction/Alien (1979).mkv

The first folder below the root becomes the *category*, every folder
in between becomes a *tag*. Channels (step 2) are built from these.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePath

_EPISODE_PATTERNS = [
    re.compile(r"[Ss](?P<season>\d{1,2})[ ._-]?[Ee](?P<episode>\d{1,3})"),
    re.compile(r"\b(?P<season>\d{1,2})x(?P<episode>\d{2,3})\b"),
]
_YEAR = re.compile(r"[(\[.\s](?P<year>(?:19|20)\d{2})[)\].\s]?")
_SEASON_DIR = re.compile(r"^(season|staffel|s)\s*\d+$", re.IGNORECASE)
_SEPARATORS = re.compile(r"[._]+")


@dataclass(frozen=True)
class PathInfo:
    title: str
    category: str | None
    tags: list[str] = field(default_factory=list)
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    year: int | None = None


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", _SEPARATORS.sub(" ", text)).strip(" -")


def parse_path(relative: PurePath) -> PathInfo:
    parts = list(relative.parts)
    stem = PurePath(parts[-1]).stem
    folders = parts[:-1]
    category = folders[0] if folders else None
    tags = [f for f in folders if not _SEASON_DIR.match(f)]

    season = episode = None
    series = None
    title = stem
    for pattern in _EPISODE_PATTERNS:
        m = pattern.search(stem)
        if m:
            season, episode = int(m["season"]), int(m["episode"])
            before, after = _tidy(stem[: m.start()]), _tidy(stem[m.end():])
            # Series name: closest non-season folder, else text before the marker.
            series_dirs = [f for f in folders[1:] if not _SEASON_DIR.match(f)]
            series = series_dirs[-1] if series_dirs else (before or None)
            title = after or before or stem
            break

    year = None
    if season is None:
        m = _YEAR.search(f" {stem} ")
        if m:
            year = int(m["year"])
            # m.start() indexes the padded string, so the delimiter before
            # the year sits at m.start() - 1 in stem.
            title = stem[: m.start() - 1] if m.start() > 0 else stem

    return PathInfo(
        title=_tidy(title) or stem,
        category=category,
        tags=tags,
        series=series,
        season=season,
        episode=episode,
        year=year,
    )
