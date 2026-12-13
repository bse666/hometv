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
import math
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from functools import lru_cache
from typing import Callable, Iterator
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
EDF_WINDOW = 60  # further candidates checked for urgency once one fits
HORIZON = 3 * 3600.0  # a video is urgent when another channel blocks it this soon


def space_out(items: list[Item], gap: float, max_in_a_row: int, history: dict[int, float] | None = None,
              conflict: Callable[[Item, float], bool] | None = None) -> list[Item]:
    """Reorder so the same video is not repeated within ``gap`` seconds and
    no series runs more than ``max_in_a_row`` times back to back.

    Greedy and best effort: when nothing fits (tiny channels), the video
    that aired longest ago goes next. ``history`` maps media ids to when
    they last ended, relative to the start of ``items`` (negative = before).
    ``conflict(item, t)`` says whether a video starting ``t`` seconds into
    ``items`` would clash with another channel; such videos are put off.
    """
    remaining = list(items)
    last = dict(history or {})
    check = getattr(conflict, "check", None)
    if conflict is not None and check is None:
        check = lambda it, t: None if conflict(it, t) else math.inf  # noqa: E731
    horizon = HORIZON
    out: list[Item] = []
    t = 0.0
    run_series, run_len = None, 0
    while remaining:
        pick, best, best_score = None, 0, None
        urgent, edf_end = None, WINDOW
        for idx, it in enumerate(remaining[:WINDOW]):
            if idx >= edf_end:
                break
            ended = last.get(it.media_id)
            gap_ok = gap <= 0 or ended is None or t - ended >= gap
            row_ok = max_in_a_row <= 0 or not it.series or it.series != run_series or run_len < max_in_a_row
            left = check(it, t) if check else math.inf
            free = left is not None
            if gap_ok and row_ok and free:
                if not check:
                    pick = idx
                    break
                # Earliest deadline first for videos that are about to be
                # blocked by another channel (looking a bit further ahead).
                if pick is None:
                    pick, edf_end = idx, idx + EDF_WINDOW
                if left < horizon and (urgent is None or left < urgent):
                    urgent, pick = left, idx
                continue
            score = (free, row_ok, -(ended if ended is not None else -1e18))
            if best_score is None or score > best_score:
                best, best_score = idx, score
        it = remaining.pop(best if pick is None else pick)
        out.append(it)
        run_len = run_len + 1 if it.series and it.series == run_series else 1
        run_series = it.series
        t += it.duration
        last[it.media_id] = t
    return out


def _repair(items: list[Item], conflict: Callable[[Item, float], bool], gap: float, max_in_a_row: int) -> list[Item]:
    """Second pass after :func:`space_out`: a video that still clashes with
    another channel (usually near the end of the loop, where the greedy
    pass runs out of choices) swaps places with a video of about the same
    length from elsewhere in the loop, when both fit there."""
    items = list(items)
    starts = list(itertools.accumulate((it.duration for it in items), initial=0.0))[:-1]

    def own_ok(it: Item, pos: int, skip: int) -> bool:
        if gap > 0 and any(k != skip and k != pos and x.media_id == it.media_id and abs(starts[k] - starts[pos]) < gap
                           for k, x in enumerate(items)):
            return False
        if max_in_a_row > 0 and it.series:
            run, k = 1, pos - 1
            while k >= 0 and items[k].series == it.series and k != skip:
                run, k = run + 1, k - 1
            k = pos + 1
            while k < len(items) and items[k].series == it.series and k != skip:
                run, k = run + 1, k + 1
            if run > max_in_a_row:
                return False
        return True

    for i, it in enumerate(items):
        if not conflict(it, starts[i]):
            continue
        for j, other in enumerate(items):
            if j == i or other.content == it.content or abs(other.duration - it.duration) > 120:
                continue
            if conflict(other, starts[i]) or conflict(it, starts[j]):
                continue
            if not (own_ok(other, i, j) and own_ok(it, j, i)):
                continue
            items[i], items[j] = other, it
            break
    return items


