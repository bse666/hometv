"""M3U playlist and XMLTV program guide."""

from __future__ import annotations

from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from .channels import Channel
from .i18n import Translator
from .schedule import Schedule


def _attr(value: str) -> str:
    return _line(value).replace('"', "'")


def _line(value: str) -> str:
    """One playlist line: a name with a line break would add a fake entry."""
    return " ".join(str(value).splitlines())


def m3u(channels: list[Channel], base_url: str) -> str:
    base = base_url.rstrip("/")
    lines = [f'#EXTM3U url-tvg="{base}/epg.xml" x-tvg-url="{base}/epg.xml"']
    for ch in channels:
        group = ch.group or "HomeTV"
        lines.append(
            f'#EXTINF:-1 tvg-id="{_attr(ch.id)}" tvg-chno="{ch.number}" tvg-name="{_attr(ch.name)}" '
            f'tvg-logo="{base}/logo/{ch.number}.svg" group-title="{_attr(group)}",{_line(ch.name)}'
        )
        lines.append(f"{base}/stream/{ch.number}.ts")
    return "\n".join(lines) + "\n"


def _xmltv_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%d%H%M%S +0000")


def xmltv(schedules: list[Schedule], start: float, end: float, t: Translator, base_url: str) -> bytes:
    base = base_url.rstrip("/")
    tv = ET.Element("tv", {"generator-info-name": "HomeTV"})
    for s in schedules:
        ch = ET.SubElement(tv, "channel", {"id": s.channel.id})
        ET.SubElement(ch, "display-name", {"lang": t.lang}).text = s.channel.name
        ET.SubElement(ch, "display-name").text = str(s.channel.number)
        ET.SubElement(ch, "icon", {"src": f"{base_url.rstrip('/')}/logo/{s.channel.number}.svg"})
    for s in schedules:
        for slot in s.programs(start, end):
            it = slot.item
            p = ET.SubElement(tv, "programme", {
                "start": _xmltv_time(slot.start), "stop": _xmltv_time(slot.end), "channel": s.channel.id,
            })
            ET.SubElement(p, "title", {"lang": t.lang}).text = it.series or it.title
            if it.series and it.title and it.title != it.series:
                ET.SubElement(p, "sub-title", {"lang": t.lang}).text = it.title
            desc = []
            if it.season is not None and it.episode is not None:
                desc.append(t("epg.episode", season=it.season, episode=it.episode))
            if it.plot:
                desc.append(it.plot)
            if desc:
                ET.SubElement(p, "desc", {"lang": t.lang}).text = "\n\n".join(desc)
            if it.season is not None and it.episode is not None:
                ET.SubElement(p, "episode-num", {"system": "xmltv_ns"}).text = f"{it.season - 1}.{it.episode - 1}."
                ET.SubElement(p, "episode-num", {"system": "onscreen"}).text = it.episode_label
            if it.year:
                ET.SubElement(p, "date").text = str(it.year)
            for genre in it.genres or ((it.category,) if it.category else ()):
                ET.SubElement(p, "category", {"lang": t.lang}).text = genre
            if it.poster:
                src = it.poster if it.poster.startswith(("http://", "https://")) else f"{base}/poster/{it.media_id}"
                ET.SubElement(p, "icon", {"src": src})
            ET.SubElement(p, "length", {"units": "minutes"}).text = str(round(it.duration / 60))
            video = ET.SubElement(p, "video")
            ET.SubElement(video, "aspect").text = s.channel.format
            if it.rating is not None:
                star = ET.SubElement(p, "star-rating")
                ET.SubElement(star, "value").text = f"{it.rating:g}/10"
    ET.indent(tv)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(tv, encoding="utf-8")


def logo_svg(number: int, name: str) -> str:
    """A simple generated channel logo: the number on a coloured tile."""
    hue = (number * 47) % 360
    initials = "".join(w[0] for w in name.split()[:2]).upper() or str(number)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 120">'
        f'<rect width="160" height="120" rx="16" fill="hsl({hue},55%,35%)"/>'
        '<text x="80" y="72" font-family="Helvetica,Arial,sans-serif" font-size="44" font-weight="700" '
        f'fill="#fff" text-anchor="middle">{number}</text>'
        '<text x="80" y="102" font-family="Helvetica,Arial,sans-serif" font-size="18" '
        f'fill="#fff" fill-opacity=".8" text-anchor="middle">{_escape(initials)}</text></svg>'
    )


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
