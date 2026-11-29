"""The channel editor page: a form for common settings plus raw YAML.

Kept as plain HTML/JS without a build step. Labels come from the
locale files, so the page follows HOMETV_LANGUAGE.
"""

from __future__ import annotations

import html
import json

from .i18n import Translator

TEXT_FIELDS = ["category", "tag", "genre", "series", "title", "path", "color_standard"]
NUMBER_FIELDS = ["year_from", "year_to", "rating_min", "rating_max", "min_minutes", "max_minutes"]
CHOICE_FIELDS = {"aspect": ["4:3", "16:9"], "hdr": ["true", "false"], "interlaced": ["true", "false"]}

LABEL_KEYS = [
    "title", "help", "preview", "save", "saved", "back", "videos", "hours", "empty", "tab_form", "tab_yaml",
    "add_channel", "remove", "number", "name", "group", "format", "order", "resume", "osd", "audio", "subtitles",
    "include", "include_help", "exclude", "exclude_help", "add_group", "add_condition", "or", "and", "is_not",
    "blocks", "blocks_help", "add_block", "block_name", "start", "end", "complex", "form_note", "default",
    "order_interleave", "order_sequential", "order_shuffle", "resume_continuous", "resume_program_start",
    "resume_random", "format_auto", "yes", "no", "block_same_content", "languages_hint",
]


def render_editor(t: Translator, style: str) -> str:
    labels = {k: t(f"ui.editor.{k}") for k in LABEL_KEYS}
    fields = {f: t(f"ui.field.{f}") for f in TEXT_FIELDS + NUMBER_FIELDS + list(CHOICE_FIELDS)}
    config = {"labels": labels, "fields": fields, "text": TEXT_FIELDS, "number": NUMBER_FIELDS, "choice": CHOICE_FIELDS}
    page = PAGE.replace("__STYLE__", style).replace("__LANG__", html.escape(t.lang))
    page = page.replace("__TITLE__", html.escape(labels["title"])).replace("__CONFIG__", json.dumps(config, ensure_ascii=False))
    return page


