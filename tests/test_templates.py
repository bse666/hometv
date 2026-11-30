import pytest

from hometv.channels import ConfigError, parse_config
from hometv.i18n import Translator
from hometv.templates import BREAK_TEMPLATES, TEMPLATES, apply_templates, catalog


def test_channel_template_with_overrides():
    specs = parse_config("""
channels:
  - number: 1
    template: sitcom_marathon
    max_in_a_row: 3
  - number: 2
    template: late_night_horror
    name: Nachtkino
""")
    sitcom, late = specs
    assert sitcom.name == "Sitcom Marathon" and sitcom.order == "shuffle"
    assert sitcom.no_repeat_hours == 24 and sitcom.max_in_a_row == 3
    assert sitcom.breaks.commercials_count == 2  # "classic" break template
    assert late.name == "Nachtkino" and late.blocks[0].start == 23 * 60


def test_own_templates_and_break_templates():
    specs = parse_config("""
templates:
  kino: {order: shuffle, include: [{category: Filme}], breaks: werbeblock}
break_templates:
  werbeblock: {commercials: [{category: Werbung}], commercials_count: 4}
breaks: ident_only
channels:
  - {number: 1, name: Kino, template: kino}
  - {number: 2, name: Rest, include: [{}]}
""")
    assert specs[0].breaks.commercials_count == 4 and specs[0].order == "shuffle"
    assert specs[1].breaks.ident and not specs[1].breaks.commercials  # default: ident_only
    with pytest.raises(ConfigError, match="unknown template"):
        parse_config("channels: [{number: 1, template: nope}]")
    with pytest.raises(ConfigError, match="unknown break template"):
        parse_config("channels: [{number: 1, include: [{}], breaks: nope}]")


def test_every_builtin_template_is_valid():
    channels = [{"number": i, "template": k} for i, k in enumerate(TEMPLATES, start=1)]
    specs = parse_config(__import__("yaml").safe_dump({"channels": channels}))
    assert len(specs) == len(TEMPLATES)
    for name in BREAK_TEMPLATES:
        parse_config(f"breaks: {name}\nchannels: [{{number: 1, include: [{{}}]}}]")
    assert apply_templates({"channels": [{"number": 1, "template": "movies_80s"}]})["channels"][0]["include"]


def test_catalog_is_translated():
    de = catalog(Translator("de"))
    assert de["channel_labels"]["movies_80s"] == "Filme der 80er" and de["channels"]["movies_80s"]["name"] == "Filme der 80er"
    assert set(de["break_labels"]) == set(BREAK_TEMPLATES)
