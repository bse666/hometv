from hometv.channels import Channel, Item
from hometv.schedule import Schedule


def chan(durations, order="sequential"):
    items = [Item(media_id=i, path=f"/m/{i}", relpath=f"{i}.mkv", title=str(i), duration=d) for i, d in enumerate(durations)]
    return Channel(number=1, name="Test", items=items, order=order)


def test_position_follows_the_clock():
    s = Schedule(chan([100, 50, 30]), epoch=1000)
    slot = s.at(1000 + 120)
    assert (slot.item.media_id, slot.start, slot.end, slot.offset(1120)) == (1, 1100, 1150, 20)
    # Loops after 180 s.
    assert s.at(1000 + 180 + 5).item.media_id == 0
    assert s.at(1000 + 180 * 1000 + 160).item.media_id == 2
    # Before the epoch still works.
    assert s.at(1000 - 10).item.media_id == 2


def test_slots_are_contiguous():
    s = Schedule(chan([100, 50, 30]), epoch=0)
    slots = s.between(50, 50 + 1000)
    assert slots[0].start == 0
    for a, b in zip(slots, slots[1:]):
        assert abs(a.end - b.start) < 1e-6
    assert slots[-1].start < 1050 <= slots[-1].end


def test_shuffle_is_deterministic_and_changes_per_cycle():
    c = chan([10] * 20, order="shuffle")
    a, b = Schedule(c, epoch=0), Schedule(c, epoch=0)
    first = [a.at(t).item.media_id for t in range(5, 200, 10)]
    assert first == [b.at(t).item.media_id for t in range(5, 200, 10)]
    assert sorted(first) == list(range(20))
    second = [a.at(200 + t).item.media_id for t in range(5, 200, 10)]
    assert sorted(second) == list(range(20)) and second != first


def test_between_limit():
    s = Schedule(chan([1, 1]), epoch=0)
    assert len(s.between(0, 10_000, limit=50)) == 50


from datetime import datetime, timedelta, timezone

from hometv.channels import Block
from hometv.schedule import BlockSchedule, make_schedule

UTC = timezone.utc


def _items(prefix, n, dur):
    return [Item(media_id=i, path=f"/m/{prefix}{i}", relpath=f"{prefix}{i}.mkv", title=f"{prefix}{i}", duration=dur)
            for i in range(n)]


def ts(day, hh, mm=0):
    return datetime(2026, 1, day, hh, mm, tzinfo=UTC).timestamp()


def block_channel():
    ch = chan([1700] * 4)  # regular: four ~28-min shows (not aligned to the hour)
    ch.blocks = [Block(start=6 * 60, end=8 * 60, items=_items("c", 3, 600), order="sequential")]  # cartoons 06-08
    return ch


def test_make_schedule_picks_type():
    assert type(make_schedule(chan([10]))) is Schedule
    assert isinstance(make_schedule(block_channel(), tz=UTC), BlockSchedule)


def test_block_plays_in_its_window_only():
    s = BlockSchedule(block_channel(), tz=UTC)
    assert s.at(ts(5, 6, 5)).item.relpath.startswith("c")
    assert s.at(ts(5, 7, 59)).item.relpath.startswith("c")
    assert not s.at(ts(5, 8, 0)).item.relpath.startswith("c")
    assert not s.at(ts(5, 5, 59)).item.relpath.startswith("c")
    assert s.current_block(ts(5, 6, 30)) == 1 and s.current_block(ts(5, 12)) == 0


def test_programs_are_cut_at_window_edges_and_contiguous():
    s = BlockSchedule(block_channel(), tz=UTC)
    slots = s.between(ts(5, 5, 0), ts(5, 9, 0))
    for a, b in zip(slots, slots[1:]):
        assert abs(a.end - b.start) < 1e-6
    assert any(sl.end == ts(5, 6) for sl in slots) and any(sl.start == ts(5, 8) for sl in slots)
    first_after = next(sl for sl in slots if sl.start == ts(5, 8))
    assert first_after.offset(first_after.start) == first_after.skip


def test_block_continues_next_day_where_it_stopped():
    s = BlockSchedule(block_channel(), tz=UTC)
    # Block gets 2 h/day, playlist is 30 min -> 4 loops a day, so day 2 starts where day 1's air time left off.
    a, b = s.at(ts(5, 6, 0) + 1), s.at(ts(6, 6, 0) + 1)
    assert (a.item.relpath, round(a.offset(ts(5, 6, 0) + 1))) == (b.item.relpath, round(b.offset(ts(6, 6, 0) + 1)))
    # Regular content's clock does not run during the block: right after 08:00 it continues from 05:59:59.
    before = s.at(ts(5, 6) - 1)
    after = s.at(ts(5, 8))
    assert after.item.relpath == before.item.relpath
    assert abs(after.offset(ts(5, 8)) - before.offset(ts(5, 6) - 1) - 1) < 1e-3


def test_block_across_midnight():
    ch = chan([1800] * 2)
    ch.blocks = [Block(start=23 * 60, end=60, items=_items("n", 2, 900), order="sequential")]
    s = BlockSchedule(ch, tz=UTC)
    assert s.at(ts(5, 23, 30)).item.relpath.startswith("n")
    assert s.at(ts(6, 0, 30)).item.relpath.startswith("n")
    assert not s.at(ts(6, 1, 0)).item.relpath.startswith("n")
