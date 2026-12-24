import re

import pytest
from fastapi.testclient import TestClient

from hometv import channels, qr
from hometv.app import create_app
from hometv.config import Settings
from hometv.guide import render_guide
from hometv.i18n import Translator
from hometv.schedule import make_schedule


@pytest.fixture
def client(tmp_path):
    (tmp_path / "media").mkdir()
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings), base_url="http://192.168.1.10:8410") as c:
        yield c


@pytest.mark.parametrize("path", ["/", "/guide", "/requests"])
def test_every_page_offers_its_own_code(client, path):
    page = client.get(path).text
    assert "<details id=qr" in page and f"<code>http://192.168.1.10:8410{path}</code>" in page
    assert qr.svg(f"http://192.168.1.10:8410{path}") in page


def test_no_code_for_localhost():
    panel = qr.panel("http://localhost:8410", "/", Translator("en"))
    assert "<svg" not in panel and "Address for players" in panel


def test_only_the_running_program_opens_the_player():
    items = [channels.Item(media_id=n, path=f"/{n}.mkv", relpath=f"{n}.mkv", title=f"Film {n}", duration=1800.0)
             for n in (1, 2)]
    sched = make_schedule(channels.Channel(number=7, name="Films", items=items, order="sequential"))
    page = render_guide([sched], Translator("en"), "", 1_800_000_000.0, base_url="http://nas:8410")
    cells = re.findall(r"<(a|button) ([^>]*)class='(prog[^']*)'", page)
    running = [(tag, attrs) for tag, attrs, cls in cells if cls == "prog now"]
    assert len(running) == 1 and len(cells) > 5
    assert running[0][0] == "a" and 'data-url="http://nas:8410/stream/7.ts"' in running[0][1]
    assert {(tag, "data-url" in attrs) for tag, attrs, cls in cells if cls != "prog now"} == {("button", False)}
