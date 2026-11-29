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

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hometv.sqlite3"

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
        )
