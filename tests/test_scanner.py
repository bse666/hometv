import os

from fastapi.testclient import TestClient

from hometv import db
from hometv.app import create_app
from hometv.config import Settings
from hometv.scanner import scan

from .conftest import make_video, needs_ffmpeg


@needs_ffmpeg
def test_scan_add_update_remove(tmp_path):
    media = tmp_path / "media"
    a = make_video(media / "Serien/Show/Staffel 1/Show S01E01.mp4", "640x480")
    b = make_video(media / "Filme/Film (1999).mkv", "1280x720")
    (media / "Filme/notes.txt").write_text("ignored")
    (media / "Filme/broken.avi").write_bytes(b"garbage")
    conn = db.connect(tmp_path / "data/db.sqlite3")

    r = scan(conn, [media], workers=2)
    assert (r.found, r.added, r.failed) == (3, 3, 1)
    items = {m["relpath"]: m for m in db.list_media(conn)}
    ep = items["Serien/Show/Staffel 1/Show S01E01.mp4"]
    assert (ep["series"], ep["season"], ep["episode"], ep["aspect"]) == ("Show", 1, 1, "4:3")
    assert {m["aspect"] for m in items.values()} == {"4:3", "16:9"}
    assert db.list_media(conn, aspect="16:9")[0]["year"] == 1999

    r = scan(conn, [media])
    assert (r.unchanged, r.added, r.updated) == (3, 0, 0)

    make_video(a, "1280x720")  # same path, new content
    os.utime(a, (1, 1))
    b.unlink()
    r = scan(conn, [media])
    assert (r.updated, r.removed) == (1, 1)
    assert [m["aspect"] for m in db.list_media(conn)] == ["16:9"]


@needs_ffmpeg
def test_empty_or_missing_root_keeps_library(tmp_path):
    media = tmp_path / "media"
    make_video(media / "x.mp4", "640x480")
    conn = db.connect(tmp_path / "db.sqlite3")
    scan(conn, [media])
    (media / "x.mp4").rename(tmp_path / "x.mp4")  # simulate unmounted share
    assert scan(conn, [media]).removed == 0
    assert scan(conn, [tmp_path / "nope"]).removed == 0
    assert len(db.list_media(conn)) == 1


@needs_ffmpeg
def test_api(tmp_path):
    make_video(tmp_path / "media/Filme/a.mp4", "640x480")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.post("/api/library/scan").json()["found"] == 1
        stats = client.get("/api/library/stats").json()
        assert stats["files"] == 1 and stats["by_aspect"] == {"4:3": 1}
        assert client.get("/api/library", params={"aspect": "4:3"}).json()[0]["category"] == "Filme"
        assert client.get("/api/library", params={"aspect": "21:9"}).status_code == 422


def test_settings_from_env(tmp_path):
    s = Settings.from_env({"HOMETV_MEDIA_DIRS": f"/a{os.pathsep}/b", "HOMETV_PORT": "9000"})
    assert [str(p) for p in s.media_dirs] == ["/a", "/b"] and s.port == 9000
    assert Settings.from_env({}).media_dirs[0].as_posix() == "/media"


def test_migration_from_first_schema(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA.replace("    interlaced      INTEGER NOT NULL DEFAULT 0,\n", "").replace("    audio_streams   TEXT,\n", ""))
    old.execute("INSERT INTO media (path, root, relpath, size, mtime, title) VALUES ('/m/a', '/m', 'a', 1, 5, 'a')")
    old.commit()
    old.close()
    conn = db.connect(path)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(media)")}
    assert {"interlaced", "audio_streams"} <= cols
    assert db.known_files(conn)["/m/a"] == (1, -1)  # forces a re-probe


