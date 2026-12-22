from pathlib import Path

from hometv import db
from hometv.channels import build, parse_config
from hometv.metadata import find_sidecars, read_metadata
from hometv.scanner import scan

from .conftest import make_video, needs_ffmpeg

EPISODE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<episodedetails>
  <title>The Man Trap</title>
  <showtitle>Star Trek</showtitle>
  <season>1</season>
  <episode>6</episode>
  <plot>A creature feeds on salt.</plot>
  <aired>1966-09-08</aired>
  <rating>7.3</rating>
</episodedetails>
https://www.themoviedb.org/tv/253
"""
SHOW = """<tvshow><title>Star Trek</title><genre>Science Fiction</genre><genre>Adventure</genre>
<plot>Space, the final frontier.</plot><thumb aspect="poster">https://img.example/st.jpg</thumb></tvshow>"""
MOVIE = """<movie><title>Alien</title><year>1979</year><plot>In space no one can hear you scream.</plot>
<genre>Horror</genre><ratings><rating name="imdb"><value>8.5</value></rating></ratings></movie>"""


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_episode_with_show_nfo(tmp_path):
    root = tmp_path / "media"
    video = write(root / "TV/Star Trek/Season 1/st.s01e06.mkv")
    write(video.with_suffix(".nfo"), EPISODE)
    write(root / "TV/Star Trek/tvshow.nfo", SHOW)
    poster = write(root / "TV/Star Trek/poster.jpg")
    sc = find_sidecars(video, root)
    assert sc.show_nfo and sc.poster == poster
    md = read_metadata(sc)
    assert (md.title, md.series, md.season, md.episode, md.year) == ("The Man Trap", "Star Trek", 1, 6, 1966)
    assert md.plot == "A creature feeds on salt."
    assert md.genres == ["Science Fiction", "Adventure"]  # from the show
    assert md.poster == str(poster)  # local file wins
    assert md.rating == 7.3


def test_movie_nfo_and_url_poster(tmp_path):
    root = tmp_path / "media"
    video = write(root / "Movies/Alien/Alien.mkv")
    write(root / "Movies/Alien/movie.nfo", MOVIE.replace("</movie>", "<thumb>https://img.example/alien.jpg</thumb></movie>"))
    md = read_metadata(find_sidecars(video, root))
    assert (md.title, md.year, md.genres, md.rating) == ("Alien", 1979, ["Horror"], 8.5)
    assert md.poster == "https://img.example/alien.jpg"


def test_broken_or_missing_nfo(tmp_path):
    root = tmp_path / "media"
    video = write(root / "a.mkv")
    write(root / "a.nfo", "<movie><title>oops")
    md = read_metadata(find_sidecars(video, root))
    assert md.title is None and md.genres == []


@needs_ffmpeg
def test_scan_uses_nfo_and_rescans_on_change(tmp_path):
    root = tmp_path / "media"
    video = make_video(root / "Movies/x.mp4", "320x240")
    conn = db.connect(tmp_path / "db.sqlite3")
    scan(conn, [root])
    assert db.list_media(conn)[0]["title"] == "x"
    write(root / "Movies/x.nfo", MOVIE)
    r = scan(conn, [root])
    assert r.updated == 1
    m = db.list_media(conn)[0]
    assert (m["title"], m["year"], m["genres"], m["plot"][:8]) == ("Alien", 1979, ["Horror"], "In space")
    assert scan(conn, [root]).unchanged == 1
    [ch] = build(parse_config("channels: [{name: Horror, include: [{genre: horror}]}]"), db.list_media(conn))
    assert ch.items[0].genres == ("Horror",)


def test_external_subtitle_files(tmp_path):
    from hometv.metadata import external_subtitles
    root = tmp_path / "media"
    video = write(root / "Movies/Film.mkv")
    for name in ("Film.de.srt", "Film.ger.forced.srt", "Film.srt", "Other.en.srt", "Film.en.sdh.ass"):
        write(root / "Movies" / name, "1\n")
    sc = find_sidecars(video, root)
    subs = {Path(s["external"]).name: s for s in external_subtitles(video, sc.subtitles)}
    assert set(subs) == {"Film.de.srt", "Film.ger.forced.srt", "Film.srt", "Film.en.sdh.ass"}
    assert subs["Film.de.srt"]["language"] == "de" and not subs["Film.de.srt"]["forced"]
    assert subs["Film.ger.forced.srt"]["forced"] and subs["Film.ger.forced.srt"]["language"] == "ger"
    assert subs["Film.srt"]["language"] is None
    assert subs["Film.en.sdh.ass"]["language"] == "en"


