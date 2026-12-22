"""The channel editor page: a form for common settings plus raw YAML.

Kept as plain HTML/JS without a build step. Labels come from the
locale files, so the page follows HOMETV_LANGUAGE.
"""

from __future__ import annotations

import html
import json

from .effects import POSITIONS, TEST_CARDS
from .i18n import Translator
from .templates import catalog
from .transcode import BUILTIN_PROFILES, MODES, PRESETS

TEXT_FIELDS = ["category", "tag", "folder", "filename", "genre", "certification", "series", "title", "path", "color_standard",
               "video_codec", "container", "audio_language", "subtitle_language"]
# Taken as typed (no splitting at commas): regular expressions and dates.
RAW_FIELDS = ["path_regex", "filename_regex", "file_date_from", "file_date_to"]
NUMBER_FIELDS = ["year_from", "year_to", "season_from", "season_to", "episode_from", "episode_to",
                 "age_max", "age_min", "rating_min", "rating_max", "min_minutes", "max_minutes",
                 "min_height", "max_height", "min_bitrate_kbps", "max_bitrate_kbps", "min_size_mb", "max_size_mb",
                 "newer_than_days", "older_than_days"]
AGES = ["0", "6", "12", "16", "18"]
CHOICE_FIELDS = {"age_max": AGES, "age_min": AGES, "has_certification": ["true", "false"], "kind": ["episode", "movie"], "aspect": ["4:3", "16:9"], "hdr": ["true", "false"],
                 "interlaced": ["true", "false"], "has_nfo": ["true", "false"]}
BOOL_FIELDS = ["hdr", "interlaced", "has_nfo", "has_certification"]

LABEL_KEYS = [
    "title", "help", "preview", "save", "saved", "back", "videos", "hours", "empty", "tab_form", "tab_yaml",
    "add_channel", "remove", "number", "name", "group", "format", "order", "resume", "osd", "audio", "subtitles",
    "include", "include_help", "exclude", "exclude_help", "add_group", "add_condition", "or", "and", "is_not",
    "blocks", "blocks_help", "add_block", "block_name", "start", "end", "complex", "form_note", "default",
    "order_interleave", "order_sequential", "order_shuffle", "resume_continuous", "resume_program_start",
    "resume_random", "format_auto", "yes", "no", "block_same_content", "languages_hint",
    "transcode", "transcode_help", "tc_default", "tc_profile", "tc_copy_above", "tc_profiles", "tc_profiles_help",
    "add_profile", "profile_name", "height", "preset", "crf", "max_bitrate", "tc_rules", "tc_rules_help", "add_rule",
    "tc_when", "tc_mode", "mode_auto", "mode_transcode", "mode_copy", "copy_warning", "auto_note",
    "channel_transcode", "channel_transcode_help", "transcoded", "passed_through", "tc_no_profile", "tc_global",
    "breaks", "breaks_help", "channel_breaks", "br_mode", "br_default", "br_off", "br_own", "br_ident", "br_ident_help",
    "br_commercials", "br_commercials_help", "br_count", "br_fill", "br_fill_off", "br_fillers", "br_fillers_help",
    "from_template", "br_template", "br_template_pick",
    "requests", "rotation", "rotation_help", "sec_basics", "sec_content", "sec_rotation", "side_global", "side_channels",
    "effects", "effects_help", "channel_effects", "fx_mode", "fx_noise", "fx_logo", "fx_logo_text", "fx_logo_image",
    "fx_position", "fx_logo_opacity", "fx_off_air", "fx_test_card", "fx_hint", "fx_copy_note", "pos_top-right", "pos_top-left",
    "pos_bottom-right", "pos_bottom-left",
    "type", "type_normal", "type_teletext", "page_seconds", "teletext_show", "teletext_help",
    "no_name", "no_channels", "sum_groups", "sum_excludes", "sum_global", "remove_channel", "no_repeat_hours", "max_in_a_row", "no_repeat_across_hours", "duplicates", "val_episode", "val_movie", "dup_skip", "dup_keep", "values_none", "age_0", "age_6", "age_12", "age_16", "age_18", "across_help", "weights", "weights_help", "add_weight", "weight",
]


def render_editor(t: Translator, style: str) -> str:
    labels = {k: t(f"ui.editor.{k}") for k in LABEL_KEYS}
    fields = {f: t(f"ui.field.{f}") for f in TEXT_FIELDS + RAW_FIELDS + NUMBER_FIELDS + list(CHOICE_FIELDS)}
    config = {"labels": labels, "fields": fields, "text": TEXT_FIELDS, "raw": RAW_FIELDS, "bool": BOOL_FIELDS, "number": NUMBER_FIELDS, "choice": CHOICE_FIELDS,
              "modes": list(MODES), "presets": list(PRESETS), "builtin_profiles": BUILTIN_PROFILES,
              "templates": catalog(t),
              "positions": list(POSITIONS), "test_cards": list(TEST_CARDS)}
    page = PAGE.replace("__STYLE__", style).replace("__LANG__", html.escape(t.lang))
    page = page.replace("__TITLE__", html.escape(labels["title"])).replace("__CONFIG__", json.dumps(config, ensure_ascii=False).replace("</", "<\\/"))
    return page


