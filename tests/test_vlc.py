import json
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from hometv import vlc
from hometv.app import create_app
from hometv.config import Settings
from hometv.i18n import Translator

URL = "http://192.168.1.10:8410/stream/1.ts"
ANDROID = "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 Chrome/142.0.0.0 Mobile Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 Version/18.6 Mobile/15E148 Safari/604.1"
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.6 Safari/605.1.15"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/142.0.0.0 Safari/537.36"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "media").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "channels.yaml").write_text(
        "channels:\n  - {number: 1, name: 'Tom & \"Jerry\"', type: teletext, requests: true}\n"
        "  - {number: 2, name: Info, type: teletext}\n", encoding="utf-8")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0,
                        base_url="http://192.168.1.10:8410")
    with TestClient(create_app(settings), base_url="http://localhost:8410") as c:
        yield c


def test_icon(client):
    assert ET.fromstring(vlc.ICON).tag == "{http://www.w3.org/2000/svg}svg"
    r = client.get("/vlc.svg")
    assert r.content == vlc.ICON and r.headers["content-type"].startswith("image/svg+xml")


def test_single_channel_playlist(client):
    r = client.get("/stream/2.m3u")
    assert r.headers["content-disposition"] == 'attachment; filename="hometv-2.m3u"'
    assert r.headers["content-type"].startswith("audio/x-mpegurl")
    assert [x for x in r.text.splitlines() if not x.startswith("#")] == ["http://192.168.1.10:8410/stream/2.ts"]
    assert client.get("/stream/99.m3u").status_code == 404


def test_playlist_is_only_a_download_when_asked(client):
    assert "content-disposition" not in client.get("/playlist.m3u").headers
    r = client.get("/playlist.m3u?download=true")
    assert r.headers["content-disposition"] == 'attachment; filename="hometv.m3u"'
    assert r.text == client.get("/playlist.m3u").text


def test_pages_link_with_the_configured_address(client):
    index, guide = client.get("/").text, client.get("/guide").text
    for page in (index, guide):
        for n in (1, 2):
            assert f'href="/stream/{n}.m3u" data-url="http://192.168.1.10:8410/stream/{n}.ts"' in page
        assert "Tom &amp; &quot;Jerry&quot;" in page
    assert 'data-url="http://192.168.1.10:8410/playlist.m3u"' in index
    assert "http://192.168.1.10:8410/stream/__NUMBER__.ts" in client.get("/requests").text
    for page in (index, guide, client.get("/requests").text):
        assert "function vlcHref" in page and 'data-url="http://localhost' not in page


def test_labels_are_translated():
    assert 'title="Info in VLC öffnen"' in vlc.channel_link(1, "Info", "http://nas", Translator("de"))
    assert 'title="Open all channels in VLC"' in vlc.playlist_link("http://nas", Translator("en"))


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("url, ua, touch, expected", [
    (URL, ANDROID, 5, "intent://192.168.1.10:8410/stream/1.ts#Intent;action=android.intent.action.VIEW;scheme=http;"
                      "type=video/mp2t;package=org.videolan.vlc;end"),
    ("https://tv.home/x/stream/1.ts", ANDROID, 5, "intent://tv.home/x/stream/1.ts#Intent;action=android.intent.action.VIEW;"
                                                  "scheme=https;type=video/mp2t;package=org.videolan.vlc;end"),
    (URL, IPHONE, 5, "vlc-x-callback://x-callback-url/stream?url=http%3A%2F%2F192.168.1.10%3A8410%2Fstream%2F1.ts"),
    (URL, MAC, 5, "vlc-x-callback://x-callback-url/stream?url=http%3A%2F%2F192.168.1.10%3A8410%2Fstream%2F1.ts"),  # iPad
    (URL, MAC, 0, None),
    (URL, WINDOWS, 10, None),
])
def test_link_per_device(url, ua, touch, expected):
    func = vlc.SCRIPT.split("<script>")[1].split("document.addEventListener")[0]
    args = ", ".join(json.dumps(a) for a in (url, vlc.STREAM_TYPE, ua, touch))
    out = subprocess.run(["node", "-e", f"{func}\nconsole.log(JSON.stringify(vlcHref({args})))"],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == expected
