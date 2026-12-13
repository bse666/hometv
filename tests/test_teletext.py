import asyncio
import subprocess
from datetime import datetime, timezone

import pytest

from hometv.channels import ConfigError, build, parse_config
from hometv.i18n import Translator
from hometv.schedule import make_schedule
from hometv.stream import ChannelStream, OutputProfile, ffmpeg_command
from hometv.teletext import COLOURS, MARK, Teletext, layers, write_layers
from hometv.transcode import summary

from .conftest import needs_ffmpeg

UTC = timezone.utc
CONFIG = """
channels:
  - {number: 1, name: Serien, include: [{category: S}]}
  - {number: 2, name: Filme, include: [{category: F}]}
  - {number: 100, name: HomeTV Text, type: teletext, page_seconds: 5}
"""


def media():
    rows = [{"id": i, "path": f"/m/S/e{i}.mkv", "relpath": f"S/Show S01E0{i}.mkv", "title": f"Episode {i}",
             "series": "Show", "season": 1, "episode": i, "duration": 1800.0, "category": "S"} for i in range(1, 5)]
    rows += [{"id": 10 + i, "path": f"/m/F/f{i}.mkv", "relpath": f"F/f{i}.mkv", "title": f"Film {i}", "year": 1980 + i,
              "duration": 5400.0, "category": "F"} for i in range(3)]
    return rows


def lineup(config=CONFIG):
    chans = build(parse_config(config), media())
    return chans, {c.number: make_schedule(c, epoch=0, tz=UTC) for c in chans}


def test_teletext_channel_needs_no_videos():
    chans, scheds = lineup()
    tt = chans[-1]
    assert tt.type == "teletext" and tt.page_seconds == 5 and tt.items[0].kind == "teletext"
    assert scheds[100].at(12345).item.kind == "teletext"
    assert summary(tt, default_mode="auto", copy_above_height=1080) == {"transcode": 0, "copy": 0}
    with pytest.raises(ConfigError):
        parse_config("channels: [{number: 1, type: radio, include: [{}]}]")
    with pytest.raises(ConfigError):
        parse_config("channels: [{number: 1}]")  # a normal channel still needs rules
    assert parse_config("channels: [{number: 9, type: teletext, show: [1, 2]}]")[0].teletext_show == (1, 2)


def test_pages_list_now_next_and_tonight():
    chans, scheds = lineup()
    tt = Teletext(lambda: list(scheds.values()), Translator("de"), tz=UTC)
    now = datetime(2026, 1, 5, 12, 0, tzinfo=UTC).timestamp()
    pages = tt.pages(chans[-1], now, 60)
    text = "\n".join("".join(t for _, t in row) for p in pages for row in p.rows)
    assert "JETZT UND DANACH" in text and "HEUTE ABEND 20:15" in text
    assert "Serien" in text and "Filme" in text and "HomeTV Text" not in text  # not listed itself
    cur = scheds[1].program_at(now)
    assert cur.item.display_title in text
    late = tt.pages(chans[-1], datetime(2026, 1, 5, 21, 0, tzinfo=UTC).timestamp(), 60)
    assert any("MORGEN ABEND" in t for p in late for _, t in p.rows[0])
    only = Teletext(lambda: list(scheds.values()), Translator("en"), tz=UTC)
    chans[-1].teletext_show = (2,)
    text = "\n".join("".join(t for _, t in row) for p in only.pages(chans[-1], now, 60) for row in p.rows)
    assert "Filme" in text and "Serien" not in text


def test_frame_layers_line_up(tmp_path):
    chans, scheds = lineup()
    tt = Teletext(lambda: list(scheds.values()), Translator("en"), tz=UTC)
    now = datetime(2026, 1, 5, 12, 0, 7, tzinfo=UTC).timestamp()
    texts = tt.frame(chans[-1], now, 60, 5, margin=2)
    rows = {c: texts[c].split("\n") for c in COLOURS}
    assert len({len(v) for v in rows.values()}) == 1  # same number of lines in every colour
    assert all(line.startswith(MARK + "  ") for v in rows.values() for line in v)
    assert "Mon 05.01." in texts["yellow"] and "12:00:07" in texts["yellow"]
    assert "HomeTV" in texts["magenta"]
    write_layers(str(tmp_path), texts)
    assert (tmp_path / "tt_white.txt").read_text(encoding="utf-8") == texts["white"]
    # Segments land on their columns; other colours leave spaces there.
    lay = layers([[("cyan", "ab"), ("white", "cd")]], 10)
    assert lay["cyan"] == MARK + "ab" and lay["white"] == MARK + "  cd"


def test_teletext_command(tmp_path):
    chans, _ = lineup()
    cmd = ffmpeg_command(chans[-1].items[0], channel=chans[-1], offset=0, length=10, ts_offset=0,
                         profile=OutputProfile(), workdir=str(tmp_path))
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.count("reload=1") == len(COLOURS) and "drawbox" in graph
    assert all((tmp_path / f"tt_{c}.txt").exists() for c in COLOURS)


@needs_ffmpeg
def test_teletext_stream_renders(tmp_path):
    chans, scheds = lineup()
    tt = Teletext(lambda: list(scheds.values()), Translator("en"), tz=UTC)
    ch = chans[-1]

    async def run():
        cs = ChannelStream(ch, scheds[100], OutputProfile(height=240, preset="ultrafast"), "ffmpeg",
                           clock=lambda: 1_767_614_400.0, teletext=tt)
        q = cs.subscribe()
        data = bytearray()
        while len(data) < 60_000:
            data += await asyncio.wait_for(q.get(), timeout=20)
        await cs.stop()
        return bytes(data)

    out = tmp_path / "tt.ts"
    out.write_bytes(asyncio.run(run()))
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(out)], capture_output=True, text=True)
    assert r.stdout.strip().startswith("426,240")
