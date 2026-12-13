"""Turn a channel's schedule into one continuous MPEG-TS stream.

For every scheduled video one ffmpeg process encodes it, from the
current position, into the channel's fixed output format: same frame
size, frame rate, colour space (BT.709 SDR) and audio layout for every
video, so IPTV players see one uninterrupted channel. Timestamps are
continued across videos with ``-output_ts_offset``.

One encoder per channel is shared by all viewers of that channel and
stops shortly after the last viewer leaves.

Videos can also be passed through ("copy", see :mod:`hometv.transcode`):
the original video track is remuxed without re-encoding, which saves a
lot of CPU for 4K sources at the cost of the normalisation above.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import logging
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from .channels import Channel, Item
from .schedule import Schedule, Slot
from .transcode import Decision, decide

log = logging.getLogger(__name__)

TS_PACKET = 188
CHUNK = TS_PACKET * 348  # ~64 KiB, always whole TS packets


@dataclass(frozen=True)
class OutputProfile:
    height: int = 720
    fps: int = 25
    preset: str = "veryfast"
    crf: int = 23
    maxrate_kbps: int = 4000
    audio_kbps: int = 160
    audio_languages: tuple[str, ...] = ("eng", "en")
    subtitle_languages: tuple[str, ...] = ()
    threads: int = 0  # 0 = ffmpeg decides
    osd_seconds: float = 5.0  # channel number/name overlay; 0 = off
    hwaccel: str = "none"  # none | vaapi | vaapi-lp | qsv (auto is resolved before use)
    hw_device: str = "/dev/dri/renderD128"
    transcode: str = "auto"  # default mode: auto | transcode | copy
    copy_above_height: int = 1080  # auto passes through videos taller than this

    def size(self, fmt: str) -> tuple[int, int]:
        w = self.height * (4 if fmt == "4:3" else 16) // (3 if fmt == "4:3" else 9)
        return w - w % 2, self.height - self.height % 2


FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)
MONO_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono-Bold.ttf",
    "/Library/Fonts/Courier New Bold.ttf",
    "C:/Windows/Fonts/courbd.ttf",
)
IMAGE_SUBTITLE_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}


@lru_cache(maxsize=8)
def _ffmpeg_list(ffmpeg: str, what: str) -> str:
    try:
        return subprocess.run([ffmpeg, "-hide_banner", what], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def has_filter(ffmpeg: str, name: str) -> bool:
    return any(line.split()[1:2] == [name] for line in _ffmpeg_list(ffmpeg, "-filters").splitlines() if line.strip())


def has_encoder(ffmpeg: str, name: str) -> bool:
    return any(line.split()[1:2] == [name] for line in _ffmpeg_list(ffmpeg, "-encoders").splitlines() if line.strip())


def font_file() -> str | None:
    return next((f for f in FONT_CANDIDATES if Path(f).is_file()), None)


def mono_font_file() -> str | None:
    return next((f for f in MONO_FONT_CANDIDATES if Path(f).is_file()), None) or font_file()


def _hw_test(ffmpeg: str, kind: str, device: str) -> bool:
    profile = OutputProfile(height=240, hwaccel=kind, hw_device=device)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", *_hw_global_args(profile),
           "-f", "lavfi", "-i", "testsrc=size=426x240:rate=25:duration=0.4",
           "-vf", "format=yuv420p," + _hw_upload(profile), *_video_encoder_args(profile, 50), "-f", "null", "-"]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def detect_hwaccel(ffmpeg: str, wanted: str, device: str) -> str:
    """Resolve none/auto/vaapi/qsv to what actually works on this machine."""
    wanted = (wanted or "none").lower()
    if wanted in ("", "none", "cpu", "off"):
        return "none"
    # vaapi-lp = VAAPI in low-power (VDEnc) mode, which newer Intel GPUs need.
    candidates = {"auto": ["vaapi", "vaapi-lp", "qsv"], "vaapi": ["vaapi", "vaapi-lp"]}.get(wanted, [wanted])
    if not Path(device).exists():
        log.warning("hardware encoding requested but %s does not exist; using CPU", device)
        return "none"
    for kind in candidates:
        encoder = f"h264_{kind.split('-')[0]}"
        if has_encoder(ffmpeg, encoder) and _hw_test(ffmpeg, kind, device):
            log.info("hardware encoding: using %s on %s", encoder, device)
            return kind
        log.info("hardware encoding: %s not usable", encoder)
    log.warning("no working hardware encoder found; using CPU")
    return "none"


def fit(display_aspect: float, frame_w: int, frame_h: int) -> tuple[int, int]:
    """Largest even size with the video's display aspect inside the frame."""
    if display_aspect >= frame_w / frame_h:
        w, h = frame_w, round(frame_w / display_aspect)
    else:
        w, h = round(frame_h * display_aspect), frame_h
    return max(2, w - w % 2), max(2, h - h % 2)