PAGE = r"""<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · HomeTV</title>__STYLE__
<style>
.tabs button.active{background:var(--accent);color:#fff;border-color:var(--accent)}
main{max-width:1200px}
.ch{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.grid.wide{grid-template-columns:repeat(auto-fill,minmax(260px,1fr))}
label{font-size:12px;color:var(--muted);display:block}
input,select{font:inherit;width:100%;box-sizing:border-box;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);min-width:0}
.group{border-left:3px solid var(--accent);padding:6px 10px;margin:8px 0;background:var(--bg);border-radius:6px}
.cond{display:grid;grid-template-columns:200px 90px 1fr 32px;gap:6px;margin:4px 0;align-items:center}
.sep{font-size:12px;font-weight:700;color:var(--accent);margin:2px 0}
.vals{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:4px;max-height:132px;overflow:auto;margin:0 0 4px}
.val{font-size:12px;padding:2px 9px;border-radius:999px;border:1px solid var(--line);background:var(--card);color:var(--fg)}
.val.on{background:var(--accent);border-color:var(--accent);color:#fff}.val small{opacity:.65}
#tip{position:fixed;z-index:20;max-width:min(320px,calc(100vw - 24px));box-sizing:border-box;padding:8px 11px;border-radius:8px;background:var(--fg);color:var(--bg);font-size:13px;line-height:1.4;pointer-events:none;box-shadow:0 4px 16px rgba(0,0,0,.25)}
.x{padding:2px 8px}.small{font-size:12px}h3{margin:16px 0 4px;font-size:14px}
.block{border:1px dashed var(--line);border-radius:8px;padding:8px;margin:8px 0}
.warn{border-left:3px solid #d97706;background:color-mix(in srgb,#d97706 12%,transparent);padding:6px 10px;border-radius:6px;font-size:12px;white-space:pre-line}
.prof{display:grid;grid-template-columns:1.2fr 1fr 1.2fr .8fr 1.2fr 32px;gap:6px;margin:4px 0;align-items:end}
.layout{display:grid;grid-template-columns:250px minmax(0,1fr);gap:20px;align-items:start}
aside{position:sticky;top:12px;max-height:calc(100vh - 90px);overflow:auto}
#side{display:flex;flex-direction:column;gap:2px}
.nav{display:flex;align-items:center;gap:10px;width:100%;text-align:left;padding:6px 8px;border-radius:10px;border:1px solid transparent;background:none}
.nav:hover{background:var(--card)}.nav.active{background:var(--card);border-color:var(--accent)}
.nav .t{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;line-height:1.25}
.nav small{display:block;color:var(--muted);font-size:11px;overflow:hidden;text-overflow:ellipsis}
.badge{flex:none;width:38px;height:28px;border-radius:7px;color:#fff;font-weight:700;display:grid;place-items:center;font-size:13px;background:var(--line)}
.badge.g{color:var(--fg);font-size:15px}
.side-h{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:12px 8px 4px}
.side-actions{display:flex;flex-direction:column;gap:6px;margin:10px 0}
details.sec{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:0 0 10px}
details.sec>summary{cursor:pointer;padding:11px 14px;font-weight:600;list-style:none;display:flex;gap:8px;align-items:baseline}
details.sec>summary::-webkit-details-marker{display:none}
details.sec>summary::before{content:'▸';color:var(--muted);display:inline-block;transition:transform .15s}
details.sec[open]>summary::before{transform:rotate(90deg)}
summary .sum{margin-left:auto;font-weight:400;color:var(--muted);font-size:12px;text-align:right}
details.sec>.body{padding:0 14px 14px}details.sec>.body>h3:first-child{margin-top:0}
.chead{display:flex;align-items:center;gap:12px;margin:0 0 12px}.chead .badge{width:60px;height:44px;font-size:20px;border-radius:10px}
.chead h2{margin:0;font-size:20px;overflow-wrap:anywhere}.chead .muted{margin:0}
.danger{color:#dc2626}
.actions{position:sticky;bottom:0;z-index:5;background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(6px);border-top:1px solid var(--line);padding:10px 0;margin:12px 0 0}
#out .card{cursor:pointer;border-left-width:6px}
@media (max-width:760px){
  main{padding:16px 12px}h1{font-size:22px}
  .layout{grid-template-columns:minmax(0,1fr);gap:8px}
  aside{position:static;max-height:none;overflow:visible}
  #side{flex-direction:row;overflow-x:auto;gap:6px;padding-bottom:4px;scroll-snap-type:x proximity}
  .side-h{display:none}
  .nav{flex:none;width:auto;max-width:190px;border-color:var(--line);background:var(--card);scroll-snap-align:start}
  .side-actions{flex-direction:row}.side-actions>*{flex:1}
  .cond{grid-template-columns:minmax(0,1fr) 96px}.cond>:nth-child(3){grid-column:1}
  .prof{grid-template-columns:1fr 1fr}
  .grid{grid-template-columns:repeat(auto-fill,minmax(130px,1fr))}.grid.wide{grid-template-columns:1fr}
  details.sec>.body{padding:0 10px 12px}details.sec>summary{padding:11px 10px}
  .group{padding:6px}
}
</style></head><body><main>
<p><a href="/" id=back></a></p>
<h1 id=title></h1><p class=muted id=help></p>
<div class="row tabs"><button id=tab-form class=active></button><button id=tab-yaml></button></div>
<div id=form-view><p class="muted small" id=form-note></p>
<div class=layout><aside><nav id=side></nav><div class=side-actions><button id=add-channel></button><select id=from-template></select></div></aside>
<section id=panel></section></div></div>
<div id=yaml-view hidden><textarea id=cfg spellcheck=false></textarea></div>
<div id=out></div>
<div id=tip role=tooltip hidden></div>
<div class="row actions"><button id=preview></button><button id=save></button><span id=msg></span></div>
<script>
const C = __CONFIG__, L = C.labels, F = C.fields;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
for (const [id, key] of [['back','back'],['title','title'],['help','help'],['tab-form','tab_form'],['tab-yaml','tab_yaml'],
  ['form-note','form_note'],['add-channel','add_channel'],['preview','preview'],['save','save']]) $(id).textContent = (id==='back'?'← ':'') + L[key];
let data = {channels: []}, mode = 'form';
const FIELDS = [...new Set([...C.text, ...C.raw, ...C.number, ...Object.keys(C.choice)])];
const FIRST = {age_max: '12', age_min: '16'};  // preselected instead of the first choice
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
  if (C.bool.includes(field)) return raw === 'true';
  if (C.raw.includes(field)) return raw;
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
let model = [], tcModel = null, brModel = null, fxModel = null;
function fxFrom(raw) {
  const mode = raw === undefined || raw === null ? 'default' : (raw === false || raw === 'off' || raw === 'none' ? 'off' : 'own');
  raw = (raw && typeof raw === 'object') ? raw : {};
  const lg = raw.logo, d = (lg && typeof lg === 'object') ? lg : {};
  const ow = raw.off_air, wins = (Array.isArray(ow) ? ow : ow ? [ow] : []).map(w => typeof w === 'object' ? `${w.start}-${w.end}` : String(w));
  return {mode, raw: {...raw}, noise: raw.tune_in_noise ?? '',
    logo: lg === undefined || lg === null ? '' : (lg === false || lg === 'off' ? 'false' : 'true'),
    logo_text: typeof lg === 'string' ? lg : (d.text ?? ''), logo_image: d.image ?? '', logo_position: d.position ?? '',
    logo_opacity: d.opacity ?? '', off_air: wins.join(', '), test_card: raw.test_card ?? ''};
}
function fxTo(f) {
  if (f.mode === 'off') return 'off';
  if (f.mode === 'default') return null;
  const o = {...f.raw};
  for (const k of ['tune_in_noise', 'logo', 'off_air', 'test_card']) delete o[k];
  if (f.noise !== '' && f.noise != null) o.tune_in_noise = Number(f.noise);
  const d = {};
  if (f.logo_text) d.text = f.logo_text;
  if (f.logo_image) d.image = f.logo_image;
  if (f.logo_position) d.position = f.logo_position;
  if (f.logo_opacity !== '' && f.logo_opacity != null) d.opacity = Number(f.logo_opacity);
  if (f.logo === 'false') o.logo = false;
  else if (f.logo === 'true' || Object.keys(d).length) o.logo = Object.keys(d).length ? d : true;
  const wins = String(f.off_air || '').split(',').map(x => x.trim()).filter(Boolean);
  if (wins.length) o.off_air = wins;
  if (f.test_card) o.test_card = f.test_card;
  return o;
}
function brFrom(raw) {
  const mode = raw === undefined || raw === null ? 'default' : (raw === false || raw === 'off' ? 'off' : 'own');
  raw = (raw && typeof raw === 'object') ? raw : {};
  return {mode, raw: {...raw}, ident: (raw.ident || []).map(toConds), commercials: (raw.commercials || []).map(toConds),
          fillers: (raw.fillers || []).map(toConds)};
}
function brTo(b) {
  if (b.mode === 'off') return 'off';
  if (b.mode === 'default') return null;
  const o = {...b.raw};
  for (const k of ['ident', 'commercials', 'fillers']) {
    const rules = b[k].map(toRule).filter(r => Object.keys(r).length);
    if (rules.length) o[k] = rules; else delete o[k];
  }
  for (const k of Object.keys(o)) if (o[k] === '' || o[k] == null) delete o[k];
  return o;
}
function tcFrom(raw, global) {
  raw = (raw && typeof raw === 'object') ? raw : (raw ? {default: raw} : {});
  const t = {raw, rules: (raw.rules || []).map(r => ({conds: toConds(r.when || {}), mode: r.mode || 'transcode', profile: r.profile || ''}))};
  if (global) t.profiles = Object.entries(raw.profiles || {}).map(([name, p]) => ({name, ...p}));
  return t;
}
function tcTo(t, global) {
  const o = {...t.raw};
  delete o.rules; delete o.profiles;
  const rules = t.rules.map(r => { const x = {when: toRule(r.conds), mode: r.mode}; if (r.profile) x.profile = r.profile; return x; });
  if (rules.length) o.rules = rules;
  if (global) {
    const profiles = {};
    for (const p of t.profiles) {
      if (!p.name) continue;
      const v = {};
      for (const k of ['height', 'preset', 'crf', 'max_bitrate_kbps']) if (p[k] !== '' && p[k] != null) v[k] = k === 'preset' ? p[k] : Number(p[k]);
      profiles[p.name] = v;
    }
    if (Object.keys(profiles).length) o.profiles = profiles;
  }
  for (const k of Object.keys(o)) if (o[k] === '' || o[k] == null) delete o[k];
  return Object.keys(o).length ? o : null;
}
function profileNames() {
  return [...new Set([...Object.keys(C.builtin_profiles), ...tcModel.profiles.map(p => p.name).filter(Boolean)])];
}
function fromData() {
  tcModel = tcFrom(data.transcode, true);
  brModel = brFrom(data.breaks); if (brModel.mode === 'default') brModel.mode = 'own';
  fxModel = fxFrom(data.effects); if (fxModel.mode === 'default') fxModel.mode = 'own';
  fromDataChannels();
}
function fromDataChannels() {
  model = (data.channels || []).map(ch => ({
    raw: ch,
    tc: tcFrom(ch.transcode, false),
    br: brFrom(ch.breaks),
    fx: fxFrom(ch.effects),
    weights: (ch.weights || []).map(w => ({conds: toConds(w.when || {}), weight: w.weight ?? 2})),
    groups: (ch.include || []).map(toConds),
    excludes: (ch.exclude || []).map(toConds),
    blocks: (ch.blocks || []).map(b => ({...b, groups: (b.include || []).map(toConds)})),
  }));
}
function toData() {
  const br = brTo(brModel);
  if (br && Object.keys(br).length) data.breaks = br; else delete data.breaks;
  const fx = fxTo(fxModel);
  if (fx && (typeof fx !== 'object' || Object.keys(fx).length)) data.effects = fx; else delete data.effects;
  const tc = tcTo(tcModel, true);
  if (tc) data.transcode = tc; else delete data.transcode;
  data.channels = model.map(m => {
    const ch = {...m.raw};
    const cbr = brTo(m.br);
    if (cbr !== null) ch.breaks = cbr; else delete ch.breaks;
    const cfx = fxTo(m.fx);
    if (cfx !== null) ch.effects = cfx; else delete ch.effects;
    const ctc = tcTo(m.tc, false);
    const weights = m.weights.map(w => ({when: toRule(w.conds), weight: Number(w.weight) || 1}));
    if (weights.length) ch.weights = weights; else delete ch.weights;
    if (ctc) ch.transcode = ctc; else delete ch.transcode;
    const inc = m.groups.map(toRule).filter(r => Object.keys(r).length);
    if (inc.length || (!ch.template && ch.type !== 'teletext')) ch.include = inc; else delete ch.include;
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
  if (c.complex) return `<div class=cond><span class="muted small" style="grid-column:1/-2">${esc(L.complex)}: <code>${esc(JSON.stringify(c.complex))}</code></span><button class=x data-act=delcond data-path="${path}" data-i=${i}>×</button></div>`;
  const fieldSel = select(FIELDS.map(f => [f, F[f]]), c.field, `data-act=field data-path="${path}" data-i=${i}`);
  const notSel = select([['0', '='], ['1', L.is_not]], c.not ? '1' : '0', `data-act=not data-path="${path}" data-i=${i}`);
  const choices = C.choice[c.field] && [...new Set([...C.choice[c.field], ...(c.value === '' ? [] : [String(c.value)])])];
  const label = v => c.field.startsWith('age_') ? L['age_' + v] ?? v : v === 'true' ? L.yes : v === 'false' ? L.no : L['val_' + v] ?? v;
  const input = choices ? select(choices.map(v => [v, label(v)]), c.value, `data-act=value data-path="${path}" data-i=${i}`)
    : `<input data-act=value data-path="${path}" data-i=${i} value="${esc(c.value)}" ${C.number.includes(c.field) ? 'type=number step=any' : ''}>`;
  return `<div class=cond>${fieldSel}${notSel}${input}<button class=x data-act=delcond data-path="${path}" data-i=${i}>×</button>${valuesHtml(path, c, i)}</div>`;
}
// Values found in the library, to click instead of typing them.
let libValues = {};
const parts = s => String(s ?? '').split(',').map(x => x.trim()).filter(Boolean);
const fold = s => s.toLowerCase();
function valuesHtml(path, c, i) {
  const offered = libValues[c.field];
  if (!offered) return '';
  if (!offered.length) return `<div class="vals muted small">${esc(L.values_none)}</div>`;
  const on = new Set(parts(c.value).map(fold));
  return `<div class=vals>` + offered.map(o => `<button class="val${on.has(fold(o.value)) ? ' on' : ''}" data-act=pick data-path="${path}" data-i=${i} data-v="${esc(o.value)}"${o.hint ? ` data-tip="${esc(o.hint)}" aria-label="${esc(`${o.value} (${o.count}): ${o.hint}`)}"` : ''}>${esc(o.value)} <small>${o.count}</small></button>`).join('') + '</div>';
}
// Tooltips: on hover, on keyboard focus and, on touch screens, after a tap.
function tip(ev) {
  const el = ev.target.closest && ev.target.closest('[data-tip]'), box = $('tip');
  box.hidden = !el;
  if (!el) return;
  box.textContent = el.dataset.tip;
  const r = el.getBoundingClientRect(), b = box.getBoundingClientRect();
  box.style.left = Math.max(12, Math.min(r.left, innerWidth - b.width - 12)) + 'px';
  box.style.top = (r.top - b.height - 6 > 0 ? r.top - b.height - 6 : r.bottom + 6) + 'px';
}
for (const type of ['mouseover', 'focusin']) document.addEventListener(type, tip);
document.addEventListener('scroll', () => { $('tip').hidden = true; }, true);
document.addEventListener('keydown', ev => { if (ev.key === 'Escape') $('tip').hidden = true; });
function pick(c, v) {
  const now = parts(c.value), rest = now.filter(x => fold(x) !== fold(v));
  c.value = (rest.length < now.length ? rest : [...now, v]).join(', ');
}
function groupsHtml(path, groups) {
  return groups.map((g, gi) => `${gi ? `<div class=sep>${esc(L.or)}</div>` : ''}<div class=group>` +
      g.map((c, i) => (i ? `<div class=sep>${esc(L.and)}</div>` : '') + condRow(`${path}.${gi}`, c, i)).join('') +
      `<button class=small data-act=addcond data-path="${path}.${gi}">+ ${esc(L.add_condition)}</button> <button class="small x" data-act=delgroup data-path="${path}" data-i=${gi}>${esc(L.remove)}</button></div>`).join('') +
    `<button class=small data-act=addgroup data-path="${path}">+ ${esc(L.add_group)}</button>`;
}
function opt(key, prefix) { return [['', L.default], ...key.map(k => [k, L[prefix + k]])]; }
function modeOpts(withDefault) { return [...(withDefault ? [['', L.tc_global]] : []), ...C.modes.map(k => [k, L['mode_' + k]])]; }
function profOpts(withDefault) { return [['', withDefault ? L.tc_global : L.tc_no_profile], ...profileNames().map(n => [n, n])]; }
function warnFor(mode) {
  if (mode === 'copy') return `<p class=warn>${esc(L.copy_warning)}</p>`;
  if (mode === 'auto') return `<p class="muted small">${esc(L.auto_note)}</p>`;
  return '';
}
function rulesHtml(path, t) {
  return t.rules.map((r, ri) => `<div class=block><div class=small><b>${esc(L.tc_when)}</b></div>` +
      r.conds.map((c, i) => (i ? `<div class=sep>${esc(L.and)}</div>` : '') + condRow(`${path}.rules.${ri}.conds`, c, i)).join('') +
      `<button class=small data-act=addcond data-path="${path}.rules.${ri}.conds">+ ${esc(L.add_condition)}</button>
      <div class="grid wide" style="margin-top:6px"><div><label>${esc(L.tc_mode)}</label>${select(modeOpts(false), r.mode, `data-act=tcrule data-path="${path}" data-i=${ri} data-k=mode`)}</div>
      ${r.mode === 'copy' ? '' : `<div><label>${esc(L.tc_profile)}</label>${select(profOpts(true), r.profile, `data-act=tcrule data-path="${path}" data-i=${ri} data-k=profile`)}</div>`}</div>
      ${warnFor(r.mode)}<p><button class="small x" data-act=delrule data-path="${path}" data-i=${ri}>${esc(L.remove)}</button></p></div>`).join('') +
    `<button class=small data-act=addrule data-path="${path}">+ ${esc(L.add_rule)}</button>`;
}
function transcodeHtml() {
  const t = tcModel, raw = t.raw;
  const profRows = t.profiles.map((p, pi) => {
    const f = (k, type) => `<div><label>${esc(L[k === 'max_bitrate_kbps' ? 'max_bitrate' : k === 'name' ? 'profile_name' : k])}</label><input data-act=tcprof data-i=${pi} data-k=${k} ${type ? `type=${type}` : ''} value="${esc(p[k] ?? '')}"></div>`;
    return `<div class=prof>${f('name')}${f('height', 'number')}<div><label>${esc(L.preset)}</label>${select([['', L.default], ...C.presets.map(x => [x, x])], p.preset, `data-act=tcprof data-i=${pi} data-k=preset`)}</div>${f('crf', 'number')}${f('max_bitrate_kbps', 'number')}<button class=x data-act=delprof data-i=${pi}>×</button></div>`;
  }).join('');
  const builtin = Object.entries(C.builtin_profiles).map(([n, v]) => `${n}: ${v.height}p`).join(', ');
  return `<h2 style="margin-top:0">${esc(L.transcode)}</h2><p class="muted small">${esc(L.transcode_help)}</p>
    <div class="grid wide"><div><label>${esc(L.tc_default)}</label>${select([['', L.default], ...modeOpts(false)], raw.default, `data-act=tcprop data-path=g data-k=default`)}</div>
    <div><label>${esc(L.tc_profile)}</label>${select(profOpts(false), raw.profile, `data-act=tcprop data-path=g data-k=profile`)}</div>
    <div><label>${esc(L.tc_copy_above)}</label><input data-act=tcprop data-path=g data-k=copy_above_height type=number placeholder=1080 value="${esc(raw.copy_above_height ?? '')}"></div></div>
    ${warnFor(raw.default || 'auto')}
    <h3>${esc(L.tc_profiles)}</h3><p class="muted small">${esc(L.tc_profiles_help)} ${esc(builtin)}</p>${profRows}
    <button class=small data-act=addprof>+ ${esc(L.add_profile)}</button>
    <h3>${esc(L.tc_rules)}</h3><p class="muted small">${esc(L.tc_rules_help)}</p>${rulesHtml('g', t)}`;
}
function breaksHtml(path, b) {
  const raw = b.raw;
  const pick = `<div><label>${esc(L.br_template)}</label>${select([['', L.br_template_pick], ...Object.entries(C.templates.break_labels)], '', `data-act=brtpl data-path="${path}"`)}</div>`;
  return `<div class=grid>${pick}<div><label>${esc(L.br_count)}</label><input type=number min=0 max=20 data-act=brprop data-path="${path}" data-k=commercials_count value="${esc(raw.commercials_count ?? '')}"></div>
    <div><label>${esc(L.br_fill)}</label>${select([['', L.br_fill_off], ['15', '15'], ['30', '30'], ['60', '60']], raw.fill_to_minutes, `data-act=brprop data-path="${path}" data-k=fill_to_minutes`)}</div></div>
    <h3>${esc(L.br_ident)}</h3><p class="muted small">${esc(L.br_ident_help)}</p>${groupsHtml(`${path}.ident`, b.ident)}
    <h3>${esc(L.br_commercials)}</h3><p class="muted small">${esc(L.br_commercials_help)}</p>${groupsHtml(`${path}.commercials`, b.commercials)}
    <h3>${esc(L.br_fillers)}</h3><p class="muted small">${esc(L.br_fillers_help)}</p>${groupsHtml(`${path}.fillers`, b.fillers)}`;
}
function effectsHtml(path, f) {
  const inp = (k, attrs = '') => `<div><label>${esc(L['fx_' + k])}</label><input data-act=fxprop data-path="${path}" data-k=${k} ${attrs} value="${esc(f[k])}"></div>`;
  return `<div class=grid>${inp('noise', 'type=number min=0 max=10 step=0.5 placeholder=0')}
    <div><label>${esc(L.fx_logo)}</label>${select([['', L.default], ['true', L.yes], ['false', L.no]], f.logo, `data-act=fxprop data-path="${path}" data-k=logo`)}</div>
    ${inp('logo_text')}
    <div><label>${esc(L.fx_position)}</label>${select([['', L.default], ...C.positions.map(p => [p, L['pos_' + p]])], f.logo_position, `data-act=fxprop data-path="${path}" data-k=logo_position`)}</div>
    ${inp('logo_opacity', 'type=number min=0.1 max=1 step=0.1 placeholder=0.7')}${inp('logo_image', 'placeholder="/data/logos/logo.png"')}</div>
    <div class="grid wide" style="margin-top:8px">${inp('off_air', 'placeholder="01:00-06:00"')}
    <div><label>${esc(L.fx_test_card)}</label><input list=testcards data-act=fxprop data-path="${path}" data-k=test_card value="${esc(f.test_card)}" placeholder=smpte></div></div>
    <datalist id=testcards>${C.test_cards.map(c => `<option value="${c}">`).join('')}</datalist>
    <p class="muted small">${esc(L.fx_hint)}</p><p class="muted small">${esc(L.fx_copy_note)}</p>`;
}
const hue = n => ((Number(n) || 0) * 47) % 360;
const colour = n => `hsl(${hue(n)},55%,35%)`;
let sel = 'tc', stats = {};
const openSecs = new Set(['basics', 'content']);
function chName(ch) { return ch.name || (stats[ch.number] || {}).name || C.templates.channel_labels[ch.template] || L.no_name; }
function chSub(m) {
  const st = stats[m.raw.number];
  if (st && st.type === 'teletext') return L.type_teletext;
  if (st) return st.videos ? `${st.videos} ${L.videos} · ${st.hours} ${L.hours}` : L.empty;
  return m.raw.group || '';
}
function renderSide() {
  const item = (key, badge, title, sub, style) => `<button class="nav${String(sel) === String(key) ? ' active' : ''}" data-sel="${key}">` +
    `<span class="badge${style ? '' : ' g'}" ${style ? `style="background:${style}"` : ''}>${esc(badge)}</span><span class=t>${esc(title)}${sub ? `<small>${esc(sub)}</small>` : ''}</span></button>`;
  $('side').innerHTML = `<div class=side-h>${esc(L.side_global)}</div>` +
    item('tc', '⚙', L.channel_transcode, L['mode_' + (tcModel.raw.default || 'auto')]) +
    item('br', '‖', L.channel_breaks, '') +
    item('fx', '✦', L.channel_effects, '') +
    `<div class=side-h>${esc(L.side_channels)}</div>` +
    model.map((m, ci) => item(ci, m.raw.number ?? '?', chName(m.raw), chSub(m), colour(m.raw.number))).join('');
}
function section(key, title, sum, body) {
  return `<details class=sec data-sec=${key} ${openSecs.has(key) ? 'open' : ''}><summary>${esc(title)}<span class=sum>${esc(sum || '')}</span></summary><div class=body>${body}</div></details>`;
}
function chead(ci) {
  const ch = model[ci].raw;
  return `<span class=badge style="background:${colour(ch.number)}">${esc(ch.number ?? '?')}</span><div><h2>${esc(chName(ch))}</h2><p class=muted>${esc(chSub(model[ci]))}</p></div>`;
}
function channelHtml(ci) {
  const m = model[ci], ch = m.raw;
  const inp = (k, type = 'text') => `<div><label>${esc(L[k === 'audio_language' ? 'audio' : k])}</label><input data-act=prop data-c=${ci} data-k=${k} type=${type} value="${esc(Array.isArray(ch[k]) ? ch[k].join(', ') : ch[k] ?? '')}"></div>`;
  const sel_ = (k, options) => `<div><label>${esc(L[k])}</label>${select(options, ch[k], `data-act=prop data-c=${ci} data-k=${k}`)}</div>`;
  const count = (label, n) => `${label}: ${n}`;
  const brSum = {default: L.br_default, off: L.br_off, own: L.br_own}[m.br.mode];
  const fxSum = {default: L.br_default, off: L.br_off, own: L.br_own}[m.fx.mode];
  const rotSum = [ch.no_repeat_hours ? `${ch.no_repeat_hours} h` : '', ch.max_in_a_row ? `max ${ch.max_in_a_row}` : '', ch.no_repeat_across_hours !== undefined ? `⇄ ${ch.no_repeat_across_hours} h` : '', ch.duplicates === 'keep' ? L.dup_keep : '', m.weights.length ? count(L.weights, m.weights.length) : ''].filter(Boolean).join(' · ');
  const tcSum = m.tc.raw.default ? L['mode_' + m.tc.raw.default] : L.sum_global;
  const typeSel = sel_('type', [['', L.type_normal], ['teletext', L.type_teletext]]);
  if (ch.type === 'teletext') {
    const show = `<div><label>${esc(L.teletext_show)}</label><input data-act=prop data-c=${ci} data-k=show value="${esc([].concat(ch.show ?? []).join(', '))}"></div>`;
    return `<div class=chead id=chead>${chead(ci)}</div>` +
      section('basics', L.sec_basics, L.type_teletext, `<div class=grid>${inp('number', 'number')}${inp('name')}${inp('group')}${typeSel}
        ${sel_('format', [['', L.default], ['16:9', '16:9'], ['4:3', '4:3']])}${inp('page_seconds', 'number')}</div>
        <div class="grid wide" style="margin-top:8px">${show}</div><p class="muted small">${esc(L.teletext_help)}</p>`) +
      `<p style="text-align:right"><button class="x danger" data-act=delchannel data-c=${ci}>${esc(L.remove_channel)}</button></p>`;
  }
  return `<div class=chead id=chead>${chead(ci)}</div>` +
    section('basics', L.sec_basics, [ch.group, ch.format].filter(Boolean).join(' · '), `<div class=grid>${inp('number', 'number')}${inp('name')}${inp('group')}${typeSel}
      ${sel_('format', [['', L.default], ['auto', L.format_auto], ['16:9', '16:9'], ['4:3', '4:3']])}
      ${sel_('order', opt(['interleave', 'sequential', 'shuffle'], 'order_'))}
      ${sel_('resume', opt(['continuous', 'program_start', 'random'], 'resume_'))}
      ${sel_('osd', [['', L.default], ['true', L.yes], ['false', L.no]])}
      ${sel_('requests', [['', L.no], ['true', L.yes]])}
      ${inp('audio_language')}${inp('subtitles')}</div>
      <p class="muted small">${esc(L.languages_hint)}</p>`) +
    section('content', L.sec_content, `${count(L.sum_groups, m.groups.length)} · ${count(L.sum_excludes, m.excludes.length)}`,
      `<h3>${esc(L.include)}</h3><p class="muted small">${esc(L.include_help)}</p>${groupsHtml(`c${ci}.groups`, m.groups)}
      <h3>${esc(L.exclude)}</h3><p class="muted small">${esc(L.exclude_help)}</p>${groupsHtml(`c${ci}.excludes`, m.excludes)}`) +
    section('blocks', L.blocks, m.blocks.map(b => `${b.start || ''}–${b.end || ''}`).join(', '), `<p class="muted small">${esc(L.blocks_help)}</p>
      ${m.blocks.map((b, bi) => `<div class=block><div class=grid>
          <div><label>${esc(L.block_name)}</label><input data-act=bprop data-c=${ci} data-b=${bi} data-k=name value="${esc(b.name ?? '')}"></div>
          <div><label>${esc(L.start)}</label><input data-act=bprop data-c=${ci} data-b=${bi} data-k=start type=time value="${esc(b.start ?? '')}"></div>
          <div><label>${esc(L.end)}</label><input data-act=bprop data-c=${ci} data-b=${bi} data-k=end type=time value="${esc(b.end ?? '')}"></div>
          <div><label>${esc(L.order)}</label>${select(opt(['interleave', 'sequential', 'shuffle'], 'order_'), b.order, `data-act=bprop data-c=${ci} data-b=${bi} data-k=order`)}</div></div>
          <p class="muted small">${esc(L.block_same_content)}</p>${groupsHtml(`c${ci}.blocks.${bi}.groups`, b.groups)}
          <p><button class="small x" data-act=delblock data-c=${ci} data-b=${bi}>${esc(L.remove)}</button></p></div>`).join('')}
      <button class=small data-act=addblock data-c=${ci}>+ ${esc(L.add_block)}</button>`) +
    section('breaks', L.channel_breaks, brSum, `<div class="grid wide"><div><label>${esc(L.br_mode)}</label>${select([['default', L.br_default], ['off', L.br_off], ['own', L.br_own]], m.br.mode, `data-act=brmode data-c=${ci}`)}</div></div>
      ${m.br.mode === 'own' ? breaksHtml(`c${ci}.br`, m.br) : ''}`) +
    section('effects', L.channel_effects, fxSum, `<div class="grid wide"><div><label>${esc(L.fx_mode)}</label>${select([['default', L.br_default], ['off', L.br_off], ['own', L.br_own]], m.fx.mode, `data-act=fxmode data-c=${ci}`)}</div></div>
      ${m.fx.mode === 'own' ? effectsHtml(`c${ci}.fx`, m.fx) : ''}`) +
    section('rotation', L.sec_rotation, rotSum, `<h3>${esc(L.rotation)}</h3><p class="muted small">${esc(L.rotation_help)}</p>
      <div class=grid>${inp('no_repeat_hours', 'number')}${inp('max_in_a_row', 'number')}</div>
      <p class="muted small">${esc(L.across_help)}</p>
      <div class=grid>${inp('no_repeat_across_hours', 'number')}
        ${sel_('duplicates', [['', L.default], ['skip', L.dup_skip], ['keep', L.dup_keep]])}</div>
      <h3>${esc(L.weights)}</h3><p class="muted small">${esc(L.weights_help)}</p>
      ${m.weights.map((w, wi) => `<div class=block>` + w.conds.map((c, i) => (i ? `<div class=sep>${esc(L.and)}</div>` : '') + condRow(`c${ci}.weights.${wi}.conds`, c, i)).join('') +
        `<button class=small data-act=addcond data-path="c${ci}.weights.${wi}.conds">+ ${esc(L.add_condition)}</button>
        <div class=grid style="margin-top:6px"><div><label>${esc(L.weight)}</label><input type=number min=1 max=10 data-act=wprop data-c=${ci} data-i=${wi} value="${esc(w.weight)}"></div></div>
        <p><button class="small x" data-act=delweight data-c=${ci} data-i=${wi}>${esc(L.remove)}</button></p></div>`).join('')}
      <button class=small data-act=addweight data-c=${ci}>+ ${esc(L.add_weight)}</button>`) +
    section('transcode', L.channel_transcode, tcSum, `<p class="muted small">${esc(L.channel_transcode_help)}</p>
      <div class="grid wide"><div><label>${esc(L.tc_default)}</label>${select(modeOpts(true), m.tc.raw.default, `data-act=tcprop data-path=c${ci}.tc data-k=default`)}</div>
      <div><label>${esc(L.tc_profile)}</label>${select(profOpts(true), m.tc.raw.profile, `data-act=tcprop data-path=c${ci}.tc data-k=profile`)}</div></div>
      ${warnFor(m.tc.raw.default)}${rulesHtml(`c${ci}.tc`, m.tc)}`) +
    `<p style="text-align:right"><button class="x danger" data-act=delchannel data-c=${ci}>${esc(L.remove_channel)}</button></p>`;
}
function render() {
  if (typeof sel === 'number' && !model[sel]) sel = model.length ? model.length - 1 : 'tc';
  renderSide();
  const p = $('panel');
  if (sel === 'tc') p.innerHTML = `<div class=ch>${transcodeHtml()}</div>`;
  else if (sel === 'fx') p.innerHTML = `<div class=ch><h2 style="margin-top:0">${esc(L.effects)}</h2><p class="muted small">${esc(L.effects_help)}</p>${effectsHtml('e', fxModel)}</div>`;
  else if (sel === 'br') p.innerHTML = `<div class=ch><h2 style="margin-top:0">${esc(L.breaks)}</h2><p class="muted small">${esc(L.breaks_help)}</p>${breaksHtml('b', brModel)}</div>`;
  else p.innerHTML = channelHtml(sel);
  if (!model.length) p.innerHTML += `<p class=muted>${esc(L.no_channels)}</p>`;
}
function choose(key) {
  sel = key === 'tc' || key === 'br' || key === 'fx' ? key : Number(key);
  render();
  if (matchMedia('(max-width:760px)').matches) $('panel').scrollIntoView({behavior: 'smooth', block: 'start'});
  const a = document.querySelector('#side .nav.active'); if (a) a.scrollIntoView({block: 'nearest', inline: 'nearest'});
}
document.addEventListener('toggle', ev => {
  const k = ev.target.dataset && ev.target.dataset.sec; if (!k) return;
  if (ev.target.open) openSecs.add(k); else openSecs.delete(k);
}, true);
function resolve(path) {  // "c0.groups.1" -> array of conditions / groups; "g..." = global transcode
  const parts = path.split('.');
  let obj = parts[0] === 'g' ? tcModel : parts[0] === 'b' ? brModel : parts[0] === 'e' ? fxModel : model[Number(parts[0].slice(1))];
  for (const p of parts.slice(1)) obj = obj[isNaN(p) ? p : Number(p)];
  return obj;
}
function timeVal(v) { return v ? v.slice(0, 5) : ''; }
document.addEventListener('input', ev => handle(ev, false));
document.addEventListener('change', ev => handle(ev, false));
document.addEventListener('click', ev => {
  const target = ev.target.closest('.val') || ev.target;
  if (target.dataset.act) { handle({target, type: ev.type}, true); return; }
  const nav = ev.target.closest('[data-sel]'); if (nav) choose(nav.dataset.sel);
});
function handle(ev, click) {
  const d = ev.target.dataset, act = d.act;
  if (!act || (click && ev.target.tagName !== 'BUTTON')) return;
  const val = ev.target.value;
  if (act === 'prop') {
    const ch = model[d.c].raw;
    if (val === '') delete ch[d.k];
    else if (d.k === 'show') { const v = val.split(',').map(x => Number(x.trim())).filter(x => x > 0); if (v.length) ch.show = v; else delete ch.show; }
    else if (d.k === 'number' || d.k === 'page_seconds' || d.k === 'no_repeat_hours' || d.k === 'max_in_a_row' || d.k === 'no_repeat_across_hours') ch[d.k] = Number(val);
    else if (d.k === 'osd' || d.k === 'requests') ch[d.k] = val === 'true';
    else if (d.k === 'audio_language' || d.k === 'subtitles') { const v = val.split(',').map(s => s.trim()).filter(Boolean); ch[d.k] = v.length === 1 ? v[0] : v; }
    else ch[d.k] = val;
    if (['number', 'name', 'group'].includes(d.k)) { renderSide(); $('chead').innerHTML = chead(Number(d.c)); }
    if (d.k === 'type' && ev.type === 'change') render();
    return;
  }
  if (act === 'bprop') { const b = model[d.c].blocks[d.b]; if (val === '') delete b[d.k]; else b[d.k] = d.k === 'start' || d.k === 'end' ? timeVal(val) : val; return; }
  if (act === 'tcprop') {
    const raw = resolve(d.path).raw;
    if (val === '') delete raw[d.k]; else raw[d.k] = d.k === 'copy_above_height' ? Number(val) : val;
    if (ev.type === 'change' && d.k !== 'copy_above_height') render();
    return;
  }
  if (act === 'brprop') { const raw = resolve(d.path).raw; if (val === '') delete raw[d.k]; else raw[d.k] = Number(val); return; }
  if (act === 'brtpl') {
    if (!val || ev.type !== 'change') return;
    const target = resolve(d.path), fresh = brFrom(JSON.parse(JSON.stringify(C.templates.breaks[val])));
    Object.assign(target, {raw: fresh.raw, ident: fresh.ident, commercials: fresh.commercials, fillers: fresh.fillers});
    render(); return;
  }
  if (act === 'brmode') { model[d.c].br.mode = val; render(); return; }
  if (act === 'fxmode') { model[d.c].fx.mode = val; render(); return; }
  if (act === 'fxprop') { resolve(d.path)[d.k] = val; return; }
  if (act === 'wprop') { model[d.c].weights[d.i].weight = Number(val); return; }
  if (act === 'tcrule') { resolve(d.path).rules[d.i][d.k] = val; if (ev.type === 'change') render(); return; }
  if (act === 'tcprof') {
    const p = tcModel.profiles[d.i]; p[d.k] = val;
    if (ev.type === 'change' && d.k === 'name') render();
    return;
  }
  if (act === 'field') { const c = resolve(d.path)[d.i]; c.field = val; c.value = C.choice[val] ? FIRST[val] ?? C.choice[val][0] : ''; render(); return; }
  if (act === 'not') { resolve(d.path)[d.i].not = val === '1'; return; }
  if (act === 'value') { resolve(d.path)[d.i].value = val; return; }
  if (!click) return;
  if (act === 'pick') {
    pick(resolve(d.path)[d.i], d.v);
    render();
    // The button was drawn anew: give it the focus back, which also shows its tooltip.
    setTimeout(() => {
      const same = [...document.querySelectorAll('.val')].find(b => b.dataset.path === d.path && b.dataset.i === d.i && b.dataset.v === d.v);
      if (same) same.focus({preventScroll: true});
    }, 50);
    return;
  }
  if (act === 'addweight') model[d.c].weights.push({conds: [{field: 'series', value: '', not: false}], weight: 2});
  if (act === 'delweight') model[d.c].weights.splice(Number(d.i), 1);
  if (act === 'addrule') resolve(d.path).rules.push({conds: [{field: 'min_height', value: '1440', not: false}], mode: 'copy', profile: ''});
  if (act === 'delrule') resolve(d.path).rules.splice(Number(d.i), 1);
  if (act === 'addprof') tcModel.profiles.push({name: 'profile' + (tcModel.profiles.length + 1), height: 576, preset: 'veryfast'});
  if (act === 'delprof') tcModel.profiles.splice(Number(d.i), 1);
  if (act === 'addcond') resolve(d.path).push({field: 'category', value: '', not: false});
  if (act === 'delcond') resolve(d.path).splice(Number(d.i), 1);
  if (act === 'addgroup') resolve(d.path).push([{field: 'category', value: '', not: false}]);
  if (act === 'delgroup') resolve(d.path).splice(Number(d.i), 1);
  if (act === 'addblock') model[d.c].blocks.push({name: '', start: '06:00', end: '09:00', groups: []});
  if (act === 'delblock') model[d.c].blocks.splice(Number(d.b), 1);
  if (act === 'delchannel') { model.splice(Number(d.c), 1); sel = model.length ? Math.max(0, Number(d.c) - 1) : 'tc'; }
  render();
}
const T = C.templates;
$('from-template').innerHTML = `<option value="">${esc(L.from_template)}</option>` +
  Object.entries(T.channel_labels).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');
$('from-template').onchange = ev => {
  const key = ev.target.value; if (!key) return;
  const n = Math.max(0, ...model.map(m => Number(m.raw.number) || 0)) + 1;
  const ch = {number: n, ...JSON.parse(JSON.stringify(T.channels[key]))};
  if (typeof ch.breaks === 'string') ch.breaks = JSON.parse(JSON.stringify(T.breaks[ch.breaks]));
  const old = data.channels; data.channels = [ch]; const before = model; fromDataChannels(); model = before.concat(model); data.channels = old;
  ev.target.value = ''; sel = model.length - 1; render();
};
$('add-channel').onclick = () => {
  const n = Math.max(0, ...model.map(m => Number(m.raw.number) || 0)) + 1;
  model.push({raw: {number: n, name: ''}, tc: tcFrom(null, false), br: brFrom(null), fx: fxFrom(null), weights: [], groups: [[{field: 'category', value: '', not: false}]], excludes: [], blocks: []});
  sel = model.length - 1; render();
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
  if (m === 'form') render();
}
$('tab-form').onclick = () => setMode('form');
$('tab-yaml').onclick = () => setMode('yaml');

function show(d) {
  if (!d.ok) { msg(`<span class=error>${esc(d.error || d.detail)}</span>`); $('out').innerHTML = ''; return; }
  stats = Object.fromEntries(d.channels.map(c => [c.number, c]));
  $('out').innerHTML = d.channels.map(c => `<div class=card style="border-left-color:${colour(c.number)}" data-sel="${model.findIndex(m => m.raw.number === c.number)}"><b>${c.number} · ${esc(c.name)}</b> <span class=muted>` +
    (c.type === 'teletext' ? esc(L.type_teletext) : c.videos ? `${c.videos} ${esc(L.videos)}, ${c.hours} ${esc(L.hours)} · ${esc(c.format)}` : esc(L.empty)) +
    `</span>` + (c.type === 'teletext' ? '' : `<div class=muted>${c.sample.map(esc).join(' · ')}</div>`) +
    (c.transcode && c.type !== 'teletext' ? `<div class=muted>${c.transcode.transcode} ${esc(L.transcoded)} · ${c.transcode.copy} ${esc(L.passed_through)}</div>` : '') +
    (c.blocks || []).map(b => `<div class=muted>▸ ${esc(b.time)} ${esc(b.name || '')}: ${b.videos} ${esc(L.videos)}</div>`).join('') + '</div>').join('');
  if (mode === 'form') render();
}
async function send(method, url) {
  msg('…');
  if (mode === 'form') await formToYaml();
  const r = await fetch(url, {method, headers: {'Content-Type': 'text/plain'}, body: $('cfg').value});
  const d = await r.json();
  if (r.status === 422) { show({ok: false, error: d.detail}); return; }
  show(d); if (d.ok) msg(method === 'PUT' ? `<span class=ok>${esc(L.saved)}</span>` : '');
}
$('preview').onclick = () => send('POST', '/api/channels/preview');
$('save').onclick = () => send('PUT', '/api/channels/config');
fetch('/api/library/values').then(r => r.json()).then(v => { libValues = v; if (mode === 'form' && tcModel) render(); }).catch(() => {});
fetch('/api/channels/config').then(r => r.json()).then(async d => { $('cfg').value = d.text; if (await yamlToForm()) { sel = model.length ? 0 : 'tc'; render(); } });
</script>
</main></body></html>"""
