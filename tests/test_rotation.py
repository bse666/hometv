import pytest

from hometv.channels import Channel, ConfigError, Item, build, order_items, parse_config
from hometv.schedule import Schedule, make_schedule, space_out


def it(i, series=None, minutes=30):
    return Item(media_id=i, path=f"/m/{i}", relpath=f"{i:03d}.mkv", title=str(i), duration=minutes * 60.0, series=series)


def test_weighted_interleave_spreads_heavy_series():
    a = [it(i, "A") for i in range(1, 4)]
    b = [it(i, "B") for i in range(11, 14)]
    seq = order_items(a + b, "interleave", {1: 2, 2: 2, 3: 2})
    ids = [x.media_id for x in seq]
    assert len(ids) == 9 and ids.count(1) == 2 and ids.count(11) == 1
    assert ids[:3] == [1, 11, 2]  # A gets two turns per round, B one
    assert all(x != y for x, y in zip(ids, ids[1:]))


def test_weighted_sequential_repeats_in_passes():
    items = [it(1), it(2), it(3)]
    assert [x.media_id for x in order_items(items, "sequential", {2: 3})] == [1, 2, 3, 2, 2]


def test_space_out_avoids_repeats_and_runs():
    items = [it(1), it(1), it(2), it(3), it(4), it(5)]
    out = space_out(items, gap=2 * 3600, max_in_a_row=0)
    pos = [i for i, x in enumerate(out) if x.media_id == 1]
    assert pos[1] - pos[0] >= 5  # four other 30-min videos in between = 2 h
    series = [it(i, "S") for i in range(1, 7)] + [it(i, None) for i in range(10, 14)]
    run = space_out(series, gap=0, max_in_a_row=2)
    longest = cur = 0
    for x, y in zip(run, run[1:]):
        cur = cur + 1 if x.series == y.series == "S" else 0
        longest = max(longest, cur)
    assert longest <= 1  # at most 2 in a row


def _repeats_within(slots, hours):
    last, bad = {}, 0
    for s in slots:
        prev = last.get(s.item.media_id)
        if prev is not None and s.start - prev < hours * 3600:
            bad += 1
        last[s.item.media_id] = s.end
    return bad


def test_shuffle_with_no_repeat_keeps_gap_over_many_loops():
    items = [it(i, minutes=30) for i in range(40)]  # 20 h loop
    plain = Channel(number=1, name="P", items=items, order="shuffle")
    guarded = Channel(number=1, name="P", items=items, order="shuffle", no_repeat_hours=6)
    span = 0, 20 * 3600 * 30
    assert _repeats_within(Schedule(plain, epoch=0).between(*span), 6) > 0
    assert _repeats_within(Schedule(guarded, epoch=0).between(*span), 6) == 0
    # Deterministic: the same schedule after a "restart".
    a = [s.item.media_id for s in Schedule(guarded, epoch=0).between(0, 3 * 86400)]
    b = [s.item.media_id for s in Schedule(guarded, epoch=0).between(0, 3 * 86400)]
    assert a == b


def test_weights_and_options_from_config():
    text = """
defaults: {no_repeat_hours: 6}
channels:
  - number: 1
    name: Mix
    order: shuffle
    max_in_a_row: 2
    include: [{category: Series}]
    weights:
      - when: {series: "Show A"}
        weight: 3
"""
    spec = parse_config(text)[0]
    assert spec.no_repeat_hours == 6 and spec.max_in_a_row == 2 and spec.weights == [({"series": "Show A"}, 3)]
    media = [{"id": i, "path": f"/m/{i}", "relpath": f"Series/{i}.mkv", "title": str(i), "duration": 1800.0,
              "category": "Series", "series": "Show A" if i < 3 else "Show B"} for i in range(6)]
    ch = build([spec], media)[0]
    assert len(ch.items) == 6 and len(ch.sequence) == 3 * 3 + 3
    sched = make_schedule(ch)
    assert sched.cycle_length == 12 * 1800
    with pytest.raises(ConfigError, match="between 1 and 10"):
        parse_config(text.replace("weight: 3", "weight: 30"))
    with pytest.raises(ConfigError, match="no_repeat_hours"):
        parse_config(text.replace("no_repeat_hours: 6", "no_repeat_hours: lots"))