_MATRIX = {"bt601": "bt601", "bt709": "bt709", "bt2020": "bt2020"}


@dataclass(frozen=True)
class SubtitleChoice:
    index: int | None  # ffmpeg stream index (embedded)
    position: int | None  # n-th subtitle stream (for the subtitles filter)
    external: str | None  # path of a .srt/.ass file
    image: bool  # bitmap subtitles (PGS/DVD) need an overlay instead of rendering


def _streams(raw: tuple) -> list[dict]:
    return [dict(a) for a in raw]


def pick_audio(item: Item, languages: tuple[str, ...]) -> int | None:
    streams = _streams(item.audio_streams)
    if not streams:
        return None
    for lang in languages:
        for a in streams:
            if (a.get("language") or "") == lang:
                return a["index"]
    for a in streams:
        if a.get("default"):
            return a["index"]
    return streams[0]["index"]


def pick_subtitle(item: Item, languages: tuple[str, ...], audio_language: str | None) -> SubtitleChoice | None:
    """Full subtitles when the audio is in another language, otherwise only forced ones."""
    if not languages:
        return None
    subs = _streams(item.subtitle_streams)
    only_forced = audio_language in languages
    for lang in languages:
        matching = [s for s in subs if (s.get("language") or "") == lang]
        matching = [s for s in matching if s.get("forced")] if only_forced else (
            [s for s in matching if not s.get("forced")] or matching)
        if matching:
            s = matching[0]
            return SubtitleChoice(
                index=s.get("index"), position=s.get("position"), external=s.get("external"),
                image=(s.get("codec") or "") in IMAGE_SUBTITLE_CODECS,
            )
    return None


def _audio_language(item: Item, index: int | None) -> str | None:
    for a in _streams(item.audio_streams):
        if a["index"] == index:
            return a.get("language")
    return None


