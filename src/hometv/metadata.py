"""Read metadata that media managers leave next to the videos.

Supports the Kodi/Jellyfin/Emby layout written by tools such as
tinyMediaManager, Sonarr, Radarr or Jellyfin itself:

* ``<video>.nfo`` or ``movie.nfo``  - movie or episode details
* ``tvshow.nfo`` in a series folder - series details (genres, plot, age rating)
* ``<video>-poster.jpg``, ``<video>-thumb.jpg``, ``poster.jpg``,
  ``folder.jpg``, ``cover.jpg`` - artwork

Everything is optional; missing or broken files are ignored.
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from . import certification

log = logging.getLogger(__name__)

MAX_NFO_BYTES = 2 * 1024 * 1024
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt")
# Two/three-letter codes as used in "Movie.de.srt" / "Movie.ger.forced.srt".
_LANG = re.compile(r"^[a-z]{2,3}$")
# "Film.cd1.avi" and "Film.cd2.avi" share "Film.nfo".
_PART = re.compile(r"[ _.-]+(?:cd|dvd|part|pt|dis[ck])[ _.-]*[0-9a-d]$", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# "&" that does not start an entity XML knows, e.g. "Tom & Jerry" or "&nbsp;".
_BARE_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d{1,7}|#x[0-9a-fA-F]{1,6});)")
# Part of the signature. Raise it when more is read from the files, so that
# the next scan reads all of them again.
READER_VERSION = 2
_ROOTS = ("movie", "episodedetails", "tvshow", "musicvideo")


@dataclass
class Sidecars:
    nfo: Path | None = None
    show_nfo: Path | None = None
    poster: Path | None = None
    subtitles: list[Path] = field(default_factory=list)

    def signature(self) -> str:
        """Changes whenever one of the files changes, so rescans pick it up."""
        parts = [f"v{READER_VERSION}"]
        for p in (self.nfo, self.show_nfo, self.poster, *self.subtitles):
            if p is None:
                parts.append("-")
                continue
            try:
                st = p.stat()
            except OSError:
                parts.append("-")
                continue
            # Fixed permissions change neither size nor time of the file.
            locked = ":locked" if p in (self.nfo, self.show_nfo) and not os.access(p, os.R_OK) else ""
            parts.append(f"{p.name}:{st.st_size}:{st.st_mtime_ns}{locked}")
        return "|".join(parts)

    def unreadable(self) -> list[Path]:
        """NFO files that exist but may not be read (missing permissions)."""
        return [p for p in (self.nfo, self.show_nfo) if p is not None and not os.access(p, os.R_OK)]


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
    certifications: list[str] = field(default_factory=list)  # e.g. ["FSK 12"]
    min_age: int | None = None


class Folders:
    """Folder contents, each read once: a scan looks for a dozen possible
    files next to every video, which is slow on network shares."""

    def __init__(self) -> None:
        self._files: dict[Path, dict[str, Path]] = {}

    def files(self, folder: Path) -> dict[str, Path]:
        """Files by name, and by lower-case name for "Film.NFO"."""
        if folder not in self._files:
            exact: dict[str, Path] = {}
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            if entry.is_file():
                                exact[entry.name] = folder / entry.name
                        except OSError:
                            continue
            except OSError as exc:
                log.warning("cannot list %s: %s", folder, exc)
            lower = {name.lower(): path for name, path in sorted(exact.items(), reverse=True)}
            self._files[folder] = {**lower, **exact}
        return self._files[folder]

    def first(self, folder: Path, names) -> Path | None:
        files = self.files(folder)
        for name in names:
            found = files.get(name) or files.get(name.lower())
            if found:
                return found
        return None


def find_sidecars(video: Path, root: Path, folders: Folders | None = None) -> Sidecars:
    folders = folders or Folders()
    folder = video.parent
    stem = video.stem
    nfo = folders.first(folder, [f"{stem}.nfo", _PART.sub("", stem) + ".nfo", "movie.nfo"])
    # The series folder is the nearest ancestor (below root) with tvshow.nfo;
    # usually the parent of a "Season 1" folder.
    show_nfo = None
    show_dir = None
    d = folder
    while True:
        candidate = folders.first(d, ["tvshow.nfo"])
        if candidate:
            show_nfo, show_dir = candidate, d
            break
        if d == root or d.parent == d or root not in d.parents:
            break
        d = d.parent
    poster_names = [f"{stem}-poster", f"{stem}-thumb", stem]
    if nfo is None or nfo.name.lower() == "movie.nfo" or show_nfo is None:
        poster_names += ["poster", "folder", "cover"]
    poster = folders.first(folder, [f"{n}{ext}" for n in poster_names for ext in IMAGE_EXTS])
    if poster is None and show_dir is not None:
        poster = folders.first(show_dir, [f"{n}{ext}" for n in ("poster", "folder", "cover") for ext in IMAGE_EXTS])
    subtitles = sorted({f for f in folders.files(folder).values()
                        if f.suffix.lower() in SUBTITLE_EXTS and (f.stem == stem or f.stem.startswith(stem + "."))})
    return Sidecars(nfo=nfo, show_nfo=show_nfo, poster=poster, subtitles=subtitles)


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
    except OSError as exc:
        log.warning("cannot read %s: %s", path, exc)
        return None
    # Only the root element is parsed, so a DOCTYPE with entities in front of
    # it (XXE, "billion laughs") is cut off and entity references fail.
    # Some NFO files append a URL line after the XML; cut to the root element.
    m = re.search(r"<(%s)\b.*?</\1>" % "|".join(_ROOTS), text, re.DOTALL)
    if not m:
        log.debug("%s holds no movie, episode or series details", path)
        return None
    try:
        return ET.fromstring(m.group(0))
    except ET.ParseError:
        pass
    # Common slips of other tools: a bare "&", HTML entities, control characters.
    try:
        return ET.fromstring(_BARE_AMP.sub("&amp;", _CONTROL.sub("", m.group(0))))
    except ET.ParseError as exc:
        log.warning("cannot parse %s: %s", path, exc)
        return None


def _text(el: ET.Element, tag: str) -> str | None:
    child = el.find(tag)
    if child is None or child.text is None:
        return None
    return child.text.strip() or None


def _genres(el: ET.Element) -> list[str]:
    """One tag per genre (Kodi, tinyMediaManager) or several in one tag."""
    parts = [p.strip() for g in el.findall("genre") for p in re.split(r"\s+/\s+|[|,]", g.text or "")]
    return list(dict.fromkeys(p for p in parts if p))


def _certification(el: ET.Element) -> tuple[list[str], int | None]:
    return certification.parse(_text(el, "mpaa"), *(c.text for c in el.findall("certification")))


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
        md.genres = _genres(show)
        md.certifications, md.min_age = _certification(show)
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
        md.genres = _genres(el) or md.genres
        labels, age = _certification(el)
        if labels:  # an episode's own rating wins over the one of the series
            md.certifications, md.min_age = labels, age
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
