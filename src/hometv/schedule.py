"""Deterministic, always-running schedules.

A channel's playlist loops forever from a fixed epoch. Which video
plays and at which second therefore follows from the clock alone: no
background process is needed, and tuning in at any time lands exactly
where "live TV" would be.

Channels can also have daily *time blocks* ("cartoons 06:00-09:00,
movies 20:15-23:00"). Each block, and the rest of the day, keeps its own
playlist running only while it is on air, so a block picks up tomorrow
where it stopped today.
"""

from __future__ import annotations

import bisect
import itertools
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from functools import lru_cache
from typing import Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .channels import Channel, Item

# Every channel's loop starts here unless configured otherwise.
DEFAULT_EPOCH = datetime(2024, 1, 1, 6, 0, tzinfo=timezone.utc).timestamp()
EPOCH_DATE = date(2024, 1, 1)
DAY = 86400.0


def local_zone():
    name = os.environ.get("TZ")
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return datetime.now().astimezone().tzinfo


@dataclass(frozen=True)
class Slot:
    item: Item
    start: float  # unix time the slot goes on air
    end: float  # unix time it goes off air (may cut the video short)
    skip: float = 0.0  # seconds into the video at ``start``

    def offset(self, now: float) -> float:
        """Position in the video file at ``now``."""
        return max(0.0, min(self.skip + now - self.start, self.item.duration))


class Playlist:
    """One looping playlist on a virtual clock (seconds of air time)."""

    def __init__(self, items: list[Item], order: str, seed: str):
        if not items:
            raise ValueError("playlist has no items")
        self.items = items
        self.order = order
        self.seed = seed
        self.cycle_length = sum(it.duration for it in items)
        self._cycle = lru_cache(maxsize=8)(self._build_cycle)

    def _build_cycle(self, cycle: int) -> tuple[list[Item], list[float]]:
        items = list(self.items)
        if self.order == "shuffle":
            random.Random(f"{self.seed}:{cycle}").shuffle(items)
        starts = list(itertools.accumulate((it.duration for it in items), initial=0.0))[:-1]
        return items, starts

    def locate(self, v: float) -> tuple[int, int]:
        cycle, pos = divmod(v, self.cycle_length)
        _, starts = self._cycle(int(cycle))
        return int(cycle), bisect.bisect_right(starts, pos) - 1

    def entry(self, cycle: int, i: int) -> tuple[Item, float]:
        """Item and its virtual start time."""
        items, starts = self._cycle(cycle)
        return items[i], cycle * self.cycle_length + starts[i]

    def iter_from(self, v: float) -> Iterator[tuple[Item, float]]:
        cycle, i = self.locate(v)
        count = len(self.items)
        while True:
            yield self.entry(cycle, i)
            i += 1
            if i == count:
                cycle, i = cycle + 1, 0


class Schedule:
    """A channel without time blocks: one playlist, always on air."""

    def __init__(self, channel: Channel, epoch: float = DEFAULT_EPOCH):
        if not channel.items:
            raise ValueError("channel has no items")
        self.channel = channel
        self.epoch = epoch
        self.playlist = Playlist(channel.items, channel.order, channel.seed)
        self.cycle_length = self.playlist.cycle_length

    def at(self, now: float) -> Slot:
        return next(self.iter_from(now))

    def iter_from(self, now: float) -> Iterator[Slot]:
        """The slot playing at ``now`` and every slot after it."""
        for item, vstart in self.playlist.iter_from(now - self.epoch):
            start = self.epoch + vstart
            yield Slot(item, start, start + item.duration)

    def between(self, start: float, end: float, limit: int = 2000) -> list[Slot]:
        """Slots overlapping [start, end), at most ``limit`` of them."""
        out = []
        for slot in self.iter_from(start):
            if slot.start >= end or len(out) >= limit:
                break
            out.append(slot)
        return out


class BlockSchedule(Schedule):
    """A channel with daily time blocks.

    The day is cut into windows: each block's own window(s) and, in
    between, the channel's regular content. Every segment (a block or
    the regular content) has its own playlist whose virtual clock only
    runs while that segment is on air. Programmes are cut at window
    edges, like a broadcaster switching to the next show on time.
    """

    def __init__(self, channel: Channel, epoch: float = DEFAULT_EPOCH, tz=None):
        super().__init__(channel, epoch)
        self.tz = tz or local_zone()
        # Segment 0 is the regular content; 1.. are the blocks.
        self.playlists = [self.playlist] + [
            Playlist(b.items, b.order, f"{channel.seed}:block{n}") for n, b in enumerate(channel.blocks)
        ]
        # Daily windows as (start_min, end_min, segment), covering 0..1440.
        marks: list[tuple[int, int, int]] = []
        for n, b in enumerate(channel.blocks, start=1):
            if b.start < b.end:
                marks.append((b.start, b.end, n))
            else:  # wraps past midnight
                marks += [(b.start, 1440, n), (0, b.end, n)]
        marks.sort()
        windows, cursor = [], 0
        for s, e, seg in marks:
            s = max(s, cursor)  # overlapping blocks: the earlier one wins
            if s >= e:
                continue
            if s > cursor:
                windows.append((cursor, s, 0))
            windows.append((s, e, seg))
            cursor = e
        if cursor < 1440:
            windows.append((cursor, 1440, 0))
        self.windows = [w for w in windows if w[1] > w[0]]
        self.daily_seconds = [0.0] * len(self.playlists)
        for s, e, seg in self.windows:
            self.daily_seconds[seg] += (e - s) * 60.0

    def _day_start(self, d: date) -> float:
        return datetime.combine(d, dtime(0), self.tz).timestamp()

    def _windows_of_day(self, d: date):
        base = self._day_start(d)
        nxt = self._day_start(d + timedelta(days=1))
        before = [0.0] * len(self.playlists)
        for s, e, seg in self.windows:
            ws, we = base + s * 60, min(base + e * 60, nxt)  # DST-short days end early
            if we > ws:
                days = (d - EPOCH_DATE).days
                yield seg, ws, we, days * self.daily_seconds[seg] + before[seg]
            before[seg] += (e - s) * 60

    def iter_from(self, now: float) -> Iterator[Slot]:
        d = datetime.fromtimestamp(now, self.tz).date()
        first = True
        while True:
            for seg, ws, we, vbase in self._windows_of_day(d):
                if we <= now:
                    continue
                playlist = self.playlists[seg]
                from_t = max(ws, now) if first else ws
                for item, vstart in playlist.iter_from(vbase + (from_t - ws)):
                    start = ws + (vstart - vbase)
                    end = start + item.duration
                    if start >= we:
                        break
                    real_start = max(start, ws)
                    yield Slot(item, real_start, min(end, we), skip=real_start - start)
                first = False
            d += timedelta(days=1)
            first = False

    def current_block(self, now: float) -> int:
        """0 = regular content, n = n-th block (1-based)."""
        for seg, ws, we, _ in self._windows_of_day(datetime.fromtimestamp(now, self.tz).date()):
            if ws <= now < we:
                return seg
        return 0


def make_schedule(channel: Channel, epoch: float = DEFAULT_EPOCH, tz=None) -> Schedule:
    return BlockSchedule(channel, epoch, tz) if channel.blocks else Schedule(channel, epoch)
