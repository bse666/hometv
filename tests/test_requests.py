import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from hometv import db
from hometv.app import create_app
from hometv.channels import Channel, Item
from hometv.config import Settings
from hometv.requests import Request, RequestConflict, RequestError, RequestSchedule, RequestStore, next_free
from hometv.schedule import Schedule

from .conftest import make_video, needs_ffmpeg


def add_media(conn, i, minutes):
    db.upsert(conn, {"path": f"/m/{i}.mkv", "root": "/m", "relpath": f"Movies/{i}.mkv", "size": 1, "mtime": 1,
                     "title": f"Film {i}", "category": "Movies", "duration": minutes * 60.0, "width": 640, "height": 480})
    return conn.execute("SELECT id FROM media WHERE path = ?", (f"/m/{i}.mkv",)).fetchone()[0]


def test_request_overlays_regular_program(tmp_path):
    conn = db.connect(tmp_path / "db.sqlite")
    special = add_media(conn, 1, 90)
    store = RequestStore(conn)
    items = [Item(media_id=100 + i, path=f"/r/{i}", relpath=f"{i}.mkv", title=str(i), duration=1800.0) for i in range(4)]
    base = Schedule(Channel(number=5, name="Wunsch", items=items, order="sequential", requests=True), epoch=0)
    sched = RequestSchedule(base, store)
    now = 10_000.0
    store.add(5, special, now + 2000, now=now)
    slots = sched.between(now, now + 4 * 3600)
    req = next(s for s in slots if s.item.media_id == special)
    assert (req.start, req.end) == (now + 2000, now + 2000 + 5400)
    before, after = slots[slots.index(req) - 1], slots[slots.index(req) + 1]
    assert before.end == req.start and after.start == req.end
    # The regular programme ran on underneath, so it resumes mid-video.
    assert after.skip == pytest.approx(base.at(req.end).offset(req.end))
    assert all(a.end == b.start for a, b in zip(slots, slots[1:]))
    with pytest.raises(RequestError, match="overlaps"):
        store.add(5, special, now + 3000, now=now)
    with pytest.raises(RequestError, match="past"):
        store.add(5, special, now - 3600, now=now)
    # Survives a restart.
    assert [q.start for q in RequestStore(conn).for_channel(5)] == [now + 2000]


def test_conflict_suggests_next_free_start(tmp_path):
    conn = db.connect(tmp_path / "db.sqlite")
    long, short = add_media(conn, 1, 90), add_media(conn, 2, 20)
    store = RequestStore(conn)
    now = 600_000.0  # a full minute
    first = store.add(5, long, now, now=now)  # "right now", runs until now + 90 min
    with pytest.raises(RequestConflict) as exc:
        store.add(5, short, now + 5, now=now)
    assert exc.value.suggested == first.end
    # A second order right after the first, then a 10-minute gap: 20 minutes don't fit there.
    store.add(5, long, first.end + 30 * 60, now=now)
    with pytest.raises(RequestConflict) as exc:
        store.add(5, long, now + 60, now=now)
    assert exc.value.suggested == first.end + 30 * 60 + 90 * 60
    assert store.suggest(5, long, now + 60) == ("Film 1", exc.value.suggested)
    assert store.suggest(5, short, first.end) is None  # fits, nothing to suggest
    # Taking the suggestion works; other channels are not affected.
    assert store.add(5, short, first.end, now=now).start == first.end
    assert store.add(6, short, now + 5, now=now).start == now + 5


def test_next_free_rounds_up_to_full_minutes():
    item = Item(media_id=1, path="/a", relpath="a", title="a", duration=100.5)
    orders = [Request(1, 5, item, 600.0)]
    assert next_free(orders, 650.0, 60) == 720.0  # ends 700.5 -> next full minute
    assert next_free(orders, 0.0, 60) == 0.0  # fits before
    assert next_free(orders, 560.0, 60) == 720.0


@needs_ffmpeg
def test_request_api_and_page(tmp_path):
    make_video(tmp_path / "media/Movies/Big Film.mp4", "64x48", seconds=120)
    make_video(tmp_path / "media/Series/Show S01E01.mp4", "64x48", seconds=60)
    data = tmp_path / "data"
    data.mkdir()
    (data / "channels.yaml").write_text(
        "channels:\n  - {number: 1, name: Normal, include: [{}]}\n"
        "  - {number: 9, template: request_tv, name: Wunsch, include: [{}]}\n")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=data, scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        client.post("/api/library/scan")
        found = client.get("/api/library/search", params={"q": "big"}).json()
        assert [f["title"] for f in found] == ["Big Film"]
        assert client.get("/api/requests").json()["channels"] == [{"number": 9, "name": "Wunsch"}]
        start = time.time() + 600
        r = client.post("/api/requests", json={"channel": 9, "media_id": found[0]["id"], "start": start})
        assert r.status_code == 200 and r.json()["title"] == "Big Film"
        clash = client.post("/api/requests", json={"channel": 9, "media_id": found[0]["id"], "start": start + 30})
        assert clash.status_code == 409 and "overlaps" in clash.json()["detail"]
        assert clash.json()["suggested_start"] >= r.json()["end"]
        assert client.post("/api/requests", json={"channel": 9, "media_id": found[0]["id"],
                                                  "start": clash.json()["suggested_start"]}).status_code == 200
        assert client.post("/api/requests", json={"channel": 1, "media_id": found[0]["id"]}).status_code == 422
        sched = client.get("/api/channels/9/schedule", params={"hours": 1}).json()
        assert any(s["title"] == "Big Film" and abs(s["start"] - start) < 1 for s in sched)
        assert "Big Film" in client.get("/guide").text
        page = client.get("/requests")
        assert page.status_code == 200 and "/api/requests" in page.text
        assert "take_suggestion" in page.text and "suggested_start" in page.text
        for q in client.get("/api/requests").json()["requests"]:
            assert client.delete(f"/api/requests/{q['id']}").status_code == 200
        assert client.get("/api/requests").json()["requests"] == []


@needs_ffmpeg
def test_request_now_interrupts_running_stream(tmp_path):
    from hometv.probe import probe
    from hometv.stream import ChannelStream, OutputProfile

    conn = db.connect(tmp_path / "db.sqlite")
    reg = make_video(tmp_path / "regular.mp4", "64x48", seconds=30)
    special_path = make_video(tmp_path / "special.mp4", "64x48", seconds=5)
    db.upsert(conn, {"path": str(special_path), "root": str(tmp_path), "relpath": "special.mp4", "size": 1, "mtime": 1,
                     "title": "special", "duration": probe(special_path).duration, "width": 64, "height": 48})
    special = conn.execute("SELECT id FROM media").fetchone()[0]
    store = RequestStore(conn)
    item = Item(media_id=999, path=str(reg), relpath="regular.mp4", title="regular", duration=probe(reg).duration)
    ch = Channel(number=3, name="W", items=[item], requests=True)
    sched = RequestSchedule(Schedule(ch, epoch=0), store)

    async def run():
        cs = ChannelStream(ch, sched, OutputProfile(height=48, preset="ultrafast"), "ffmpeg")
        q = cs.subscribe()

        async def drain():
            while True:
                await q.get()

        drainer = asyncio.create_task(drain())
        await asyncio.sleep(2)
        store.add(3, special, time.time())
        cs.reschedule()
        seen = None
        for _ in range(150):  # up to 15 s
            await asyncio.sleep(0.1)
            if cs.current and cs.current.item.media_id == special:
                seen = cs.current.item.title
                break
        drainer.cancel()
        await cs.stop()
        return seen

    assert asyncio.run(run()) == "special"
