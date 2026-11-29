import pytest

from hometv.channels import ConfigError, auto_specs, build, matches, order_items, parse_config, Item, EXAMPLE_CONFIG


def media(i, relpath, *, duration=1800, aspect="16:9", series=None, season=None, episode=None, year=None, **kw):
    parts = relpath.split("/")
    return {
        "id": i, "path": "/media/" + relpath, "relpath": relpath, "title": kw.pop("title", parts[-1].rsplit(".", 1)[0]),
        "category": parts[0] if len(parts) > 1 else None, "tags": parts[:-1], "series": series, "season": season,
        "episode": episode, "year": year, "duration": duration, "aspect": aspect, "display_aspect": 16 / 9 if aspect == "16:9" else 4 / 3,
        "width": 1280, "height": 720, "color_standard": "bt709", "hdr": False, "interlaced": False,
        "audio_streams": [], "error": None, **kw,
    }


LIB = [
    media(1, "Series/Show A/Show A S01E01.mkv", series="Show A", season=1, episode=1, aspect="4:3"),
    media(2, "Series/Show A/Show A S01E02.mkv", series="Show A", season=1, episode=2, aspect="4:3"),
    media(3, "Series/Show B/Show B S01E01.mkv", series="Show B", season=1, episode=1),
    media(4, "Movies/Sci-Fi/Alien (1979).mkv", duration=7000, year=1979, title="Alien"),
    media(5, "Movies/Short.mp4", duration=600),
    media(6, "Movies/Broken.avi", error="no video stream"),
]


def test_matching_fields():
    m = LIB[3]
    assert matches({"category": "movies"}, m)  # case-insensitive
    assert matches({"tag": "Sci-*"}, m)
    assert matches({"path": "Movies/*/Alien*"}, m)
    assert matches({"year_from": 1970, "year_to": 1980, "min_minutes": 100}, m)
    assert not matches({"year_to": 1970}, m)
    assert matches({"category": ["Series", "Movies"]}, m)
    assert not matches({"aspect": "4:3"}, m)
    assert matches({}, m)


def test_format_is_not_a_channel_rule_by_default():
    # Mixed 4:3 and 16:9 content stays on one auto channel.
    chans = build(auto_specs(LIB), LIB)
    series = next(c for c in chans if c.name == "Series")
    assert {i.aspect for i in series.items} == {"4:3", "16:9"}
    # "auto" output format follows the majority of running time.
    assert series.format == "4:3"


def test_auto_specs_and_broken_files_skipped():
    chans = build(auto_specs(LIB, everything="Alles"), LIB)
    assert [c.name for c in chans] == ["Movies", "Series", "Alles"]
    assert len(chans[2].items) == 5


def test_config_include_exclude():
    specs = parse_config("""
channels:
  - number: 7
    name: Long movies
    format: "4:3"
    include: [{category: Movies}]
    exclude: [{max_minutes: 30}]
""")
    [ch] = build(specs, LIB)
    assert (ch.number, ch.name, ch.format) == (7, "Long movies", "4:3")
    assert [i.title for i in ch.items] == ["Alien"]


def test_interleave_rotates_series():
    items = [Item.from_row(m) for m in LIB[:3]]
    assert [i.media_id for i in order_items(items, "interleave")] == [1, 3, 2]
    assert [i.media_id for i in order_items(items, "sequential")] == [1, 2, 3]


@pytest.mark.parametrize("text,error", [
    ("channels: [{name: x}]", "include"),
    ("channels: [{include: [{colour: red}]}]", "unknown rule field"),
    ("channels: [{number: 1, include: [{}]}, {number: 1, include: [{}]}]", "used twice"),
    ("channels: [{include: [{}], order: random}]", "order"),
    ("channels: [{include: [{}], format: '21:9'}]", "format"),
    ("channels: [", "invalid YAML"),
])
def test_config_errors(text, error):
    with pytest.raises(ConfigError, match=error):
        parse_config(text)


def test_example_config_is_valid():
    specs = parse_config(EXAMPLE_CONFIG)
    assert [s.number for s in specs] == [1, 2, 4, 3]
    assert specs[2].blocks[0].start == 20 * 60 + 15 and specs[2].resume == "program_start"
    assert parse_config("channels: [{include: [{}]}]", lambda n: f"Kanal {n}")[0].name == "Kanal 1"


def test_nested_rules():
    rule = {"all": [{"category": "Movies"}, {"any": [{"year_to": 1980}, {"min_minutes": 100}]}], "not": {"title": "Short"}}
    assert matches(rule, LIB[3])  # Alien: 1979, 116 min
    assert not matches(rule, LIB[4])  # Short: excluded
    assert not matches({"not": [{"category": "Movies"}, {"category": "Series"}]}, LIB[0])
    assert matches({"any": [{"category": "Nope"}, {"series": "Show B"}]}, LIB[2])


def test_rating_and_nfo_tags():
    m = media(9, "Movies/x.mkv", rating=7.5, nfo_tags=["Christmas"])
    assert matches({"rating_min": 7, "rating_max": 8}, m)
    assert not matches({"rating_min": 8}, m)
    assert not matches({"rating_min": 1}, LIB[0])  # no rating -> no match
    assert matches({"tag": "christmas"}, m)


def test_nested_rule_validation():
    with pytest.raises(ConfigError, match="unknown rule field"):
        parse_config("channels: [{include: [{any: [{colour: red}]}]}]")
    with pytest.raises(ConfigError, match="needs at least one"):
        parse_config("channels: [{include: [{all: []}]}]")
    with pytest.raises(ConfigError, match="must be a number"):
        parse_config("channels: [{include: [{rating_min: high}]}]")


def test_blocks_and_resume_config():
    [spec] = parse_config("""
channels:
  - name: Day
    resume: program_start
    include: [{category: Series}]
    blocks:
      - {start: "06:00", end: "09:30", include: [{category: Movies}], order: shuffle}
      - {start: "23:00", end: "01:00"}
      - {start: 20:15, end: "24:00"}
""")
    assert [(b.start, b.end) for b in spec.blocks] == [(360, 570), (1380, 60), (1215, 0)]
    chans = build([spec], LIB)
    assert [len(b.items) for b in chans[0].blocks] == [2, 3, 3]
    assert chans[0].blocks[0].order == "shuffle" and chans[0].resume == "program_start"
    for bad, msg in [("resume: later", "resume"), ("blocks: [{start: '25:00', end: '26:00'}]", "time must"),
                     ("blocks: [{start: '06:00', end: '06:00'}]", "differ")]:
        with pytest.raises(ConfigError, match=msg):
            parse_config(f"channels: [{{include: [{{}}], {bad}}}]")