def _fix_head(items: list[Item], history: dict[int, float], gap: float,
              conflict: Callable[[Item, float], bool] | None = None) -> list[Item]:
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
                if conflict is not None and (conflict(other, st[i]) or conflict(it, st[j])):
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
        # Set by avoid(): other channels' airings to keep away from.
        self.clock: Callable[[float], float] | None = None
        self.busy: "Airings | None" = None
        self.across = 0.0
        self._reset()

    def _reset(self) -> None:
        self._cycle = lru_cache(maxsize=8)(self._build_cycle)
        self._base = lru_cache(maxsize=8)(self._build_base)

    def avoid(self, clock: Callable[[float], float], busy, gap: float) -> None:
        """Keep this playlist's videos away from airings elsewhere.

        ``clock`` turns the playlist's virtual time into real time,
        ``busy`` holds the other channels' airings, and ``gap`` is the
        distance to keep (seconds).
        Only shuffled playlists can move videos around; reordering a loop
        never changes its length, so the schedule stays a pure function of
        the clock.
        """
        if self.order != "shuffle" or gap <= 0:
            return
        self.clock, self.busy, self.across = clock, busy, gap
        self._reset()

    @property
    def avoiding(self) -> bool:
        return self.busy is not None

    @property
    def spaced(self) -> bool:
        return self.order == "shuffle" and (self.gap > 0 or self.max_in_a_row > 0)

    def _conflict(self, cycle: int) -> Callable[[Item, float], bool]:
        length = self.cycle_length
        v0 = cycle * length
        programs = sum(it.duration for it in self.items)
        scale = length / programs if programs else 1.0  # room for breaks
        gap = self.across
        airings = self.busy
        memo: list = [None, 0.0]

        def at(t: float) -> float:
            if memo[0] != t:
                memo[0], memo[1] = t, self.clock(v0 + t * scale)
            return memo[1]

        def check(it: Item, t: float) -> float | None:
            """None = clashes with another channel; else the seconds left
            before another channel blocks it (inf = no hurry)."""
            start = at(t)
            return airings.check(it.content, start, start + it.duration * scale, gap)

        def conflict(it: Item, t: float) -> bool:
            return check(it, t) is None

        conflict.check = check  # type: ignore[attr-defined]
        return conflict

    def _build_base(self, cycle: int) -> list[Item]:
        items = list(self.items)
        if self.order == "shuffle":
            random.Random(f"{self.seed}:{cycle}").shuffle(items)
            if self.spaced or self.avoiding:
                conflict = self._conflict(cycle) if self.avoiding else None
                items = space_out(items, self.gap, self.max_in_a_row, conflict=conflict)
                if conflict is not None:
                    items = _repair(items, conflict, self.gap, self.max_in_a_row)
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
            items = _fix_head(items, history, self.gap, self._conflict(cycle) if self.avoiding else None)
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
        self.playlists = [self.playlist]

    @property
    def adapts(self) -> bool:
        """Whether the order of programs can bend around other channels."""
        return any(p.order == "shuffle" for p in self.playlists)

    def real_time(self, segment: int, v: float) -> float:
        """Real time at which playlist ``segment`` reaches virtual time ``v``."""
        return self.epoch + v

    def avoid(self, busy, gap: float) -> None:
        for n, p in enumerate(self.playlists):
            p.avoid(lambda v, n=n: self.real_time(n, v), busy, gap)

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
                     None if getattr(b, "off_air", False) else getattr(channel, "breaks", None))
            for n, b in enumerate(channel.blocks)
        ]
        # Daily windows as (start_min, end_min, segment), covering 0..1440.
        # Overlapping blocks: the one that starts earlier wins, and off-air
        # times (test card) win over everything.
        marks: list[tuple[int, int, int]] = []
        for n, b in enumerate(channel.blocks, start=1):
            marks += [(b.start, b.end, n)] if b.start < b.end else [(b.start, 1440, n), (0, b.end, n)]
        off_air = {n for n, b in enumerate(channel.blocks, start=1) if getattr(b, "off_air", False)}
        owner = [0] * 1440
        # Paint the last mark first, so the earliest one ends up on top.
        for s, e, seg in sorted(marks, key=lambda m: (m[2] not in off_air, m), reverse=True):
            owner[s:e] = [seg] * (e - s)
        windows = []
        for minute, seg in enumerate(owner):
            if windows and windows[-1][2] == seg:
                windows[-1] = (windows[-1][0], minute + 1, seg)
            else:
                windows.append((minute, minute + 1, seg))
        self.windows = [w for w in windows if w[1] > w[0]]
        self.daily_seconds = [0.0] * len(self.playlists)
        for s, e, seg in self.windows:
            self.daily_seconds[seg] += (e - s) * 60.0

    def real_time(self, segment: int, v: float) -> float:
        per_day = self.daily_seconds[segment]
        if per_day <= 0:
            return self.epoch
        days = int(v // per_day)
        d = EPOCH_DATE + timedelta(days=days)
        last = self._day_start(d)
        for seg, ws, we, vbase in self._windows_of_day(d):
            if seg != segment:
                continue
            if v < vbase + (we - ws):
                return ws + max(0.0, v - vbase)
            last = we
        return last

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


def coordinate(schedules: list[Schedule]) -> None:
    """Keep the same video off two channels at the same time.

    Channels whose order cannot bend (interleave, sequential) go first,
    then shuffled channels by number. Each shuffled channel steers its
    videos clear of everything before it, by its ``no_repeat_across_hours``
    (copies of the same file under other paths count as the same video).
    Best effort: when a channel has nothing else left to play, it repeats.
    """
    ordered = sorted(schedules, key=lambda s: (s.adapts, s.channel.number))
    for n, sched in enumerate(ordered):
        gap = float(getattr(sched.channel, "no_repeat_across_hours", 0.0) or 0.0) * 3600
        if n == 0 or gap <= 0 or not sched.adapts:
            continue
        sched.avoid(Airings(ordered[:n], gap), gap)


class Airings:
    """What other channels air when, looked up in cached time buckets."""

    BUCKET = 6 * 3600.0
    REACH = 6 * 3600.0  # programs up to this long are checked over their whole length

    def __init__(self, schedules: list[Schedule], gap: float):
        self.schedules = schedules
        self.gap = gap
        self._bucket = lru_cache(maxsize=512)(self._build)

    def _build(self, b: int) -> dict[int, tuple[list[float], list[float]]]:
        lo, hi = b * self.BUCKET - self.gap, (b + 1) * self.BUCKET + self.REACH + self.gap
        spans: dict[int, list[tuple[float, float]]] = {}
        for sched in self.schedules:
            for slot in sched.iter_from(lo):
                if slot.start >= hi:
                    break
                if getattr(slot.item, "kind", "program") == "program":
                    spans.setdefault(slot.item.content, []).append((slot.start, slot.end))
        # Start times and the running maximum of end times, for bisecting.
        return {c: ([a for a, _ in sorted(v)], list(itertools.accumulate((e for _, e in sorted(v)), max)))
                for c, v in spans.items()}

    def check(self, content: int, start: float, end: float, gap: float) -> float | None:
        """None = ``content`` airs elsewhere within ``gap`` of [start, end);
        else seconds left before it does (inf = not soon)."""
        found = self._bucket(int(start // self.BUCKET)).get(content)
        if found is None:
            return math.inf
        starts, ends = found
        i = bisect.bisect_left(starts, end + gap)
        if i and ends[i - 1] > start - gap:
            return None
        return starts[i] - gap - end if i < len(starts) else math.inf
