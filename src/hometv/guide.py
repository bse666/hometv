"""The programme guide as a web page: channels as rows, time running left to right."""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta

from . import qr, vlc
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
                 hours: float = 6.0, tz=None, base_url: str = "") -> str:
    offset_hours, hours = float(offset_hours), float(hours)  # they end up in the page's links: numbers only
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
            # What is on now opens in VLC (and shows its details); the rest only shows details.
            tag, link = ("a", vlc.attributes(r["number"], base_url)) if p["now"] else ("button", "")
            hint = f"{p['time']} {p['title']}" + (f" · {t('ui.vlc.channel', name=r['name'])}" if p["now"] else "")
            cells.append(
                f"<{tag} {link} class='{cls}' style='left:{left:.3f}%;width:{max(right - left, 0.2):.3f}%' "
                f"data-ch='{r['number']}' data-i='{i}' title='{e(hint)}'>"
                f"<b>{e(p['title'])}</b><small>{e(p['time'])}</small></{tag}>"
            )
        body.append(
            f"<div class=row><div class=chan data-ch='{r['number']}'><img src='/logo/{r['number']}.svg' alt=''>"
            f"<span>{e(r['name'])}</span>{vlc.channel_link(r['number'], r['name'], base_url, t)}</div><div class=track>{''.join(cells)}</div></div>"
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
{refresh}<title>{e(title)} · HomeTV</title>{style}{vlc.SCRIPT}
<style>
main{{max-width:1400px}}
.gnav{{display:flex;gap:16px;flex-wrap:wrap;align-items:center;margin:12px 0}}.gnav a.on{{font-weight:700;text-decoration:none}}
.guide{{position:relative;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow-x:auto}}
.inner{{min-width:{max(700, int(hours * 220))}px;position:relative}}
.row,.ruler{{display:flex;border-bottom:1px solid var(--line)}}
.chan{{flex:0 0 180px;min-width:0;box-sizing:border-box;display:flex;gap:8px;align-items:center;padding:6px 8px;font-size:13px;font-weight:600;position:sticky;left:0;background:var(--card);z-index:2;border-right:1px solid var(--line)}}
.chan>img{{width:40px;height:30px}}.chan span{{min-width:0;overflow-wrap:anywhere;hyphens:auto}}.chan .vlc{{margin-left:auto}}
.track{{flex:1;position:relative;height:56px}}
.ruler .track{{height:26px}}.tick{{position:absolute;top:5px;font-size:12px;color:var(--muted);transform:translateX(4px)}}
.tick::before{{content:"";position:absolute;left:-4px;top:-5px;height:26px;border-left:1px solid var(--line)}}
.prog{{position:absolute;top:4px;bottom:4px;overflow:hidden;text-align:left;padding:4px 6px;border-radius:6px;font-size:12px;line-height:1.25;background:var(--bg);border:1px solid var(--line);white-space:nowrap;cursor:pointer;color:var(--fg);text-decoration:none;box-sizing:border-box}}
.prog b{{display:block;overflow:hidden;text-overflow:ellipsis}}.prog small{{color:var(--muted)}}
.prog.now{{border-color:var(--accent);box-shadow:inset 3px 0 0 var(--accent)}}.prog.past{{opacity:.55}}
.overlay{{position:absolute;top:0;bottom:0;left:180px;right:0;pointer-events:none}}
.nowline{{position:absolute;top:0;bottom:0;border-left:2px solid var(--accent);z-index:1}}
#info{{display:flex;gap:16px}}#info img{{max-width:120px;border-radius:8px}}#info:empty{{display:none}}
</style></head><body><main>
<p><a href="/">← {e(t('ui.editor.back'))}</a></p>
<h1>{e(title)}</h1><div class=muted>{e(day.strftime('%Y-%m-%d'))} · {_hhmm(start, tz)}–{_hhmm(end, tz)}</div>
<div class=gnav>{nav}<a href="/guide?hours={hours:g}">{e(t('ui.guide_page.now'))}</a><span class=muted>|</span>{sizes}</div>
{qr.panel(base_url, '/guide', t)}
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
    `<p>${{esc(p.plot)}}</p>${{document.querySelector(`.chan[data-ch="${{b.dataset.ch}}"] .vlc`).outerHTML}} <a href="/stream/${{b.dataset.ch}}.ts">{e(t('ui.watch'))}</a></div>`;
}});
</script>
</main></body></html>"""


REQUEST_KEYS = ["title", "help", "none", "channel", "search", "search_hint", "pick", "when", "now", "at", "order",
                "ordered", "upcoming", "empty", "delete", "minutes", "running", "error", "no_hits",
                "next_free", "take_suggestion"]


def render_requests(t: Translator, style: str, base_url: str = "") -> str:
    """The "order a program" page; it talks to /api/requests."""
    e = html.escape
    labels = json.dumps({k: t(f"ui.requests.{k}") for k in REQUEST_KEYS}, ensure_ascii=False).replace("</", "<\\/")
    vlc_link = json.dumps(vlc.channel_link("__NUMBER__", "__NAME__", base_url, t), ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="{e(t.lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(t('ui.requests.title'))} · HomeTV</title>{style}{vlc.SCRIPT}
<style>
label{{font-size:12px;color:var(--muted);display:block;margin-top:10px}}
input,select{{font:inherit;box-sizing:border-box;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}}
#q{{width:100%}}#results button{{display:block;width:100%;text-align:left;margin:4px 0}}#results button.sel{{border-color:var(--accent);box-shadow:inset 3px 0 0 var(--accent)}}
</style></head><body><main>
<p><a href="/">← {e(t('ui.editor.back'))}</a> · <a href="/guide">{e(t('ui.guide_page.title'))}</a></p>
<h1>⭐ {e(t('ui.requests.title'))}</h1><p class=muted>{e(t('ui.requests.help'))}</p>
{qr.panel(base_url, '/requests', t)}
<div id=form class=card></div>
<h2>{e(t('ui.requests.upcoming'))}</h2><div id=list></div>
<script>
const L = {labels};
const VLC = {vlc_link};
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));
const vlcLink = (number, name) => VLC.replaceAll('__NUMBER__', number).replaceAll('__NAME__', () => esc(name));
const fmt = ts => new Date(ts * 1000).toLocaleString([], {{weekday: 'short', hour: '2-digit', minute: '2-digit'}});
let picked = null, channels = [];
function nextHalfHour() {{
  const d = new Date(); d.setSeconds(0, 0); d.setMinutes(d.getMinutes() < 30 ? 30 : 60);
  const p = n => String(n).padStart(2, '0');
  return `${{d.getFullYear()}}-${{p(d.getMonth() + 1)}}-${{p(d.getDate())}}T${{p(d.getHours())}}:${{p(d.getMinutes())}}`;
}}
async function load() {{
  const d = await (await fetch('/api/requests')).json();
  channels = d.channels;
  if (!channels.length) {{ $('form').innerHTML = `<p>${{esc(L.none)}}</p>`; }}
  else if (!$('q')) {{
    $('form').innerHTML = `<label>${{esc(L.channel)}}</label><select id=ch>${{channels.map(c => `<option value="${{c.number}}">${{c.number}} · ${{esc(c.name)}}</option>`).join('')}}</select> <span id=chvlc></span>
      <label>${{esc(L.search)}}</label><input id=q placeholder="${{esc(L.search_hint)}}" autocomplete=off><div id=results></div>
      <label>${{esc(L.when)}}</label><div class=row><label style="margin:0"><input type=radio name=when value=now> ${{esc(L.now)}}</label>
      <label style="margin:0"><input type=radio name=when value=at checked> ${{esc(L.at)}}</label><input type=datetime-local id=at value="${{nextHalfHour()}}"></div>
      <div class=row><button id=order>${{esc(L.order)}}</button><span id=msg></span></div>`;
    let timer;
    $('q').oninput = () => {{ clearTimeout(timer); timer = setTimeout(search, 250); }};
    $('order').onclick = order;
    const showVlc = () => {{ const c = channels.find(c => c.number === Number($('ch').value)); $('chvlc').innerHTML = c ? vlcLink(c.number, c.name) : ''; }};
    $('ch').onchange = showVlc; showVlc();
  }}
  const names = Object.fromEntries(channels.map(c => [c.number, c.name]));
  const now = Date.now() / 1000;
  $('list').innerHTML = d.requests.length ? `<table><tbody>${{d.requests.map(q => `<tr><td>${{fmt(q.start)}}</td><td>${{q.channel}} · ${{esc(names[q.channel] || '')}} ${{q.channel in names ? vlcLink(q.channel, names[q.channel]) : ''}}</td>
    <td>${{esc(q.title)}}${{q.start <= now && now < q.end ? ` <b>${{esc(L.running)}}</b>` : ''}}</td>
    <td><button data-id=${{q.id}}>${{esc(L.delete)}}</button></td></tr>`).join('')}}</tbody></table>` : `<p class=muted>${{esc(L.empty)}}</p>`;
  document.querySelectorAll('#list button').forEach(b => b.onclick = async () => {{ await fetch(`/api/requests/${{b.dataset.id}}`, {{method: 'DELETE'}}); load(); }});
}}
let searchSeq = 0;
async function search() {{
  const q = $('q').value.trim();
  const seq = ++searchSeq;
  if (!q) {{ $('results').innerHTML = ''; return; }}
  const r = await (await fetch('/api/library/search?q=' + encodeURIComponent(q))).json();
  if (seq !== searchSeq) return;  // a newer search is under way; don't let this older answer overwrite it
  if (!Array.isArray(r) || !r.length) {{ $('results').innerHTML = `<p class=muted>${{esc(L.no_hits)}}</p>`; return; }}
  $('results').innerHTML = r.map(m => `<button data-id=${{m.id}} class="${{picked === m.id ? 'sel' : ''}}">${{esc(m.title)}} <span class=muted>${{m.minutes}} ${{esc(L.minutes)}} · ${{esc(m.relpath)}}</span></button>`).join('');
  document.querySelectorAll('#results button').forEach(b => b.onclick = () => {{ picked = Number(b.dataset.id);
    document.querySelectorAll('#results button').forEach(x => x.classList.toggle('sel', x === b)); }});
}}
// Clock time for a suggestion; the weekday only when it is not today.
const clock = ts => {{ const d = new Date(ts * 1000);
  return d.toDateString() === new Date().toDateString() ? d.toLocaleTimeString([], {{hour: '2-digit', minute: '2-digit'}}) : fmt(ts); }};
async function order(ev, at) {{
  if (!picked) {{ $('msg').innerHTML = `<span class=error>${{esc(L.pick)}}</span>`; return; }}
  const when = document.querySelector('input[name=when]:checked').value;
  const start = at ?? (when === 'now' ? Date.now() / 1000 : new Date($('at').value).getTime() / 1000);
  const ch = Number($('ch').value), media = picked;
  const r = await fetch('/api/requests', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{channel: ch, media_id: media, start}})}});
  const d = await r.json();
  if (r.ok) $('msg').innerHTML = `<span class=ok>${{esc(L.ordered)}} ${{fmt(d.start)}}</span>`;
  else if (d.suggested_start) {{
    // Slot taken: offer the next free time with one click.
    const s = d.suggested_start;
    $('msg').innerHTML = `<span class=error>${{esc(L.error)}}: ${{esc(d.detail)}}</span><br>${{esc(L.next_free)}} <b>${{esc(clock(s))}}</b>
      <button id=take>${{esc(L.take_suggestion.replace('{{time}}', clock(s)))}}</button>`;
    $('take').onclick = () => {{ $('ch').value = ch; $('ch').onchange(); picked = media; order(null, s); }};
  }}
  else $('msg').innerHTML = `<span class=error>${{esc(L.error)}}: ${{esc(d.detail)}}</span>`;
  load();
}}
load();
</script>
</main></body></html>"""
