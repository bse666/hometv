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


def _subs(*specs):
    return tuple(tuple(sorted(s.items())) for s in specs)


def test_subtitle_choice():
    eng_audio = (tuple({"index": 1, "language": "eng"}.items()),)
    ger_audio = (tuple({"index": 1, "language": "ger"}.items()),)
    subs = _subs(
        {"index": 2, "position": 0, "language": "ger", "codec": "subrip", "forced": True},
        {"index": 3, "position": 1, "language": "ger", "codec": "subrip", "forced": False},
        {"index": 4, "position": 2, "language": "eng", "codec": "hdmv_pgs_subtitle", "forced": False},
    )
    from hometv.stream import pick_subtitle
    full = pick_subtitle(item(audio_streams=eng_audio, subtitle_streams=subs), ("ger",), "eng")
    assert (full.index, full.position, full.image) == (3, 1, False)
    # Audio already German: only forced German subtitles.
    forced = pick_subtitle(item(audio_streams=ger_audio, subtitle_streams=subs), ("ger",), "ger")
    assert forced.index == 2
    assert pick_subtitle(item(subtitle_streams=subs), ("eng",), None).image is True
    assert pick_subtitle(item(subtitle_streams=subs), (), None) is None
    assert pick_subtitle(item(subtitle_streams=subs), ("fra",), None) is None


def test_filter_graph_with_subtitles_osd_and_hw(tmp_path):
    from hometv.stream import SubtitleChoice
    text = SubtitleChoice(index=3, position=1, external=None, image=False)
    g = video_filter(item(), 1280, 720, 25, True, subtitle=text, subtitle_file="/tmp/x/sub.mkv", offset=30,
                     osd_file="/tmp/x/osd.txt", osd_seconds=5)
    assert g.startswith("[0:v]") and g.endswith("[vout]")
    assert "setpts=PTS+30.000/TB,subtitles=filename=/tmp/x/sub.mkv:si=1,setpts=PTS-STARTPTS" in g
    assert "drawtext=" in g and "textfile=/tmp/x/osd.txt" in g and "enable=lt(t\\,5)" in g
    image = SubtitleChoice(index=4, position=2, external=None, image=True)
    assert video_filter(item(), 1280, 720, 25, True, subtitle=image).startswith("[0:v][0:4]overlay=")
    assert video_filter(item(), 1280, 720, 25, True, hw_upload="format=nv12,hwupload").endswith(",format=nv12,hwupload[vout]")


def test_command_per_channel_languages_and_workdir(tmp_path):
    audio = (tuple({"index": 1, "language": "eng"}.items()), tuple({"index": 2, "language": "ger"}.items()))
    subs = _subs({"external": str(tmp_path / "a.de.srt"), "language": "de", "codec": "srt", "forced": False})
    (tmp_path / "a.de.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    work = tmp_path / "work"
    work.mkdir()
    ch = Channel(number=7, name="English", items=[], audio_languages=("eng",), subtitle_languages=("de",))
    cmd = ffmpeg_command(item(audio_streams=audio, subtitle_streams=subs), channel=ch, offset=0, length=10,
                         ts_offset=0, profile=OutputProfile(audio_languages=("ger",)), workdir=str(work), show_osd=True)
    joined = " ".join(cmd)
    assert "-map 0:1" in joined  # channel prefers English over the global German
    assert (work / "sub.srt").is_symlink() and "subtitles=filename=" + str(work / "sub.srt") in joined
    assert (work / "osd.txt").read_text() == "7  English"
    quiet = Channel(number=8, name="Q", items=[], osd=False)
    assert "drawtext" not in " ".join(ffmpeg_command(item(), channel=quiet, offset=0, length=10, ts_offset=0,
                                                     profile=OutputProfile(), workdir=str(work), show_osd=True))


def test_hw_encoder_args():
    from hometv.stream import _hw_global_args, _video_encoder_args
    vaapi = OutputProfile(hwaccel="vaapi")
    assert _hw_global_args(vaapi) == ["-vaapi_device", "/dev/dri/renderD128"]
    assert "h264_vaapi" in _video_encoder_args(vaapi, 50)
    assert "h264_qsv" in _video_encoder_args(OutputProfile(hwaccel="qsv"), 50)
    assert "libx264" in _video_encoder_args(OutputProfile(), 50)


def test_detect_hwaccel_without_device(tmp_path):
    from hometv.stream import detect_hwaccel
    assert detect_hwaccel("ffmpeg", "none", "/dev/dri/renderD128") == "none"
    assert detect_hwaccel("ffmpeg", "auto", str(tmp_path / "missing")) == "none"


def _first_offsets(channel, now, monkeypatch):
    import hometv.stream as st
    calls = []

    def fake_cmd(it, **kw):
        calls.append((it.relpath, kw["offset"], kw["length"]))
        return ["true"]

    async def fake_play(self, cmd):
        return (len(calls) >= 2), 0, ""

    monkeypatch.setattr(st, "ffmpeg_command", fake_cmd)
    monkeypatch.setattr(st.ChannelStream, "_play", fake_play)
    cs = ChannelStream(channel, Schedule(channel, epoch=0), OutputProfile(), "ffmpeg", clock=lambda: now)

    async def run():
        cs.subscribe()
        await cs.task
    asyncio.run(run())
    return calls


def test_resume_modes(monkeypatch):
    items = [Item(media_id=i, path=f"/m/{i}", relpath=f"{i}.mkv", title=str(i), duration=100.0) for i in range(3)]
    live = Channel(number=1, name="L", items=items, order="sequential")
    assert _first_offsets(live, 130, monkeypatch)[:2] == [("1.mkv", 30, 70), ("2.mkv", 0, 100)]
    top = Channel(number=1, name="T", items=items, order="sequential", resume="program_start")
    assert _first_offsets(top, 130, monkeypatch)[0] == ("1.mkv", 0, 100)
    rnd = Channel(number=1, name="R", items=items, order="sequential", resume="random")
    first = _first_offsets(rnd, 130, monkeypatch)[0]
    assert 0 <= first[1] <= 100 and abs(first[1] + first[2] - 100) < 1e-6