# As written by tinyMediaManager (shortened).
TMM_MOVIE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<!--created on 2026-12-20 20:15:00 - tinyMediaManager 5.1-->
<movie>
  <title>Das Boot</title>
  <originaltitle>Das Boot</originaltitle>
  <year>1981</year>
  <ratings><rating default="true" max="10" name="themoviedb"><value>8.1</value><votes>2000</votes></rating></ratings>
  <mpaa>DE:FSK 12 / DE:FSK12 / DE:12 / DE:ab 12</mpaa>
  <certification>DE:FSK 12 / DE:FSK12 / DE:12 / DE:ab 12</certification>
  <genre>Kriegsfilm</genre>
  <genre>Drama</genre>
</movie>"""


def test_tmm_age_rating_and_episode_fallback(tmp_path):
    root = tmp_path / "media"
    film = write(root / "Filme/Das Boot.mkv")
    write(root / "Filme/Das Boot.NFO", TMM_MOVIE)  # upper-case extension
    md = read_metadata(find_sidecars(film, root))
    assert (md.genres, md.certifications, md.min_age) == (["Kriegsfilm", "Drama"], ["FSK 12"], 12)
    ep = write(root / "TV/Star Trek/Season 1/st.s01e06.mkv")
    nfo = write(ep.with_suffix(".nfo"), EPISODE)
    write(root / "TV/Star Trek/tvshow.nfo", SHOW.replace("<plot>", "<mpaa>TV-PG</mpaa><plot>"))
    assert read_metadata(find_sidecars(ep, root)).certifications == ["TV-PG"]
    nfo.write_text(EPISODE.replace("<plot>", "<mpaa>TV-14</mpaa><plot>"))
    md = read_metadata(find_sidecars(ep, root))
    assert (md.certifications, md.min_age) == (["TV-14"], 14)


def test_sloppy_nfo_and_split_films(tmp_path):
    root = tmp_path / "media"
    parts = [write(root / f"Films/Tom.cd{n}.avi") for n in (1, 2)]
    write(root / "Films/Tom.nfo", "<movie><title>Tom & Jerry&nbsp;\x0b</title><genre>Animation / Family</genre></movie>")
    for part in parts:
        md = read_metadata(find_sidecars(part, root))
        assert md.title.startswith("Tom & Jerry") and md.genres == ["Animation", "Family"]


@needs_ffmpeg
def test_new_nfo_is_read_without_probing_again(tmp_path, monkeypatch):
    from hometv import scanner

    root = tmp_path / "media"
    make_video(root / "Filme/x.mp4", "320x240")
    show = make_video(root / "Serien/Show/Staffel 1/Show S01E01.mp4", "320x240")
    write(show.with_suffix(".de.srt"), "1\n")
    conn = db.connect(tmp_path / "db.sqlite3")
    scan(conn, [root])
    before = {m["relpath"]: m for m in db.list_media(conn)}

    def no_probe(*a, **k):
        raise AssertionError("must not probe unchanged videos")
    monkeypatch.setattr(scanner, "probe", no_probe)
    write(root / "Filme/x.nfo", TMM_MOVIE)
    write(root / "Serien/Show/tvshow.nfo", SHOW)
    r = scan(conn, [root])
    assert (r.updated, r.unchanged, r.failed) == (2, 0, 0)
    after = {m["relpath"]: m for m in db.list_media(conn)}
    film, ep = after["Filme/x.mp4"], after["Serien/Show/Staffel 1/Show S01E01.mp4"]
    assert film["genres"] == ["Kriegsfilm", "Drama"] and film["certifications"] == ["FSK 12"] and film["min_age"] == 12
    assert ep["genres"] == ["Science Fiction", "Adventure"]
    assert [s["language"] for s in ep["subtitle_streams"]] == ["de"]
    for key in ("id", "duration", "width", "fingerprint", "video_codec", "mtime"):
        assert film[key] == before["Filme/x.mp4"][key]
    assert scan(conn, [root]).unchanged == 2
    assert scan(conn, [root], refresh_metadata=True).updated == 2
    (root / "Filme/x.nfo").unlink()
    scan(conn, [root])
    assert {m["relpath"]: m["genres"] for m in db.list_media(conn)}["Filme/x.mp4"] == []


@needs_ffmpeg
def test_nfo_without_read_permission(tmp_path, monkeypatch):
    from hometv import metadata

    root = tmp_path / "media"
    make_video(root / "x.mp4", "64x48")
    nfo = write(root / "x.nfo", TMM_MOVIE)
    conn = db.connect(tmp_path / "db.sqlite3")
    real_access, real_parse = metadata.os.access, metadata._parse_xml
    monkeypatch.setattr(metadata.os, "access", lambda p, mode: False if Path(p) == nfo else real_access(p, mode))
    monkeypatch.setattr(metadata, "_parse_xml", lambda p: None if p == nfo else real_parse(p))
    assert scan(conn, [root]).nfo_unreadable == 1
    assert db.list_media(conn)[0]["genres"] == []
    monkeypatch.undo()  # permission fixed: neither size nor time of the file changed
    r = scan(conn, [root])
    assert (r.updated, r.nfo_unreadable) == (1, 0) and db.list_media(conn)[0]["genres"] == ["Kriegsfilm", "Drama"]


@needs_ffmpeg
def test_one_bad_file_does_not_stop_the_scan(tmp_path, monkeypatch):
    from hometv import scanner

    root = tmp_path / "media"
    for name in "abc":
        make_video(root / f"{name}.mp4", "64x48")
    real = scanner.read_metadata
    conn = db.connect(tmp_path / "db.sqlite3")
    calls = []

    def flaky(sidecars):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return real(sidecars)
    monkeypatch.setattr(scanner, "read_metadata", flaky)
    r = scan(conn, [root], workers=1)
    assert (r.added, r.failed) == (2, 1)
    assert scan(conn, [root]).added == 1


@needs_ffmpeg
def test_upgrade_reads_nfo_again_without_probe(tmp_path, monkeypatch):
    from hometv import scanner

    root = tmp_path / "media"
    make_video(root / "x.mp4", "64x48")
    write(root / "x.nfo", TMM_MOVIE)
    conn = db.connect(tmp_path / "db.sqlite3")
    scan(conn, [root])
    with conn:  # as left by version 0.16
        conn.execute("ALTER TABLE media DROP COLUMN certifications")
        conn.execute("ALTER TABLE media DROP COLUMN min_age")
        conn.execute("UPDATE media SET sidecar_sig = 'x.nfo:1:1|-|-'")
    conn.close()
    conn = db.connect(tmp_path / "db.sqlite3")
    monkeypatch.setattr(scanner, "probe", None)
    assert scan(conn, [root]).updated == 1
    assert db.list_media(conn)[0]["certifications"] == ["FSK 12"]


@needs_ffmpeg
def test_api_values_and_metadata_scan(tmp_path):
    from fastapi.testclient import TestClient

    from hometv.app import create_app
    from hometv.config import Settings

    make_video(tmp_path / "media/Filme/x.mp4", "64x48", seconds=2)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/channels.yaml").write_text("channels: [{number: 1, name: Kinder, include: [{age_max: 12}]}]")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        client.post("/api/library/scan")
        assert client.get("/api/channels").json()["channels"] == []
        write(tmp_path / "media/Filme/x.nfo", TMM_MOVIE)
        assert client.post("/api/library/scan").json()["updated"] == 1
        assert [c["name"] for c in client.get("/api/channels").json()["channels"]] == ["Kinder"]
        values = client.get("/api/library/values").json()
        assert {"value": "Kriegsfilm", "count": 1} in values["genre"]
        [rating] = values["certification"]
        assert (rating["value"], rating["count"]) == ("FSK 12", 1) and "12" in rating["hint"]
        assert client.post("/api/library/scan?metadata=true").json()["updated"] == 1
        assert "metadata=true" in client.get("/").text
