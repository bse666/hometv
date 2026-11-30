"""Read technical video properties with ffprobe.

Besides the raw values, this module derives the two things channel
building cares about:

* ``aspect``: "4:3" or "16:9", from the display aspect ratio (so
  anamorphic DVD rips are classified by how they look, not by their
  stored pixel size).
* ``color``: the effective colour standard ("bt601", "bt709", "bt2020")
  and whether the video is HDR, so playback can later convert
  everything to one target colour space.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

# Display aspect ratios below this count as 4:3 (1.333), at or above as
# 16:9 (1.778). The midpoint keeps e.g. 1.5 (3:2) on the 4:3 side and
# cinema formats (1.85, 2.39) on the 16:9 side.
ASPECT_SPLIT = 1.55

HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}  # PQ (HDR10) and HLG
BT601_PRIMARIES = {"bt470bg", "smpte170m", "bt470m", "smpte240m"}
BT601_MATRICES = {"bt470bg", "smpte170m", "bt601", "smpte240m", "fcc"}


class ProbeError(RuntimeError):
    pass


@dataclass(frozen=True)
class VideoInfo:
    duration: float
    width: int
    height: int
    display_aspect: float
    aspect: str  # "4:3" or "16:9"
    video_codec: str | None
    fps: float | None
    color_primaries: str | None
    color_transfer: str | None
    color_space: str | None
    color_range: str | None
    color_standard: str  # "bt601", "bt709" or "bt2020"
    hdr: bool
    interlaced: bool = False
    # Audio tracks in file order: [{"index": <ffmpeg stream index>, "language": "ger", "channels": 2}]
    audio_streams: list = None  # type: ignore[assignment]
    # Embedded subtitles: [{"index": 3, "position": 0, "language": "ger", "codec": "subrip", "forced": False}]
    subtitle_streams: list = None  # type: ignore[assignment]
    # Overall bitrate in kbit/s (container level), None when unknown.
    bitrate_kbps: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _ratio(value: str | None) -> Fraction | None:
    if not value or value in {"0:1", "N/A", "0/0"}:
        return None
    try:
        r = Fraction(value.replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return None
    return r if r > 0 else None


def _clean(value: str | None) -> str | None:
    if not value or value in {"unknown", "reserved", "unspecified"}:
        return None
    return value


def classify_aspect(display_aspect: float) -> str:
    return "4:3" if display_aspect < ASPECT_SPLIT else "16:9"


def color_standard(primaries: str | None, matrix: str | None, transfer: str | None, height: int) -> str:
    """Effective colour standard, guessing like players do when tags are missing."""
    if (primaries == "bt2020") or (matrix and matrix.startswith("bt2020")) or transfer in HDR_TRANSFERS:
        return "bt2020"
    if primaries == "bt709" or matrix == "bt709":
        return "bt709"
    if primaries in BT601_PRIMARIES or matrix in BT601_MATRICES:
        return "bt601"
    # Untagged: SD material is almost always BT.601, HD BT.709.
    return "bt601" if height <= 576 else "bt709"


def parse_ffprobe(data: dict) -> VideoInfo:
    streams = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    # Skip cover art / thumbnails that ffprobe reports as video streams.
    streams = [s for s in streams if not (s.get("disposition") or {}).get("attached_pic")]
    if not streams:
        raise ProbeError("no video stream")
    v = streams[0]
    width, height = int(v.get("width") or 0), int(v.get("height") or 0)
    if not width or not height:
        raise ProbeError("video stream has no size")

    duration = None
    for candidate in (data.get("format", {}).get("duration"), v.get("duration")):
        try:
            duration = float(candidate)
            break
        except (TypeError, ValueError):
            continue
    if not duration or duration <= 0:
        raise ProbeError("unknown duration")

    dar = _ratio(v.get("display_aspect_ratio"))
    if dar is None:
        sar = _ratio(v.get("sample_aspect_ratio")) or Fraction(1)
        dar = Fraction(width, height) * sar
    display_aspect = float(dar)

    fps_ratio = _ratio(v.get("avg_frame_rate")) or _ratio(v.get("r_frame_rate"))

    primaries = _clean(v.get("color_primaries"))
    transfer = _clean(v.get("color_transfer"))
    matrix = _clean(v.get("color_space"))
    bitrate = None
    for candidate in (data.get("format", {}).get("bit_rate"), v.get("bit_rate")):
        try:
            bitrate = int(int(candidate) / 1000)
            break
        except (TypeError, ValueError):
            continue
    return VideoInfo(
        duration=duration,
        width=width,
        height=height,
        display_aspect=round(display_aspect, 4),
        aspect=classify_aspect(display_aspect),
        video_codec=v.get("codec_name"),
        fps=round(float(fps_ratio), 3) if fps_ratio else None,
        color_primaries=primaries,
        color_transfer=transfer,
        color_space=matrix,
        color_range=_clean(v.get("color_range")),
        color_standard=color_standard(primaries, matrix, transfer, height),
        hdr=transfer in HDR_TRANSFERS,
        interlaced=v.get("field_order") in {"tt", "bb", "tb", "bt"},
        audio_streams=[
            {
                "index": int(a["index"]),
                "language": ((a.get("tags") or {}).get("language") or "").lower() or None,
                "channels": a.get("channels"),
                "default": bool((a.get("disposition") or {}).get("default")),
            }
            for a in data.get("streams", [])
            if a.get("codec_type") == "audio" and "index" in a
        ],
        subtitle_streams=[
            {
                "index": int(st["index"]),
                "position": pos,  # n-th subtitle stream, as the subtitles filter counts
                "language": ((st.get("tags") or {}).get("language") or "").lower() or None,
                "codec": st.get("codec_name"),
                "forced": bool((st.get("disposition") or {}).get("forced")),
                "default": bool((st.get("disposition") or {}).get("default")),
            }
            for pos, st in enumerate(x for x in data.get("streams", []) if x.get("codec_type") == "subtitle")
            if "index" in st
        ],
        bitrate_kbps=bitrate or None,
    )


def probe(path: Path, ffprobe: str = "ffprobe", timeout: float = 60) -> VideoInfo:
    cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProbeError(str(exc)) from exc
    if result.returncode != 0:
        raise ProbeError(result.stderr.strip() or f"ffprobe exited with {result.returncode}")
    try:
        return parse_ffprobe(json.loads(result.stdout))
    except json.JSONDecodeError as exc:
        raise ProbeError(f"invalid ffprobe output: {exc}") from exc
