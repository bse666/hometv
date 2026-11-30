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

from .breaks import expand, merge_programs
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


WINDOW = 300  # candidates looked at per pick when spacing out repeats


def space_out(items: list[Item], gap: float, max_in_a_row: int, history: dict[int, float] | None = None) -> list[Item]:
    """Reorder so the same video is not repeated within ``gap`` seconds and
    no series runs more than ``max_in_a_row`` times back to back.

    Greedy and best effort: when nothing fits (tiny channels), the video
    that aired longest ago goes next. ``history`` maps media ids to when
    they last ended, relative to the start of ``items`` (negative = before).
    """
    remaining = list(items)
    last = dict(history or {})
    out: list[Item] = []
    t = 0.0
    run_series, run_len = None, 0
    while remaining:
        pick, best, best_score = None, 0, None
        for idx, it in enumerate(remaining[:WINDOW]):
            ended = last.get(it.media_id)
            gap_ok = gap <= 0 or ended is None or t - ended >= gap
            row_ok = max_in_a_row <= 0 or not it.series or it.series != run_series or run_len < max_in_a_row
            if gap_ok and row_ok:
                pick = idx
                break
            score = (row_ok, -(ended if ended is not None else -1e18))
            if best_score is None or score > best_score:
                best, best_score = idx, score
        it = remaining.pop(best if pick is None else pick)
        out.append(it)
        run_len = run_len + 1 if it.series and it.series == run_series else 1
        run_series = it.series
        t += it.duration
        last[it.media_id] = t
    return out


def _fix_head(items: list[Item], history: dict[int, float], gap: float) -> list[Item]:
    """Move videos that would repeat right after the previous loop away from
    the start, swapping them with videos from the middle of the loop. The
    end of the loop stays as it is, so the next loop's check stays valid."""
    items = list(items)
    total = sum(it.duration for it in items)
    if total <= 2 * gap:
        return items

    def starts() -> list[float]:
        return list(itertools.accumulate((it.duration for it in items), initial=0.0))[:-1]

    st = starts()
    i = 0
    while i < len(items) and st[i] < gap:
        it = items[i]
        ended = history.get(it.media_id)
        if ended is not None and st[i] - ended < gap:
            for j in range(i + 1, len(items)):
                if st[j] < gap:
                    continue
                if st[j] + items[j].duration > total - gap:
                    break
                other = items[j]
                o_end = history.get(other.media_id)
                if other.media_id == it.media_id or (o_end is not None and st[i] - o_end < gap):
                    continue
                # The moved video must not land next to another airing of itself.
                if any(x.media_id == it.media_id and abs(st[k] - st[j]) < gap for k, x in enumerate(items)):
                    continue
                items[i], items[j] = other, it
                st = starts()
                break
        i += 1
    return items


class Playlist:
    """One looping playlist on a virtual clock (seconds of air time)."""

    def __init__(self, items: list[Item], order: str, seed: str, no_repeat_hours: float = 0.0, max_in_a_row: int = 0,
                 breaks=None):
        if not items:
            raise ValueError("playlist has no items")
        self.items = items
        self.order = order
        self.seed = seed
        self.gap = max(0.0, no_repeat_hours) * 3600
        self.max_in_a_row = max(0, max_in_a_row)
        self.breaks = breaks
        self.cycle_length = sum(it.duration for it in expand(items, breaks, seed, 0))
        self._cycle = lru_cache(maxsize=8)(self._build_cycle)
        self._base = lru_cache(maxsize=8)(self._build_base)

    @property
    def spaced(self) -> bool:
        return self.order == "shuffle" and (self.gap > 0 or self.max_in_a_row > 0)

    def _build_base(self, cycle: int) -> list[Item]:
        items = list(self.items)
        if self.order == "shuffle":
            random.Random(f"{self.seed}:{cycle}").shuffle(items)
            if self.spaced:
                items = space_out(items, self.gap, self.max_in_a_row)
        return items

    def _build_cycle(self, cycle: int) -> tuple[list[Item], list[float]]:
        items = self._build_base(cycle)
        if self.spaced and self.gap > 0:
            # Look at the end of the previous loop.
            history: dict[int, float] = {}
            t = 0.0
            for it in reversed(self._base(cycle - 1)):
                history.setdefault(it.media_id, -t)  # it ended t seconds before this loop
                t += it.duration
                if t > self.gap:
                    break
            items = _fix_head(items, history, self.gap)
        items = expand(items, self.breaks, self.seed, cycle)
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
        count = len(self._cycle(cycle)[0])
        while True:
            yield self.entry(cycle, i)
            i += 1
            if i == count:
                cycle, i = cycle + 1, 0
                count = len(self._cycle(cycle)[0])  # breaks can differ per loop


class Schedule:
    """A channel without time blocks: one playlist, always on air."""

    def __init__(self, channel: Channel, epoch: float = DEFAULT_EPOCH):
        if not channel.items:
            raise ValueError("channel has no items")
        self.channel = channel
        self.epoch = epoch
        self.playlist = Playlist(channel.sequence or channel.items, channel.order, channel.seed,
                                 getattr(channel, "no_repeat_hours", 0.0), getattr(channel, "max_in_a_row", 0),
                                 getattr(channel, "breaks", None))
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

    def programs(self, start: float, end: float, limit: int = 2000) -> list[Slot]:
        """Like :meth:`between`, but breaks are folded into the programs (for guides)."""
        # Look back so the program whose break is running now is found (breaks are < 1.5 h).
        merged = merge_programs(self.between(start - 5400, end, limit * 4 + 20000))
        return [s for s in merged if s.end > start and s.start < end][:limit]

    def program_at(self, now: float) -> Slot:
        progs = self.programs(now, now + 1, limit=1)
        return progs[0] if progs else self.at(now)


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
            Playlist(b.sequence or b.items, b.order, f"{channel.seed}:block{n}",
                     getattr(channel, "no_repeat_hours", 0.0), getattr(channel, "max_in_a_row", 0),
                     getattr(channel, "breaks", None))
            for n, b in enumerate(channel.blocks)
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