@needs_ffmpeg
def test_logs_status_and_channel_editor(tmp_path):
    make_video(tmp_path / "media/Movies/a.mp4", "640x480")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        client.post("/api/library/scan")
        assert client.get("/api/status").json()["encoder"] == "libx264 (CPU)"
        assert any("scan finished" in r["message"] for r in client.get("/api/logs").json())
        assert client.get("/api/channels/config").json()["exists"] is False
        good = "channels:\n  - number: 4\n    name: Films\n    include: [{category: Movies}]\n"
        prev = client.post("/api/channels/preview", content=good, headers={"Content-Type": "text/plain"}).json()
        assert prev["ok"] and prev["channels"][0]["videos"] == 1
        bad = client.put("/api/channels/config", content="channels: [{}]", headers={"Content-Type": "text/plain"})
        assert bad.status_code == 422
        assert client.put("/api/channels/config", content=good, headers={"Content-Type": "text/plain"}).status_code == 200
        assert (tmp_path / "data/channels.yaml").read_text() == good
        assert [c["name"] for c in client.get("/api/channels").json()["channels"]] == ["Films"]
        assert "Films" in client.get("/").text and client.get("/channels/edit").status_code == 200
        page = client.get("/channels/edit").text
        assert "id=side" in page and "sec_basics" in page and "* 47) % 360" in page


@needs_ffmpeg
def test_editor_parse_and_dump_roundtrip(tmp_path):
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        text = 'channels:\n  - number: 1\n    include: [{any: [{genre: Crime}, {rating_min: 8}]}]\n    blocks: [{start: "20:15", end: "22:00"}]\n'
        parsed = client.post("/api/channels/parse", content=text, headers={"Content-Type": "text/plain"}).json()
        assert parsed["ok"] and parsed["data"]["channels"][0]["blocks"][0]["start"] == "20:15"
        dumped = client.post("/api/channels/dump", json=parsed["data"]).json()["text"]
        from hometv.channels import parse_config
        [spec] = parse_config(dumped)
        assert spec.blocks[0].start == 1215 and spec.include == [{"any": [{"genre": "Crime"}, {"rating_min": 8}]}]
        assert client.post("/api/channels/parse", content="channels: [", headers={"Content-Type": "text/plain"}).json()["ok"] is False


@needs_ffmpeg
def test_guide_page(tmp_path):
    make_video(tmp_path / "media/Movies/a.mp4", "64x48", seconds=300)
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        client.post("/api/library/scan")
        page = client.get("/guide", params={"hours": 3})
        assert page.status_code == 200 and "class='prog now'" in page.text and "<div class=nowline" in page.text
        later = client.get("/guide", params={"offset": 6}).text
        assert "<div class=nowline" not in later and "prog" in later
        data = client.get("/api/guide").json()
        assert data["channels"][0]["programs"] and data["end"] - data["start"] == 6 * 3600
        assert "/guide" in client.get("/").text


def test_playlist_address(tmp_path):
    from hometv.address import clean_url, is_loopback

    assert clean_url("nas.local:8410/") == "http://nas.local:8410" and is_loopback("http://127.0.0.1:8410")
    assert not is_loopback("http://192.168.1.10:8410")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings), base_url="http://localhost:8410") as client:
        assert client.get("/api/address").json()["loopback"] is True
        assert "localhost" in client.get("/").text and "class=error" in client.get("/").text
        proxied = client.get("/api/address", headers={"X-Forwarded-Host": "tv.home", "X-Forwarded-Proto": "https"}).json()
        assert proxied["base_url"] == "https://tv.home" and proxied["source"] == "proxy"
        lan = TestClient(client.app, base_url="http://192.168.1.10:8410")
        assert lan.get("/api/address").json()["base_url"] == "http://192.168.1.10:8410"
        assert client.put("/api/address", json={"base_url": "not a url!"}).status_code == 422
        assert client.put("/api/address", json={"base_url": "192.168.1.20:8410"}).json()["source"] == "saved"
        assert "http://192.168.1.20:8410/stream/" in client.get("/playlist.m3u").text or client.get("/playlist.m3u").text.startswith("#EXTM3U url-tvg=\"http://192.168.1.20:8410/epg.xml\"")
    # Saved address survives a restart; the environment variable wins over it.
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/address").json()["base_url"] == "http://192.168.1.20:8410"
    env = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0, base_url="http://tv:8410")
    with TestClient(create_app(env)) as client:
        assert client.get("/api/address").json()["source"] == "env"