def video_filter(
    item: Item, frame_w: int, frame_h: int, fps: int, tonemap: bool, *,
    subtitle: SubtitleChoice | None = None, subtitle_file: str | None = None, offset: float = 0.0,
    osd_file: str | None = None, osd_seconds: float = 0.0, font: str | None = None, hw_upload: str = "",
    logo: "LogoOverlay | None" = None,
) -> str:
    """The filter graph from input 0 to the [vout] label."""
    w, h = fit(item.display_aspect, frame_w, frame_h)
    prefix = "[0:v]"
    chain: list[str] = []
    if subtitle and subtitle.image and subtitle.index is not None:
        prefix = f"[0:v][0:{subtitle.index}]overlay=(W-w)/2:(H-h):eof_action=pass,"
    if item.interlaced:
        chain.append("bwdif=mode=send_frame:deint=interlaced")
    in_range = "full" if item.color_range == "pc" else "tv"
    if item.hdr and tonemap:
        # HDR -> linear light -> BT.709 primaries -> tone map -> SDR BT.709.
        # Tone mapping works on 32-bit float RGB, so shrink big (4K) sources
        # to the output size first: that alone makes it several times faster.
        shrink = f"w={w}:h={h}:f=bilinear:" if item.height > h or item.width > w else ""
        chain += [
            f"zscale={shrink}t=linear:npl=100",
            "format=gbrpf32le",
            "zscale=p=bt709",
            "tonemap=tonemap=hable:desat=0",
            "zscale=t=bt709:m=bt709:r=tv",
            "format=yuv420p",
        ]
        in_matrix, in_range = "bt709", "tv"
    else:
        in_matrix = _MATRIX.get(item.color_standard, "bt709")
    if subtitle and not subtitle.image and subtitle_file:
        # The subtitles filter reads the file from the start, so shift
        # timestamps to the seek position while rendering.
        si = f":si={subtitle.position}" if subtitle.external is None and subtitle.position is not None else ""
        chain += [f"setpts=PTS+{offset:.3f}/TB", f"subtitles=filename={subtitle_file}{si}", "setpts=PTS-STARTPTS"]
    chain += [
        f"scale={w}:{h}:flags=bicubic:in_color_matrix={in_matrix}:out_color_matrix=bt709"
        f":in_range={in_range}:out_range=tv",
        "setsar=1",
        f"pad={frame_w}:{frame_h}:(ow-iw)/2:(oh-ih)/2:black",
        f"fps={fps}",
    ]
    if osd_file and osd_seconds > 0:
        size = max(12, frame_h // 14)
        font_arg = f"fontfile={font}:" if font else ""
        chain.append(
            f"drawtext={font_arg}textfile={osd_file}:fontsize={size}:fontcolor=white:"
            f"box=1:boxcolor=black@0.55:boxborderw={max(4, size // 3)}:x=w*0.05:y=h*0.07:"
            f"enable=lt(t\\,{osd_seconds:g})"
        )
    tail = ["format=yuv420p"] + ([hw_upload] if hw_upload else [])
    if logo and logo.text_file:
        chain.append(logo.drawtext(frame_h, font))
    elif logo and logo.image_file:
        return (prefix + ",".join(chain) + "[base];" + logo.movie(frame_h) + "[logo];[base][logo]"
                + logo.overlay() + "," + ",".join(tail) + "[vout]")
    return prefix + ",".join(chain + tail) + "[vout]"


_MARGIN = {"top-right": ("W-w-W*0.04", "H*0.06"), "top-left": ("W*0.04", "H*0.06"),
           "bottom-right": ("W-w-W*0.04", "H-h-H*0.06"), "bottom-left": ("W*0.04", "H-h-H*0.06")}


@dataclass(frozen=True)
class LogoOverlay:
    """A station logo in a corner: text (drawtext) or an image (movie + overlay)."""

    position: str = "top-right"
    opacity: float = 0.7
    text_file: str | None = None
    image_file: str | None = None

    def drawtext(self, frame_h: int, font: str | None) -> str:
        x, y = _MARGIN.get(self.position, _MARGIN["top-right"])
        x, y = x.replace("W", "w").replace("-w-", "-tw-"), y.replace("H", "h").replace("-h-", "-th-")
        size = max(12, frame_h // 18)
        font_arg = f"fontfile={font}:" if font else ""
        return (f"drawtext={font_arg}textfile={self.text_file}:fontsize={size}:fontcolor=white@{self.opacity:g}:"
                f"shadowcolor=black@{self.opacity * 0.6:.2f}:shadowx=2:shadowy=2:x={x}:y={y}")

    def movie(self, frame_h: int) -> str:
        return (f"movie=filename={self.image_file},scale=-2:{max(16, frame_h // 9)},format=rgba,"
                f"colorchannelmixer=aa={self.opacity:g},format=yuva420p")

    def overlay(self) -> str:
        x, y = _MARGIN.get(self.position, _MARGIN["top-right"])
        return f"overlay=x={x}:y={y}:format=yuv420"


def _link(workdir: str, name: str, src: str) -> str:
    """Make ``src`` reachable under a plain name in ``workdir`` (no escaping in filter graphs)."""
    link = Path(workdir) / f"{name}{Path(src).suffix.lower()}"
    with contextlib.suppress(FileNotFoundError):
        link.unlink()
    link.symlink_to(src)
    return str(link)


def logo_overlay(channel: Channel, workdir: str | None) -> LogoOverlay | None:
    effects = getattr(channel, "effects", None)
    logo = effects.logo if effects else None
    if logo is None or not workdir:
        return None
    if logo.image:
        if not Path(logo.image).is_file():
            log.warning("channel %s: logo image %s not found", channel.number, logo.image)
            return None
        return LogoOverlay(logo.position, logo.opacity, image_file=_link(workdir, "logo", logo.image))
    path = Path(workdir) / "logo.txt"
    path.write_text(logo.text or channel.name, encoding="utf-8")
    return LogoOverlay(logo.position, logo.opacity, text_file=str(path))


def _hw_global_args(profile: OutputProfile) -> list[str]:
    if profile.hwaccel.startswith("vaapi"):
        return ["-vaapi_device", profile.hw_device]
    if profile.hwaccel == "qsv":
        return ["-init_hw_device", f"qsv=hw:{profile.hw_device}", "-filter_hw_device", "hw"]
    return []


def _hw_upload(profile: OutputProfile) -> str:
    if profile.hwaccel.startswith("vaapi"):
        return "format=nv12,hwupload"
    if profile.hwaccel == "qsv":
        return "format=nv12,hwupload=extra_hw_frames=64"
    return ""


def _video_encoder_args(profile: OutputProfile, gop: int) -> list[str]:
    rate = ["-maxrate", f"{profile.maxrate_kbps}k", "-bufsize", f"{profile.maxrate_kbps * 2}k"]
    keyframes = ["-g", str(gop)]
    if profile.hwaccel.startswith("vaapi"):
        low_power = ["-low_power", "1"] if profile.hwaccel == "vaapi-lp" else []
        return ["-c:v", "h264_vaapi", *low_power, "-rc_mode", "VBR", "-b:v", f"{profile.maxrate_kbps * 3 // 4}k",
                *rate, "-profile:v", "high", *keyframes]
    if profile.hwaccel == "qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(profile.crf),
                "-look_ahead", "0", *rate, "-profile:v", "high", *keyframes]
    args = ["-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf), *rate,
            "-profile:v", "high", "-level:v", "4.1", *keyframes, "-keyint_min", str(gop), "-sc_threshold", "0"]
    if profile.threads:
        args += ["-threads", str(profile.threads)]
    return args


def ffmpeg_command(
    item: Item,
    *,
    channel: Channel,
    offset: float,
    length: float,
    ts_offset: float,
    profile: OutputProfile,
    ffmpeg: str = "ffmpeg",
    burst: float = 0.0,
    tonemap: bool = True,
    workdir: str | None = None,
    show_osd: bool = False,
    decision: Decision | None = None,
    show_logo: bool = False,
) -> list[str]:
    """Build the ffmpeg call for one scheduled video.

    ``workdir`` is a private temp folder: subtitle files and the OSD text
    are linked/written there so arbitrary file names never need escaping
    inside the filter graph.

    ``decision`` says whether to transcode (optionally with a profile) or
    pass the video through; without one the video is transcoded.
    """
    if item.kind == "teletext":
        return teletext_command(channel=channel, length=length, ts_offset=ts_offset, profile=profile,
                                ffmpeg=ffmpeg, burst=burst, workdir=workdir)
    if item.kind == "off_air":
        return test_card_command(channel=channel, length=length, ts_offset=ts_offset, profile=profile,
                                 ffmpeg=ffmpeg, burst=burst, workdir=workdir)
    if decision is not None and decision.mode == "copy":
        return copy_command(item, channel=channel, offset=offset, length=length, ts_offset=ts_offset,
                            profile=profile, ffmpeg=ffmpeg, burst=burst)
    if decision is not None and decision.profile is not None:
        profile = decision.profile.apply(profile)
    frame_w, frame_h = profile.size(channel.format)
    gop = profile.fps * 2
    audio_langs = channel.audio_languages or profile.audio_languages
    sub_langs = channel.subtitle_languages or profile.subtitle_languages
    audio = pick_audio(item, audio_langs)
    subtitle = pick_subtitle(item, sub_langs, _audio_language(item, audio))

    subtitle_file = osd_file = None
    if workdir:
        if subtitle and not subtitle.image:
            src = subtitle.external or item.path
            link = Path(workdir) / f"sub{Path(src).suffix.lower() or '.mkv'}"
            with contextlib.suppress(FileNotFoundError):
                link.unlink()
            link.symlink_to(src)
            subtitle_file = str(link)
        osd_enabled = channel.osd if channel.osd is not None else profile.osd_seconds > 0
        if show_osd and osd_enabled and profile.osd_seconds > 0:
            osd = Path(workdir) / "osd.txt"
            osd.write_text(f"{channel.number}  {channel.name}", encoding="utf-8")
            osd_file = str(osd)

    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", *_hw_global_args(profile),
           "-fflags", "+genpts+discardcorrupt"]
    # Real-time pacing; a short burst at the start fills the player's buffer.
    cmd += ["-readrate", "1"]
    if burst > 0:
        cmd += ["-readrate_initial_burst", f"{burst:g}"]
    if offset > 0.5:
        cmd += ["-ss", f"{offset:.3f}"]
    cmd += ["-i", item.path]
    if audio is None:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    graph = video_filter(
        item, frame_w, frame_h, profile.fps, tonemap, subtitle=subtitle, subtitle_file=subtitle_file,
        offset=offset if offset > 0.5 else 0.0, osd_file=osd_file, osd_seconds=profile.osd_seconds,
        font=font_file(), hw_upload=_hw_upload(profile),
        logo=logo_overlay(channel, workdir) if show_logo else None,
    )
    cmd += ["-filter_complex", graph, "-t", f"{length:.3f}", "-map", "[vout]",
            "-map", f"0:{audio}" if audio is not None else "1:a:0"]
    cmd += _video_encoder_args(profile, gop)
    cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
    return cmd + _audio_and_mux_args(channel, profile, ts_offset)


