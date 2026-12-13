"""Teletext-style info channel: what runs now and next on every channel,
tonight's lineup, and the time, as text pages that flip by themselves.

A channel with ``type: teletext`` needs no videos::

    channels:
      - number: 100
        name: HomeTV Text
        type: teletext
        page_seconds: 12      # how long each page stays (default 12)
        show: [1, 2, 3]       # which channels to list (default: all)

The pages are plain text in a monospace font, written to small files
that ffmpeg's drawtext re-reads every frame (one file per colour, so
every colour lines up on the same character grid).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

COLOURS = ("white", "yellow", "cyan", "green", "magenta")
PAGE_ROWS = 16  # content rows between header and footer
DEFAULT_PAGE_SECONDS = 12.0
PRIME_TIME = (20, 15)


@dataclass
class Page:
    title: str
    rows: list[list[tuple[str, str]]] = field(default_factory=list)  # segments of (colour, text)


ADVANCE = 0.602  # width of a DejaVu Sans Mono character, in em


def grid(fontsize: int, width: int) -> int:
    """How many monospace characters fit on a line."""
    return max(32, int(width * 0.92 / (fontsize * ADVANCE)))


def margin(fontsize: int, width: int) -> int:
    """Blank columns left of the text, to centre the grid."""
    return max(0, int((width / (fontsize * ADVANCE) - grid(fontsize, width)) / 2))


def fontsize(height: int) -> int:
    return max(10, height // 28)


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: max(0, n - 1)] + "…"


MARK = "\u2588"  # full block, drawn just left of the picture


def layers(page_rows: list[list[tuple[str, str]]], cols: int, margin: int = 0) -> dict[str, str]:
    """One text per colour: each segment at its column, spaces elsewhere.

    Every line starts with a full block that sits just outside the left
    edge of the picture: drawtext sizes its text box from the inked
    lines, so without it lines after a run of empty ones get cut off.
    """
    out = {c: [] for c in COLOURS}
    for row in page_rows:
        lines = {c: [" "] * cols for c in COLOURS}
        x = 0
        for colour, text in row:
            for ch in text:
                if x >= cols:
                    break
                lines[colour if colour in lines else "white"][x] = ch
                x += 1
        for c in COLOURS:
            out[c].append(MARK + " " * margin + "".join(lines[c]).rstrip())
    return {c: "\n".join(v) for c, v in out.items()}


class Teletext:
    """Builds the pages from the current lineup."""

    def __init__(self, lineup: Callable[[], list], t, tz=None):
        self.lineup = lineup  # -> list of Schedule
        self.t = t
        self.tz = tz

    def _zone(self):
        if self.tz is None:
            from .schedule import local_zone

            self.tz = local_zone()
        return self.tz

    def _schedules(self, channel) -> list:
        show = set(getattr(channel, "teletext_show", ()) or ())
        out = []
        for s in sorted(self.lineup(), key=lambda s: s.channel.number):
            if getattr(s.channel, "type", "normal") == "teletext":
                continue
            if show and s.channel.number not in show:
                continue
            out.append(s)
        return out

    def _program(self, sched, at: float):
        try:
            return sched.program_at(at)
        except Exception:  # an empty or broken schedule must not take the page down
            return None

    def _time(self, ts: float) -> str:
        return datetime.fromtimestamp(ts, self._zone()).strftime("%H:%M")

    def pages(self, channel, now: float, cols: int) -> list[Page]:
        t = self.t
        name_w = 14
        title_w = cols - 4 - name_w - 7
        scheds = self._schedules(channel)
        rows: list[list[tuple[str, str]]] = []
        for s in scheds:
            cur = self._program(s, now)
            nxt = self._program(s, cur.end + 1) if cur else None
            label = _cut(s.channel.name, name_w - 1).ljust(name_w)
            num = f"{s.channel.number:>3} "
            if cur:
                rows.append([("cyan", num), ("cyan", label), ("white", self._time(cur.start) + "  "),
                             ("white", _cut(cur.item.display_title, title_w))])
            else:
                rows.append([("cyan", num), ("cyan", label)])
            if nxt:
                rows.append([("white", " " * (4 + name_w)), ("green", self._time(nxt.start) + "  "),
                             ("green", _cut(nxt.item.display_title, title_w))])
            else:
                rows.append([])
        per_page = max(2, PAGE_ROWS - 2 - (PAGE_ROWS - 2) % 2)
        pages = []
        if not rows:
            pages.append(Page(t("teletext.now_next"), [[("white", t("teletext.no_channels"))]]))
        for i in range(0, len(rows), per_page):
            body = [[("yellow", t("teletext.now_next").upper())], []] + rows[i:i + per_page]
            pages.append(Page(t("teletext.now_next"), body))
        # Tonight: what runs at 20:15 (tomorrow once that has passed).
        local = datetime.fromtimestamp(now, self._zone())
        prime = local.replace(hour=PRIME_TIME[0], minute=PRIME_TIME[1], second=0, microsecond=0)
        heading = t("teletext.tonight")
        if local >= prime:
            prime += timedelta(days=1)
            heading = t("teletext.tomorrow")
        at = prime.timestamp()
        tonight = []
        for s in scheds:
            p = self._program(s, at)
            if p:
                tonight.append([("cyan", f"{s.channel.number:>3} "), ("cyan", _cut(s.channel.name, name_w - 1).ljust(name_w)),
                                ("white", self._time(p.start) + "  "), ("white", _cut(p.item.display_title, title_w))])
        for i in range(0, len(tonight), PAGE_ROWS - 2):
            pages.append(Page(heading, [[("yellow", f"{heading.upper()} {PRIME_TIME[0]}:{PRIME_TIME[1]:02d}")], []]
                              + tonight[i:i + PAGE_ROWS - 2]))
        return pages

    def frame(self, channel, now: float, cols: int, page_seconds: float, margin: int = 0) -> dict[str, str]:
        """All text layers for the moment ``now``: header, page body, footer."""
        pages = self.pages(channel, now, cols)
        n = int(now // max(1.0, page_seconds)) % len(pages)
        page = pages[n]
        local = datetime.fromtimestamp(now, self._zone())
        weekday = self.t.list("teletext.weekdays")
        day = weekday[local.weekday()] if len(weekday) == 7 else local.strftime("%a")
        clock = f"{day} {local:%d.%m.}  {local:%H:%M:%S}"
        head = f" {100 + n:<4}{_cut(channel.name, cols - len(clock) - 8)}"
        header = [("white", head.ljust(cols - len(clock) - 1)), ("yellow", clock)]
        body = page.rows + [[] for _ in range(PAGE_ROWS - len(page.rows))]
        footer = [("cyan", f" {n + 1}/{len(pages)}  "), ("magenta", "HomeTV")]
        return layers([header, []] + body[:PAGE_ROWS] + [[], footer], cols, margin)


def write_layers(workdir: str, texts: dict[str, str]) -> None:
    """Atomically replace the per-colour text files ffmpeg reads."""
    for colour in COLOURS:
        path = Path(workdir) / f"tt_{colour}.txt"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(texts.get(colour, "") or " ", encoding="utf-8")
        os.replace(tmp, path)


def drawtext_chain(workdir: str, font: str | None, size: int, y: int) -> list[str]:
    from_rgb = {"white": "white", "yellow": "yellow", "cyan": "cyan", "green": "lime", "magenta": "magenta"}
    font_arg = f"fontfile={font}:" if font else ""
    return [f"drawtext={font_arg}textfile={Path(workdir) / f'tt_{c}.txt'}:reload=1:expansion=none:fontsize={size}:"
            f"fontcolor={from_rgb[c]}:line_spacing={math.ceil(size * 0.1)}:x=-{math.ceil(size * ADVANCE) + 2}:y={y}"
            for c in COLOURS]
