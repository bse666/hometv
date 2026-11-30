import asyncio
import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from hometv.app import create_app
from hometv.channels import EXAMPLE_CONFIG, Channel, ConfigError, Item, matches, parse_config
from hometv.config import Settings
from hometv.probe import parse_ffprobe, probe
from hometv.schedule import Schedule
from hometv.stream import ChannelStream, OutputProfile, ffmpeg_command, video_filter
from hometv.transcode import Decision, attach, config_from_text, decide, effective, parse_transcode

from .conftest import make_video, needs_ffmpeg


def item(**kw):
    base = dict(media_id=1, path="/m/a.mkv", relpath="Movies/a.mkv", title="A", duration=60.0,
                width=1920, height=1080, video_codec="h264", bitrate_kbps=8000)
    return Item(**{**base, **kw})


UHD = dict(width=3840, height=2160, video_codec="hevc", hdr=True, color_standard="bt2020")


def test_bitrate_from_ffprobe():
    data = {"format": {"duration": "10", "bit_rate": "12345678"},
            "streams": [{"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160}]}
    assert parse_ffprobe(data).bitrate_kbps == 12345


def test_new_rule_fields():
    m = item(**UHD).rule_view() | {"relpath": "Movies/a.mkv"}
    assert matches({"video_codec": ["hevc", "av1"], "min_height": 1440, "container": "mkv"}, m)
    assert not matches({"max_height": 1080}, m)
    assert matches({"min_bitrate_kbps": 5000, "max_bitrate_kbps": 9000}, m)
    assert not matches({"container": "mp4"}, m)


def test_auto_passes_through_4k_only():
    assert decide(item(**UHD), None).mode == "copy"
    assert decide(item(), None).mode == "transcode"
    assert decide(item(**UHD), None, default_mode="transcode").mode == "transcode"
    assert decide(item(**UHD), None, copy_above_height=2160).mode == "transcode"
    # MPEG-TS cannot carry everything: fall back to transcoding.
    d = decide(item(**{**UHD, "video_codec": "vp9"}), None, default_mode="copy")
    assert d.mode == "transcode" and "vp9" in d.reason


def test_rules_channel_before_global_and_profiles():
    cfg = parse_transcode({
        "default": "transcode", "profile": "light", "copy_above_height": 2000,
        "profiles": {"light": {"height": 480, "preset": "superfast", "crf": 26, "max_bitrate_kbps": 1500}},
        "rules": [{"when": {"min_height": 1440}, "mode": "copy"},
                  {"when": {"video_codec": "mpeg2video"}, "mode": "transcode", "profile": "sd"}],
    })
    assert set(cfg.profiles) >= {"light", "sd", "hd", "fullhd"}
    glob = effective(None, cfg)
    assert decide(item(**UHD), glob).mode == "copy"
    d = decide(item(), glob)
    assert d.mode == "transcode" and d.profile.name == "light" and d.label == "transcode:light"
    assert decide(item(video_codec="mpeg2video", height=576), glob).profile.name == "sd"
    from hometv.transcode import parse_policy
    ch = parse_policy({"rules": [{"when": {"hdr": True}, "mode": "transcode", "profile": "hd"}]}, "ch", cfg.profiles)
    d = decide(item(**UHD), effective(ch, cfg))
    assert d.mode == "transcode" and d.profile.name == "hd" and d.reason == "rule #1"
    out = cfg.profiles["light"].apply(OutputProfile())
    assert (out.height, out.preset, out.crf, out.maxrate_kbps) == (480, "superfast", 26, 1500)


@pytest.mark.parametrize("raw, error", [
    ({"default": "fast"}, "mode must be"),
    ({"rules": [{"mode": "copy"}]}, "when"),
    ({"rules": [{"when": {"bogus": 1}, "mode": "copy"}]}, "unknown rule field"),
    ({"rules": [{"when": {}, "profile": "nope"}]}, "unknown profile"),
    ({"profiles": {"x": {"preset": "turbo"}}}, "preset"),
    ({"profiles": {"x": {"height": 99999}}}, "height"),
])
def test_transcode_config_errors(raw, error):
    with pytest.raises(ConfigError, match=error):
        parse_transcode(raw)


def test_channel_transcode_in_config_and_example():
    text = """
transcode:
  profiles: {tiny: {height: 360}}
channels:
  - number: 1
    name: Kino
    include: [{category: Movies}]
    transcode: {default: copy}
  - number: 2
    name: Small
    include: [{category: Movies}]
    transcode: {profile: tiny}
"""
    specs = parse_config(text)
    assert specs[0].transcode.default == "copy" and specs[1].transcode.profile == "tiny"
    with pytest.raises(ConfigError, match="unknown profile"):
        parse_config(text.replace("profile: tiny", "profile: huge"))
    chans = [Channel(number=s.number, name=s.name, items=[item()], transcode=s.transcode) for s in specs]
    attach(chans, text)
    assert decide(item(), chans[0].transcode).mode == "copy"
    assert decide(item(), chans[1].transcode).profile.height == 360
    example = config_from_text(EXAMPLE_CONFIG)
    assert "light" in example.profiles and len(example.policy.rules) == 2
    parse_config(EXAMPLE_CONFIG)


def test_copy_command_skips_filters():
    ch = Channel(number=7, name="Kino", items=[item()])
    cmd = ffmpeg_command(item(**UHD), channel=ch, offset=30, length=60, ts_offset=5, profile=OutputProfile(),
                         decision=Decision("copy"), show_osd=True)
    joined = " ".join(cmd)
    assert "-c:v copy" in joined and "-map 0:V:0" in joined and "-filter_complex" not in joined
    assert "-ss 30.000" in joined and "-output_ts_offset 5.000" in joined and "-c:a aac" in joined
    t = ffmpeg_command(item(), channel=ch, offset=0, length=60, ts_offset=0, profile=OutputProfile(),
                       decision=Decision("transcode", parse_transcode(None).profiles["sd"]))
    assert "pad=1024:576" in " ".join(t)


def test_hdr_is_shrunk_before_tonemapping():
    graph = video_filter(item(**UHD), 1280, 720, 25, tonemap=True)
    assert graph.index("zscale=w=1280:h=720") < graph.index("tonemap=")
    small = video_filter(item(**{**UHD, "width": 1280, "height": 720}), 1280, 720, 25, tonemap=True)
    assert "zscale=w=" not in small


@needs_ffmpeg
def test_passthrough_stream_keeps_original_picture(tmp_path):
    p = make_video(tmp_path / "big.mkv", "1920x1080", seconds=3)
    info = probe(p)
    it = Item(media_id=1, path=str(p), relpath=p.name, title="big", duration=info.duration, width=1920,
              height=1080, video_codec=info.video_codec)
    ch = Channel(number=1, name="T", items=[it], transcode=effective(None, parse_transcode({"default": "copy"})))
    profile = OutputProfile(height=240, preset="ultrafast")

    async def run():
        cs = ChannelStream(ch, Schedule(ch, epoch=0), profile, "ffmpeg", clock=lambda: 0.0)
        q = cs.subscribe()
        data = bytearray()
        while len(data) < 200_000:
            chunk = await asyncio.wait_for(q.get(), timeout=20)
            if chunk is None:
                break
            data += chunk
        mode = cs.current_decision.mode if cs.current_decision else None
        await cs.stop()
        return bytes(data), mode

    data, mode = asyncio.run(run())
    assert mode == "copy" and data[0] == 0x47
    out = tmp_path / "out.ts"
    out.write_bytes(data)
    streams = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out)], capture_output=True, text=True).stdout)["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1920, 1080)
    assert any(s["codec_type"] == "audio" and s["codec_name"] == "aac" for s in streams)


@needs_ffmpeg
def test_preview_reports_transcode_counts(tmp_path):
    make_video(tmp_path / "media/Movies/a.mp4", "640x480")
    settings = Settings(media_dirs=[tmp_path / "media"], data_dir=tmp_path / "data", scan_interval_minutes=0)
    with TestClient(create_app(settings)) as client:
        client.post("/api/library/scan")
        cfg = "transcode: {rules: [{when: {container: mp4}, mode: copy}]}\nchannels:\n  - {number: 1, name: F, include: [{category: Movies}]}\n"
        prev = client.post("/api/channels/preview", content=cfg, headers={"Content-Type": "text/plain"}).json()
        assert prev["ok"] and prev["channels"][0]["transcode"] == {"transcode": 0, "copy": 1}
        bad = client.post("/api/channels/preview", content="transcode: {default: nope}\nchannels: []\n",
                          headers={"Content-Type": "text/plain"}).json()
        assert not bad["ok"] and "mode" in bad["error"]
        assert client.get("/api/status").json()["transcode_default"] == "auto"
        assert "Pass through" in client.get("/channels/edit").text
