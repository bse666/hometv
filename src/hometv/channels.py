"""Build channels from the library.

Channels are defined in a YAML file (``/data/channels.yaml``). Every
channel lists *include* rules (a file is on the channel when it matches
any of them) and optional *exclude* rules. Without a file, HomeTV
creates one channel per top-level folder plus an "everything" channel,
so there is something to watch right away.

Aspect ratio, colour, HDR and so on are just more fields a rule *can*
filter on; nothing is split by format unless a rule says so.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

import regex
import yaml

from . import certification

log = logging.getLogger(__name__)

ORDERS = {"interleave", "sequential", "shuffle"}
TYPES = {"normal", "teletext"}
RESUMES = {"continuous", "random", "program_start"}
FORMATS = {"auto", "16:9", "4:3"}
DUPLICATES = {"skip", "keep"}
# The same video is not shown on two channels within this many hours.
DEFAULT_ACROSS_HOURS = 3.0
RULE_FIELDS = {
    "category", "tag", "series", "title", "path", "genre", "aspect", "color_standard",
    "hdr", "interlaced", "year_from", "year_to", "rating_min", "rating_max", "min_minutes", "max_minutes",
    "certification", "age_min", "age_max", "has_certification",
    "video_codec", "container", "min_height", "max_height", "min_bitrate_kbps", "max_bitrate_kbps",
    # Work without any .nfo files: folders and file names, file facts.
    "folder", "filename", "path_regex", "filename_regex", "kind", "has_nfo",
    "season_from", "season_to", "episode_from", "episode_to",
    "min_size_mb", "max_size_mb", "file_date_from", "file_date_to", "newer_than_days", "older_than_days",
    "audio_language", "subtitle_language",
}
KINDS = {"episode", "movie"}

EXAMPLE_CONFIG = """\
# HomeTV channel configuration.
# Copy this file to channels.yaml (same folder) and edit it.
# Changes are picked up automatically, no restart needed.
#
# A file is on a channel when it matches ANY include rule and NO exclude
# rule. Inside one rule all fields must match. Text fields accept
# wildcards (* and ?), are case-insensitive and may be a list.
# Rules nest with  all: [...]  (and),  any: [...]  (or),  not: ...  (not).
#
# Rule fields:
#   category        first folder below the media folder (e.g. Series)
#   tag             any folder in the path
#   series          series name (from folders or S01E02 file names)
#   title           title (from the file name)
#   path            path below the media folder, e.g. "Movies/Sci-Fi/*"
#   genre           genre from .nfo files (Kodi/Jellyfin), e.g. Comedy
#   tag             also matches <tag> entries from .nfo files
#   rating_min, rating_max   rating from .nfo files (0-10)
#   certification   age rating from .nfo files, e.g. "FSK 12" or [PG, PG-13]
#   age_max, age_min   limit by age over all rating systems: age_max: 12
#                   covers FSK 0/6/12 as well as G, PG and PG-13. Videos
#                   without an age rating never match.
#   has_certification  true / false: has an age rating
#   aspect          "4:3" or "16:9" (as detected from the file)
#   color_standard  bt601, bt709 or bt2020
#   hdr, interlaced true / false
#   year_from, year_to, min_minutes, max_minutes
#   video_codec     e.g. h264, hevc, mpeg2video, av1
#   container       file type, e.g. mkv, mp4, avi
#   min_height, max_height   picture height in pixels (2160 = 4K)
#   min_bitrate_kbps, max_bitrate_kbps   overall bitrate of the file
#
# These need no .nfo files at all:
#   folder          any folder in the path, e.g. "Staffel*" or "Kids"
#   filename        file name with extension, e.g. "*German*.mkv"
#   path_regex, filename_regex   regular expression (case-insensitive,
#                   matches anywhere), e.g. "720p|1080p" or "German|Deutsch"
#   kind            episode (series/season/episode found) or movie
#   season_from, season_to, episode_from, episode_to   from S01E02 / 1x02
#   has_nfo         true / false: has .nfo details (plot, genre, rating or age rating)
#   min_size_mb, max_size_mb   file size
#   file_date_from, file_date_to   file date, "2024-06-01"
#   newer_than_days, older_than_days   file date relative to today
#   audio_language, subtitle_language   has a track in this language, e.g. [ger, deu]
#   year_from/year_to also use a year in a folder name ("Star Trek (1966)")
#   when neither the .nfo nor the file name has one.
#
# Channel options:
#   number   channel number (unique)
#   name     shown in the IPTV client
#   group    optional group/category in the IPTV client
#   format   output picture: "16:9", "4:3" or "auto" (majority of the
#            content). Other content is letter-/pillarboxed, never cropped.
#   order    interleave  - rotate between series, episodes in order (default)
#            sequential  - library order (series by season/episode)
#            shuffle     - new random order every cycle
#   audio_language  preferred audio tracks, e.g. [eng, en]; default from
#            HOMETV_LANGUAGE / HOMETV_AUDIO_LANGUAGES
#   subtitles       burn in subtitles in these languages when a video has
#            them, e.g. [ger, deu, de]; default off
#   osd      show channel number and name for a few seconds when tuning
#            in and at the start of each program (true / false)
#   resume   what you see when tuning in:
#            continuous    - wherever the program is right now (default)
#            program_start - the current program from its beginning
#            random        - a random point in the channel's loop
#   blocks   daily time windows with their own content, e.g. cartoons in
#            the morning. Outside all blocks the channel's own content
#            plays. A block without include rules uses the channel's
#            content (useful with its own order or exclude).
#            Programs are cut when a block starts or ends, like on TV.
#   no_repeat_hours  random order only: the same video does not come up
#            again within this many hours (best effort on small channels)
#   max_in_a_row     random order only: at most this many episodes of one
#            series back to back
#   no_repeat_across_hours  random order only: keep a video this many hours
#            away from the same video on other channels (default 3, 0 = off).
#            Channels in interleave/sequential order keep their order and
#            the shuffled ones plan around them.
#   duplicates  skip (default) = play one copy of a video that exists
#            several times (same episode/film or identical file under
#            other paths; the best picture wins), keep = play every copy
#   weights  matching videos come up several times per loop (1-10):
#              weights: [{when: {series: "The Simpsons"}, weight: 3}]
#   breaks   idents/commercials/fillers for this channel (replaces the
#            top-level breaks section) or "off"
#   effects  retro effects for this channel, laid over the top-level
#            effects section key by key, or "off"
#   type     normal (default) or teletext: info pages with now/next for
#            every channel, tonight at 20:15 and the time; needs no
#            include rules. Options: page_seconds (default 12) and
#            show: [1, 2] (channels to list, default all)
#   requests true = request channel: videos can be ordered for a time on
#            the "Requests" web page; its own content plays in between
#   transcode  per-channel transcoding, same keys as the top-level
#            transcode section below except profiles; its rules are
#            checked before the global ones.
#
# Breaks (optional): clips around programs, picked with rules.
#   breaks:
#     ident: [{category: Idents}]      # one before each program
#     commercials: [{category: Ads}]   # after each program
#     commercials_count: 2
#     fill_to_minutes: 30              # 0/15/30/60: programs start on the grid
#     fillers: [{category: Fillers}]   # pad up to the next start
#
# Retro effects (optional):
#   effects:
#     tune_in_noise: 1.5               # seconds of static when tuning in
#     logo: true                       # channel name in the corner, or
#                                      # {text: ..., image: /data/logo.png,
#                                      #  position: top-right, opacity: 0.7}
#     off_air: ["02:00-06:00"]         # daily test card instead of programs
#     test_card: smpte                 # smpte, pal, testsrc or an image path
#
# Transcoding (optional). Every video is either re-encoded to the channel
# format ("transcode", optionally with a named profile) or its video track
# is passed through unchanged ("copy"). "auto" passes through videos taller
# than copy_above_height (default 1080, i.e. 4K) and transcodes the rest.
# Rules use the same fields as channel rules; the first match wins.
# Passthrough saves a lot of CPU but has drawbacks: no scaling, letterbox,
# colour/HDR conversion, OSD or burnt-in subtitles; tuning in snaps to the
# nearest keyframe (a few seconds off); some players stutter when the
# resolution or codec changes between programs.