PAGE = r"""<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · HomeTV</title>__STYLE__
<style>
.tabs button.active{background:var(--accent);color:#fff;border-color:var(--accent)}
.ch{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
label{font-size:12px;color:var(--muted);display:block}
input,select{font:inherit;width:100%;box-sizing:border-box;padding:5px 7px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
.group{border-left:3px solid var(--accent);padding:6px 10px;margin:8px 0;background:var(--bg);border-radius:6px}
.cond{display:grid;grid-template-columns:200px 90px 1fr 28px;gap:6px;margin:4px 0;align-items:center}
.sep{font-size:12px;font-weight:700;color:var(--accent);margin:2px 0}
.x{padding:2px 8px}.small{font-size:12px}h3{margin:16px 0 4px;font-size:14px}
.block{border:1px dashed var(--line);border-radius:8px;padding:8px;margin:8px 0}
</style></head><body><main>
<p><a href="/" id=back></a></p>
<h1 id=title></h1><p class=muted id=help></p>
<div class="row tabs"><button id=tab-form class=active></button><button id=tab-yaml></button></div>
<div id=form-view><p class="muted small" id=form-note></p><div id=channels></div><button id=add-channel></button></div>
<div id=yaml-view hidden><textarea id=cfg spellcheck=false></textarea></div>
<div class=row><button id=preview></button><button id=save></button><span id=msg></span></div>
<div id=out></div>
<script>
const C = __CONFIG__, L = C.labels, F = C.fields;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
for (const [id, key] of [['back','back'],['title','title'],['help','help'],['tab-form','tab_form'],['tab-yaml','tab_yaml'],
  ['form-note','form_note'],['add-channel','add_channel'],['preview','preview'],['save','save']]) $(id).textContent = (id==='back'?'← ':'') + L[key];
let data = {channels: []}, mode = 'form';
const FIELDS = [...C.text, ...C.number, ...Object.keys(C.choice)];
const isField = k => FIELDS.includes(k);

// ---- rule <-> conditions -------------------------------------------------
function toConds(rule) {
  const conds = [];
  for (const [k, v] of Object.entries(rule || {})) {
    if (isField(k)) conds.push({field: k, value: Array.isArray(v) ? v.join(', ') : String(v), not: false});
    else if (k === 'not') {
      for (const r of (Array.isArray(v) ? v : [v])) {
        const keys = Object.keys(r || {});
        if (keys.length === 1 && isField(keys[0])) { const val = r[keys[0]]; conds.push({field: keys[0], value: Array.isArray(val) ? val.join(', ') : String(val), not: true}); }
        else conds.push({complex: {not: r}});
      }
    } else if (k === 'all' && Array.isArray(v) && v.every(simple)) {
      for (const r of v) conds.push(...toConds(r));
    } else conds.push({complex: {[k]: v}});
  }
  return conds;
}
function simple(r) {  // {field: v} or {not: {field: v}}
  const keys = Object.keys(r || {});
  if (keys.length !== 1) return false;
  if (isField(keys[0])) return true;
  return keys[0] === 'not' && !Array.isArray(r.not) && Object.keys(r.not || {}).length === 1 && isField(Object.keys(r.not)[0]);
}
function value(field, raw) {
  raw = String(raw).trim();
  if (C.number.includes(field)) return Number(raw);
  if (field === 'hdr' || field === 'interlaced') return raw === 'true';
  const parts = raw.split(',').map(s => s.trim()).filter(Boolean);
  return parts.length > 1 ? parts : (parts[0] ?? '');
}
function toRule(conds) {
  const rule = {}, nots = [];
  for (const c of conds) {
    if (c.complex) { const [k, v] = Object.entries(c.complex)[0]; if (k === 'not') nots.push(v); else rule[k] = v; continue; }
    if (c.value === '' || c.value == null) continue;
    if (c.not) nots.push({[c.field]: value(c.field, c.value)}); else rule[c.field] = value(c.field, c.value);
  }
  if (nots.length) rule.not = nots.length === 1 ? nots[0] : nots;
  return rule;
}

// ---- model -----------------------------------------------------------------
let model = [];
function fromData() {
  model = (data.channels || []).map(ch => ({
    raw: ch,
    groups: (ch.include || []).map(toConds),
    excludes: (ch.exclude || []).map(toConds),
    blocks: (ch.blocks || []).map(b => ({...b, groups: (b.include || []).map(toConds)})),
  }));
}
function toData() {
  data.channels = model.map(m => {
    const ch = {...m.raw};
    ch.include = m.groups.map(toRule);
    const ex = m.excludes.map(toRule).filter(r => Object.keys(r).length);
    if (ex.length) ch.exclude = ex; else delete ch.exclude;
    const blocks = m.blocks.map(b => { const o = {...b}; delete o.groups; const inc = b.groups.map(toRule).filter(r => Object.keys(r).length);
      if (inc.length) o.include = inc; else delete o.include; return o; });
    if (blocks.length) ch.blocks = blocks; else delete ch.blocks;
    for (const k of Object.keys(ch)) if (ch[k] === '' || ch[k] == null) delete ch[k];
    return ch;
  });
  return data;
}

// ---- rendering ---------------------------------------------------------------
function select(options, current, attrs) {
  return `<select ${attrs}>` + options.map(([v, label]) => `<option value="${esc(v)}" ${String(current ?? '') === String(v) ? 'selected' : ''}>${esc(label)}</option>`).join('') + '</select>';
}
function condRow(path, c, i) {
  if (c.complex) return `<div class=cond><span class="muted small" style="grid-column:1/4">${esc(L.complex)}: <code>${esc(JSON.stringify(c.complex))}</code></span><button class=x data-act=delcond data-path="${path}" data-i=${i}>×</button></div>`;
  const fieldSel = select(FIELDS.map(f => [f, F[f]]), c.field, `data-act=field data-path="${path}" data-i=${i}`);
  const notSel = select([['0', '='], ['1', L.is_not]], c.not ? '1' : '0', `data-act=not data-path="${path}" data-i=${i}`);
  const input = C.choice[c.field] ? select(C.choice[c.field].map(v => [v, v === 'true' ? L.yes : v === 'false' ? L.no : v]), c.value, `data-act=value data-path="${path}" data-i=${i}`)
    : `<input data-act=value data-path="${path}" data-i=${i} value="${esc(c.value)}" ${C.number.includes(c.field) ? 'type=number step=any' : ''}>`;
  return `<div class=cond>${fieldSel}${notSel}${input}<button class=x data-act=delcond data-path="${path}" data-i=${i}>×</button></div>`;
}
function groupsHtml(path, groups) {
  return groups.map((g, gi) => `${gi ? `<div class=sep>${esc(L.or)}</div>` : ''}<div class=group>` +
      g.map((c, i) => (i ? `<div class=sep>${esc(L.and)}</div>` : '') + condRow(`${path}.${gi}`, c, i)).join('') +
      `<button class=small data-act=addcond data-path="${path}.${gi}">+ ${esc(L.add_condition)}</button> <button class="small x" data-act=delgroup data-path="${path}" data-i=${gi}>${esc(L.remove)}</button></div>`).join('') +
    `<button class=small data-act=addgroup data-path="${path}">+ ${esc(L.add_group)}</button>`;
}
function opt(key, prefix) { return [['', L.default], ...key.map(k => [k, L[prefix + k]])]; }
function render() {
  $('channels').innerHTML = model.map((m, ci) => {
    const ch = m.raw;
    const inp = (k, type = 'text') => `<div><label>${esc(L[k === 'audio_language' ? 'audio' : k])}</label><input data-act=prop data-c=${ci} data-k=${k} type=${type} value="${esc(Array.isArray(ch[k]) ? ch[k].join(', ') : ch[k] ?? '')}"></div>`;
    const sel = (k, options) => `<div><label>${esc(L[k])}</label>${select(options, ch[k], `data-act=prop data-c=${ci} data-k=${k}`)}</div>`;
    return `<div class=ch><div class=grid>${inp('number', 'number')}${inp('name')}${inp('group')}
      ${sel('format', [['', L.default], ['auto', L.format_auto], ['16:9', '16:9'], ['4:3', '4:3']])}
      ${sel('order', opt(['interleave', 'sequential', 'shuffle'], 'order_'))}
      ${sel('resume', opt(['continuous', 'program_start', 'random'], 'resume_'))}
      ${sel('osd', [['', L.default], ['true', L.yes], ['false', L.no]])}
      ${inp('audio_language')}${inp('subtitles')}</div>
      <p class="muted small">${esc(L.languages_hint)}</p>
      <h3>${esc(L.include)}</h3><p class="muted small">${esc(L.include_help)}</p>${groupsHtml(`c${ci}.groups`, m.groups)}
      <h3>${esc(L.exclude)}</h3><p class="muted small">${esc(L.exclude_help)}</p>${groupsHtml(`c${ci}.excludes`, m.excludes)}
      <h3>${esc(L.blocks)}</h3><p class="muted small">${esc(L.blocks_help)}</p>
      ${m.blocks.map((b, bi) => `<div class=block><div class=grid>
          <div><label>${esc(L.block_name)}</label><input data-act=bprop data-c=${ci} data-b=${bi} data-k=name value="${esc(b.name ?? '')}"></div>
          <div><label>${esc(L.start)}</label><input data-act=bprop data-c=${ci} data-b=${bi} data-k=start type=time value="${esc(b.start ?? '')}"></div>
          <div><label>${esc(L.end)}</label><input data-act=bprop data-c=${ci} data-b=${bi} data-k=end type=time value="${esc(b.end ?? '')}"></div>
          <div><label>${esc(L.order)}</label>${select(opt(['interleave', 'sequential', 'shuffle'], 'order_'), b.order, `data-act=bprop data-c=${ci} data-b=${bi} data-k=order`)}</div></div>
          <p class="muted small">${esc(L.block_same_content)}</p>${groupsHtml(`c${ci}.blocks.${bi}.groups`, b.groups)}
          <p><button class="small x" data-act=delblock data-c=${ci} data-b=${bi}>${esc(L.remove)}</button></p></div>`).join('')}
      <button class=small data-act=addblock data-c=${ci}>+ ${esc(L.add_block)}</button>
      <p style="text-align:right"><button class=x data-act=delchannel data-c=${ci}>${esc(L.remove)}</button></p></div>`;
  }).join('');
}
function resolve(path) {  // "c0.groups.1" -> array of conditions / groups
  const parts = path.split('.');
  let obj = model[Number(parts[0].slice(1))];
  for (const p of parts.slice(1)) obj = obj[isNaN(p) ? p : Number(p)];
  return obj;
}
function timeVal(v) { return v ? v.slice(0, 5) : ''; }
document.addEventListener('input', ev => handle(ev, false));
document.addEventListener('change', ev => handle(ev, false));
document.addEventListener('click', ev => { if (ev.target.dataset.act) handle(ev, true); });
function handle(ev, click) {
  const d = ev.target.dataset, act = d.act;
  if (!act || (click && ev.target.tagName !== 'BUTTON')) return;
  const val = ev.target.value;
  if (act === 'prop') {
    const ch = model[d.c].raw;
    if (val === '') delete ch[d.k];
    else if (d.k === 'number') ch[d.k] = Number(val);
    else if (d.k === 'osd') ch[d.k] = val === 'true';
    else if (d.k === 'audio_language' || d.k === 'subtitles') { const v = val.split(',').map(s => s.trim()).filter(Boolean); ch[d.k] = v.length === 1 ? v[0] : v; }
    else ch[d.k] = val;
    return;
  }
  if (act === 'bprop') { const b = model[d.c].blocks[d.b]; if (val === '') delete b[d.k]; else b[d.k] = d.k === 'start' || d.k === 'end' ? timeVal(val) : val; return; }
  if (act === 'field') { const c = resolve(d.path)[d.i]; c.field = val; c.value = C.choice[val] ? C.choice[val][0] : ''; render(); return; }
  if (act === 'not') { resolve(d.path)[d.i].not = val === '1'; return; }
  if (act === 'value') { resolve(d.path)[d.i].value = val; return; }
  if (!click) return;
  if (act === 'addcond') resolve(d.path).push({field: 'category', value: '', not: false});
  if (act === 'delcond') resolve(d.path).splice(Number(d.i), 1);
  if (act === 'addgroup') resolve(d.path).push([{field: 'category', value: '', not: false}]);
  if (act === 'delgroup') resolve(d.path).splice(Number(d.i), 1);
  if (act === 'addblock') model[d.c].blocks.push({name: '', start: '06:00', end: '09:00', groups: []});
  if (act === 'delblock') model[d.c].blocks.splice(Number(d.b), 1);
  if (act === 'delchannel') model.splice(Number(d.c), 1);
  render();
}
$('add-channel').onclick = () => {
  const n = Math.max(0, ...model.map(m => Number(m.raw.number) || 0)) + 1;
  model.push({raw: {number: n, name: ''}, groups: [[{field: 'category', value: '', not: false}]], excludes: [], blocks: []});
  render();
};

// ---- sync between form and YAML ------------------------------------------------
async function post(url, body, type) {
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': type}, body});
  return r.json();
}
async function formToYaml() { $('cfg').value = (await post('/api/channels/dump', JSON.stringify(toData()), 'application/json')).text; }
async function yamlToForm() {
  const d = await post('/api/channels/parse', $('cfg').value, 'text/plain');
  if (!d.ok) { msg(`<span class=error>${esc(d.error)}</span>`); return false; }
  data = d.data; fromData(); render(); return true;
}
function msg(h) { $('msg').innerHTML = h; }
async function setMode(m) {
  if (m === mode) return;
  if (m === 'yaml') await formToYaml(); else if (!(await yamlToForm())) return;
  mode = m;
  $('form-view').hidden = m !== 'form'; $('yaml-view').hidden = m !== 'yaml';
  $('tab-form').classList.toggle('active', m === 'form'); $('tab-yaml').classList.toggle('active', m === 'yaml');
}
$('tab-form').onclick = () => setMode('form');
$('tab-yaml').onclick = () => setMode('yaml');

function show(d) {
  if (!d.ok) { msg(`<span class=error>${esc(d.error || d.detail)}</span>`); $('out').innerHTML = ''; return; }
  $('out').innerHTML = d.channels.map(c => `<div class=card><b>${c.number} · ${esc(c.name)}</b> <span class=muted>` +
    (c.videos ? `${c.videos} ${esc(L.videos)}, ${c.hours} ${esc(L.hours)} · ${esc(c.format)}` : esc(L.empty)) +
    `</span><div class=muted>${c.sample.map(esc).join(' · ')}</div>` +
    (c.blocks || []).map(b => `<div class=muted>▸ ${esc(b.time)} ${esc(b.name || '')}: ${b.videos} ${esc(L.videos)}</div>`).join('') + '</div>').join('');
}
async function send(method, url) {
  msg('…');
  if (mode === 'form') await formToYaml();
  const r = await fetch(url, {method, headers: {'Content-Type': 'text/plain'}, body: $('cfg').value});
  const d = await r.json();
  if (r.status === 422) { show({ok: false, error: d.detail}); return; }
  show(d); msg(method === 'PUT' ? `<span class=ok>${esc(L.saved)}</span>` : '');
}
$('preview').onclick = () => send('POST', '/api/channels/preview');
$('save').onclick = () => send('PUT', '/api/channels/config');
fetch('/api/channels/config').then(r => r.json()).then(async d => { $('cfg').value = d.text; await yamlToForm(); });
</script>
</main></body></html>"""
