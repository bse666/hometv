"""The programme guide as a web page: channels as rows, time running left to right."""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta

from .i18n import Translator
from .schedule import local_zone


def _hhmm(ts: float, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def window_start(now: float, offset_hours: float, tz) -> float:
    """Start of the visible window: the last half hour before now, shifted."""
    local = datetime.fromtimestamp(now, tz)
    floored = local.replace(minute=0 if local.minute < 30 else 30, second=0, microsecond=0)
    return (floored + timedelta(hours=offset_hours)).timestamp()


def guide_data(schedules, start: float, end: float, now: float, tz) -> list[dict]:
    rows = []
    for sched in schedules:
        ch = sched.channel
        progs = []
        for slot in sched.programs(start, end, limit=3000):
            it = slot.item
            progs.append({
                "title": it.display_title, "start": slot.start, "end": slot.end,
                "time": f"{_hhmm(slot.start, tz)}–{_hhmm(slot.end, tz)}",
                "plot": it.plot or "", "genres": list(it.genres), "year": it.year,
                "poster": f"/poster/{it.media_id}" if it.poster and not it.poster.startswith("http") else (it.poster or ""),
                "now": slot.start <= now < slot.end,
            })
        rows.append({"number": ch.number, "name": ch.name, "programs": progs})
    return rows


def render_guide(schedules, t: Translator, style: str, now: float, offset_hours: float = 0.0,
                 hours: float = 6.0, tz=None) -> str:
    tz = tz or local_zone()
    start = window_start(now, offset_hours, tz)
    end = start + hours * 3600
    rows = guide_data(sorted(schedules, key=lambda s: s.channel.number), start, end, now, tz)
    e = html.escape
    span = end - start

    def pct(ts: float) -> float:
        return max(0.0, min(100.0, 100 * (ts - start) / span))

    ticks = []
    tick = start
    while tick < end:
        ticks.append(f"<span class=tick style='left:{pct(tick):.3f}%'>{_hhmm(tick, tz)}</span>")
        tick += 1800
    body = []
    for r in rows:
        cells = []
        for i, p in enumerate(r["programs"]):
            left, right = pct(p["start"]), pct(p["end"])
            if right - left < 0.25 and not p["now"]:
                continue  # too short to see (idents, ads); the gap shows as track
            cls = "prog now" if p["now"] else ("prog past" if p["end"] <= now else "prog")
            cells.append(
                f"<button class='{cls}' style='left:{left:.3f}%;width:{max(right - left, 0.2):.3f}%' "
                f"data-ch='{r['number']}' data-i='{i}' title='{e(p['time'])} {e(p['title'])}'>"
                f"<b>{e(p['title'])}</b><small>{e(p['time'])}</small></button>"
            )
        body.append(
            f"<div class=row><div class=chan><img src='/logo/{r['number']}.svg' alt=''>"
            f"<span>{e(r['name'])}</span></div><div class=track>{''.join(cells)}</div></div>"
        )
    now_line = f"<div class=nowline style='left:{pct(now):.3f}%'></div>" if start <= now < end else ""
    day = datetime.fromtimestamp(start, tz)
    title = t("ui.guide_page.title")
    nav = "".join(
        f"<a href='/guide?offset={offset_hours + d:g}&hours={hours:g}'>{e(label)}</a>"
        for d, label in ((-hours, t("ui.guide_page.earlier")), (hours, t("ui.guide_page.later")))
    )
    sizes = "".join(
        f"<a class='{'on' if h == hours else ''}' href='/guide?offset={offset_hours:g}&hours={h}'>{e(t('ui.guide_page.hours', hours=h))}</a>"
        for h in (3, 6, 12)
    )
    data = json.dumps({str(r["number"]): r["programs"] for r in rows}, ensure_ascii=False).replace("</", "<\\/")
    refresh = "<meta http-equiv='refresh' content='120'>" if offset_hours == 0 else ""
    return f"""<!doctype html>
<html lang="{e(t.lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
{refresh}<title>{e(title)} · HomeTV</title>{style}
<style>
main{{max-width:1400px}}
.gnav{{display:flex;gap:16px;flex-wrap:wrap;align-items:center;margin:12px 0}}.gnav a.on{{font-weight:700;text-decoration:none}}
.guide{{position:relative;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow-x:auto}}
.inner{{min-width:{max(700, int(hours * 220))}px;position:relative}}
.row,.ruler{{display:flex;border-bottom:1px solid var(--line)}}
.chan{{flex:0 0 150px;box-sizing:border-box;display:flex;gap:8px;align-items:center;padding:6px 8px;font-size:13px;font-weight:600;position:sticky;left:0;background:var(--card);z-index:2;border-right:1px solid var(--line)}}
.chan img{{width:40px;height:30px}}
.track{{flex:1;position:relative;height:56px}}
.ruler .track{{height:26px}}.tick{{position:absolute;top:5px;font-size:12px;color:var(--muted);transform:translateX(4px)}}
.tick::before{{content:"";position:absolute;left:-4px;top:-5px;height:26px;border-left:1px solid var(--line)}}
.prog{{position:absolute;top:4px;bottom:4px;overflow:hidden;text-align:left;padding:4px 6px;border-radius:6px;font-size:12px;line-height:1.25;background:var(--bg);border:1px solid var(--line);white-space:nowrap;cursor:pointer}}
.prog b{{display:block;overflow:hidden;text-overflow:ellipsis}}.prog small{{color:var(--muted)}}
.prog.now{{border-color:var(--accent);box-shadow:inset 3px 0 0 var(--accent)}}.prog.past{{opacity:.55}}
.overlay{{position:absolute;top:0;bottom:0;left:150px;right:0;pointer-events:none}}
.nowline{{position:absolute;top:0;bottom:0;border-left:2px solid var(--accent);z-index:1}}
#info{{display:flex;gap:16px}}#info img{{max-width:120px;border-radius:8px}}#info:empty{{display:none}}
</style></head><body><main>
<p><a href="/">← {e(t('ui.editor.back'))}</a></p>
<h1>{e(title)}</h1><div class=muted>{e(day.strftime('%Y-%m-%d'))} · {_hhmm(start, tz)}–{_hhmm(end, tz)}</div>
<div class=gnav>{nav}<a href="/guide?hours={hours:g}">{e(t('ui.guide_page.now'))}</a><span class=muted>|</span>{sizes}</div>
<div class=guide><div class=inner>
<div class=ruler><div class=chan></div><div class=track>{''.join(ticks)}</div></div>
{''.join(body) or f"<p>{e(t('ui.no_channels'))}</p>"}
<div class=overlay>{now_line}</div>
</div></div>
<div id=info class=card></div>
<script>
const G = {data};
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));
document.querySelectorAll('.prog').forEach(b => b.onclick = () => {{
  const p = G[b.dataset.ch][b.dataset.i];
  document.getElementById('info').innerHTML = (p.poster ? `<img src="${{esc(p.poster)}}" alt="">` : '') +
    `<div><b>${{esc(p.title)}}</b><div class=muted>${{esc(p.time)}}${{p.year ? ' · ' + p.year : ''}}${{p.genres.length ? ' · ' + esc(p.genres.join(', ')) : ''}}</div>` +
    `<p>${{esc(p.plot)}}</p><a href="/stream/${{b.dataset.ch}}.ts">{e(t('ui.watch'))}</a></div>`;
}});
</script>
</main></body></html>"""
