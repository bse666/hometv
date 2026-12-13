"""Breaks between programs: channel idents, commercials and fillers.

Configured in ``channels.yaml`` at the top level (defaults for every
channel) and per channel (replaces the defaults, ``breaks: off`` turns
them off)::

    breaks:
      ident: [{category: Idents}]       # one short clip before every program
      commercials: [{category: Ads}]    # clips after every program ...
      commercials_count: 2              # ... this many
      fill_to_minutes: 30               # pad so programs start on :00 / :30
      fillers: [{category: Fillers}]    # used for padding (default: commercials)

Everything is decided deterministically from the channel's seed, so the
guide stays right and a restart changes nothing. Clips in a break pool
are not used as programs on that channel.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace
from typing import Any

from .channels import ConfigError, Item, _rules

KINDS = ("ident", "commercial", "filler")
FILL_CHOICES = (0, 15, 30, 60)


@dataclass(frozen=True)
class BreakSpec:
    ident: tuple = ()
    commercials: tuple = ()
    commercials_count: int = 0
    fill_to_minutes: int = 0
    fillers: tuple = ()

    @property
    def rules(self) -> list[dict]:
        return list(self.ident) + list(self.commercials) + list(self.fillers)


OFF = BreakSpec()


@dataclass
class BreakPlan:
    idents: list[Item] = field(default_factory=list)
    commercials: list[Item] = field(default_factory=list)
    fillers: list[Item] = field(default_factory=list)
    count: int = 0
    fill: float = 0.0  # seconds; 0 = no padding

    @property
    def active(self) -> bool:
        return bool(self.idents or (self.commercials and self.count) or (self.fill and self.fillers))


def parse_breaks(raw: Any, where: str) -> BreakSpec | None:
    """None = not set (use the defaults); OFF = explicitly off."""
    if raw is None:
        return None
    if raw is False or raw in ("off", "none"):
        return OFF
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping with ident, commercials, ... or 'off'")
    unknown = set(raw) - {"ident", "commercials", "commercials_count", "fill_to_minutes", "fillers"}
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    try:
        count = int(raw.get("commercials_count", 2 if raw.get("commercials") else 0) or 0)
        fill = int(raw.get("fill_to_minutes", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{where}: commercials_count and fill_to_minutes must be whole numbers") from exc
    if not 0 <= count <= 20:
        raise ConfigError(f"{where}: commercials_count must be between 0 and 20")
    if fill not in FILL_CHOICES:
        raise ConfigError(f"{where}: fill_to_minutes must be one of {', '.join(map(str, FILL_CHOICES))}")
    return BreakSpec(
        ident=tuple(_rules(raw.get("ident"), f"{where} ident")),
        commercials=tuple(_rules(raw.get("commercials"), f"{where} commercials")),
        commercials_count=count, fill_to_minutes=fill,
        fillers=tuple(_rules(raw.get("fillers"), f"{where} fillers")),
    )


def make_plan(spec: BreakSpec | None, rows: list[dict]) -> BreakPlan | None:
    from .channels import matches

    if spec is None or spec == OFF:
        return None

    def pool(rules, kind) -> list[Item]:
        chosen = [m for m in rows if any(matches(r, m) for r in rules)] if rules else []
        return [replace(Item.from_row(m), kind=kind) for m in sorted(chosen, key=lambda m: m["relpath"])]

    plan = BreakPlan(
        idents=pool(spec.ident, "ident"), commercials=pool(spec.commercials, "commercial"),
        fillers=pool(spec.fillers, "filler"), count=spec.commercials_count, fill=spec.fill_to_minutes * 60.0,
    )
    if plan.fill and not plan.fillers:
        plan.fillers = [replace(i, kind="filler") for i in plan.commercials or plan.idents]
    return plan if plan.active else None


def expand(items: list[Item], plan: BreakPlan | None, seed: str, cycle: int) -> list[Item]:
    """Programs with their breaks: [ident] program [commercials] [fillers].

    Without padding, the clips after a program only depend on the program
    (so every loop has the same length); with padding every program slot
    has a fixed length anyway, so the clips change from loop to loop.
    """
    if plan is None:
        return list(items)
    out: list[Item] = []
    seen: dict[int, int] = {}
    max_ident = max((i.duration for i in plan.idents), default=0.0)
    for it in items:
        k = seen.get(it.media_id, 0)
        seen[it.media_id] = k + 1
        rng = random.Random(f"{seed}:break:{it.media_id}:{k}:{cycle if plan.fill else ''}")
        pre = [rng.choice(plan.idents)] if plan.idents else []
        post = [rng.choice(plan.commercials) for _ in range(plan.count)] if plan.commercials else []
        if plan.fill:
            slot = math.ceil((it.duration + max_ident) / plan.fill - 1e-9) * plan.fill
            room = slot - it.duration - sum(c.duration for c in pre)
            kept, used = [], 0.0
            for c in post:  # commercials that do not fit are dropped
                if used + c.duration <= room:
                    kept.append(c)
                    used += c.duration
            post = kept
            left = room - used
            guard = 0
            while left > 0.5 and plan.fillers and guard < 500:
                c = rng.choice(plan.fillers)
                if c.duration > left:
                    c = replace(c, duration=left)  # the last filler is cut, like on TV
                post.append(c)
                left -= c.duration
                guard += 1
        out += pre + [it] + post
    return out


def merge_programs(slots) -> list:
    """Guide view: breaks belong to the program around them.

    An ident is shown as the start of the following program, commercials
    and fillers as the end of the previous one.
    """
    from .schedule import Slot

    out = []
    pending_start = None
    for s in slots:
        kind = getattr(s.item, "kind", "program")
        if kind in ("program", "off_air"):
            start = pending_start if pending_start is not None else s.start
            out.append(Slot(s.item, start, s.end, s.skip))
            pending_start = None
        elif kind == "ident":
            if pending_start is None:
                pending_start = s.start
        elif out:
            last = out[-1]
            out[-1] = Slot(last.item, last.start, s.end, last.skip)
        elif pending_start is None:
            pending_start = s.start
    return out