transcode:
  default: auto
  copy_above_height: 1080
  profiles:
    light: {height: 576, preset: superfast, crf: 24, max_bitrate_kbps: 2500}
  rules:
    - when: {min_height: 1440}       # 4K and up: pass through, no re-encode
      mode: copy
    - when: {max_height: 576}        # SD material: keep it SD, cheaper
      mode: transcode
      profile: light

defaults:
  format: auto
  order: interleave

channels:
  - number: 1
    name: Series
    include:
      - category: [Series, Serien]

  - number: 2
    name: Movies
    order: shuffle
    no_repeat_hours: 48
    include:
      - category: [Movies, Filme]
    exclude:
      - max_minutes: 60

  - number: 4
    name: Prime Time
    resume: program_start
    include:
      - all:
          - category: [Series, Serien]
          - not: {genre: [Kids, Animation]}
    blocks:
      - name: Evening movie
        start: "20:15"
        end: "22:30"
        order: shuffle
        include:
          - any:
              - {genre: [Thriller, Crime], rating_min: 7}
              - {category: [Movies, Filme], year_from: 1990}

  - number: 3
    name: Saturday Morning Cartoons
    format: "4:3"
    audio_language: [eng, en]
    subtitles: [ger, deu, de]
    include:
      - tag: [Cartoons, Animation]
      - series: "The Smurfs*"
