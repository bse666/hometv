import pytest

from hometv.breaks import OFF, expand, make_plan, merge_programs, parse_breaks
from hometv.channels import ConfigError, build, parse_config
from hometv.schedule import Schedule


def row(i, category, seconds, series=None):
    return {"id": i, "path": f"/m/{i}", "relpath": f"{category}/{i}.mkv", "title": f"{category}{i}",
            "duration": float(seconds), "category": category, "series": series}


MEDIA = ([row(i, "Series", 22 * 60 + i * 7) for i in range(1, 6)]
         + [row(20 + i, "Ads", 20 + i * 5) for i in range(4)]
         + [row(30, "Idents", 4.0), row(31, "Idents", 6.0)])

CONFIG = """
breaks:
  ident: [{category: Idents}]
  commercials: [{category: Ads}]
  commercials_count: 2
channels:
  - number: 1
    name: Shows
    order: shuffle
    include: [{}]
  - number: 2
    name: Aligned
    include: [{category: Series}]
    breaks:
      commercials: [{category: Ads}]
      fill_to_minutes: 30
  - number: 3
    name: Plain
    include: [{category: Series}]
    breaks: off
"""


def test_parse_breaks():
    assert parse_breaks(None, "x") is None and parse_breaks("off", "x") == OFF
    spec = parse_breaks({"commercials": [{"category": "Ads"}]}, "x")
    assert spec.commercials_count == 2  # default when commercials are set
    with pytest.raises(ConfigError, match="fill_to_minutes"):
        parse_breaks({"fill_to_minutes": 20}, "x")
    with pytest.raises(ConfigError, match="unknown"):
        parse_breaks({"adverts": []}, "x")


def test_break_clips_are_not_programs_and_defaults_apply():
    shows, aligned, plain = build(parse_config(CONFIG), MEDIA)
    assert {i.category for i in shows.items} == {"Series"}  # ads/idents excluded although include: [{}]
    assert shows.breaks and len(shows.breaks.idents) == 2 and shows.breaks.count == 2
    assert aligned.breaks.idents == [] and aligned.breaks.fill == 1800
    assert plain.breaks is None


def test_expand_ident_program_commercials():
    shows = build(parse_config(CONFIG), MEDIA)[0]
    seq = expand(shows.items, shows.breaks, "seed", 0)
    kinds = [i.kind for i in seq]
    assert kinds[:4] == ["ident", "program", "commercial", "commercial"] and len(seq) == 4 * len(shows.items)
    # Same breaks in every loop, so the loop length is constant.
    assert [i.media_id for i in seq] == [i.media_id for i in expand(shows.items, shows.breaks, "seed", 5)]


def test_fill_to_half_hours_starts_programs_on_the_grid():
    aligned = build(parse_config(CONFIG), MEDIA)[1]
    sched = Schedule(aligned, epoch=0)
    programs = [s for s in sched.between(0, 6 * 3600) if s.item.kind == "program"]
    assert programs and all(s.start % 1800 == 0 for s in programs)
    loop = sched.cycle_length
    assert loop % 1800 == 0
    # Different filler choice per loop, same timing.
    a = [(s.item.media_id, s.start - 0) for s in sched.between(0, loop)]
    b = [(s.item.media_id, s.start - loop) for s in sched.between(loop, 2 * loop)]
    assert [x for x in a if x[0] < 20] == [x for x in b if x[0] < 20]
    # Walking across many loops works although each loop has other fillers.
    assert len(sched.between(0, 40 * loop, limit=100000)) > 40 * 5


def test_guide_folds_breaks_into_programs():
    shows = build(parse_config(CONFIG), MEDIA)[0]
    sched = Schedule(shows, epoch=0)
    raw = sched.between(0, 4 * 3600)
    merged = merge_programs(raw)
    assert all(s.item.kind == "program" for s in merged)
    assert all(a.end == b.start for a, b in zip(merged, merged[1:]))  # no gaps in the guide
    mid_break = next(s for s in raw if s.item.kind == "commercial" and s.start > 3600)
    assert sched.program_at(mid_break.start + 1).item.kind == "program"
