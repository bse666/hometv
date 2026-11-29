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
