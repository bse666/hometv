"""Protection for the web UI and API, which have no login.

HomeTV is meant for the home network, so anyone on the LAN may use it.
What must not work is a *web page from elsewhere* driving it through the
browser of someone at home:

* **DNS rebinding**: a page on ``evil.example`` re-points its own name to
  the HomeTV address and then talks to HomeTV as if it were same-origin.
  Every request therefore needs a ``Host`` that is a plausible LAN
  address (see :func:`host_allowed`).
* **Cross-site requests (CSRF)**: a page posts a form or ``fetch`` to
  HomeTV. Changing requests (POST, PUT, PATCH, DELETE) are refused when
  the browser says they come from another site.

``HOMETV_ALLOWED_HOSTS`` adds names (e.g. ``tv.example.com`` or
``*.example.com`` behind a reverse proxy); ``*`` turns the host check off.
The hosts of ``HOMETV_BASE_URL`` and of the address saved on the web page
are always allowed.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Names that never leave the home network.
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".localhost", ".fritz.box")
HOST_RE = re.compile(r"^[a-z0-9_]([a-z0-9_-]{0,62})(\.[a-z0-9_]([a-z0-9_-]{0,62}))*\.?$")
MAX_BODY_BYTES = 2 * 1024 * 1024

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"same-origin"),
    (b"content-security-policy", b"frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"),
]


def split_host(value: str) -> tuple[str, str]:
    """``"Nas:8410"`` -> ``("nas", "8410")``; IPv6 brackets are removed."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        host, _, rest = value[1:].partition("]")
        return host, rest.lstrip(":")
    if value.count(":") == 1:
        host, _, port = value.partition(":")
        return host, port
    return value, ""


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def valid_host(value: str) -> bool:
    """A syntactically sane ``host[:port]`` (no spaces, slashes, quotes ...)."""
    host, port = split_host(value)
    if port and not (port.isdigit() and len(port) <= 5):
        return False
    return bool(host) and (_is_ip(host) or bool(HOST_RE.match(host)))


def host_allowed(value: str, extra: Iterable[str] = ()) -> bool:
    """Whether a ``Host`` header may reach HomeTV.

    Allowed: IP addresses, single-label names (``nas``, ``truenas``),
    local suffixes (``nas.local``, ``nas.fritz.box``) and ``extra``
    entries (exact, ``*.domain`` or ``*``).
    """
    if not valid_host(value):
        return False
    host = split_host(value)[0].rstrip(".")
    for pattern in extra:
        pattern = pattern.strip().lower().rstrip(".")
        if not pattern:
            continue
        if pattern == "*" or host == pattern or (pattern.startswith("*.") and host.endswith(pattern[1:])):
            return True
    if _is_ip(host) or "." not in host or host == "localhost":
        return True
    return host.endswith(LOCAL_SUFFIXES)


def cross_site(method: str, headers: dict[str, str]) -> bool:
    """True for a changing request that a browser sent from another site."""
    if method.upper() in SAFE_METHODS:
        return False
    # Modern browsers say it directly; "none" = typed by the user.
    fetch_site = headers.get("sec-fetch-site", "")
    if fetch_site:
        return fetch_site in {"cross-site", "same-site"}
    # Older browsers: compare Origin (or Referer) with the address used.
    # Behind a reverse proxy the browser's host arrives as X-Forwarded-Host.
    hosts = {headers.get("host", "").lower(), headers.get("x-forwarded-host", "").split(",")[0].strip().lower()}
    value = headers.get("origin") or headers.get("referer")
    if not value:
        return False  # not a browser (curl, IPTV players, scripts)
    if value == "null":
        return True
    parts = urlsplit(value)
    return parts.scheme not in {"http", "https"} or parts.netloc.lower() not in hosts - {""}


def _host_of(url: str) -> str:
    return (urlsplit(url).netloc or "").lower() if url else ""


class GuardMiddleware:
    """ASGI middleware: host check, cross-site check, body limit, headers."""

    def __init__(self, app, allowed_hosts: Callable[[], Iterable[str]], max_body: int = MAX_BODY_BYTES):
        self.app = app
        self.allowed_hosts = allowed_hosts
        self.max_body = max_body

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        method = scope.get("method", "GET")
        path = scope.get("path", "")
        host = headers.get("host", "")
        if path != "/health" and not host_allowed(host, self.allowed_hosts()):
            log.warning("refused request for unknown host %r (set HOMETV_ALLOWED_HOSTS to allow it)", host[:100])
            return await _deny(send, 421, f"Host {host[:100]!r} is not allowed. Add it to HOMETV_ALLOWED_HOSTS.")
        if cross_site(method, headers):
            log.warning("refused cross-site %s %s from %r", method, path, headers.get("origin") or headers.get("referer"))
            return await _deny(send, 403, "Cross-site request refused.")
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > self.max_body:
            return await _deny(send, 413, "Request body too large.")

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body:
                    raise BodyTooLarge
            return message

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [
                    (k, v) for k, v in SECURITY_HEADERS if k not in existing
                ]
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except BodyTooLarge:
            await _deny(send, 413, "Request body too large.")


class BodyTooLarge(Exception):
    pass


async def _deny(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *SECURITY_HEADERS,
    ]})
    await send({"type": "http.response.body", "body": body})


def allowed_from(env_value: str, *urls: str) -> list[str]:
    """Extra allowed hosts: the env list plus the hosts of known base URLs."""
    hosts = [h.strip() for h in (env_value or "").split(",") if h.strip()]
    for url in urls:
        if h := split_host(_host_of(url))[0]:
            hosts.append(h)
    return hosts


# --- YAML -------------------------------------------------------------------

MAX_YAML_NODES = 200_000


def check_size(data, limit: int = MAX_YAML_NODES) -> None:
    """Refuse YAML whose aliases expand to a huge structure ("billion laughs").

    PyYAML shares aliased nodes, so loading is cheap, but everything that
    walks or serialises the result would expand them.
    """
    sizes: dict[int, int] = {}

    def size(obj, depth: int = 0) -> int:
        if depth > 200:
            raise ValueError("YAML is nested too deeply")
        if isinstance(obj, dict):
            children = [*obj.keys(), *obj.values()]
        elif isinstance(obj, list):
            children = obj
        else:
            return 1
        key = id(obj)
        if key in sizes:
            return sizes[key]
        sizes[key] = limit + 1  # a cycle counts as too large
        total = 1
        for child in children:
            total += size(child, depth + 1)
            if total > limit:
                break
        sizes[key] = total
        return total

    if size(data) > limit:
        raise ValueError("YAML expands to too many entries (anchors/aliases?)")
