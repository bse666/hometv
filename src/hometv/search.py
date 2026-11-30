"""Forgiving library search for the request page.

Finds videos even when the query is only close to the title:

* case, accents and umlauts do not matter ("amelie" finds "Amélie",
  "kase" and "kaese" both find "Käse"),
* words may come in any order and anywhere in title, series, genres,
  tags or the file path,
* a word may be the start of a longer word ("simp" finds "Simpsons"),
* small typos are tolerated ("simspons", "termintor"),
* "S01E02", "s1e2", "1x02" find that episode,
* hits are ranked by how well they match, best first.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass, field

from .db import row_to_dict

# How much a word counts depending on where it was found.
FIELD_WEIGHT = {"title": 1.0, "series": 1.0, "episode": 1.0, "year": 0.9, "genre": 0.7, "path": 0.6}
_SPECIAL = str.maketrans({"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "đ": "d", "ł": "l", "þ": "th"})
_UMLAUT = {"ae": "a", "oe": "o", "ue": "u"}
_WORD = re.compile(r"[a-z0-9]+")
_EPISODE = re.compile(r"\bs(\d{1,3})\s*e(\d{1,4})\b|\b(\d{1,2})x(\d{1,3})\b")
_MIN_SCORE = 0.55


def fold(text: str) -> str:
    """Lower case without accents: "Amélie Straße" -> "amelie strasse"."""
    text = unicodedata.normalize("NFKD", text.casefold().translate(_SPECIAL))
    return "".join(c for c in text if not unicodedata.combining(c))


def words(text: str) -> list[str]:
    text = _EPISODE.sub(lambda m: f" s{int(m[1] or m[3])}e{int(m[2] or m[4])} ", fold(text))
    return _WORD.findall(text)


def _variants(word: str) -> set[str]:
    """The word plus its spelling with umlauts written out undone (kaese -> kase)."""
    out = {word}
    for long, short in _UMLAUT.items():
        if long in word:
            out.add(word.replace(long, short))
    return out


def distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance with adjacent swaps, giving up above ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def word_score(query: str, word: str) -> float:
    """How well one query word matches one word of a video, 0..1."""
    if query == word:
        return 1.0
    if word.startswith(query):
        return 0.9 if len(query) >= 2 else 0.6
    if query.isdigit() or word.isdigit():
        return 0.0  # numbers only match exactly or as a start ("19" -> "1984")
    if len(query) >= 3 and query in word:
        return 0.7
    if len(query) < 4:
        return 0.0
    best = 0.0
    for q in _variants(query):
        for w in _variants(word):
            limit = 1 if len(q) < 7 else 2
            # Typo in what was typed so far: compare against the word's start too.
            for target in {w, w[:len(q)]}:
                d = distance(q, target, limit)
                if d <= limit:
                    best = max(best, (0.8 if target == w else 0.7) - 0.1 * d)
    return best


@dataclass
class Entry:
    row: dict
    fields: dict[str, list[str]] = field(default_factory=dict)
    joined: str = ""  # all title/series words without spaces, for "spiderman" vs "Spider-Man"
    phrase: str = ""  # folded title and series, for whole-phrase bonuses


def _entry(row: dict) -> Entry:
    e = Entry(row)
    e.fields["title"] = words(row.get("title") or "")
    e.fields["series"] = words(row.get("series") or "")
    if row.get("season") is not None and row.get("episode") is not None:
        e.fields["episode"] = [f"s{row['season']}e{row['episode']}"]
    if row.get("year"):
        e.fields["year"] = [str(row["year"])]
    genres: list[str] = []
    for key in ("genres", "nfo_tags", "tags"):
        value = row.get(key)
        genres += [w for item in value or [] for w in words(str(item))]
    if row.get("category"):
        genres += words(row["category"])
    e.fields["genre"] = genres
    e.fields["path"] = words(row.get("relpath") or "")
    e.joined = "".join(e.fields["series"] + e.fields["title"])
    e.phrase = " ".join(e.fields["series"] + e.fields["title"])
    return e


class LibraryIndex:
    """Search index over all playable videos, rebuilt when the library changes."""

    def __init__(self) -> None:
        self._sig: tuple | None = None
        self._entries: list[Entry] = []
        self._vocab: dict[str, list[tuple[int, str]]] = {}
        self._lock = threading.Lock()

    def refresh(self, conn: sqlite3.Connection) -> None:
        sig = tuple(conn.execute("SELECT count(*), max(id), max(scanned_at) FROM media WHERE error IS NULL").fetchone())
        with self._lock:
            if sig == self._sig:
                return
            rows = conn.execute(
                "SELECT * FROM media WHERE error IS NULL ORDER BY series, season, episode, title").fetchall()
            entries = [_entry(row_to_dict(r)) for r in rows]
            vocab: dict[str, list[tuple[int, str]]] = {}
            for i, e in enumerate(entries):
                for name, ws in e.fields.items():
                    for w in set(ws):
                        vocab.setdefault(w, []).append((i, name))
            self._entries, self._vocab, self._sig = entries, vocab, sig

    def search(self, query: str, limit: int = 30) -> list[dict]:
        entries, vocab = self._entries, self._vocab
        terms = list(dict.fromkeys(words(query)))
        if not terms:
            return []
        # Score every distinct word in the library once per query word.
        per_entry: list[dict[int, float]] = []
        for term in terms:
            hits: dict[int, float] = {}
            for word, places in vocab.items():
                s = word_score(term, word)
                if s <= 0:
                    continue
                for i, name in places:
                    v = s * FIELD_WEIGHT[name]
                    if v > hits.get(i, 0.0):
                        hits[i] = v
            if len(term) >= 4:  # "spiderman" in "Spider-Man", "starwars" in "Star Wars"
                for i, e in enumerate(entries):
                    if term in e.joined and hits.get(i, 0.0) < 0.75:
                        hits[i] = 0.75
            per_entry.append(hits)

        folded = " ".join(terms)
        results = []
        for i, e in enumerate(entries):
            scores = [hits.get(i, 0.0) for hits in per_entry]
            missing = sum(1 for s in scores if s == 0)
            # Every word has to match; with three or more words one may miss.
            if missing > (1 if len(terms) >= 3 else 0):
                continue
            score = sum(scores) / len(scores)
            if e.phrase.startswith(folded):
                score += 0.3
            elif folded in e.phrase:
                score += 0.15
            if score >= _MIN_SCORE:
                results.append((score, i))
        results.sort(key=lambda t: (-t[0], t[1]))
        return [entries[i].row for _, i in results[:limit]]