def _audio_and_mux_args(channel: Channel, profile: OutputProfile, ts_offset: float) -> list[str]:
    return [
        "-af", "aresample=48000:async=1:first_pts=0",
        "-c:a", "aac", "-b:a", f"{profile.audio_kbps}k", "-ar", "48000", "-ac", "2",
        "-output_ts_offset", f"{ts_offset:.3f}",
        "-f", "mpegts", "-mpegts_service_id", str(channel.number),
        "-metadata", f"service_name={channel.name}", "-metadata", "service_provider=HomeTV",
        "pipe:1",
    ]


TEST_CARD_SOURCES = {"smpte": "smptehdbars", "pal": "pal75bars", "testsrc": "testsrc2"}


def _generated(cmd_inputs: list[str], graph: str, *, channel: Channel, length: float, ts_offset: float,
               profile: OutputProfile, ffmpeg: str, burst: float) -> list[str]:
    """ffmpeg call for a picture made by ffmpeg itself (input 0 = video, 1 = audio)."""
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", *_hw_global_args(profile), "-readrate", "1"]
    if burst > 0:
        cmd += ["-readrate_initial_burst", f"{burst:g}"]
    cmd += [*cmd_inputs, "-filter_complex", graph, "-t", f"{length:.3f}", "-map", "[vout]", "-map", "1:a:0"]
    cmd += _video_encoder_args(profile, profile.fps * 2)
    cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
    return cmd + _audio_and_mux_args(channel, profile, ts_offset)


