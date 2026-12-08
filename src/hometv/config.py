"""Runtime settings, read from environment variables.

All settings have defaults that fit the Docker image (media in /media,
state in /data), so the container runs without any configuration.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _paths(value: str) -> list[Path]:
    # os.pathsep is ":" on Linux/macOS and ";" on Windows.
    return [Path(p).expanduser() for p in value.split(os.pathsep) if p.strip()]


@dataclass(frozen=True)
class Settings:
    media_dirs: list[Path] = field(default_factory=lambda: [Path("/media")])
    data_dir: Path = Path("/data")
    host: str = "0.0.0.0"
    port: int = 8410
    # Minutes between automatic library rescans; 0 disables them.
    scan_interval_minutes: int = 60
    scan_workers: int = 4
    ffprobe: str = "ffprobe"
    ffmpeg: str = "ffmpeg"
    language: str = "en"
    # Public address for links in the playlist; empty = taken from the request.
    base_url: str = ""
    # Extra host names the web UI answers to (comma-separated, "*.example.com"
    # allowed, "*" = any). LAN addresses always work; see security.py.
    allowed_hosts: str = ""
    epg_hours: int = 48
    # Output picture and encoder (CPU-friendly defaults, no GPU needed).
    output_height: int = 720
    output_fps: int = 25
    x264_preset: str = "veryfast"
    x264_crf: int = 23
    max_bitrate_kbps: int = 4000
    audio_bitrate_kbps: int = 160
    # Preferred audio tracks, e.g. "ger,deu"; empty = from the language.
    audio_languages: str = ""
    encoder_threads: int = 0
    # Burn in subtitles in these languages by default, e.g. "ger,deu"; empty = off.
    subtitle_languages: str = ""
    # Channel number/name overlay at tune-in and program start; 0 = off.
    osd_seconds: float = 5.0
    # none (CPU), auto, vaapi or qsv.
    hwaccel: str = "none"
    hw_device: str = "/dev/dri/renderD128"
    # What happens to the video track by default: auto, transcode or copy.
    # auto = pass videos taller than auto_copy_above_height through unchanged
    # (no CPU-heavy 4K re-encode), transcode everything else.
    transcode: str = "auto"
    auto_copy_above_height: int = 1080

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hometv.sqlite3"

    @property
    def channels_file(self) -> Path:
        return self.data_dir / "channels.yaml"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)
        defaults = cls()
        return cls(
            media_dirs=_paths(env["HOMETV_MEDIA_DIRS"]) if env.get("HOMETV_MEDIA_DIRS") else defaults.media_dirs,
            data_dir=Path(env.get("HOMETV_DATA_DIR", str(defaults.data_dir))).expanduser(),
            host=env.get("HOMETV_HOST", defaults.host),
            port=int(env.get("HOMETV_PORT", defaults.port)),
            scan_interval_minutes=int(env.get("HOMETV_SCAN_INTERVAL_MINUTES", defaults.scan_interval_minutes)),
            scan_workers=max(1, int(env.get("HOMETV_SCAN_WORKERS", defaults.scan_workers))),
            ffprobe=env.get("HOMETV_FFPROBE", defaults.ffprobe),
            ffmpeg=env.get("HOMETV_FFMPEG", defaults.ffmpeg),
            language=env.get("HOMETV_LANGUAGE", defaults.language),
            base_url=env.get("HOMETV_BASE_URL", defaults.base_url),
            allowed_hosts=env.get("HOMETV_ALLOWED_HOSTS", defaults.allowed_hosts),
            epg_hours=int(env.get("HOMETV_EPG_HOURS", defaults.epg_hours)),
            output_height=int(env.get("HOMETV_OUTPUT_HEIGHT", defaults.output_height)),
            output_fps=int(env.get("HOMETV_OUTPUT_FPS", defaults.output_fps)),
            x264_preset=env.get("HOMETV_X264_PRESET", defaults.x264_preset),
            x264_crf=int(env.get("HOMETV_X264_CRF", defaults.x264_crf)),
            max_bitrate_kbps=int(env.get("HOMETV_MAX_BITRATE_KBPS", defaults.max_bitrate_kbps)),
            audio_bitrate_kbps=int(env.get("HOMETV_AUDIO_BITRATE_KBPS", defaults.audio_bitrate_kbps)),
            audio_languages=env.get("HOMETV_AUDIO_LANGUAGES", defaults.audio_languages),
            encoder_threads=int(env.get("HOMETV_ENCODER_THREADS", defaults.encoder_threads)),
            subtitle_languages=env.get("HOMETV_SUBTITLE_LANGUAGES", defaults.subtitle_languages),
            osd_seconds=float(env.get("HOMETV_OSD_SECONDS", defaults.osd_seconds)),
            hwaccel=env.get("HOMETV_HWACCEL", defaults.hwaccel),
            hw_device=env.get("HOMETV_HW_DEVICE", defaults.hw_device),
            transcode=env.get("HOMETV_TRANSCODE", defaults.transcode).strip().lower() or defaults.transcode,
            auto_copy_above_height=int(env.get("HOMETV_AUTO_COPY_ABOVE_HEIGHT", defaults.auto_copy_above_height)),
        )
