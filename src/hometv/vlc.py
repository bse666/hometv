"""Icon links on the web pages that open a stream or the channel list in VLC.

There is no link format that works everywhere, so it depends on the device:

- Android: an ``intent://`` link to the VLC app (without VLC, the browser
  offers it in the Play Store)
- iPhone, iPad: VLC's ``vlc-x-callback://`` scheme
- everything else: a small ``.m3u`` file, which the system opens in VLC

The page always carries the ``.m3u`` link, so it also works without
JavaScript; ``SCRIPT`` swaps it when a phone or tablet is tapping it. That
has to happen in the browser: an iPad calls itself a Mac in its user agent
and only its touch screen gives it away.
"""

from __future__ import annotations

import html
from pathlib import Path

from .i18n import Translator

ICON = (Path(__file__).parent / "static" / "vlc.svg").read_bytes()

STREAM_TYPE = "video/mp2t"
PLAYLIST_TYPE = "audio/x-mpegurl"

SCRIPT = """<style>
a.vlc{display:inline-block;vertical-align:middle;line-height:0;padding:3px;border-radius:6px}a.vlc:hover{background:var(--line)}
a.vlc img{width:26px;height:26px}
</style><script>
function vlcHref(url, type, ua, touchPoints) {
  if (/Android/i.test(ua)) {
    const [, scheme, rest] = url.match(/^(https?):\\/\\/(.*)$/);
    return `intent://${rest}#Intent;action=android.intent.action.VIEW;scheme=${scheme};type=${type};package=org.videolan.vlc;end`;
  }
  if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && touchPoints > 1))
    return 'vlc-x-callback://x-callback-url/stream?url=' + encodeURIComponent(url);
  return null;  // desktop: keep the .m3u download
}
document.addEventListener('click', ev => {
  const a = ev.target.closest('a[data-url]');
  const href = a && vlcHref(a.dataset.url, a.dataset.type, navigator.userAgent, navigator.maxTouchPoints);
  if (href) a.href = href;
}, true);
</script>"""


def attributes(number: int | str, base_url: str) -> str:
    """The attributes that make any ``<a>`` open a channel in VLC."""
    return _attributes(f"/stream/{number}.m3u", f"{base_url.rstrip('/')}/stream/{number}.ts", STREAM_TYPE)


def _attributes(href: str, url: str, kind: str) -> str:
    return f'href="{html.escape(href)}" data-url="{html.escape(url)}" data-type="{kind}"'


def _link(attrs: str, label: str) -> str:
    e = html.escape
    return (f'<a class="vlc" {attrs} title="{e(label)}">'
            f'<img src="/vlc.svg" alt="{e(label)}"></a>')


def channel_link(number: int | str, name: str, base_url: str, t: Translator) -> str:
    return _link(attributes(number, base_url), t("ui.vlc.channel", name=name))


def playlist_link(base_url: str, t: Translator) -> str:
    return _link(_attributes("/playlist.m3u?download=true", f"{base_url.rstrip('/')}/playlist.m3u", PLAYLIST_TYPE),
                 t("ui.vlc.playlist"))