def noise_command(*, channel: Channel, length: float, ts_offset: float, profile: OutputProfile,
                  ffmpeg: str = "ffmpeg", burst: float = 0.0) -> list[str]:
    """Static ("snow") with hiss, like an analogue TV between stations."""
    w, h = profile.size(channel.format)
    # Coarse grains look like an analogue tuner and are cheap to generate.
    graph = (f"[0:v]geq=lum='255*pow(random(1),1.4)':cb=128:cr=128,scale={w}:{h}:flags=bilinear,setsar=1,"
             + ",".join(["format=yuv420p"] + ([_hw_upload(profile)] if _hw_upload(profile) else [])) + "[vout]")
    inputs = ["-f", "lavfi", "-i", f"nullsrc=size={max(2, w // 4)}x{max(2, h // 3)}:rate={profile.fps}",
              "-f", "lavfi", "-i", "anoisesrc=color=white:amplitude=0.12:sample_rate=48000"]
    return _generated(inputs, graph, channel=channel, length=length, ts_offset=ts_offset, profile=profile,
                      ffmpeg=ffmpeg, burst=burst)


def test_card_command(*, channel: Channel, length: float, ts_offset: float, profile: OutputProfile,
                      ffmpeg: str = "ffmpeg", burst: float = 0.0, workdir: str | None = None) -> list[str]:
    """Test card with the channel name, a clock and a quiet 1 kHz tone, for off-air times."""
    w, h = profile.size(channel.format)
    effects = getattr(channel, "effects", None)
    card = effects.test_card if effects else "smpte"
    if card in TEST_CARD_SOURCES or not Path(card).is_file() or not workdir:
        source = TEST_CARD_SOURCES.get(card, "smptehdbars")
        video_in = ["-f", "lavfi", "-i", f"{source}=size={w}x{h}:rate={profile.fps}"]
    else:
        video_in = ["-loop", "1", "-framerate", str(profile.fps), "-i", _link(workdir, "testcard", card)]
    chain = [f"scale={w}:{h}:force_original_aspect_ratio=decrease", f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black",
             "setsar=1", f"fps={profile.fps}"]
    if workdir:
        font = font_file()
        font_arg = f"fontfile={font}:" if font else ""
        size = max(12, h // 14)
        name = Path(workdir) / "card_name.txt"
        name.write_text(f"{channel.number}  {channel.name}", encoding="utf-8")
        clock = Path(workdir) / "card_clock.txt"
        clock.write_text("%{localtime:%X}", encoding="utf-8")
        box = f"fontcolor=white:box=1:boxcolor=black@0.85:boxborderw={max(4, size // 3)}"
        chain += [
            f"drawtext={font_arg}textfile={name}:fontsize={size}:{box}:x=(w-tw)/2:y=h*0.62",
            f"drawtext={font_arg}textfile={clock}:expansion=normal:fontsize={size}:{box}:x=(w-tw)/2:y=h*0.62+{size * 2}",
        ]
    chain += ["format=yuv420p"] + ([_hw_upload(profile)] if _hw_upload(profile) else [])
    inputs = video_in + ["-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000,volume=0.1"]
    return _generated(inputs, "[0:v]" + ",".join(chain) + "[vout]", channel=channel, length=length,
                      ts_offset=ts_offset, profile=profile, ffmpeg=ffmpeg, burst=burst)


def teletext_command(*, channel: Channel, length: float, ts_offset: float, profile: OutputProfile,
                     ffmpeg: str = "ffmpeg", burst: float = 0.0, workdir: str | None = None) -> list[str]:
    """Teletext pages on black; the text files are rewritten while it runs (see teletext.py)."""
    from . import teletext

    w, h = profile.size(channel.format)
    size = teletext.fontsize(h)
    top = max(0, int(h - size * 1.3 * 20) // 2)
    chain = [f"drawbox=x=0:y={max(0, top - size // 4)}:w=iw:h={size + size // 2}:color=0x0000aa:t=fill"]
    if workdir:
        for colour in teletext.COLOURS:  # ffmpeg refuses to start without the files
            path = Path(workdir) / f"tt_{colour}.txt"
            if not path.exists():
                path.write_text(" ", encoding="utf-8")
        chain += teletext.drawtext_chain(workdir, mono_font_file(), size, top)
    chain += ["format=yuv420p"] + ([_hw_upload(profile)] if _hw_upload(profile) else [])
    inputs = ["-f", "lavfi", "-i", f"color=c=black:size={w}x{h}:rate={profile.fps}",
              "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    return _generated(inputs, "[0:v]" + ",".join(chain) + "[vout]", channel=channel, length=length,
                      ts_offset=ts_offset, profile=profile, ffmpeg=ffmpeg, burst=burst)


def copy_command(
    item: Item, *, channel: Channel, offset: float, length: float, ts_offset: float,
    profile: OutputProfile, ffmpeg: str = "ffmpeg", burst: float = 0.0,
) -> list[str]:
    """Pass the video track through unchanged; only audio is converted.

    Nothing is scaled, colour-converted, overlaid or burnt in. Seeking
    snaps to the keyframe before ``offset``.
    """
    audio = pick_audio(item, channel.audio_languages or profile.audio_languages)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-fflags", "+genpts+discardcorrupt",
           "-readrate", "1"]
    if burst > 0:
        cmd += ["-readrate_initial_burst", f"{burst:g}"]
    if offset > 0.5:
        cmd += ["-ss", f"{offset:.3f}"]
    cmd += ["-i", item.path]
    if audio is None:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    # 0:V = video streams that are not cover art.
    cmd += ["-t", f"{length:.3f}", "-map", "0:V:0", "-map", f"0:{audio}" if audio is not None else "1:a:0",
            "-c:v", "copy"]
    return cmd + _audio_and_mux_args(channel, profile, ts_offset)


class ChannelStream:
    """One running encoder for a channel, fanned out to all its viewers."""

    def __init__(self, channel: Channel, schedule: Schedule, profile: OutputProfile, ffmpeg: str,
                 idle_seconds: float = 5.0, clock=time.time, teletext=None):
        self.channel = channel
        self.schedule = schedule
        self.profile = profile
        self.ffmpeg = ffmpeg
        self.idle_seconds = idle_seconds
        self.clock = clock
        self.teletext = teletext  # teletext.Teletext for info channels
        self.viewers: set[asyncio.Queue] = set()
        self.task: asyncio.Task | None = None
        self.current: Slot | None = None
        self.current_decision: Decision | None = None
        self.last_error: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._reschedule = False
        self.tonemap = has_filter(ffmpeg, "zscale") and has_filter(ffmpeg, "tonemap")
        if not self.tonemap:
            log.warning("ffmpeg lacks zscale/tonemap; HDR videos will look washed out")

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.viewers.add(q)
        if not self.running:
            self.task = asyncio.create_task(self._run(), name=f"channel-{self.channel.number}")
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.viewers.discard(q)

    def _broadcast(self, chunk: bytes | None) -> None:
        for q in list(self.viewers):
            try:
                q.put_nowait(chunk)
            except asyncio.QueueFull:
                log.warning("channel %s: viewer too slow, disconnecting", self.channel.number)
                self.viewers.discard(q)
                with contextlib.suppress(asyncio.QueueFull):
                    q.get_nowait()
                    q.put_nowait(None)

    async def _play(self, cmd: list[str]) -> tuple[bool, int, str]:
        """Run one ffmpeg; returns (stopped_for_idle, returncode, stderr)."""
        self._proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stderr_task = asyncio.create_task(self._proc.stderr.read())
        idle_since: float | None = None
        while True:
            try:
                chunk = await self._proc.stdout.readexactly(CHUNK)
            except asyncio.IncompleteReadError as exc:
                chunk = exc.partial
            if not chunk:
                break
            self._broadcast(chunk)
            if not self.viewers:
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since > self.idle_seconds:
                    stderr_task.cancel()
                    return True, 0, ""
            else:
                idle_since = None
            if len(chunk) < CHUNK:
                break
        rc = await self._proc.wait()
        err = (await stderr_task).decode(errors="replace").strip()
        return False, rc, err

    async def _run(self) -> None:
        log.info("channel %s: encoder started", self.channel.number)
        ts_offset = 0.0
        first = True
        workdir = tempfile.mkdtemp(prefix="hometv-")
        try:
            effects = getattr(self.channel, "effects", None)
            noise = effects.tune_in_noise if effects else 0.0
            if noise > 0:
                # Static while "the tuner finds the station"; the program joins live after it.
                stopped, rc, err = await self._play(noise_command(
                    channel=self.channel, length=noise, ts_offset=0.0, profile=self.profile,
                    ffmpeg=self.ffmpeg, burst=noise))
                if stopped:
                    return
                if rc != 0:
                    log.warning("channel %s: tune-in static failed: %s", self.channel.number, err[-300:])
                ts_offset = noise
            now = self.clock()
            resume = getattr(self.channel, "resume", "continuous")
            slots = self.schedule.iter_from(now)
            if resume == "random":
                # Pretend it is a random moment of the loop (or of the last day for
                # channels with time blocks) and play on from there.
                span = max(self.schedule.cycle_length, 86400.0 if getattr(self.channel, "blocks", None) else 0.0)
                picked = now - random.uniform(0, span)
                shift = now - picked
                slots = (Slot(s.item, s.start + shift, s.end + shift, s.skip) for s in self.schedule.iter_from(picked))
            burst = 3.0
            while True:
                restarted = False
                for slot in slots:
                    if first and resume == "program_start":
                        offset = slot.skip  # from the top of the program (or where its time block began)
                        length = slot.end - slot.start
                    elif first:
                        offset = slot.offset(now)
                        length = slot.end - max(now, slot.start)
                    else:
                        offset = slot.skip
                        length = slot.end - slot.start
                    if length < 0.5:
                        continue
                    self.current = slot
                    decision = decide(slot.item, getattr(self.channel, "transcode", None),
                                      default_mode=self.profile.transcode,
                                      copy_above_height=self.profile.copy_above_height)
                    log.info("channel %s: playing %s from %.0fs (%s, %s)", self.channel.number, slot.item.relpath,
                             offset, decision.label, decision.reason)
                    while True:
                        self.current_decision = decision
                        cmd = ffmpeg_command(
                            slot.item, channel=self.channel, offset=offset, length=length, ts_offset=ts_offset,
                            profile=self.profile, ffmpeg=self.ffmpeg, burst=burst if first else 0.0,
                            tonemap=self.tonemap, workdir=workdir, decision=decision,
                            show_osd=getattr(slot.item, "kind", "program") == "program",
                            show_logo=getattr(slot.item, "kind", "program") == "program",
                        )
                        started = time.monotonic()
                        pager = None
                        if slot.item.kind == "teletext":
                            self._write_teletext(workdir)
                            pager = asyncio.create_task(self._teletext_loop(workdir))
                        try:
                            stopped, rc, err = await self._play(cmd)
                        finally:
                            if pager:
                                pager.cancel()
                        if stopped:
                            return
                        if self._reschedule:
                            # The schedule changed under us (e.g. a request): continue from now.
                            self._reschedule = False
                            played = time.monotonic() - started + (burst if first else 0.0)
                            ts_offset += max(0.0, min(played, length))
                            restarted = True
                            break
                        if rc != 0 and decision.mode == "copy" and time.monotonic() - started < 5:
                            log.warning("channel %s: passthrough failed for %s (%s), transcoding instead",
                                        self.channel.number, slot.item.relpath, err[-300:])
                            decision = Decision("transcode", None, "passthrough failed")
                            continue
                        if rc != 0 and self.profile.hwaccel != "none" and time.monotonic() - started < 5:
                            log.warning("channel %s: hardware encoding failed (%s), switching to CPU",
                                        self.channel.number, err[-300:])
                            self.profile = replace(self.profile, hwaccel="none")
                            continue
                        break
                    if restarted:
                        break
                    first = False
                    if rc != 0:
                        self.last_error = f"{slot.item.relpath}: {err[-300:]}"
                        log.warning("channel %s: ffmpeg failed on %s (%s): %s", self.channel.number,
                                    slot.item.relpath, rc, err[-500:])
                        if time.monotonic() - started < 1:
                            # Do not spin through a broken file list; give the CPU a break.
                            await asyncio.sleep(1)
                    ts_offset += length
                if not restarted:
                    break
                log.info("channel %s: schedule changed, continuing from now", self.channel.number)
                now = self.clock()
                slots = self.schedule.iter_from(now)
                first, resume, burst = True, "continuous", 0.0
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("channel %s: encoder crashed", self.channel.number)
        finally:
            await self._kill()
            shutil.rmtree(workdir, ignore_errors=True)
            self.current = None
            self.current_decision = None
            self._broadcast(None)
            self.viewers.clear()
            log.info("channel %s: encoder stopped", self.channel.number)

    def _write_teletext(self, workdir: str) -> None:
        from . import teletext

        if self.teletext is None:
            return
        w, h = self.profile.size(self.channel.format)
        size = teletext.fontsize(h)
        seconds = getattr(self.channel, "page_seconds", 0) or teletext.DEFAULT_PAGE_SECONDS
        try:
            teletext.write_layers(workdir, self.teletext.frame(self.channel, self.clock(), teletext.grid(size, w),
                                                               seconds, teletext.margin(size, w)))
        except Exception:
            log.exception("channel %s: teletext page failed", self.channel.number)

    async def _teletext_loop(self, workdir: str) -> None:
        while True:
            await asyncio.sleep(1.0 - (time.time() % 1.0) + 0.02)  # just after each full second
            await asyncio.to_thread(self._write_teletext, workdir)

    def reschedule(self) -> None:
        """Pick up a changed schedule right away instead of after the current video."""
        if self.running and self._proc and self._proc.returncode is None:
            self._reschedule = True
            with contextlib.suppress(ProcessLookupError):
                self._proc.kill()

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task


class StreamManager:
    def __init__(self, profile: OutputProfile, ffmpeg: str = "ffmpeg"):
        self.profile = profile
        self.ffmpeg = ffmpeg
        if not shutil.which(ffmpeg):
            log.error("ffmpeg not found (%s); streams will not work", ffmpeg)
        self.streams: dict[int, ChannelStream] = {}
        self.teletext = None  # teletext.Teletext, set by the app

    def get(self, channel: Channel, schedule: Schedule) -> ChannelStream:
        cs = self.streams.get(channel.number)
        # A channel whose content changed gets a fresh encoder once idle.
        if cs is None or (not cs.running and cs.schedule is not schedule):
            cs = ChannelStream(channel, schedule, self.profile, self.ffmpeg, teletext=self.teletext)
            self.streams[channel.number] = cs
        return cs

    async def stop_all(self) -> None:
        for cs in self.streams.values():
            await cs.stop()
