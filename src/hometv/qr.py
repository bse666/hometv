"""A QR code that opens the current web page on a phone, shown on request."""

from __future__ import annotations

import html

import segno

from .address import is_loopback
from .i18n import Translator

# The start page reloads itself; without this the code would vanish while someone is scanning it.
SCRIPT = """<script>
(d => {
  try { d.open = sessionStorage.getItem('qr') === '1'; } catch { return; }
  d.addEventListener('toggle', () => sessionStorage.setItem('qr', d.open ? '1' : '0'));
})(document.getElementById('qr'));
</script>"""


def svg(url: str) -> str:
    # Black on white with the full quiet zone, also in dark mode: many scanners need that.
    return segno.make_qr(url, error="m").svg_inline(scale=5, border=4, dark="#000", light="#fff")


def panel(base_url: str, path: str, t: Translator) -> str:
    e = html.escape
    url = base_url.rstrip("/") + path
    body = (f"<p class=error>{e(t('ui.qr.loopback'))}</p>" if is_loopback(base_url)
            else f"<p class=muted>{e(t('ui.qr.help'))}</p>{svg(url)}<p><code>{e(url)}</code></p>")
    return f"<details id=qr class=card><summary>📱 {e(t('ui.qr.show'))}</summary>{body}</details>{SCRIPT}"
