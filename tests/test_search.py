import time

import pytest

from hometv import db
from hometv.search import LibraryIndex, distance, fold, words

LIBRARY = [
    {"title": "Die Simpsons", "series": "Die Simpsons", "season": 1, "episode": 2, "relpath": "Serien/Simpsons/S01E02.mkv",
     "genres": ["Animation", "Comedy"]},
    {"title": "Bart der Genie", "series": "Die Simpsons", "season": 1, "episode": 3, "relpath": "Serien/Simpsons/S01E03.mkv"},
    {"title": "Der Terminator", "year": 1984, "relpath": "Filme/Terminator (1984).mkv", "genres": ["Action", "Science Fiction"]},
    {"title": "Die fabelhafte Welt der Amélie", "year": 2001, "relpath": "Filme/Amelie.mkv", "genres": ["Komödie"]},
    {"title": "Spider-Man", "year": 2002, "relpath": "Filme/Spider-Man.mkv"},
    {"title": "Käse und Brot", "relpath": "Doku/kaese.mkv"},
    {"title": "Zurück in die Zukunft", "year": 1985, "relpath": "Filme/BTTF.mkv"},
    {"title": "Star Wars", "year": 1977, "relpath": "Filme/star_wars_episode_iv.mkv"},
]


@pytest.fixture
def index(tmp_path):
    conn = db.connect(tmp_path / "db.sqlite")
    for i, row in enumerate(LIBRARY):
        db.upsert(conn, {"path": f"/m/{i}", "root": "/m", "size": 1, "mtime": 1, **row})
    idx = LibraryIndex()
    idx.refresh(conn)
    return idx


def titles(index, q):
    return [r["title"] for r in index.search(q)]


def test_fold_and_words():
    assert fold("Amélie STRASSE Straße") == "amelie strasse strasse"
    assert words("Simpsons S01E02") == words("simpsons s1e2") == words("simpsons 1x02") == ["simpsons", "s1e2"]


def test_distance():
    assert distance("simspons", "simpsons", 2) == 1  # swapped letters count once
    assert distance("termintor", "terminator", 2) == 1
    assert distance("abc", "xyz", 1) == 2


@pytest.mark.parametrize("query, expected", [
    ("terminator", "Der Terminator"),
    ("TERMINATOR", "Der Terminator"),
    ("termintor", "Der Terminator"),       # typo
    ("terminator 1984", "Der Terminator"),
    ("1984 terminator", "Der Terminator"),  # any order
    ("amelie", "Die fabelhafte Welt der Amélie"),  # accents
    ("welt amelie", "Die fabelhafte Welt der Amélie"),
    ("fabelhaft", "Die fabelhafte Welt der Amélie"),  # word start
    ("spiderman", "Spider-Man"),            # written together
    ("spider man", "Spider-Man"),
    ("kase", "Käse und Brot"),
    ("kaese", "Käse und Brot"),             # umlaut written out
    ("zuruck zukunft", "Zurück in die Zukunft"),
    ("zukunft", "Zurück in die Zukunft"),   # word in the middle
    ("star wars", "Star Wars"),
    ("starwars", "Star Wars"),
    ("bart genie", "Bart der Genie"),
    ("bart", "Bart der Genie"),
])
def test_finds_best_match_first(index, query, expected):
    assert titles(index, query)[0] == expected


def test_episode_codes(index):
    for q in ("simpsons s01e03", "simpsons s1e3", "simpsons 1x03", "simspons s01e03"):
        assert titles(index, q)[0] == "Bart der Genie", q


def test_series_and_genre(index):
    assert set(titles(index, "simpsons")) == {"Die Simpsons", "Bart der Genie"}
    assert titles(index, "science fiction") == ["Der Terminator"]
    assert "Die fabelhafte Welt der Amélie" in titles(index, "komodie")


def test_typing_on_keeps_finding(index):
    # Every prefix of what is being typed keeps the film in the list.
    q = "zurück in die zukunft"
    for n in range(3, len(q) + 1):
        assert "Zurück in die Zukunft" in titles(index, q[:n]), q[:n]
    q = "terminatr 1984"  # with a typo, still typing
    for n in range(4, len(q) + 1):
        assert "Der Terminator" in titles(index, q[:n]), q[:n]


def test_no_nonsense_hits(index):
    assert titles(index, "xyzzy") == []
    assert titles(index, "") == []
    assert "Der Terminator" not in titles(index, "simpsons")


def test_one_wrong_word_of_three_is_forgiven(index):
    assert titles(index, "terminator 1984 blu")[0] == "Der Terminator"


def test_index_follows_library_changes(tmp_path):
    conn = db.connect(tmp_path / "db.sqlite")
    idx = LibraryIndex()
    idx.refresh(conn)
    assert idx.search("matrix") == []
    db.upsert(conn, {"path": "/m/x", "root": "/m", "relpath": "x.mkv", "size": 1, "mtime": 1, "title": "The Matrix"})
    idx.refresh(conn)
    assert [r["title"] for r in idx.search("matrix")] == ["The Matrix"]


def test_large_library_is_fast(tmp_path):
    conn = db.connect(tmp_path / "db.sqlite")
    with conn:
        for i in range(3000):
            db.upsert(conn, {"path": f"/m/{i}", "root": "/m", "relpath": f"Serie {i % 50}/Folge {i}.mkv", "size": 1,
                             "mtime": 1, "title": f"Episode number {i} of something", "series": f"Serie {i % 50}",
                             "season": 1, "episode": i})
    idx = LibraryIndex()
    idx.refresh(conn)
    t = time.perf_counter()
    idx.search("somethng serie 7")
    assert time.perf_counter() - t < 2.0
