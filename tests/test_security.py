"""Web UI/API protection and hardened inputs (see hometv/security.py)."""

import time

import pytest
from fastapi.testclient import TestClient

from hometv import channels, db
from hometv.app import create_app
from hometv.channels import ConfigError, parse_config
from hometv.config import Settings
from hometv.iptv import m3u
from hometv.security import check_size, cross_site, host_allowed

CONFIG = "channels:\n- number: 1\n  name: Test\n  include: [{category: Filme}]\n"


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "media").mkdir()
    return Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)


@pytest.mark.parametrize("host, ok", [
    ("192.168.1.10:8410", True), ("[fe80::1]:8410", True), ("nas:8410", True), ("truenas", True),
    ("nas.local", True), ("nas.fritz.box:8410", True), ("tv.home.arpa", True), ("localhost:8410", True),
    ("evil.example.com", False), ("evil.example.com:8410", False), ("rebind.attacker.io", False),
    ("", False), ("nas:abc", False), ("a b", False), ("nas/x", False),
])
def test_host_allowed(host, ok):
    assert host_allowed(host) is ok


def test_host_allowed_extra():
    assert host_allowed("tv.example.com", ["tv.example.com"])
    assert host_allowed("tv.example.com:443", ["*.example.com"])
    assert not host_allowed("example.com.evil.io", ["*.example.com"])
    assert host_allowed("anything.example.org", ["*"])


@pytest.mark.parametrize("method, headers, refused", [
    ("GET", {"sec-fetch-site": "cross-site"}, False),
    ("PUT", {"sec-fetch-site": "cross-site"}, True),
    ("POST", {"sec-fetch-site": "same-site"}, True),
    ("POST", {"sec-fetch-site": "same-origin"}, False),
    ("POST", {"sec-fetch-site": "none"}, False),
    ("POST", {"host": "nas:8410", "origin": "http://nas:8410"}, False),
    ("POST", {"host": "nas:8410", "origin": "http://evil.example.com"}, True),
    ("POST", {"host": "nas:8410", "origin": "null"}, True),
    ("DELETE", {"host": "nas:8410", "referer": "http://evil.example.com/page"}, True),
    ("POST", {"host": "hometv:8410", "x-forwarded-host": "tv.example.com", "origin": "https://tv.example.com"}, False),
    ("POST", {"host": "nas:8410"}, False),  # curl, scripts
])
def test_cross_site(method, headers, refused):
    assert cross_site(method, headers) is refused


def test_dns_rebinding_refused(settings):
    with TestClient(create_app(settings), base_url="http://evil.example.com") as client:
        r = client.put("/api/channels/config", content=CONFIG)
        assert r.status_code == 421 and "HOMETV_ALLOWED_HOSTS" in r.json()["detail"]
        assert client.get("/api/library").status_code == 421
        assert client.get("/health").status_code == 200  # container health check
    assert not (settings.data_dir / "channels.yaml").exists()


def test_allowed_hosts_setting_and_base_url(tmp_path, settings):
    from dataclasses import replace

    proxied = replace(settings, allowed_hosts="tv.example.com")
    with TestClient(create_app(proxied), base_url="http://tv.example.com") as client:
        assert client.get("/api/library").status_code == 200
    with_base = replace(settings, base_url="https://hometv.example.net")
    with TestClient(create_app(with_base), base_url="http://hometv.example.net") as client:
        assert client.get("/playlist.m3u").status_code == 200


