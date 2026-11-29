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
