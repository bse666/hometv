"""Deterministic, always-running schedules.

A channel's playlist loops forever from a fixed epoch. Which video
plays and at which second therefore follows from the clock alone: no
background process is needed, and tuning in at any time lands exactly
where "live TV" would be.
"""

from __future__ import annotations

import bisect
import itertools
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Iterator

from .channels import Channel, Item

# Every channel's loop starts here unless configured otherwise.
DEFAULT_EPOCH = datetime(2024, 1, 1, 6, 0, tzinfo=timezone.utc).timestamp()


@dataclass(frozen=True)
class Slot:
    item: Item
    start: float  # unix time
    end: float

    def offset(self, now: float) -> float:
        return max(0.0, min(now - self.start, self.item.duration))


class Schedule:
    def __init__(self, channel: Channel, epoch: float = DEFAULT_EPOCH):
        if not channel.items:
            raise ValueError("channel has no items")
        self.channel = channel
        self.epoch = epoch
        self.cycle_length = sum(it.duration for it in channel.items)
        self._cycle = lru_cache(maxsize=8)(self._build_cycle)

    def _build_cycle(self, cycle: int) -> tuple[list[Item], list[float]]:
        items = list(self.channel.items)
        if self.channel.order == "shuffle":
            random.Random(f"{self.channel.seed}:{cycle}").shuffle(items)
        starts = list(itertools.accumulate((it.duration for it in items), initial=0.0))[:-1]
        return items, starts

    def _locate(self, now: float) -> tuple[int, int]:
        cycle, pos = divmod(now - self.epoch, self.cycle_length)
        _, starts = self._cycle(int(cycle))
        return int(cycle), bisect.bisect_right(starts, pos) - 1

    def _slot(self, cycle: int, i: int) -> Slot:
        items, starts = self._cycle(cycle)
        start = self.epoch + cycle * self.cycle_length + starts[i]
        return Slot(items[i], start, start + items[i].duration)

    def at(self, now: float) -> Slot:
        return self._slot(*self._locate(now))

    def iter_from(self, now: float) -> Iterator[Slot]:
        """The slot playing at ``now`` and every slot after it."""
        cycle, i = self._locate(now)
        count = len(self.channel.items)
        while True:
            yield self._slot(cycle, i)
            i += 1
            if i == count:
                cycle, i = cycle + 1, 0

    def between(self, start: float, end: float, limit: int = 2000) -> list[Slot]:
        """Slots overlapping [start, end), at most ``limit`` of them."""
        out = []
        for slot in self.iter_from(start):
            if slot.start >= end or len(out) >= limit:
                break
            out.append(slot)
        return out
