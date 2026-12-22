import pytest

from hometv.certification import normalize, parse
from hometv.channels import matches, parse_config, rule_values


# All notations tinyMediaManager can write (CertificationStyle), plus Kodi's.
@pytest.mark.parametrize("text, labels, age", [
    ("FSK 12", ["FSK 12"], 12),
    ("DE: FSK 12", ["FSK 12"], 12),
    ("Germany: FSK 12", ["FSK 12"], 12),
    ("DE:FSK 12 / DE:FSK-12 / DE:FSK12 / DE:12 / DE:12+ / DE:ab 12", ["FSK 12"], 12),
    ("Germany:FSK 0 / Germany:FSK0 / Germany:0+", ["FSK 0"], 0),
    ("DE_FSK16", ["FSK 16"], 16),
    ("DE-FSK18", ["FSK 18"], 18),
    ("PG-13", ["PG-13"], 12),
    ("Rated R", ["R"], 16),
    ("Rated R for strong violence", ["R"], 16),
    ("US: NC-17", ["NC-17"], 18),
    ("United States:PG / United States:Rated PG", ["PG"], 6),
    ("US_TVY7", ["TV-Y7"], 6),
    ("US-PG13", ["PG-13"], 12),
    ("TV-14", ["TV-14"], 14),
    ("TV-MA", ["TV-MA"], 18),
    ("UK:12 / UK:12+", ["GB 12"], 12),
    ("GB: 12A", ["GB 12A"], 12),
    ("GB: U", ["GB U"], 0),
    ("AT: 10", ["AT 10"], 10),
    ("FR: –16", ["FR –16"], 16),
    ("US:R / DE:16", ["R", "FSK 16"], 16),
    ("12", ["12"], 12),
    ("Approved", ["Approved"], None),
    ("NR", [], None),
    ("Not Rated", [], None),
    ("", [], None),
    (None, [], None),
])
def test_notations(text, labels, age):
    assert parse(text) == (labels, age)


def test_both_tags():
    assert parse("12", "DE:12") == (["FSK 12"], 12)
    assert parse("Rated PG-13", "DE:FSK 12") == (["PG-13", "FSK 12"], 12)


def test_rules():
    fsk12 = {"relpath": "a.mkv", "certifications": ["FSK 12"], "min_age": 12}
    r = {"relpath": "b.mkv", "certifications": ["R"], "min_age": 16}
    bare = {"relpath": "c.mkv"}
    for rule, want in [
        ({"certification": "fsk12"}, (True, False, False)),
        ({"certification": ["Rated R", "PG-13"]}, (False, True, False)),
        ({"certification": "FSK*"}, (True, False, False)),
        ({"age_max": 12}, (True, False, False)),
        ({"age_min": 16}, (False, True, False)),
        ({"age_max": 18}, (True, True, False)),  # unrated videos never match a limit
        ({"has_certification": False}, (False, False, True)),
        ({"has_nfo": True}, (True, True, False)),
    ]:
        assert tuple(matches(rule, m) for m in (fsk12, r, bare)) == want, rule
    assert normalize("de:16") == "FSK 16" and normalize("TV-*") == "TV-*"
    [spec] = parse_config("channels: [{number: 1, include: [{age_max: 12, certification: [FSK 6, PG]}]}]")
    assert spec.include[0]["age_max"] == 12


def test_rule_values():
    media = [
        {"relpath": "Films/a.mkv", "category": "Films", "genres": ["Komödie", "Drama"], "certifications": ["FSK 16"]},
        {"relpath": "Films/b.mp4", "category": "Films", "genres": ["Drama"], "certifications": ["FSK 6"],
         "audio_streams": [{"language": "ger"}, {"language": "ger"}]},
        {"relpath": "c.mkv", "certifications": ["Approved"]},
    ]
    v = rule_values(media)
    assert v["genre"] == [{"value": "Drama", "count": 2}, {"value": "Komödie", "count": 1}]
    assert [x["value"] for x in v["certification"]] == ["FSK 6", "FSK 16", "Approved"]
    assert v["audio_language"] == [{"value": "ger", "count": 1}] and v["category"][0]["count"] == 2


def test_order_from_harmless_to_strictest():
    import random

    from hometv.certification import severity

    want = ["FSK 0", "TV-Y", "G", "TV-G", "FSK 6", "TV-Y7", "PG", "TV-PG", "GB PG", "FSK 12", "PG-13", "GB 12A",
            "TV-14", "GB 15", "FSK 16", "R", "FSK 18", "TV-MA", "NC-17", "X", "Approved"]
    mixed = random.Random(1).sample(want, len(want))
    assert sorted(mixed, key=severity) == want
    media = [{"relpath": "a.mkv", "certifications": mixed}]
    assert [v["value"] for v in rule_values(media)["certification"]] == want


def test_every_known_rating_is_described_in_every_language():
    from hometv.certification import _ORDER, _US, _key, describe
    from hometv.i18n import Translator, _load, available

    keys = {f"rating.{k}" for k in [*_ORDER, *(_key(label) for label, _ in _US.values())]}
    for lang in available():
        assert keys <= set(_load(lang)), lang
    de = Translator("de")
    assert "Restricted" in describe("R", de) and "15" in describe("GB 15", de)
    assert describe("GB U", de) == de("rating.any_age") and describe("Mystery", de) == ""
