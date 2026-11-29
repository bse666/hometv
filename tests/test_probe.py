import pytest

from hometv.probe import ProbeError, classify_aspect, color_standard, parse_ffprobe, probe

from .conftest import make_video, needs_ffmpeg


def stream(**kw):
    base = {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "25/1"}
    return {"streams": [{**base, **kw}], "format": {"duration": "60.0"}}


def test_aspect_classification():
    assert classify_aspect(4 / 3) == "4:3"
    assert classify_aspect(16 / 9) == "16:9"
    assert classify_aspect(2.39) == "16:9"


def test_anamorphic_dvd_uses_display_aspect():
    # PAL DVD: 720x576 pixels, shown as 16:9.
    info = parse_ffprobe(stream(width=720, height=576, sample_aspect_ratio="64:45", display_aspect_ratio="16:9"))
    assert info.aspect == "16:9"
    info = parse_ffprobe(stream(width=720, height=576, sample_aspect_ratio="16:15", display_aspect_ratio="4:3"))
    assert info.aspect == "4:3"


def test_aspect_from_sar_when_dar_missing():
    info = parse_ffprobe(stream(width=720, height=576, sample_aspect_ratio="16:15"))
    assert info.aspect == "4:3"


def test_color_guess_for_untagged_video():
    assert parse_ffprobe(stream(width=640, height=480)).color_standard == "bt601"
    assert parse_ffprobe(stream()).color_standard == "bt709"


def test_hdr_detection():
    info = parse_ffprobe(stream(color_primaries="bt2020", color_transfer="smpte2084", color_space="bt2020nc"))
    assert info.hdr is True
    assert info.color_standard == "bt2020"


def test_tagged_colors_win_over_guess():
    assert color_standard("bt709", "bt709", "bt709", 480) == "bt709"
    assert color_standard("smpte170m", None, None, 1080) == "bt601"


def test_cover_art_is_ignored():
    data = stream()
    data["streams"].insert(0, {"codec_type": "video", "width": 600, "height": 600, "disposition": {"attached_pic": 1}})
    assert parse_ffprobe(data).width == 1920


def test_no_video_stream():
    with pytest.raises(ProbeError):
        parse_ffprobe({"streams": [{"codec_type": "audio"}], "format": {"duration": "3"}})


@needs_ffmpeg
def test_probe_real_files(tmp_path):
    sd = probe(make_video(tmp_path / "sd.mp4", "640x480"))
    assert (sd.width, sd.height, sd.aspect, sd.color_standard) == (640, 480, "4:3", "bt601")
    assert sd.duration == pytest.approx(1.0, abs=0.2)
    hd = probe(make_video(tmp_path / "hd.mp4", "1280x720"))
    assert (hd.aspect, hd.color_standard) == ("16:9", "bt709")
    # Colour tags must win over the resolution guess. Matroska and the
    # H.264 VUI keep them on every ffmpeg version (MP4 depends on version).
    tags = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709"]
    tagged = probe(make_video(tmp_path / "tagged.mkv", "640x480", extra=tags))
    assert (tagged.aspect, tagged.color_primaries, tagged.color_standard) == ("4:3", "bt709", "bt709")


def test_probe_broken_file(tmp_path):
    bad = tmp_path / "bad.mkv"
    bad.write_bytes(b"not a video")
    with pytest.raises(ProbeError):
        probe(bad)