"""


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Item:
    media_id: int
    path: str
    relpath: str
    title: str
    duration: float
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    year: int | None = None
    category: str | None = None
    width: int = 0
    height: int = 0
    display_aspect: float = 16 / 9
    aspect: str = "16:9"
    color_standard: str = "bt709"
    color_range: str | None = None
    hdr: bool = False
    interlaced: bool = False
    audio_streams: tuple = ()
    subtitle_streams: tuple = ()
    plot: str | None = None
    genres: tuple[str, ...] = ()
    poster: str | None = None
    rating: float | None = None
    certifications: tuple[str, ...] = ()  # age ratings, e.g. "FSK 12"
    min_age: int | None = None
    video_codec: str | None = None
    bitrate_kbps: int | None = None
    tags: tuple[str, ...] = ()
    kind: str = "program"  # program, ident, commercial, filler, off_air (test card) or teletext
    size: int = 0
    mtime: float = 0.0
    # Same id for copies of the same video under different paths (see duplicates.py).
    content_id: int | None = None

    @property
    def content(self) -> int:
        return self.content_id if self.content_id is not None else self.media_id

    @property
    def container(self) -> str:
        return Path(self.relpath).suffix.lower().lstrip(".")

    def rule_view(self) -> dict:
        """The fields rules look at, in the shape of a library row."""
        return {
            "category": self.category, "tags": list(self.tags), "series": self.series, "title": self.title,
            "relpath": self.relpath, "genres": list(self.genres), "aspect": self.aspect,
            "color_standard": self.color_standard, "hdr": self.hdr, "interlaced": self.interlaced,
            "year": self.year, "rating": self.rating,
            "certifications": list(self.certifications), "min_age": self.min_age, "duration": self.duration, "height": self.height,
            "width": self.width, "video_codec": self.video_codec, "bitrate_kbps": self.bitrate_kbps,
            "season": self.season, "episode": self.episode, "plot": self.plot, "size": self.size, "mtime": self.mtime,
            "audio_streams": [dict(a) for a in self.audio_streams],
            "subtitle_streams": [dict(a) for a in self.subtitle_streams],
        }

    @classmethod
    def from_row(cls, m: dict) -> "Item":
        return cls(
            media_id=m["id"], path=m["path"], relpath=m["relpath"], title=m["title"],
            duration=float(m["duration"]), series=m.get("series"), season=m.get("season"),
            episode=m.get("episode"), year=m.get("year"), category=m.get("category"),
            width=m.get("width") or 0, height=m.get("height") or 0,
            display_aspect=m.get("display_aspect") or 16 / 9, aspect=m.get("aspect") or "16:9",
            color_standard=m.get("color_standard") or "bt709", color_range=m.get("color_range"),
            hdr=bool(m.get("hdr")), interlaced=bool(m.get("interlaced")),
            audio_streams=tuple(tuple(sorted(a.items())) for a in (m.get("audio_streams") or [])),
            subtitle_streams=tuple(tuple(sorted(a.items())) for a in (m.get("subtitle_streams") or [])),
            plot=m.get("plot"), genres=tuple(m.get("genres") or ()), poster=m.get("poster"), rating=m.get("rating"),
            certifications=tuple(m.get("certifications") or ()), min_age=m.get("min_age"),
            video_codec=m.get("video_codec"), bitrate_kbps=m.get("bitrate_kbps"),
            tags=tuple(m.get("tags") or ()) + tuple(m.get("nfo_tags") or ()),
            content_id=m.get("content_id"), size=m.get("size") or 0, mtime=m.get("mtime") or 0.0,
        )

    @property
    def episode_label(self) -> str | None:
        if self.season is None or self.episode is None:
            return None
        return f"S{self.season:02d}E{self.episode:02d}"

    @property
    def display_title(self) -> str:
        if self.series:
            label = self.episode_label
            return f"{self.series} – {label} {self.title}" if label and self.title != self.series else self.series
        return f"{self.title} ({self.year})" if self.year else self.title


@dataclass
class Block:
    """A daily time window with its own content, e.g. 06:00-09:00 cartoons."""

    start: int  # minutes after midnight
    end: int  # minutes after midnight; smaller than start = wraps past midnight
    items: list[Item]
    order: str = "interleave"
    name: str | None = None
    # What the playlist loops through: items, repeated by weight. None = items.
    sequence: list[Item] | None = None
    off_air: bool = False  # test card instead of programs (see effects.py)

    @property
    def label(self) -> str:
        return f"{self.start // 60:02d}:{self.start % 60:02d}-{self.end // 60:02d}:{self.end % 60:02d}"


@dataclass
class BlockSpec:
    start: int
    end: int
    include: list[dict] = field(default_factory=list)
    exclude: list[dict] = field(default_factory=list)
    order: str | None = None
    name: str | None = None


@dataclass
class Channel:
    number: int
    name: str
    items: list[Item]
    format: str = "16:9"  # resolved: "16:9" or "4:3"
    order: str = "interleave"
    group: str | None = None
    # Empty = use the global defaults.
    audio_languages: tuple[str, ...] = ()
    subtitle_languages: tuple[str, ...] = ()
    osd: bool | None = None
    resume: str = "continuous"
    blocks: list[Block] = field(default_factory=list)
    # Effective transcoding policy (channel rules first, then the global ones).
    transcode: Any = None
    # What the playlist loops through: items, repeated by weight. None = items.
    sequence: list[Item] | None = None
    no_repeat_hours: float = 0.0  # same video not again within this time (shuffle)
    max_in_a_row: int = 0  # at most this many episodes of one series back to back (shuffle); 0 = no limit
    breaks: Any = None  # breaks.BreakPlan or None
    requests: bool = False  # viewers can order videos for a time (request channel)
    no_repeat_across_hours: float = 0.0  # keep away from the same video on other channels
    effects: Any = None  # effects.Effects or None
    type: str = "normal"  # normal or teletext (info pages, see teletext.py)
    page_seconds: float = 0.0  # teletext: seconds per page (0 = default)
    teletext_show: tuple[int, ...] = ()  # teletext: channels to list (empty = all)

    @property
    def id(self) -> str:
        return f"hometv.{self.number}"

    @property
    def seed(self) -> str:
        # Stable across restarts; changes only if name or content changes.
        h = hashlib.sha1(self.name.encode())
        for it in self.items:
            h.update(it.relpath.encode())
        return h.hexdigest()


@dataclass
class ChannelSpec:
    number: int
    name: str
    include: list[dict] = field(default_factory=list)
    exclude: list[dict] = field(default_factory=list)
    format: str = "auto"
    order: str = "interleave"
    group: str | None = None
    audio_languages: tuple[str, ...] = ()
    subtitle_languages: tuple[str, ...] = ()
    osd: bool | None = None
    resume: str = "continuous"
    blocks: list[BlockSpec] = field(default_factory=list)
    transcode: Any = None  # transcode.Policy or None
    weights: list[tuple[dict, int]] = field(default_factory=list)
    no_repeat_hours: float = 0.0
    max_in_a_row: int = 0
    breaks: Any = None  # breaks.BreakSpec (OFF = off) or None = defaults
    requests: bool = False
    no_repeat_across_hours: float = DEFAULT_ACROSS_HOURS
    duplicates: str = "skip"
    effects: Any = None  # effects.Effects
    type: str = "normal"
    page_seconds: float = 0.0
    teletext_show: tuple[int, ...] = ()


def parse_time(value: Any, where: str) -> int:
    """'20:15' -> 1215 minutes after midnight ('24:00' allowed as end)."""
    if isinstance(value, int) and not isinstance(value, bool):
        # YAML 1.1 reads unquoted 20:15 as a base-60 number (1215).
        if 0 <= value <= 1440:
            return value
    try:
        h, m = str(value).strip().split(":")
        minutes = int(h) * 60 + int(m)
        if 0 <= int(m) < 60 and 0 <= minutes <= 1440:
            return minutes
    except (ValueError, AttributeError):
        pass
    raise ConfigError(f"{where}: time must look like \"06:30\" (got {value!r})")


def _languages(value: Any, where: str) -> tuple[str, ...]:
    if value in (None, False, "", "off", "none"):
        return ()
    items = value if isinstance(value, list) else str(value).split(",")
    langs = tuple(str(v).strip().lower() for v in items if str(v).strip())
    if not all(l.isalpha() and 2 <= len(l) <= 3 for l in langs):
        raise ConfigError(f"{where}: languages must be 2- or 3-letter codes like ger, deu, de, eng")
    return langs


# --- rule matching -------------------------------------------------------

def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else [value]


def _text_match(patterns: Any, values: list[str | None]) -> bool:
    # fnmatch translates globs into atomic regular expressions (no
    # catastrophic backtracking); long patterns are cut like regexes.
    values = [v.casefold()[:MAX_MATCH_TEXT] for v in values if v]
    return any(fnmatch.fnmatchcase(v, str(p).casefold()[:MAX_REGEX]) for p in _as_list(patterns) for v in values)


GROUP_KEYS = {"all", "any", "not"}


_FOLDER_YEAR = re.compile(r"(?:^|[^0-9])((?:19|20)\d{2})(?:[^0-9]|$)")


def effective_year(m: dict) -> int | None:
    """The year from .nfo or file name, else from the closest folder name."""
    if m.get("year") is not None:
        return m["year"]
    for folder in reversed(PurePosixPath(m.get("relpath") or "").parts[:-1]):
        found = _FOLDER_YEAR.search(folder)
        if found:
            return int(found.group(1))
    return None


MAX_REGEX = 300  # characters
MAX_MATCH_TEXT = 1000  # characters of a path a pattern is matched against
REGEX_TIMEOUT = 0.05  # seconds per file; a runaway pattern counts as "no match"


@lru_cache(maxsize=256)
def _regex(pattern: str):
    """Rule patterns come from the config/editor, so they run in the ``regex``
    module with a time limit instead of ``re`` (no catastrophic backtracking)."""
    if len(pattern) > MAX_REGEX:
        raise ValueError(f"longer than {MAX_REGEX} characters")
    return regex.compile(pattern, regex.IGNORECASE)


# Patterns that ran into the time limit once. They are not tried again,
# so one bad pattern costs REGEX_TIMEOUT once instead of once per file.
_SLOW_PATTERNS: set[str] = set()


def _regex_search(pattern: str, text: str) -> bool:
    if pattern in _SLOW_PATTERNS:
        return False
    try:
        return _regex(pattern).search(text[:MAX_MATCH_TEXT], timeout=REGEX_TIMEOUT) is not None
    except TimeoutError:
        _SLOW_PATTERNS.add(pattern)
        log.warning("regular expression %r took too long on %r; it now matches nothing, simplify it", pattern, text)
        return False


def _date(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, _dt.datetime):
        return value.timestamp()
    if isinstance(value, _dt.date):
        return _dt.datetime(value.year, value.month, value.day).timestamp()
    return _dt.datetime.strptime(str(value).strip(), "%Y-%m-%d").timestamp()


def rule_values(media: list[dict]) -> dict[str, list[dict]]:
    """What the library offers for rule fields with a manageable set of
    values, most frequent first: {field: [{"value": ..., "count": ...}]}."""
    found: dict[str, Counter] = {k: Counter() for k in (
        "category", "genre", "certification", "video_codec", "container", "audio_language", "subtitle_language")}
    ages: dict[str, int | None] = {}
    for m in media:
        found["category"].update({m.get("category")})
        found["genre"].update(set(m.get("genres") or ()))
        found["certification"].update(set(m.get("certifications") or ()))
        for label in m.get("certifications") or ():
            ages[label] = certification.parse(label)[1]
        found["video_codec"].update({m.get("video_codec")})
        found["container"].update({PurePosixPath(m.get("relpath") or "").suffix.lower().lstrip(".")})
        for key in ("audio", "subtitle"):
            found[f"{key}_language"].update({s.get("language") for s in m.get(f"{key}_streams") or ()})

    def order(key: str, value: str, count: int) -> tuple:
        if key == "certification":  # youngest first, unknown ages last
            return (ages[value] if ages[value] is not None else 99, value)
        return (-count, value.casefold())

    return {key: [{"value": v, "count": n} for v, n in sorted(
        ((v, n) for v, n in counter.items() if v), key=lambda vn: order(key, *vn))] for key, counter in found.items()}


def _has_language(want: Any, streams) -> bool:
    langs = {str(w).casefold() for w in _as_list(want)}
    for st in streams or ():
        lang = (dict(st) if not isinstance(st, dict) else st).get("language")
        if lang and str(lang).casefold() in langs:
            return True
    return False


def _field_match(key: str, want: Any, m: dict) -> bool:
    if key == "category":
        return _text_match(want, [m.get("category")])
    if key == "tag":
        return _text_match(want, list(m.get("tags") or []) + list(m.get("nfo_tags") or []))
    if key in {"series", "title", "color_standard", "video_codec"}:
        return _text_match(want, [m.get(key)])
    if key == "path":
        return _text_match(want, [m.get("relpath")])
    if key == "genre":
        return _text_match(want, list(m.get("genres") or []))
    if key == "certification":
        return _text_match([certification.normalize(str(w)) for w in _as_list(want)], list(m.get("certifications") or []))
    if key in {"age_min", "age_max"}:
        age = m.get("min_age")
        return age is not None and (age >= float(want) if key == "age_min" else age <= float(want))
    if key == "has_certification":
        return bool(m.get("certifications")) == _truthy(want)
    if key == "aspect":
        return m.get("aspect") in [str(a) for a in _as_list(want)]
    if key in {"hdr", "interlaced"}:
        return bool(m.get(key)) == _truthy(want)
    if key in {"year_from", "year_to"}:
        year = effective_year(m)
        return year is not None and (year >= int(want) if key == "year_from" else year <= int(want))
    if key in {"rating_min", "rating_max"}:
        rating = m.get("rating")
        return rating is not None and (rating >= float(want) if key == "rating_min" else rating <= float(want))
    if key == "container":
        return _text_match(want, [Path(m.get("relpath") or "").suffix.lower().lstrip(".")])
    if key in {"min_height", "max_height"}:
        height = m.get("height") or 0
        return bool(height) and (height >= int(want) if key == "min_height" else height <= int(want))
    if key in {"min_bitrate_kbps", "max_bitrate_kbps"}:
        rate = m.get("bitrate_kbps")
        return rate is not None and (rate >= float(want) if key == "min_bitrate_kbps" else rate <= float(want))
    if key in {"min_minutes", "max_minutes"}:
        minutes = (m.get("duration") or 0) / 60
        return minutes >= float(want) if key == "min_minutes" else minutes <= float(want)
    relpath = m.get("relpath") or ""
    if key == "folder":
        return _text_match(want, list(PurePosixPath(relpath).parts[:-1]))
    if key == "filename":
        return _text_match(want, [PurePosixPath(relpath).name])
    if key in {"path_regex", "filename_regex"}:
        text = relpath if key == "path_regex" else PurePosixPath(relpath).name
        return any(_regex_search(str(p), text) for p in _as_list(want))
    if key == "kind":
        episode = m.get("episode") is not None or bool(m.get("series"))
        return ("episode" if episode else "movie") in [str(k).lower() for k in _as_list(want)]
    if key == "has_nfo":
        described = bool(m.get("plot") or m.get("genres") or m.get("rating") is not None or m.get("certifications"))
        return described == _truthy(want)
    if key in {"season_from", "season_to", "episode_from", "episode_to"}:
        value = m.get("season" if key.startswith("season") else "episode")
        return value is not None and (value >= int(want) if key.endswith("_from") else value <= int(want))
    if key in {"min_size_mb", "max_size_mb"}:
        size = (m.get("size") or 0) / 1_000_000
        return bool(size) and (size >= float(want) if key == "min_size_mb" else size <= float(want))
    if key in {"file_date_from", "file_date_to", "newer_than_days", "older_than_days"}:
        mtime = m.get("mtime")
        if not mtime or mtime < 0:
            return False
        if key == "file_date_from":
            return mtime >= _date(want)
        if key == "file_date_to":
            return mtime < _date(want) + 86400  # the whole day counts
        age_days = (time.time() - mtime) / 86400
        return age_days <= float(want) if key == "newer_than_days" else age_days >= float(want)
    if key == "audio_language":
        return _has_language(want, m.get("audio_streams"))
    if key == "subtitle_language":
        return _has_language(want, m.get("subtitle_streams"))
    return False


def _truthy(value: Any) -> bool:
    return value if isinstance(value, bool) else str(value).strip().lower() in {"true", "yes", "1", "on"}


def matches(rule: dict, m: dict) -> bool:
    """All fields of a rule must match. ``all``/``any``/``not`` nest rules:

    * ``all: [rule, ...]`` - every listed rule matches
    * ``any: [rule, ...]`` - at least one listed rule matches
    * ``not: rule`` or ``not: [rule, ...]`` - none of them matches
    """
    for key, want in rule.items():
        if key == "all":
            if not all(matches(r, m) for r in _as_list(want)):
                return False
        elif key == "any":
            if not any(matches(r, m) for r in _as_list(want)):
                return False
        elif key == "not":
            if any(matches(r, m) for r in _as_list(want)):
                return False
        elif not _field_match(key, want, m):
            return False
    return True


# --- config --------------------------------------------------------------

_NUMERIC = {"year_from", "year_to", "rating_min", "rating_max", "age_min", "age_max", "min_minutes", "max_minutes",
            "min_height", "max_height", "min_bitrate_kbps", "max_bitrate_kbps",
            "season_from", "season_to", "episode_from", "episode_to", "min_size_mb", "max_size_mb",
            "newer_than_days", "older_than_days"}


def _check_rule(rule: Any, where: str) -> None:
    if not isinstance(rule, dict):
        raise ConfigError(f"{where}: a rule must be a mapping like {{genre: Comedy}}")
    unknown = set(rule) - RULE_FIELDS - GROUP_KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown rule field(s) {', '.join(sorted(unknown))}")
    for key, value in rule.items():
        if key in GROUP_KEYS:
            items = _as_list(value)
            if not items:
                raise ConfigError(f"{where}: '{key}' needs at least one rule")
            for sub in items:
                _check_rule(sub, f"{where} > {key}")
        elif key in _NUMERIC:
            try:
                float(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"{where}: {key} must be a number") from exc
        elif key in {"path_regex", "filename_regex"}:
            for p in _as_list(value):
                try:
                    _regex(str(p))
                except (regex.error, ValueError) as exc:
                    raise ConfigError(f"{where}: {key} {p!r} is not a valid regular expression ({exc})") from exc
        elif key in {"file_date_from", "file_date_to"}:
            try:
                _date(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"{where}: {key} must be a date like 2024-06-01") from exc
        elif key == "kind":
            if not all(str(k).lower() in KINDS for k in _as_list(value)):
                raise ConfigError(f"{where}: kind must be episode or movie")


def _rules(raw: Any, where: str) -> list[dict]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise ConfigError(f"{where}: expected a list of rules")
    for r in raw:
        _check_rule(r, where)
    return raw


def parse_config(text: str, default_name=lambda n: f"Channel {n}") -> list[ChannelSpec]:
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("top level must be a mapping with 'channels'")
    from .security import check_size

    try:
        check_size(data)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    from .templates import apply_templates

    data = apply_templates(data)
    from .breaks import parse_breaks
    from .effects import merge as merge_effects, parse_effects
    from .transcode import parse_policy, parse_transcode

    defaults = data.get("defaults") or {}
    default_breaks = parse_breaks(data.get("breaks"), "breaks")
    default_effects = data.get("effects")
    parse_effects(default_effects, "effects")  # report mistakes even when every channel overrides them
    profiles = parse_transcode(data.get("transcode"), "transcode").profiles
    specs: list[ChannelSpec] = []
    seen: set[int] = set()
    for i, raw in enumerate(data.get("channels") or [], start=1):
        where = f"channel #{i}"
        if not isinstance(raw, dict):
            raise ConfigError(f"{where}: expected a mapping")
        try:
            number = int(raw.get("number", i))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{where}: number must be an integer") from exc
        if number in seen:
            raise ConfigError(f"{where}: channel number {number} used twice")
        seen.add(number)
        fmt = str(raw.get("format", defaults.get("format", "auto")))
        order = str(raw.get("order", defaults.get("order", "interleave")))
        if fmt not in FORMATS:
            raise ConfigError(f"{where}: format must be one of {sorted(FORMATS)}")
        if order not in ORDERS:
            raise ConfigError(f"{where}: order must be one of {sorted(ORDERS)}")
        ch_type = _choice(raw.get("type", "normal"), TYPES, f"{where} type")
        include = _rules(raw.get("include"), f"{where} include")
        if not include and ch_type != "teletext":
            raise ConfigError(f"{where}: needs at least one include rule")
        show = raw.get("show") or []
        try:
            show = tuple(int(n) for n in (show if isinstance(show, list) else [show]))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{where} show: expected a list of channel numbers") from exc
        osd = raw.get("osd", defaults.get("osd"))
        resume = str(raw.get("resume", defaults.get("resume", "continuous")))
        if resume not in RESUMES:
            raise ConfigError(f"{where}: resume must be one of {sorted(RESUMES)}")
        blocks = []
        raw_blocks = raw.get("blocks") or []
        if not isinstance(raw_blocks, list):
            raise ConfigError(f"{where}: blocks must be a list")
        for b_i, rb in enumerate(raw_blocks, start=1):
            bw = f"{where} block #{b_i}"
            if not isinstance(rb, dict):
                raise ConfigError(f"{bw}: expected a mapping with start, end and include")
            start, end = parse_time(rb.get("start"), f"{bw} start"), parse_time(rb.get("end"), f"{bw} end")
            if start == end:
                raise ConfigError(f"{bw}: start and end must differ")
            b_order = rb.get("order")
            if b_order is not None and b_order not in ORDERS:
                raise ConfigError(f"{bw}: order must be one of {sorted(ORDERS)}")
            blocks.append(BlockSpec(
                start=start, end=end % 1440 if end == 1440 and start > 0 else end,
                include=_rules(rb.get("include"), f"{bw} include"),
                exclude=_rules(rb.get("exclude"), f"{bw} exclude"),
                order=b_order, name=rb.get("name"),
            ))
        specs.append(ChannelSpec(
            number=number, name=str(raw.get("name") or default_name(number)),
            include=include, exclude=_rules(raw.get("exclude"), f"{where} exclude"),
            format=fmt, order=order, group=raw.get("group"),
            audio_languages=_languages(raw.get("audio_language", defaults.get("audio_language")), where),
            subtitle_languages=_languages(raw.get("subtitles", defaults.get("subtitles")), where),
            osd=None if osd is None else bool(osd), resume=resume, blocks=blocks,
            transcode=parse_policy(raw.get("transcode"), f"{where} transcode", profiles),
            weights=_weights(raw.get("weights", defaults.get("weights")), f"{where} weights"),
            no_repeat_hours=_number(raw.get("no_repeat_hours", defaults.get("no_repeat_hours", 0)),
                                    f"{where} no_repeat_hours", 0, 24 * 60),
            max_in_a_row=int(_number(raw.get("max_in_a_row", defaults.get("max_in_a_row", 0)),
                                     f"{where} max_in_a_row", 0, 100)),
            breaks=parse_breaks(raw["breaks"], f"{where} breaks") if "breaks" in raw else default_breaks,
            requests=bool(raw.get("requests", False)),
            no_repeat_across_hours=_number(
                raw.get("no_repeat_across_hours", defaults.get("no_repeat_across_hours", DEFAULT_ACROSS_HOURS)),
                f"{where} no_repeat_across_hours", 0, 24 * 7),
            duplicates=_choice(raw.get("duplicates", defaults.get("duplicates", "skip")), DUPLICATES,
                               f"{where} duplicates"),
            effects=parse_effects(merge_effects(default_effects, raw.get("effects")), f"{where} effects"),
            type=ch_type, teletext_show=show,
            page_seconds=_number(raw.get("page_seconds"), f"{where} page_seconds", 0, 600),
        ))
    return specs


def _number(value: Any, where: str, low: float, high: float) -> float:
    if value in (None, ""):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{where}: must be a number") from exc
    if not low <= number <= high:
        raise ConfigError(f"{where}: must be between {low:g} and {high:g}")
    return number


def _choice(value: Any, allowed: set[str], where: str) -> str:
    value = str(value).strip().lower()
    if value not in allowed:
        raise ConfigError(f"{where}: must be one of {sorted(allowed)}")
    return value


def _weights(raw: Any, where: str) -> list[tuple[dict, int]]:
    """[{when: rule, weight: 3}, ...]: matching videos come up this many times per loop."""
    if raw in (None, []):
        return []
    if not isinstance(raw, list):
        raise ConfigError(f"{where}: expected a list like [{{when: {{series: Simpsons}}, weight: 3}}]")
    out = []
    for i, w in enumerate(raw, start=1):
        ww = f"{where} #{i}"
        if not isinstance(w, dict) or "weight" not in w:
            raise ConfigError(f"{ww}: expected {{when: {{...}}, weight: 2}}")
        rule = w.get("when") or {}
        _check_rule(rule, f"{ww} when")
        try:
            weight = int(w["weight"])
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{ww}: weight must be a whole number") from exc
        if not 1 <= weight <= 10:
            raise ConfigError(f"{ww}: weight must be between 1 and 10")
        out.append((rule, weight))
    return out


def auto_specs(media: list[dict], everything: str = "Everything") -> list[ChannelSpec]:
    """One channel per top-level folder, then one with everything."""
    categories = sorted({m["category"] for m in media if m.get("category")}, key=str.casefold)
    specs = [ChannelSpec(number=i, name=c, include=[{"category": c}]) for i, c in enumerate(categories, start=1)]
    if len(categories) != 1:
        specs.append(ChannelSpec(number=len(specs) + 1, name=everything, include=[{}], order="shuffle"))
    return specs


# --- building ------------------------------------------------------------

def _library_key(it: Item):
    return (
        (it.category or "").casefold(), (it.series or "").casefold(),
        it.season or 0, it.episode or 0, it.title.casefold(), it.relpath,
    )


def order_items(items: list[Item], order: str, weights: dict[int, int] | None = None) -> list[Item]:
    """The loop of a channel. With ``weights`` (media id -> n), a video
    comes up n times per loop, spread out instead of back to back."""
    weights = weights or {}
    items = sorted(items, key=_library_key)
    w = lambda it: weights.get(it.media_id, 1)
    if order != "interleave":
        # shuffle is applied per cycle by the schedule; sequential plays the
        # library, then again everything with weight >= 2, and so on.
        top = max((w(it) for it in items), default=1)
        return [it for r in range(top) for it in items if w(it) > r]
    groups: dict[str, list[Item]] = {}
    for it in items:
        groups.setdefault(it.series or f"\0{it.relpath}", []).append(it)
    queues = []
    for _, g in sorted(groups.items(), key=lambda kv: kv[0].casefold()):
        gw = max(w(it) for it in g)  # a series is as heavy as its heaviest episode
        queues.append((gw, [it for _ in range(gw) for it in g]))
    total = sum(len(q) for _, q in queues)
    out: list[Item] = []
    pos = [0] * len(queues)
    top = max((gw for gw, _ in queues), default=1)
    while len(out) < total:
        # One round: every series once, heavier series again in extra turns.
        for turn in range(top):
            for n, (gw, q) in enumerate(queues):
                if gw > turn and pos[n] < len(q):
                    out.append(q[pos[n]])
                    pos[n] += 1
    return out


def off_air_item(number: int, n: int, seconds: float, title: str) -> Item:
    """The test card shown while a channel is off the air (played by stream.py, not from a file)."""
    return Item(media_id=-(number * 100 + n + 1), path="", relpath=f"hometv:off_air/{number}/{n}", title=title,
                duration=seconds, kind="off_air")


def teletext_item(number: int, title: str) -> Item:
    """One hour of info pages; the loop repeats it forever."""
    return Item(media_id=-(number * 100 + 99), path="", relpath=f"hometv:teletext/{number}", title=title,
                duration=3600.0, kind="teletext")


def build(specs: list[ChannelSpec], media: list[dict], off_air_title: str = "Off air") -> list[Channel]:
    from .breaks import make_plan
    from .duplicates import mark_duplicates, one_copy_each

    playable = mark_duplicates([m for m in media if not m.get("error") and (m.get("duration") or 0) >= 1])
    channels = []
    for spec in sorted(specs, key=lambda s: s.number):
        if spec.type == "teletext":
            channels.append(Channel(
                number=spec.number, name=spec.name, items=[teletext_item(spec.number, spec.name)],
                format="16:9" if spec.format == "auto" else spec.format, order="sequential", group=spec.group,
                resume="continuous", transcode=spec.transcode, no_repeat_across_hours=0.0,
                effects=spec.effects, type="teletext", page_seconds=spec.page_seconds, teletext_show=spec.teletext_show,
            ))
            continue
        break_rules = spec.breaks.rules if spec.breaks else []
        chosen = [
            m for m in playable
            if any(matches(r, m) for r in spec.include) and not any(matches(r, m) for r in spec.exclude)
            and not any(matches(r, m) for r in break_rules)  # break clips are not programs here
        ]
        if spec.duplicates == "skip":
            chosen = one_copy_each(chosen)
        if not chosen:
            log.warning("channel %s (%s) has no matching videos, skipping", spec.number, spec.name)
            continue
        fmt = spec.format
        if fmt == "auto":
            # Weighted by running time; ties go to 16:9.
            weight = Counter()
            for m in chosen:
                weight[m.get("aspect") or "16:9"] += m["duration"]
            fmt = "4:3" if weight["4:3"] > weight["16:9"] else "16:9"
        weights = {}
        if spec.weights:
            for m in playable:
                for rule, weight in spec.weights:
                    if matches(rule, m):
                        if weight != 1:
                            weights[m["id"]] = weight
                        break
        items = order_items([Item.from_row(m) for m in chosen], spec.order)
        sequence = order_items(items, spec.order, weights) if weights else None
        blocks = []
        for bs in spec.blocks:
            if bs.include:
                rows = [m for m in playable if any(matches(r, m) for r in bs.include)
                        and not any(matches(r, m) for r in bs.exclude)
                        and not any(matches(r, m) for r in break_rules)]
            else:  # no own rules: the channel's content, filtered by the block's excludes
                rows = [m for m in chosen if not any(matches(r, m) for r in bs.exclude)]
            if spec.duplicates == "skip":
                rows = one_copy_each(rows)
            if not rows:
                log.warning("channel %s: block %s has no matching videos, skipping", spec.number, bs.name or bs.start)
                continue
            order = bs.order or spec.order
            b_items = order_items([Item.from_row(m) for m in rows], order)
            blocks.append(Block(start=bs.start, end=bs.end, items=b_items, order=order, name=bs.name,
                                sequence=order_items(b_items, order, weights) if weights else None))
        if spec.effects is not None:
            from .effects import window_seconds

            for n, (start, end) in enumerate(spec.effects.off_air):
                card = off_air_item(spec.number, n, window_seconds(start, end), off_air_title)
                blocks.append(Block(start=start, end=end, items=[card], order="sequential", name=off_air_title,
                                    off_air=True))
        channels.append(Channel(
            number=spec.number, name=spec.name, items=items, format=fmt, order=spec.order, group=spec.group,
            audio_languages=spec.audio_languages, subtitle_languages=spec.subtitle_languages, osd=spec.osd,
            resume=spec.resume, blocks=blocks, transcode=spec.transcode, sequence=sequence,
            no_repeat_hours=spec.no_repeat_hours, max_in_a_row=spec.max_in_a_row,
            breaks=make_plan(spec.breaks, playable), requests=spec.requests,
            no_repeat_across_hours=spec.no_repeat_across_hours, effects=spec.effects,
        ))
    return channels


def load_specs(config_file: Path, media: list[dict], t=None) -> tuple[list[ChannelSpec], str]:
    """Return channel specs and where they came from ("file" or "auto")."""
    default_name = (lambda n: t("channel.default_name", number=n)) if t else (lambda n: f"Channel {n}")
    everything = t("channel.everything") if t else "Everything"
    if config_file.is_file():
        return parse_config(config_file.read_text(encoding="utf-8"), default_name), "file"
    return auto_specs(media, everything), "auto"
