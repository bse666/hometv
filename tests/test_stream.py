import asyncio
import subprocess

from hometv.channels import Channel, Item
from hometv.i18n import Translator
from hometv.iptv import m3u, xmltv
from hometv.schedule import Schedule
from hometv.stream import ChannelStream, OutputProfile, ffmpeg_command, fit, pick_audio, video_filter

from .conftest import make_video, needs_ffmpeg


def item(**kw):
    base = dict(media_id=1, path="/m/a.mkv", relpath="a.mkv", title="A", duration=60.0)
    return Item(**{**base, **kw})


def test_fit_letter_and_pillarbox():
    assert fit(4 / 3, 1280, 720) == (960, 720)
    assert fit(16 / 9, 960, 720) == (960, 540)
    assert fit(2.39, 1280, 720) == (1280, 536)


def test_colour_conversion_in_filter():
    sd = video_filter(item(color_standard="bt601", display_aspect=4 / 3), 1280, 720, 25, tonemap=True)
    assert "in_color_matrix=bt601:out_color_matrix=bt709" in sd and "pad=1280:720" in sd
    hdr = video_filter(item(color_standard="bt2020", hdr=True), 1280, 720, 25, tonemap=True)
    assert "tonemap=" in hdr
    assert "tonemap=" not in video_filter(item(hdr=True), 1280, 720, 25, tonemap=False)
    assert "bwdif" in video_filter(item(interlaced=True), 1280, 720, 25, tonemap=True)


def test_audio_track_choice():
    tracks = (tuple({"index": 1, "language": "eng", "default": True}.items()),
              tuple({"index": 2, "language": "ger", "default": False}.items()))
    assert pick_audio(item(audio_streams=tracks), ("ger", "deu")) == 2
    assert pick_audio(item(audio_streams=tracks), ("fra",)) == 1
    assert pick_audio(item(), ("ger",)) is None


def test_command_without_audio_adds_silence():
    ch = Channel(number=4, name="Test", items=[item()], format="4:3")
    cmd = ffmpeg_command(item(), channel=ch, offset=12, length=48, ts_offset=100, profile=OutputProfile())
    joined = " ".join(cmd)
    assert "-ss 12.000" in joined and "-t 48.000" in joined and "-output_ts_offset 100.000" in joined
    assert "anullsrc" in joined and "pad=960:720" in joined


def test_m3u_and_epg():
    ch = Channel(number=2, name="Retro", items=[item(series="Show", season=1, episode=3, title="Ep")])
    playlist = m3u([ch], "http://nas:8410/")
    assert 'tvg-chno="2"' in playlist and "http://nas:8410/stream/2.ts" in playlist
    epg = xmltv([Schedule(ch, epoch=0)], 0, 300, Translator("de"), "http://nas:8410").decode()
    assert "<title lang=\"de\">Show</title>" in epg and "Staffel 1, Folge 3" in epg
    assert epg.count("<programme") == 5
    ch2 = Channel(number=3, name="M", items=[item(plot="Plot.", genres=("Horror",), poster="/m/p.jpg", rating=8.5)])
    epg2 = xmltv([Schedule(ch2, epoch=0)], 0, 60, Translator("en"), "http://nas:8410").decode()
    assert "<desc lang=\"en\">Plot.</desc>" in epg2 and "<category lang=\"en\">Horror</category>" in epg2
    assert 'src="http://nas:8410/poster/1"' in epg2 and "8.5/10" in epg2


def test_translator_fallback():
    assert Translator("de")("channel.everything") == "Alles"
    assert Translator("xx")("channel.everything") == "Everything"
    assert Translator("de-AT").lang == "de"
    assert Translator("en")("no.such.key") == "no.such.key"


@needs_ffmpeg
def test_stream_crosses_video_boundaries(tmp_path):
    from hometv.probe import probe

    items = []
    for i, size in enumerate(["640x480", "1280x720"]):
        p = make_video(tmp_path / f"v{i}.mp4", size, seconds=2)
        info = probe(p)
        items.append(Item(media_id=i, path=str(p), relpath=p.name, title=p.stem, duration=info.duration,
                          display_aspect=info.display_aspect, color_standard=info.color_standard))
    ch = Channel(number=1, name="T", items=items, order="sequential")
    sched = Schedule(ch, epoch=0)
    profile = OutputProfile(height=240, preset="ultrafast")

    async def run():
        cs = ChannelStream(ch, sched, profile, "ffmpeg", clock=lambda: 0.0)
        q = cs.subscribe()
        data = bytearray()
        while len(data) < 400_000:
            chunk = await asyncio.wait_for(q.get(), timeout=20)
            data += chunk
            if cs.current and cs.current.start >= 4:  # into the second loop
                break
        await cs.stop()
        return bytes(data)

    data = asyncio.run(run())
    assert data[0] == 0x47  # MPEG-TS sync byte
    out = tmp_path / "out.ts"
    out.write_bytes(data)
    pts = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    times = sorted(float(t.strip(",")) for t in pts if t.strip(","))
    assert times[-1] - times[0] > 3.5  # spans more than one source video
    assert max(b - a for a, b in zip(times, times[1:])) < 0.2  # no gaps at the joins
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True).stdout.strip()
    assert size.split()[0] == "426,240"
