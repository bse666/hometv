import time

import pytest

from hometv.channels import ConfigError, Item, effective_year, matches, parse_config

NOW = time.time()


def m(relpath, **kw):
    base = {"id": 1, "relpath": relpath, "title": relpath.rsplit("/", 1)[-1], "duration": 1800.0,
            "size": 700_000_000, "mtime": NOW - 10 * 86400}
    return {**base, **kw}


EP = m("Serien/Star Trek (1966)/Staffel 2/Star Trek - S02E05 - German.mkv", series="Star Trek", season=2, episode=5,
       audio_streams=[{"index": 1, "language": "ger"}], subtitle_streams=[{"language": "eng"}])
FILM = m("Filme/Alien (1979) 1080p.mp4", year=1979, plot="In space...", genres=["Horror"], size=4_000_000_000,
         mtime=NOW - 400 * 86400)


@pytest.mark.parametrize("rule, ep, film", [
    ({"folder": "Staffel*"}, True, False),
    ({"folder": "filme"}, False, True),
    ({"filename": "*.mkv"}, True, False),
    ({"filename": "*german*"}, True, False),
    ({"path_regex": r"\(19[67]\d\)"}, True, True),
    ({"filename_regex": "720p|1080p"}, False, True),
    ({"filename_regex": ["S0[1-2]E0[1-5]", "nothing"]}, True, False),
    ({"kind": "episode"}, True, False),
    ({"kind": "movie"}, False, True),
    ({"has_nfo": False}, True, False),
    ({"has_nfo": "true"}, False, True),
    ({"season_from": 2, "season_to": 3}, True, False),
    ({"episode_to": 4}, False, False),
    ({"min_size_mb": 1000}, False, True),
    ({"max_size_mb": 1000}, True, False),
    ({"newer_than_days": 30}, True, False),
    ({"older_than_days": 365}, False, True),
    ({"file_date_from": time.strftime("%Y-%m-%d", time.localtime(NOW - 20 * 86400))}, True, False),
    ({"file_date_to": time.strftime("%Y-%m-%d", time.localtime(NOW - 300 * 86400))}, False, True),
    ({"audio_language": ["ger", "deu"]}, True, False),
    ({"subtitle_language": "eng"}, True, False),
    ({"year_to": 1970}, True, False),  # year from the series folder, no .nfo needed
    ({"year_from": 1975}, False, True),
])
def test_filters_without_nfo(rule, ep, film):
    assert matches(rule, EP) is ep
    assert matches(rule, FILM) is film


def test_effective_year_prefers_known_year():
    assert effective_year(EP) == 1966
    assert effective_year({"relpath": "Serien/Show 2010/x.mkv", "year": 2012}) == 2012
    assert effective_year({"relpath": "Serien/Show/x.mkv"}) is None
    assert effective_year({"relpath": "Serien/Area 51/x.mkv"}) is None


def test_missing_facts_never_match():
    bare = {"id": 2, "relpath": "a.mkv", "title": "a", "duration": 60.0}
    for rule in ({"season_from": 1}, {"min_size_mb": 0}, {"newer_than_days": 999}, {"audio_language": "ger"},
                 {"year_from": 1900}):
        assert not matches(rule, bare)
    assert matches({"kind": "movie"}, bare) and matches({"has_nfo": False}, bare)


def test_item_rule_view_supports_new_fields():
    item = Item.from_row({**EP, "path": "/m/x.mkv"})
    view = item.rule_view()
    assert matches({"kind": "episode", "season_from": 2, "audio_language": "ger", "newer_than_days": 30}, view)


def test_config_validation():
    ok = "channels:\n- number: 1\n  include: [{filename_regex: 'S0\\\\dE', file_date_from: 2024-06-01, kind: movie}]\n"
    assert parse_config(ok)[0].include[0]["kind"] == "movie"
    for bad in ("{path_regex: '(unclosed'}", "{file_date_from: 'last week'}", "{kind: documentary}",
                "{season_from: two}", "{path_regex: '" + "a" * 400 + "'}"):
        with pytest.raises(ConfigError):
            parse_config(f"channels:\n- number: 1\n  include: [{bad}]\n")
