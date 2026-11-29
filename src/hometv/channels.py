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

import fnmatch
import hashlib
import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

ORDERS = {"interleave", "sequential", "shuffle"}
FORMATS = {"auto", "16:9", "4:3"}
RULE_FIELDS = {
    "category", "tag", "series", "title", "path", "genre", "aspect", "color_standard",
    "hdr", "interlaced", "year_from", "year_to", "min_minutes", "max_minutes",
}

EXAMPLE_CONFIG = """\
# HomeTV channel configuration.
# Copy this file to channels.yaml (same folder) and edit it.
# Changes are picked up automatically, no restart needed.
#
# A file is on a channel when it matches ANY include rule and NO exclude
# rule. Inside one rule all fields must match. Text fields accept
# wildcards (* and ?), are case-insensitive and may be a list.
#
# Rule fields:
#   category        first folder below the media folder (e.g. Series)
#   tag             any folder in the path
#   series          series name (from folders or S01E02 file names)
#   title           title (from the file name)
#   path            path below the media folder, e.g. "Movies/Sci-Fi/*"
#   genre           genre from .nfo files (Kodi/Jellyfin), e.g. Comedy
#   aspect          "4:3" or "16:9" (as detected from the file)
#   color_standard  bt601, bt709 or bt2020
#   hdr, interlaced true / false
#   year_from, year_to, min_minutes, max_minutes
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
    include:
      - category: [Movies, Filme]
    exclude:
      - max_minutes: 60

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
    values = [v.casefold() for v in values if v]
    return any(fnmatch.fnmatchcase(v, str(p).casefold()) for p in _as_list(patterns) for v in values)


def matches(rule: dict, m: dict) -> bool:
    for key, want in rule.items():
        if key == "category" and not _text_match(want, [m.get("category")]):
            return False
        if key == "tag" and not _text_match(want, list(m.get("tags") or [])):
            return False
        if key == "series" and not _text_match(want, [m.get("series")]):
            return False
        if key == "title" and not _text_match(want, [m.get("title")]):
            return False
        if key == "path" and not _text_match(want, [m.get("relpath")]):
            return False
        if key == "genre" and not _text_match(want, list(m.get("genres") or [])):
            return False
        if key == "aspect" and m.get("aspect") not in [str(a) for a in _as_list(want)]:
            return False
        if key == "color_standard" and not _text_match(want, [m.get("color_standard")]):
            return False
        if key in {"hdr", "interlaced"} and bool(m.get(key)) != bool(want):
            return False
        year = m.get("year")
        if key == "year_from" and (year is None or year < int(want)):
            return False
        if key == "year_to" and (year is None or year > int(want)):
            return False
        minutes = (m.get("duration") or 0) / 60
        if key == "min_minutes" and minutes < float(want):
            return False
        if key == "max_minutes" and minutes > float(want):
            return False
    return True


# --- config --------------------------------------------------------------

def _rules(raw: Any, where: str) -> list[dict]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
        raise ConfigError(f"{where}: expected a list of rules")
    for r in raw:
        unknown = set(r) - RULE_FIELDS
        if unknown:
            raise ConfigError(f"{where}: unknown rule field(s) {', '.join(sorted(unknown))}")
    return raw


def parse_config(text: str, default_name=lambda n: f"Channel {n}") -> list[ChannelSpec]:
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("top level must be a mapping with 'channels'")
    defaults = data.get("defaults") or {}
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
        include = _rules(raw.get("include"), f"{where} include")
        if not include:
            raise ConfigError(f"{where}: needs at least one include rule")
        osd = raw.get("osd", defaults.get("osd"))
        specs.append(ChannelSpec(
            number=number, name=str(raw.get("name") or default_name(number)),
            include=include, exclude=_rules(raw.get("exclude"), f"{where} exclude"),
            format=fmt, order=order, group=raw.get("group"),
            audio_languages=_languages(raw.get("audio_language", defaults.get("audio_language")), where),
            subtitle_languages=_languages(raw.get("subtitles", defaults.get("subtitles")), where),
            osd=None if osd is None else bool(osd),
        ))
    return specs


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


def order_items(items: list[Item], order: str) -> list[Item]:
    items = sorted(items, key=_library_key)
    if order != "interleave":
        return items  # shuffle is applied per cycle by the schedule
    groups: dict[str, list[Item]] = {}
    for it in items:
        groups.setdefault(it.series or f"\0{it.relpath}", []).append(it)
    queues = [g for _, g in sorted(groups.items(), key=lambda kv: kv[0].casefold())]
    out: list[Item] = []
    depth = 0
    while len(out) < len(items):
        for q in queues:
            if depth < len(q):
                out.append(q[depth])
        depth += 1
    return out


def build(specs: list[ChannelSpec], media: list[dict]) -> list[Channel]:
    playable = [m for m in media if not m.get("error") and (m.get("duration") or 0) >= 1]
    channels = []
    for spec in sorted(specs, key=lambda s: s.number):
        chosen = [
            m for m in playable
            if any(matches(r, m) for r in spec.include) and not any(matches(r, m) for r in spec.exclude)
        ]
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
        items = order_items([Item.from_row(m) for m in chosen], spec.order)
        channels.append(Channel(
            number=spec.number, name=spec.name, items=items, format=fmt, order=spec.order, group=spec.group,
            audio_languages=spec.audio_languages, subtitle_languages=spec.subtitle_languages, osd=spec.osd,
        ))
    return channels


def load_specs(config_file: Path, media: list[dict], t=None) -> tuple[list[ChannelSpec], str]:
    """Return channel specs and where they came from ("file" or "auto")."""
    default_name = (lambda n: t("channel.default_name", number=n)) if t else (lambda n: f"Channel {n}")
    everything = t("channel.everything") if t else "Everything"
    if config_file.is_file():
        return parse_config(config_file.read_text(encoding="utf-8"), default_name), "file"
    return auto_specs(media, everything), "auto"
