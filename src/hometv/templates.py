"""Channel templates and break templates.

Built-in templates are starting points; ``channels.yaml`` can define its
own under ``templates:`` (channels) and ``break_templates:`` (breaks), and
they replace built-ins of the same name. Use them with::

    channels:
      - number: 9
        template: sitcom_marathon   # all its settings ...
        name: Sitcoms               # ... and anything here wins
        breaks: classic             # a break template by name

Folder names in the built-ins cover English and German libraries.
"""

from __future__ import annotations

import copy
from typing import Any

from .channels import ConfigError

IDENT_DIRS = ["Idents", "Senderkennung", "Bumpers"]
AD_DIRS = ["Ads", "Commercials", "Werbung"]
FILLER_DIRS = ["Fillers", "Filler", "Füller"]
MOVIE_DIRS = ["Movies", "Filme", "Films"]
SERIES_DIRS = ["Series", "Serien", "TV Shows", "Shows"]

BREAK_TEMPLATES: dict[str, dict] = {
    "ident_only": {"ident": [{"category": IDENT_DIRS}]},
    "classic": {"ident": [{"category": IDENT_DIRS}], "commercials": [{"category": AD_DIRS}], "commercials_count": 2},
    "commercial_block": {"ident": [{"category": IDENT_DIRS}], "commercials": [{"category": AD_DIRS}],
                         "commercials_count": 5},
    "half_hour_grid": {"ident": [{"category": IDENT_DIRS}], "commercials": [{"category": AD_DIRS}],
                       "commercials_count": 2, "fill_to_minutes": 30, "fillers": [{"category": FILLER_DIRS}]},
}

TEMPLATES: dict[str, dict] = {
    "saturday_cartoons": {
        "name": "Saturday Morning Cartoons", "format": "4:3", "order": "interleave",
        "include": [{"genre": ["Animation", "Kids", "Cartoon*", "Zeichentrick", "Kinder*"]},
                    {"tag": ["Cartoons", "Zeichentrick"]}],
        "breaks": "ident_only",
    },
    "sitcom_marathon": {
        "name": "Sitcom Marathon", "order": "shuffle", "no_repeat_hours": 24, "max_in_a_row": 2,
        "include": [{"all": [{"category": SERIES_DIRS}, {"genre": ["Sitcom", "Comedy", "Komödie"]}]}],
        "breaks": "classic",
    },
    "movies_80s": {
        "name": "80s Movies", "order": "shuffle", "no_repeat_hours": 72,
        "include": [{"category": MOVIE_DIRS, "year_from": 1980, "year_to": 1989}],
    },
    "late_night_horror": {
        "name": "Late Night", "order": "shuffle", "no_repeat_hours": 48,
        "include": [{"category": MOVIE_DIRS}],
        "blocks": [{"name": "Horror", "start": "23:00", "end": "03:00", "order": "shuffle",
                    "include": [{"genre": ["Horror", "Thriller"]}]}],
    },
    "retro_tv": {
        "name": "Retro TV", "order": "interleave", "resume": "program_start",
        "include": [{"year_to": 1999}], "breaks": "half_hour_grid",
    },
    "documentaries": {
        "name": "Documentaries", "order": "shuffle", "no_repeat_hours": 48,
        "include": [{"genre": ["Documentary", "Dokumentation", "Doku*"]}, {"category": ["Documentaries", "Dokus"]}],
    },
    "request_tv": {
        "name": "Request TV", "order": "shuffle", "no_repeat_hours": 24, "requests": True,
        "include": [{"category": MOVIE_DIRS + SERIES_DIRS}], "breaks": "ident_only",
    },
    "teletext": {"name": "HomeTV Text", "type": "teletext", "page_seconds": 12},
    "kids_daytime": {
        "name": "Family", "order": "interleave",
        "include": [{"category": MOVIE_DIRS}],
        "blocks": [{"name": "Kids", "start": "06:00", "end": "19:00", "order": "interleave",
                    "include": [{"genre": ["Animation", "Kids", "Family", "Familie", "Kinder*"]}]}],
    },
}


def _mapping(raw: Any, where: str) -> dict[str, dict]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(v, dict) for v in raw.values()):
        raise ConfigError(f"{where}: expected a mapping of names to settings")
    return {str(k): v for k, v in raw.items()}


def apply_templates(data: dict) -> dict:
    """Resolve ``template:`` on channels and break templates by name.

    Returns a copy of the config where every channel carries its full
    settings, so the rest of the code never sees template references.
    """
    data = copy.deepcopy(data)
    channel_templates = {**TEMPLATES, **_mapping(data.get("templates"), "templates")}
    break_templates = {**BREAK_TEMPLATES, **_mapping(data.get("break_templates"), "break_templates")}

    def breaks(value: Any, where: str) -> Any:
        if isinstance(value, str) and value not in ("off", "none"):
            if value not in break_templates:
                raise ConfigError(f"{where}: unknown break template {value!r} (known: {', '.join(sorted(break_templates))})")
            return copy.deepcopy(break_templates[value])
        return value

    if "breaks" in data:
        data["breaks"] = breaks(data["breaks"], "breaks")
    channels = data.get("channels") or []
    for i, ch in enumerate(channels if isinstance(channels, list) else [], start=1):
        if not isinstance(ch, dict):
            continue
        where = f"channel #{i}"
        names = ch.get("template")
        if names:
            merged: dict = {}
            for name in names if isinstance(names, list) else [names]:
                if name not in channel_templates:
                    raise ConfigError(f"{where}: unknown template {name!r} (known: {', '.join(sorted(channel_templates))})")
                merged.update(copy.deepcopy(channel_templates[name]))
            merged.update({k: v for k, v in ch.items() if k != "template"})
            ch.clear()
            ch.update(merged)
        if "breaks" in ch:
            ch["breaks"] = breaks(ch["breaks"], f"{where} breaks")
    return data


def catalog(t=None) -> dict:
    """Templates for the editor, with translated names."""
    def label(kind: str, key: str, fallback: str) -> str:
        if t is None:
            return fallback
        text = t(f"template.{kind}.{key}")
        return fallback if text == f"template.{kind}.{key}" else text

    return {
        "channels": {k: {**copy.deepcopy(v), "name": label("channel", k, v["name"]).split(" (")[0]}
                     for k, v in TEMPLATES.items()},
        "channel_labels": {k: label("channel", k, v["name"]) for k, v in TEMPLATES.items()},
        "breaks": copy.deepcopy(BREAK_TEMPLATES),
        "break_labels": {k: label("break", k, k) for k in BREAK_TEMPLATES},
    }
