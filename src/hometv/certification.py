"""Age ratings (MPAA, FSK, TV, ...) from ``<mpaa>``/``<certification>`` tags.

The same rating is written in many ways. tinyMediaManager alone offers
``FSK 12``, ``DE: FSK 12``, ``Germany: FSK 12``, ``DE_FSK12``, ``DE-FSK12`` and
``DE:FSK 12 / DE:FSK12 / DE:12 / DE:ab 12``. All of these become the one
label ``FSK 12``, and every known rating gets a minimum age, so a rule can
say "up to 12" without caring which country's rating a film carries.
"""

from __future__ import annotations

import re

MAX_LABELS = 12
MAX_TEXT = 60  # characters of one label

# US ratings: key -> (label, age). The ages follow the closest FSK step, so
# one limit works for a library with ratings from both countries.
_US = {
    "G": ("G", 0), "PG": ("PG", 6), "PG13": ("PG-13", 12), "R": ("R", 16), "NC17": ("NC-17", 18), "X": ("X", 18),
    "TVY": ("TV-Y", 0), "TVY7": ("TV-Y7", 6), "TVY7FV": ("TV-Y7-FV", 6), "TVG": ("TV-G", 0),
    "TVPG": ("TV-PG", 6), "TV14": ("TV-14", 14), "TVMA": ("TV-MA", 18),
    "APPROVED": ("Approved", None), "PASSED": ("Passed", None),
}
# "No rating" is not a rating: these are treated like an empty tag.
_NONE = {"", "NR", "NOTRATED", "UNRATED", "UNKNOWN", "NONE", "NA", "RATEDNR", "RATEDNOTRATED"}
# Ratings of other countries that carry no number.
_WORDS = {"U": 0, "UC": 0, "G": 0, "TP": 0, "ALL": 0, "AL": 0, "PG": 6, "ADULT": 18, "X": 18}
_COUNTRY_NAMES = {
    "GERMANY": "DE", "DEUTSCHLAND": "DE", "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US", "USA": "US",
    "UNITED KINGDOM": "GB", "UK": "GB", "AUSTRIA": "AT", "SWITZERLAND": "CH", "FRANCE": "FR",
}
_PREFIX = re.compile(r"^([A-Za-z][A-Za-z ]{1,30}?)\s*:\s*(.*)$")  # "DE: ...", "Germany:..."
_TECHNICAL = re.compile(r"^([A-Z]{2})[_-](.+)$")  # "DE_FSK16", "US-PG13"
_FSK = re.compile(r"^(?:FSK|AB)?\s*-?\s*(\d{1,2})\s*\+?$", re.IGNORECASE)
_NUMBER = re.compile(r"(?<!\d)(\d{1,2})(?!\d)")


def _key(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _one(text: str) -> tuple[str, int | None] | None:
    """One notation -> (label, minimum age or None)."""
    text = " ".join(text.split())[:MAX_TEXT]
    if _key(text) in _NONE:
        return None
    country = None
    m = _PREFIX.match(text)
    if m:
        name = m[1].strip().upper()
        country, text = _COUNTRY_NAMES.get(name, name), m[2]
    elif _key(text) not in _US:  # "TV-14" is a rating, not Tuvalu
        m = _TECHNICAL.match(text)
        if m:
            country, text = m[1], m[2].replace("_", " ")
    if country == "UK":
        country = "GB"
    # "Rated R for strong violence" -> "R"
    m = re.match(r"^rated\s+(\S+)", text, re.IGNORECASE)
    if m:
        text, country = m[1], country or "US"
    key = _key(text)
    if key in _NONE:
        return None
    if country in (None, "US") and key in _US:
        return _US[key]
    m = _FSK.match(text)
    if m and (country == "DE" or (country is None and key.startswith("FSK"))):
        return f"FSK {int(m[1])}", int(m[1])
    if m and key.startswith("AB"):
        text = m[1]
    text = text.rstrip("+ ") or text
    age = _WORDS.get(key)
    number = _NUMBER.search(text)
    if number and int(number[1]) <= 21:
        age = int(number[1])
    return (f"{country} {text}" if country else text), age


def parse(*texts: str | None) -> tuple[list[str], int | None]:
    """All labels in the given tags, and the minimum age of the first that has one."""
    found: list[tuple[str, int | None]] = []
    for text in texts:
        for part in re.split(r"\s+/\s+|[|,;]", text or ""):
            one = _one(part)
            if one and one not in found:
                found.append(one)
    # <mpaa>12</mpaa> next to <certification>DE:12</certification>: keep "FSK 12".
    named = {age for label, age in found if not label.isdigit()}
    found = [(label, age) for label, age in found if not (label.isdigit() and age in named)]
    ages = [age for _, age in found if age is not None]
    return [label for label, _ in found][:MAX_LABELS], ages[0] if ages else None


def normalize(pattern: str) -> str:
    """A rating typed in a rule ("FSK12", "Rated R", "de:12") -> its label."""
    if any(c in pattern for c in "*?["):
        return pattern
    one = _one(pattern)
    return one[0] if one else pattern


# Mildest first, for ratings that share an age step.
_ORDER = [_key(k) for k in (
    "FSK 0", "TV-Y", "G", "TV-G", "FSK 6", "TV-Y7", "TV-Y7-FV", "PG", "TV-PG", "FSK 12", "PG-13", "TV-14",
    "FSK 16", "R", "FSK 18", "TV-MA", "NC-17", "X")]


def age_of(label: str) -> int | None:
    """Minimum age of a label made by ``parse``, e.g. "PG-13" or "GB PG"."""
    m = re.match(r"^([A-Z]{2}) (.+)$", label)
    if m and _key(label) not in _US:
        label = f"{m[1]}: {m[2]}"
    one = _one(label)
    return one[1] if one else None


def severity(label: str) -> tuple:
    """Sort key: from harmless to the strictest rating, unknown ones last."""
    age, key = age_of(label), _key(label)
    return (age is None, age or 0, _ORDER.index(key) if key in _ORDER else len(_ORDER), label)


def describe(label: str, t) -> str:
    """What a rating means, in the language of ``t`` (a Translator); "" if unknown."""
    name = f"rating.{_key(label)}"
    text = t(name)
    if text != name:
        return text
    age = age_of(label)
    if age is None:
        return ""
    return t("rating.any_age") if age == 0 else t("rating.other", age=age)
