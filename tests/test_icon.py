import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from hometv.app import APP_ICON, create_app
from hometv.config import Settings


@pytest.fixture
def client(tmp_path):
    (tmp_path / "media").mkdir()
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings), base_url="http://nas:8410") as c:
        yield c


def test_icon_is_valid_svg():
    root = ET.fromstring(APP_ICON)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.get("viewBox") == "0 0 256 256"


def test_icon_served_and_linked(client):
    r = client.get("/icon.svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert r.content == APP_ICON
    r = client.get("/favicon.ico", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/icon.svg"
    for page in ("/", "/guide", "/requests", "/channels/edit"):
        assert 'rel="icon" type="image/svg+xml" href="/icon.svg"' in client.get(page).text, page
