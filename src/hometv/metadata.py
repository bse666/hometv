"""Read metadata that media managers leave next to the videos.

Supports the Kodi/Jellyfin/Emby layout written by tools such as
tinyMediaManager, Sonarr, Radarr or Jellyfin itself:

* ``<video>.nfo`` or ``movie.nfo``  - movie or episode details
* ``tvshow.nfo`` in a series folder - series details (genres, plot)
* ``<video>-poster.jpg``, ``<video>-thumb.jpg``, ``poster.jpg``,
  ``folder.jpg``, ``cover.jpg`` - artwork

Everything is optional; missing or broken files are ignored.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

MAX_NFO_BYTES = 2 * 1024 * 1024
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt")
# Two/three-letter codes as used in "Movie.de.srt" / "Movie.ger.forced.srt".
_LANG = re.compile(r"^[a-z]{2,3}$")
_ROOTS = ("movie", "episodedetails", "tvshow", "musicvideo")


@dataclass
class Sidecars:
    nfo: Path | None = None
    show_nfo: Path | None = None
    poster: Path | None = None
    subtitles: list[Path] = field(default_factory=list)

    def signature(self) -> str:
        """Changes whenever one of the files changes, so rescans pick it up."""
        parts = []
        for p in (self.nfo, self.show_nfo, self.poster, *self.subtitles):
            if p is None:
                parts.append("-")
                continue
            try:
                st = p.stat()
                parts.append(f"{p.name}:{st.st_size}:{int(st.st_mtime)}")
            except OSError:
                parts.append("-")
        return "|".join(parts)


@dataclass
class Metadata:
    title: str | None = None
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    year: int | None = None
    plot: str | None = None
    genres: list[str] = field(default_factory=list)
    poster: str | None = None  # local path or http(s) URL
    rating: float | None = None
    tags: list[str] = field(default_factory=list)


def _first_existing(candidates) -> Path | None:
    for c in candidates:
        if c.is_file():
            return c
    return None


def find_sidecars(video: Path, root: Path) -> Sidecars:
    folder = video.parent
    stem = video.stem
    nfo = _first_existing([video.with_suffix(".nfo"), folder / "movie.nfo"])
    # The series folder is the nearest ancestor (below root) with tvshow.nfo;
    # usually the parent of a "Season 1" folder.
    show_nfo = None
    show_dir = None
    d = folder
    while True:
        candidate = d / "tvshow.nfo"
        if candidate.is_file():
            show_nfo, show_dir = candidate, d
            break
        if d == root or d.parent == d or root not in d.parents:
            break
        d = d.parent
    poster_names = [f"{stem}-poster", f"{stem}-thumb", stem]
    if nfo is None or nfo.name == "movie.nfo" or show_nfo is None:
        poster_names += ["poster", "folder", "cover"]
    candidates = [folder / f"{n}{ext}" for n in poster_names for ext in IMAGE_EXTS]
    if show_dir is not None:
        candidates += [show_dir / f"{n}{ext}" for n in ("poster", "folder", "cover") for ext in IMAGE_EXTS]
    subtitles = []
    try:
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() in SUBTITLE_EXTS and (f.stem == stem or f.stem.startswith(stem + ".")):
                subtitles.append(f)
    except OSError:
        pass
    return Sidecars(nfo=nfo, show_nfo=show_nfo, poster=_first_existing(candidates), subtitles=subtitles)


def external_subtitles(video: Path, files: list[Path]) -> list[dict]:
    """Describe subtitle files like the embedded ones (language, forced)."""
    out = []
    for f in files:
        tags = [t.lower() for t in f.stem[len(video.stem):].split(".") if t]
        language = next((t for t in tags if _LANG.match(t) and t not in {"sdh", "cc"}), None)
        out.append({
            "external": str(f),
            "language": language,
            "codec": f.suffix.lower().lstrip("."),
            "forced": "forced" in tags,
            "default": "default" in tags,
        })
    return out


def _parse_xml(path: Path) -> ET.Element | None:
    try:
        if path.stat().st_size > MAX_NFO_BYTES:
            log.warning("%s is larger than %d bytes, ignored", path, MAX_NFO_BYTES)
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # Only the root element is parsed, so a DOCTYPE with entities in front of
    # it (XXE, "billion laughs") is cut off and entity references fail.
    # Some NFO files append a URL line after the XML; cut to the root element.
    m = re.search(r"<(%s)\b.*?</\1>" % "|".join(_ROOTS), text, re.DOTALL)
    if not m:
        return None
    try:
        return ET.fromstring(m.group(0))
    except ET.ParseError as exc:
        log.debug("cannot parse %s: %s", path, exc)
        return None


def _text(el: ET.Element, tag: str) -> str | None:
    child = el.find(tag)
    if child is None or child.text is None:
        return None
    return child.text.strip() or None


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _poster_from_nfo(el: ET.Element) -> str | None:
    for thumb in el.findall("thumb"):
        url = (thumb.text or "").strip()
        if url.startswith(("http://", "https://")) and thumb.get("aspect") in (None, "poster", "thumb"):
            return url
    return None


def read_metadata(sidecars: Sidecars) -> Metadata:
    md = Metadata()
    show = _parse_xml(sidecars.show_nfo) if sidecars.show_nfo else None
    if show is not None:
        md.series = _text(show, "title")
        md.genres = [g.text.strip() for g in show.findall("genre") if g.text and g.text.strip()]
        md.plot = _text(show, "plot") or _text(show, "outline")
        md.poster = _poster_from_nfo(show)
        md.tags = [t.text.strip() for t in show.findall("tag") if t.text and t.text.strip()]
    el = _parse_xml(sidecars.nfo) if sidecars.nfo else None
    if el is not None:
        md.title = _text(el, "title") or md.title
        if el.tag == "episodedetails":
            md.series = _text(el, "showtitle") or md.series
            md.season = _int(_text(el, "season"))
            md.episode = _int(_text(el, "episode"))
        year = _int(_text(el, "year"))
        if year is None:
            date = _text(el, "premiered") or _text(el, "aired")
            year = _int(date[:4]) if date else None
        md.year = year
        md.plot = _text(el, "plot") or _text(el, "outline") or md.plot
        genres = [g.text.strip() for g in el.findall("genre") if g.text and g.text.strip()]
        md.genres = genres or md.genres
        md.tags = [t.text.strip() for t in el.findall("tag") if t.text and t.text.strip()] or md.tags
        md.poster = _poster_from_nfo(el) or md.poster
        rating = _text(el, "rating") or _text(el, "ratings/rating/value")
        try:
            md.rating = round(float(rating), 1) if rating else None
        except ValueError:
            pass
    if sidecars.poster is not None:
        md.poster = str(sidecars.poster)  # local artwork wins over URLs
    return md
