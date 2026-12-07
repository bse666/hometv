"""Which address players should use to reach HomeTV.

Playlist and guide links must point at an address other devices can
reach. In order of precedence:

1. ``HOMETV_BASE_URL`` (environment)
2. the address saved on the web page (``/data/settings.json``)
3. a reverse proxy's ``X-Forwarded-Host`` / ``X-Forwarded-Proto``
4. the address the request came in on (the ``Host`` header)

A loopback address (localhost, 127.0.0.1) is only used when nothing
else is known, and the web page then asks for the real one.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

from .security import valid_host

log = logging.getLogger(__name__)

PREFIX_RE = re.compile(r"^(/[A-Za-z0-9._~-]+)*$")
URL_RE = re.compile(r"^https?://[^\s/?#]+(:\d+)?(/[^\s?#]*)?$")


def clean_url(value: str) -> str:
    """Validate and normalise a base URL ("http://nas:8410")."""
    value = (value or "").strip().rstrip("/")
    if value and "://" not in value:
        value = "http://" + value
    if value and not URL_RE.match(value):
        raise ValueError("address must look like http://192.168.1.10:8410")
    return value


def is_loopback(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if host in {"localhost", "0.0.0.0", ""} or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback or ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return False


class AddressBook:
    def __init__(self, data_dir: Path, env_url: str = ""):
        self.file = data_dir / "settings.json"
        self.env_url = clean_url(env_url) if env_url else ""
        self.saved = ""
        try:
            self.saved = clean_url(json.loads(self.file.read_text(encoding="utf-8")).get("base_url", ""))
        except (OSError, ValueError, AttributeError):
            pass

    def save(self, url: str) -> str:
        url = clean_url(url)
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data["base_url"] = url
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.file)
        self.saved = url
        log.info("playlist address set to %s", url or "(automatic)")
        return url

    def resolve(self, headers, fallback: str) -> tuple[str, str]:
        """(base url, where it came from: env, saved, proxy or request)."""
        if self.env_url:
            return self.env_url, "env"
        if self.saved:
            return self.saved, "saved"
        host = (headers.get("x-forwarded-host") or "").split(",")[0].strip()
        if host and valid_host(host):
            proto = (headers.get("x-forwarded-proto") or "http").split(",")[0].strip().lower()
            prefix = (headers.get("x-forwarded-prefix") or "").rstrip("/")
            if proto not in {"http", "https"} or not PREFIX_RE.match(prefix):
                proto, prefix = "http", ""
            return f"{proto}://{host}{prefix}", "proxy"
        return fallback.rstrip("/"), "request"
