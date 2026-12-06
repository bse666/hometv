import sqlite3
import time

import pytest

from hometv import db
from hometv.channels import ChannelSpec, ConfigError, build, parse_config
from hometv.duplicates import fingerprint, groups, mark_duplicates, one_copy_each
from hometv.schedule import coordinate, make_schedule


def row(i, title=None, minutes=30.0, **kw):
    return {"id": i, "path": f"/m/{i}.mkv", "relpath": kw.pop("relpath", f"Lib/{i:03d}.mkv"),
            "title": title or f"Video {i}", "duration": minutes * 60, "category": kw.pop("category", "Lib"), **kw}


def test_fingerprint_same_bytes_same_print(tmp_path):
    a, b, c = tmp_path / "a.mkv", tmp_path / "b.mp4", tmp_path / "c.mkv"
    data = bytes(range(256)) * 2000
    a.write_bytes(data)
    b.write_bytes(data)
    c.write_bytes(data[:-1] + b"x")
    assert fingerprint(a) == fingerprint(b) != fingerprint(c)
    assert fingerprint(tmp_path / "missing") is None


def test_groups_by_episode_film_and_fingerprint():
    media = [
        row(1, "Pilot", series="Star Trek", season=1, episode=1, height=576),
        row(2, "Pilot", series="star.trek", season=1, episode=1, height=1080, minutes=30.5),  # other copy
        row(3, "Pilot", series="Star Trek", season=1, episode=2),  # other episode
        row(4, "Alien", year=1979, minutes=117),
        row(5, "ALIEN", year=1979, minutes=116),
        row(6, "Alien", year=1979, minutes=137),  # director's cut: different length
        row(7, "Alien", year=1986, minutes=117),  # other film
        row(8, "Home video", fingerprint="abc"),
        row(9, "Home video copy", fingerprint="abc"),
        row(10, "Intro"), row(11, "Intro"),  # no year, no episode: not guessed
    ]
    found = [[m["id"] for m in g] for g in groups(media)]
    assert found == [[2, 1], [4, 5], [8, 9]]  # best copy (taller picture) first
    marked = {m["id"]: m["content_id"] for m in mark_duplicates(media)}
    assert marked[1] == marked[2] == 1 and marked[3] == 3 and marked[9] == 8
    assert [m["id"] for m in one_copy_each(mark_duplicates(media))] == [2, 3, 4, 6, 7, 8, 10, 11]


def test_channels_play_one_copy_unless_keep():
    media = [row(1, "Pilot", series="S", season=1, episode=1), row(2, "Pilot", series="S", season=1, episode=1),
             row(3, "Other", series="S", season=1, episode=2)]
    skip, keep = build([ChannelSpec(1, "A", include=[{}]), ChannelSpec(2, "B", include=[{}], duplicates="keep")], media)
    assert sorted(it.media_id for it in skip.items) == [1, 3]
    assert sorted(it.media_id for it in keep.items) == [1, 2, 3]
    assert {it.content for it in keep.items} == {1, 3}


def test_config_options():
    specs = parse_config("channels:\n- {number: 1, include: [{}]}\n"
                         "- {number: 2, include: [{}], no_repeat_across_hours: 0, duplicates: keep}\n")
    assert (specs[0].no_repeat_across_hours, specs[0].duplicates) == (3.0, "skip")
    assert (specs[1].no_repeat_across_hours, specs[1].duplicates) == (0.0, "keep")
    specs = parse_config("defaults: {no_repeat_across_hours: 6}\nchannels:\n- {number: 1, include: [{}]}\n")
    assert specs[0].no_repeat_across_hours == 6.0
    with pytest.raises(ConfigError):
        parse_config("channels:\n- {number: 1, include: [{}], duplicates: maybe}\n")


def _clashes(scheds, start, end, gap):
    airings = []
    for s in scheds:
        for slot in s.between(start, end, limit=100000):
            airings.append((slot.item.content, slot.start, slot.end, s.channel.number))
    bad = 0
    for i, (c, s1, e1, n1) in enumerate(airings):
        for c2, s2, e2, n2 in airings[i + 1:]:
            if c == c2 and n1 != n2 and s1 < e2 + gap and s2 < e1 + gap:
                bad += 1
    return bad


def _lineup(specs, media):
    chans = build(specs, media)
    scheds = [make_schedule(c) for c in chans]
    return scheds


def test_shuffled_channels_keep_away_from_each_other():
    media = [row(i, minutes=25 + i % 7) for i in range(1, 61)]  # ~28 h of video
    specs = [ChannelSpec(1, "Movies", include=[{}], order="shuffle", no_repeat_across_hours=3),
             ChannelSpec(2, "Everything", include=[{}], order="shuffle", no_repeat_across_hours=3)]
    start = time.time()
    plain = _lineup(specs, media)
    assert _clashes(plain, start, start + 3 * 86400, 3 * 3600) > 0  # without coordination they meet
    scheds = _lineup(specs, media)
    coordinate(scheds)
    assert _clashes(scheds, start, start + 3 * 86400, 3 * 3600) == 0
    # Reordering never changes the loop length, so the clock still decides alone.
    assert scheds[1].cycle_length == plain[1].cycle_length
    assert scheds[1].at(start + 5000).item == scheds[1].at(start + 5000).item


def test_series_channel_stays_and_shuffle_channel_bends():
    eps = [row(i, f"E{i}", series="Show", season=1, episode=i, minutes=22) for i in range(1, 31)]
    films = [row(100 + i, minutes=90) for i in range(12)]
    specs = [ChannelSpec(2, "Show", include=[{"series": "Show"}], order="interleave"),
             ChannelSpec(1, "Everything", include=[{}], order="shuffle", no_repeat_across_hours=2)]
    scheds = _lineup(specs, eps + films)
    before = [s.item.media_id for s in scheds[1].between(0, 1e9, limit=30)]  # channel 2 = Show
    coordinate(scheds)
    show = next(s for s in scheds if s.channel.name == "Show")
    assert [s.item.media_id for s in show.between(0, 1e9, limit=30)] == before  # fixed order untouched
    start = time.time()
    assert _clashes(scheds, start, start + 2 * 86400, 2 * 3600) == 0


def test_block_channel_avoids_too():
    media = [row(i, minutes=30) for i in range(1, 41)]
    text = """
channels:
  - number: 1
    order: shuffle
    include: [{}]
  - number: 2
    order: shuffle
    include: [{}]
    blocks:
      - {start: "18:00", end: "23:00", order: shuffle}
"""
    scheds = _lineup(parse_config(text), media)
    coordinate(scheds)
    start = time.time()
    assert _clashes(scheds, start, start + 2 * 86400, 3 * 3600) == 0


def test_opt_out_per_channel():
    media = [row(i, minutes=25 + i % 7) for i in range(1, 61)]
    specs = [ChannelSpec(1, "A", include=[{}], order="shuffle"),
             ChannelSpec(2, "B", include=[{}], order="shuffle", no_repeat_across_hours=0)]
    scheds = _lineup(specs, media)
    coordinate(scheds)
    assert not any(p.avoiding for s in scheds for p in s.playlists)


def test_fingerprint_column_added_without_reprobe(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.SCHEMA.replace("    fingerprint     TEXT,\n", ""))
    conn.execute("INSERT INTO media (path, root, relpath, size, mtime, title) VALUES ('/m/a', '/m', 'a', 1, 5, 'a')")
    conn.commit()
    conn.close()
    conn = db.connect(path)
    assert conn.execute("SELECT mtime FROM media").fetchone()[0] == 5  # no full re-scan
    assert db.missing_fingerprints(conn) == [("/m/a", 1)]
