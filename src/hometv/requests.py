"""Requests ("Wunschsendung"): order a video for a time on a request channel.

A channel with ``requests: true`` keeps playing its normal content, but
an ordered video takes over its time slot. Orders are stored in SQLite,
so they survive restarts.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Iterator

from . import db
from .channels import Item
from .schedule import Schedule, Slot

KEEP_SECONDS = 86400  # finished requests stay visible for a day


class RequestError(ValueError):
    pass


class RequestConflict(RequestError):
    """The slot is taken; ``suggested`` is the next start where the video fits."""

    def __init__(self, message: str, suggested: float):
        super().__init__(message)
        self.suggested = suggested


def _next_minute(t: float) -> float:
    return math.ceil(t / 60) * 60


@dataclass(frozen=True)
class Request:
    id: int
    channel: int
    item: Item
    start: float

    @property
    def end(self) -> float:
        return self.start + self.item.duration

    def as_dict(self) -> dict:
        return {"id": self.id, "channel": self.channel, "media_id": self.item.media_id,
                "title": self.item.display_title, "start": self.start, "end": self.end}


class RequestStore:
    def __init__(self, conn):
        self.conn = conn
        self.lock = threading.Lock()
        self.version = 0
        self._cache: dict[int, list[Request]] | None = None

    def _load(self) -> dict[int, list[Request]]:
        if self._cache is None:
            out: dict[int, list[Request]] = {}
            for r in db.list_requests(self.conn, 0):  # old ones are pruned at start and on add
                m = db.get_media(self.conn, r["media_id"])
                if not m or m.get("error") or not m.get("duration"):
                    continue
                out.setdefault(r["channel"], []).append(Request(r["id"], r["channel"], Item.from_row(m), r["start"]))
            for lst in out.values():
                lst.sort(key=lambda q: q.start)
            self._cache = out
        return self._cache

    def for_channel(self, channel: int) -> list[Request]:
        with self.lock:
            return list(self._load().get(channel, []))

    def all(self) -> list[Request]:
        with self.lock:
            return sorted((q for lst in self._load().values() for q in lst), key=lambda q: q.start)

    def add(self, channel: int, media_id: int, start: float, now: float | None = None) -> Request:
        now = time.time() if now is None else now
        m = db.get_media(self.conn, media_id)
        if not m or m.get("error") or not m.get("duration"):
            raise RequestError("video not found")
        start = max(start, now) if start > now - 60 else start
        if start < now - 1:
            raise RequestError("start is in the past")
        item = Item.from_row(m)
        with self.lock:
            db.prune_requests(self.conn, now - KEEP_SECONDS)
            self._cache = None
            orders = self._load().get(channel, [])
            for q in orders:
                if start < q.end and q.start < start + item.duration:
                    raise RequestConflict(f"overlaps with {q.item.display_title}",
                                          next_free(orders, start, item.duration))
            rid = db.add_request(self.conn, channel, media_id, start)
            self._cache = None
            self.version += 1
        return Request(rid, channel, item, start)

    def suggest(self, channel: int, media_id: int, start: float) -> tuple[str, float] | None:
        """For a clashing order: the title in the way and the next free start, or None if it fits."""
        m = db.get_media(self.conn, media_id)
        if not m or not m.get("duration"):
            return None
        duration = float(m["duration"])
        orders = self.for_channel(channel)
        clash = next((q for q in orders if start < q.end and q.start < start + duration), None)
        return (clash.item.display_title, next_free(orders, start, duration)) if clash else None

    def delete(self, request_id: int) -> bool:
        with self.lock:
            ok = db.delete_request(self.conn, request_id)
            self._cache = None
            self.version += 1
        return ok

    def prune(self) -> None:
        with self.lock:
            db.prune_requests(self.conn, time.time() - KEEP_SECONDS)
            self._cache = None


def next_free(orders: list[Request], start: float, duration: float) -> float:
    """Earliest time at or after ``start`` where ``duration`` seconds fit between ``orders``.

    Pushed-back starts land on the next full minute, so the suggestion reads
    as a clean clock time and never cuts into the previous order.
    """
    t = start
    for q in sorted(orders, key=lambda q: q.start):
        if t < q.end and q.start < t + duration:
            t = _next_minute(q.end)
    return t


class RequestSchedule:
    """A channel's schedule with requested videos laid over it.

    The regular programme keeps running on its own clock underneath, like
    a broadcaster interrupting the schedule for a special.
    """

    at = Schedule.at
    between = Schedule.between
    programs = Schedule.programs
    program_at = Schedule.program_at

    def __init__(self, base: Schedule, store: RequestStore):
        self.base = base
        self.store = store

    def __getattr__(self, name):
        return getattr(self.base, name)

    def iter_from(self, now: float) -> Iterator[Slot]:
        orders = [q for q in self.store.for_channel(self.base.channel.number) if q.end > now]
        t = now
        while True:
            nxt = orders[0] if orders else None
            if nxt and nxt.start <= t:
                orders.pop(0)
                yield Slot(nxt.item, nxt.start, nxt.end, 0.0)
                t = nxt.end
                continue
            for s in self.base.iter_from(t):
                start = max(s.start, t)
                skip = s.skip + (start - s.start)
                if nxt and s.end > nxt.start:
                    if nxt.start > start:
                        yield Slot(s.item, start, nxt.start, skip)
                    t = nxt.start
                    break
                yield Slot(s.item, start, s.end, skip)
            else:  # pragma: no cover - base schedules never end
                return