def test_cross_site_write_refused(settings):
    with TestClient(create_app(settings), base_url="http://192.168.1.10:8410") as client:
        evil = {"Origin": "http://evil.example.com", "Content-Type": "text/plain"}
        assert client.put("/api/channels/config", content=CONFIG, headers=evil).status_code == 403
        assert client.post("/api/library/scan", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.put("/api/address", json={"base_url": "http://evil:1"}, headers=evil).status_code == 403
        assert not (settings.data_dir / "channels.yaml").exists()
        # The page itself (same origin) still works.
        same = {"Origin": "http://192.168.1.10:8410", "Sec-Fetch-Site": "same-origin"}
        assert client.put("/api/channels/config", content=CONFIG, headers=same).status_code == 200
        r = client.get("/")
        assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"


def test_body_limit(settings):
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/channels/parse", content="#" * (3 * 1024 * 1024)).status_code == 413


BOMB = "a: &a [x, x, x, x, x, x, x, x, x, x]\n" + "".join(
    f"{n}: &{n} [*{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}]\n"
    for p, n in zip("abcdefgh", "bcdefghi")
) + "channels: []\n"


def test_yaml_bomb_refused(settings):
    with pytest.raises(ValueError):
        import yaml
        check_size(yaml.safe_load(BOMB))
    with pytest.raises(ConfigError, match="too many"):
        parse_config(BOMB)
    with TestClient(create_app(settings)) as client:
        start = time.monotonic()
        assert client.post("/api/channels/parse", content=BOMB).json()["ok"] is False
        assert client.put("/api/channels/config", content=BOMB).status_code == 422
        assert time.monotonic() - start < 5
    # Normal anchors still work.
    check_size({"a": [1, 2], "b": [[1, 2]] * 50})


def test_poster_only_from_media_folders(settings, tmp_path):
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"secret")
    inside = settings.media_dirs[0] / "Film-poster.jpg"
    inside.write_bytes(b"jpeg")
    conn = db.connect(settings.db_path)
    base = {"root": str(settings.media_dirs[0]), "size": 1, "mtime": 1.0, "title": "x", "duration": 60.0}
    ids = {}
    for name, poster in [("out", str(secret)), ("dots", str(settings.media_dirs[0] / ".." / "secret.png")),
                         ("txt", str(settings.data_dir / "hometv.sqlite3")), ("ok", str(inside))]:
        db.upsert(conn, {**base, "path": f"/m/{name}.mkv", "relpath": f"{name}.mkv", "poster": poster})
        ids[name] = conn.execute("select id from media where relpath = ?", (f"{name}.mkv",)).fetchone()[0]
    conn.commit()
    conn.close()
    with TestClient(create_app(settings)) as client:
        assert client.get(f"/poster/{ids['ok']}").content == b"jpeg"
        for name in ("out", "dots", "txt"):
            assert client.get(f"/poster/{ids[name]}").status_code == 404, name


def test_playlist_names_cannot_add_entries():
    ch = channels.Channel(number=1, name="News\nhttp://evil/stream.ts", items=[])
    text = m3u([ch], "http://nas:8410")
    assert "\nhttp://evil" not in text and text.count("\n") == 3


def test_forwarded_headers_validated(settings):
    with TestClient(create_app(settings)) as client:
        bad = client.get("/api/address", headers={"X-Forwarded-Host": "evil\"><script>", "X-Forwarded-Proto": "https"}).json()
        assert bad["source"] == "request"
        odd = client.get("/api/address", headers={"X-Forwarded-Host": "tv.home", "X-Forwarded-Proto": "javascript",
                                                  "X-Forwarded-Prefix": "/a b"}).json()
        assert odd["base_url"] == "http://tv.home"


def test_slow_regex_is_disabled_after_first_timeout(monkeypatch):
    calls = []
    real = channels._regex

    class Slow:
        def search(self, text, timeout):
            calls.append(text)
            raise TimeoutError

    monkeypatch.setattr(channels, "_regex", lambda p: Slow() if p == "(a+)+$" else real(p))
    monkeypatch.setattr(channels, "_SLOW_PATTERNS", set())
    assert not any(channels._regex_search("(a+)+$", "a" * 40 + "b") for _ in range(50))
    assert len(calls) == 1


def test_catastrophic_regex_stays_fast():
    start = time.monotonic()
    channels._SLOW_PATTERNS.discard("(a+)+$")
    for _ in range(200):
        channels._regex_search("(a+)+$", "a" * 5000 + "b")
    assert time.monotonic() - start < 2
