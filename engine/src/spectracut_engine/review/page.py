"""Static, self-contained review page: ``build(project_dir) -> <project>/index.html``.

Inline CSS and JS only, no external requests. Media is referenced by relative path under ``media/``.
"""
from __future__ import annotations

import dataclasses
import datetime
import html
import json
import os
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from . import media as M
from .models import Item, ReviewProject, Section
from .store import ITEMS, load, media_dir

e = html.escape
TEXT_INLINE_MAX = 20_000


def _url(rel: str) -> str:
    return quote("media/" + rel, safe="/")


# ------------------------------------------------------------------ media cache
class MediaCache:
    """Per-name web-media results, cached in ``media/web/manifest.json`` keyed by source mtime."""

    def __init__(self, mdir: Path, prepare: Callable[..., M.WebMedia], runner: M.Runner | None):
        self.mdir, self.prepare, self.runner = mdir, prepare, runner
        self.path = mdir / "web" / "manifest.json"
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}

    def get(self, name: str) -> M.WebMedia:
        src = self.mdir / name
        mt = src.stat().st_mtime if src.exists() else 0
        hit = self.data.get(name)
        if hit and hit["mtime"] == mt and src.exists():
            wm = M.WebMedia(**hit["wm"])
            if all((self.mdir / p).exists() for p in (wm.play, wm.poster) if p):
                return wm
        wm = self.prepare(self.mdir, name, runner=self.runner)
        self.data[name] = {"mtime": mt, "wm": dataclasses.asdict(wm)}
        return wm

    def save(self) -> None:
        if self.data:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1))


# ------------------------------------------------------------------ fragments
def _wh(wm: M.WebMedia) -> str:
    return f' width="{wm.width}" height="{wm.height}"' if wm.width and wm.height else ""


def render_media(name: str, wm: M.WebMedia, mdir: Path, eager: bool) -> str:
    n = e(name)
    if wm.kind == "missing":
        return f'<div class="fn miss">missing: {n}</div>'
    if wm.kind == "image":
        load_ = "eager" if eager else "lazy"
        return (f'<a href="{e(_url(name))}" target="_blank"><img loading="{load_}" decoding="async" '
                f'src="{e(_url(wm.play))}"{_wh(wm)} alt="{n}"></a>'
                f'<div class="fn">{n} · <a href="{e(_url(name))}" target="_blank">full resolution</a></div>')
    if wm.kind == "video":
        poster = f' poster="{e(_url(wm.poster))}"' if wm.poster else ""
        return (f'<video controls preload="none" playsinline{poster}{_wh(wm)} src="{e(_url(wm.play))}"></video>'
                f'<div class="fn">{n}</div>')
    if wm.kind == "audio":
        return f'<div class="aud"><span>{n}</span><audio controls preload="none" src="{e(_url(name))}"></audio></div>'
    if wm.kind == "text":
        txt = (mdir / name).read_text(errors="replace")[:TEXT_INLINE_MAX].rstrip()
        return f'<pre>{e(txt)}</pre><div class="fn">{n}</div>'
    return f'<a href="{e(_url(name))}">{n}</a>'


def gate_chip(g) -> str:
    score = f" · {g.score:g}" if g.score is not None else ""
    tip = f' title="{e(g.notes)}"' if g.notes else ""
    return f'<span class="chip g-{g.status}"{tip}><i class="dot"></i>{e(g.name)} · {g.status}{e(score)}</span>'


def health(item: Item) -> str:
    st = {g.status for g in item.gates}
    return "block" if "block" in st else "warn" if "warn" in st else "pass" if st else "none"


def decision_html(item: Item) -> str:
    d = item.decision
    label = {"pending": "pending review", "approved": "approved", "changes": "changes requested"}[d.state]
    bits = [f'<span class="chip d-{d.state}"><i class="dot"></i>{label}</span>']
    if d.state != "pending":
        latest = item.latest.tag if item.latest else None
        if d.version:
            stale = f' <span class="warn">(newer: {e(latest)})</span>' if latest and latest != d.version else ""
            bits.append(f"on <b>{e(d.version)}</b>{stale}")
        who = " ".join(x for x in (e(d.who), e(d.when)) if x)
        if who:
            bits.append(f'<span class="dim">{who}</span>')
        if d.comment:
            bits.append(f'<span class="cmt">“{e(d.comment)}”</span>')
    return f'<div class="decrow">{" ".join(bits)}</div>'


def compare_sources(item: Item, mdir: Path, cache: MediaCache) -> list[dict]:
    """First visual file of each version and reference, as ``{id,label,kind,src,poster}``."""
    out = []
    groups = [(v.tag, v.tag, v.files) for v in item.versions] + [("ref:" + r.label, "ref: " + r.label, r.files) for r in item.references]
    for sid, label, files in groups:
        for f in files:
            if M.kind_of(f) in ("image", "video") and (mdir / f).exists():
                wm = cache.get(f)
                out.append({"id": sid, "label": label, "kind": wm.kind, "src": _url(wm.play),
                            "poster": _url(wm.poster) if wm.poster else "", "w": wm.width, "h": wm.height})
                break
    return out


def card_html(item: Item, mdir: Path, cache: MediaCache, eager: bool) -> str:
    vtabs, panels = [], []
    last = item.versions[-1].tag if item.versions else ""
    for v in item.versions:
        sel = "true" if v.tag == last else "false"
        vtabs.append(f'<button class="tab" role="tab" data-v="{e(v.tag)}" aria-selected="{sel}">{e(v.tag)}</button>')
        items = "".join(f'<div class="m">{render_media(f, cache.get(f), mdir, eager and v.tag == last)}</div>' for f in v.files)
        notes = f'<p class="vnotes">{e(v.notes)}</p>' if v.notes else ""
        added = f'<div class="fn">{e(v.tag)} · added {e(v.added)}</div>' if v.added else ""
        hid = "" if v.tag == last else " hidden"
        panels.append(f'<div class="vp" data-v="{e(v.tag)}"{hid}>{notes}<div class="grid">{items}</div>{added}</div>')
    for r in item.references:
        key = "ref:" + r.label
        vtabs.append(f'<button class="tab ref" role="tab" data-v="{e(key)}" aria-selected="false">ref: {e(r.label)}</button>')
        items = "".join(f'<div class="m">{render_media(f, cache.get(f), mdir, False)}</div>' for f in r.files)
        panels.append(f'<div class="vp" data-v="{e(key)}" hidden><div class="grid">{items}</div></div>')

    srcs = compare_sources(item, mdir, cache)
    acts = []
    if len([s for s in srcs if not s["id"].startswith("ref:")]) >= 2:
        acts.append('<button class="act" data-act="compare">Compare</button>')
    if item.references and any(s["id"].startswith("ref:") for s in srcs):
        acts.append('<button class="act" data-act="ref">vs reference</button>')
    cmp_block = ""
    if acts:
        data = json.dumps(srcs).replace("</", "<\\/")
        cmp_block = (
            '<div class="cmp" hidden><div class="cmpbar">'
            '<label>A <select class="sel-a"></select></label><label>B <select class="sel-b"></select></label>'
            '<span class="modes"><button class="mode" data-mode="wipe" aria-pressed="true">Wipe</button>'
            '<button class="mode" data-mode="side" aria-pressed="false">Side by side</button></span></div>'
            '<div class="stage"></div>'
            '<input class="wipe-in" type="range" min="0" max="100" value="50" aria-label="wipe position">'
            f'<script type="application/json" class="cmp-data">{data}</script></div>')
    rows = [("Machine", item.machine), ("Added", item.added)] + [(k, v) for k, v in item.meta.items() if k != "layout"]
    dl = "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in rows if v)
    what = f'<p class="what">{e(item.what)}</p>' if item.what else ""
    look = f'<p class="look"><b>Look for:</b> {e(item.look_for)}</p>' if item.look_for else ""
    gates = f'<span class="chips">{"".join(gate_chip(g) for g in item.gates)}</span>' if item.gates else ""
    kind = f'<span class="badge">{e(item.kind)}</span>' if item.kind else ""
    tabs = f'<nav class="tabs" role="tablist">{"".join(vtabs)}<span class="sp"></span>{"".join(acts)}</nav>' if vtabs else ""
    return (f'<article class="card" id="{e(item.id)}" data-item="{e(item.id)}" data-state="{item.decision.state}" '
            f'data-health="{health(item)}"><header><i class="dot d-{item.decision.state}"></i><h3>{e(item.title)}</h3>'
            f'{kind}{gates}</header>{what}{look}{tabs}{"".join(panels)}{cmp_block}{decision_html(item)}'
            f'<dl>{dl}</dl></article>')


def sort_items(items: list[Item]) -> list[Item]:
    """Newest first, then by rank (lower = higher up)."""
    out = sorted(items, key=lambda i: i.added, reverse=True)
    return sorted(out, key=lambda i: i.rank)


def render(project: ReviewProject, mdir: Path, cache: MediaCache, now: str) -> str:
    groups: dict[str, list[Item]] = {s.id: [] for s in project.sections}
    first = project.sections[0].id if project.sections else "current"
    for it in project.items:
        groups.setdefault(it.section if it.section in groups else first, []).append(it)
    secs: list[Section] = list(project.sections)
    body, nav = [], []
    for s in secs:
        its = sort_items(groups.get(s.id, []))
        if not its:
            continue
        nav.append(f'<a href="#s-{e(s.id)}">{e(s.title)}</a>')
        cards = "".join(card_html(i, mdir, cache, eager=not s.collapsed and n < 2) for n, i in enumerate(its))
        if s.collapsed:
            body.append(f'<details class="sec older" id="s-{e(s.id)}"><summary>{e(s.title)} ({len(its)})</summary>{cards}</details>')
        else:
            body.append(f'<section class="sec" id="s-{e(s.id)}"><h2>{e(s.title)} <span class="dim">{len(its)}</span></h2>{cards}</section>')
    n = lambda f: sum(1 for i in project.items if f(i))  # noqa: E731
    summ = (f'<span class="chip d-approved"><i class="dot"></i>{n(lambda i: i.decision.state == "approved")} approved</span>'
            f'<span class="chip d-pending"><i class="dot"></i>{n(lambda i: i.decision.state == "pending")} pending</span>'
            f'<span class="chip d-changes"><i class="dot"></i>{n(lambda i: i.decision.state == "changes")} changes</span>'
            f'<span class="chip g-block"><i class="dot"></i>{n(lambda i: health(i) == "block")} gate-blocked</span>')
    sub = f'<p class="sub">{e(project.subtitle)}</p>' if project.subtitle else ""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(project.title)}</title>'
            f'<style>{CSS}</style></head><body><main><h1>{e(project.title)}</h1>{sub}'
            f'<div class="top">{summ}<span class="dim keys">← → versions · tap an image for the original · updated {e(now)}</span></div>'
            f'<p class="nav">{" · ".join(nav)}</p>{"".join(body)}</main><script>{JS}</script></body></html>')


def build(project_dir: str | os.PathLike, *, runner: M.Runner | None = None, now: str | None = None,
          prepare: Callable[..., M.WebMedia] = M.prepare) -> Path:
    """Build ``<project_dir>/index.html`` (web media is created as needed under ``media/web/``)."""
    d = Path(project_dir)
    project = load(d)
    mdir = media_dir(d)
    cache = MediaCache(mdir, prepare, runner)
    stamp = now or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    page = render(project, mdir, cache, stamp)
    cache.save()
    tmp = d / ".index.html.tmp"
    tmp.write_text(page)
    os.replace(tmp, d / "index.html")
    os.chmod(d / "index.html", 0o644)
    return d / "index.html"


CSS = """
:root{color-scheme:dark;--bg:#0a0a0a;--panel:#121212;--line:#232323;--fg:#eceff2;--dim:#9a9ea6;--acc:#9fbc23;
--ok:#5fae3a;--warn:#e0a23a;--bad:#e5574f;--idle:#6b7078}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1240px;margin:0 auto;padding:28px 20px 80px}h1{font-size:24px;margin:0 0 2px}.sub{color:var(--dim);margin:0 0 10px}
.top{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0 6px}.keys{margin-left:auto;font-size:12px}.dim{color:var(--dim)}
.nav a{color:var(--acc);text-decoration:none}.nav{margin:6px 0 4px}
h2{font-size:17px;margin:34px 0 10px;padding-top:8px;border-top:1px solid #222;font-weight:600}
details.sec>summary{cursor:pointer;font-size:16px;font-weight:600;margin:32px 0 10px;color:#cfd3d8}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:14px 0}
.card header{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:8px}h3{margin:0;font-size:15px;font-weight:600}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--idle);flex:none}
.d-approved .dot,i.d-approved,.chip.d-approved .dot{background:var(--ok)}i.d-changes,.chip.d-changes .dot{background:var(--warn)}
.g-pass .dot{background:var(--ok)}.g-warn .dot{background:var(--warn)}.g-block .dot{background:var(--bad)}
i.dot.d-approved{background:var(--ok)}i.dot.d-changes{background:var(--warn)}i.dot.d-pending{background:var(--idle)}
.badge{font:11px ui-monospace,SFMono-Regular,Menlo,monospace;padding:1px 8px;border-radius:99px;border:1px solid #3a3a3a;color:#c5c9cf}
.chips{display:inline-flex;gap:6px;flex-wrap:wrap;margin-left:auto}
.chip{display:inline-flex;align-items:center;gap:6px;font:11.5px ui-monospace,SFMono-Regular,Menlo,monospace;padding:2px 9px;
border-radius:99px;border:1px solid #333;background:#171717;color:#d6d9de}
.chip.g-block{border-color:#6e2a27;color:#ff9a93}.chip.g-warn{border-color:#6b4d17;color:#f2c36a}.chip.g-pass{border-color:#2f5a1c;color:#9fd47f}
.chip.d-approved{border-color:#2f5a1c;color:#9fd47f}.chip.d-changes{border-color:#6b4d17;color:#f2c36a}
.what{margin:4px 0;color:#cfd3d8}.look{margin:4px 0 10px;color:var(--dim)}.look b{color:#cfd3d8;font-weight:600}
.tabs{display:flex;gap:4px;flex-wrap:wrap;align-items:center;margin:10px 0;border-bottom:1px solid var(--line);padding-bottom:8px}
.tabs .sp{flex:1}button{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;background:#171717;color:#cfd3d8;border:1px solid #2c2c2c;
border-radius:6px;padding:4px 10px;cursor:pointer}button:hover{border-color:#555}
button[aria-selected=true],button[aria-pressed=true]{background:#202a0c;border-color:#59711a;color:#d8ee8c}
.tab.ref{border-style:dashed}.act{border-color:#3a4a60;color:#9fc4ff}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(340px,100%),1fr));gap:12px}.m{min-width:0}
.m img,.m video{width:100%;height:auto;display:block;border-radius:6px;background:#1c1c1c}
.fn{color:var(--dim);font-size:11.5px;margin-top:4px;overflow-wrap:anywhere}.fn a{color:var(--dim)}.miss{color:var(--bad)}
.vnotes{color:#cfd3d8;margin:0 0 8px}pre{background:#000;color:#d6d9de;padding:10px 12px;border-radius:6px;overflow:auto;
font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;margin:0}.aud{display:flex;flex-direction:column;gap:4px;color:var(--dim)}audio{width:100%}
.cmp{margin:8px 0;border:1px solid var(--line);border-radius:8px;padding:10px;background:#0e0e0e}
.cmpbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px}.cmpbar label{color:var(--dim);font-size:12px}
select{background:#171717;color:var(--fg);border:1px solid #2c2c2c;border-radius:6px;padding:3px 6px;font:12px ui-monospace,monospace}
.modes{margin-left:auto;display:inline-flex;gap:4px}
.stage.wipe{position:relative;line-height:0;overflow:hidden;border-radius:6px;background:#000}
.stage.wipe img{width:100%;height:auto;display:block}.stage.wipe .top{position:absolute;inset:0;margin:0}
.stage.wipe .top img{height:100%;object-fit:cover}.stage.wipe .bar{position:absolute;top:0;bottom:0;width:2px;background:var(--acc);pointer-events:none}
.stage.side{display:grid;grid-template-columns:1fr 1fr;gap:10px}.stage.side figure{margin:0}.stage.side img,.stage.side video{width:100%;display:block;border-radius:6px}
.stage figcaption{color:var(--dim);font-size:11.5px;margin-top:3px}.wipe-in{width:100%;margin-top:8px;accent-color:var(--acc)}
.decrow{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:12px 0 4px;font-size:13px}.cmt{color:#cfd3d8}.warn{color:var(--warn)}
dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 14px;margin:10px 0 0;font-size:12.5px}dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}
.card.active{border-color:#3a3f2a}
@media(max-width:640px){main{padding:18px 12px 60px}.stage.side{grid-template-columns:1fr}.keys{margin-left:0}}
"""

JS = r"""
(function(){
var $=function(s,r){return (r||document).querySelector(s)},$$=function(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))};
var active=null;
function tabs(c){return $$('.tab',c)}
function curTag(c){var t=$('.tab[aria-selected=true]',c);return t?t.dataset.v:null}
function setV(c,tag){
  tabs(c).forEach(function(t){t.setAttribute('aria-selected',t.dataset.v===tag?'true':'false')});
  $$('.vp',c).forEach(function(p){p.hidden=p.dataset.v!==tag});
  var cm=$('.cmp',c);if(cm&&!cm.hidden){var sel=$(cm.dataset.kind==='ref'?'.sel-b':'.sel-a',c);if(pick(c,tag)){sel.value=tag;draw(c)}}
}
function step(c,d){
  var vt=tabs(c).filter(function(t){return !t.classList.contains('ref')});if(!vt.length)return;
  var i=vt.findIndex(function(t){return t.dataset.v===curTag(c)});
  i=i<0?vt.length-1:Math.max(0,Math.min(vt.length-1,i+d));setV(c,vt[i].dataset.v)
}
function data(c){var s=$('.cmp-data',c);return s?JSON.parse(s.textContent):[]}
function pick(c,id){return data(c).filter(function(x){return x.id===id})[0]}
function el(s,cls){var n;if(s.kind==='video'){n=document.createElement('video');n.controls=true;n.preload='none';n.setAttribute('playsinline','');if(s.poster)n.poster=s.poster;n.src=s.src}
  else{n=document.createElement('img');n.src=s.src;n.alt=s.label}if(cls)n.className=cls;return n}
function draw(c){
  var cmp=$('.cmp',c),a=pick(c,$('.sel-a',c).value),b=pick(c,$('.sel-b',c).value),st=$('.stage',c),rg=$('.wipe-in',c);
  var mode=$('.mode[aria-pressed=true]',c).dataset.mode;st.innerHTML='';
  if(!a||!b)return;
  if(mode==='wipe'&&a.kind==='image'&&b.kind==='image'){
    st.className='stage wipe';rg.hidden=false;st.appendChild(el(a));
    var top=document.createElement('div');top.className='top';top.appendChild(el(b));st.appendChild(top);
    var bar=document.createElement('div');bar.className='bar';st.appendChild(bar);
    var set=function(){var p=rg.value;top.style.clipPath='inset(0 '+(100-p)+'% 0 0)';bar.style.left=p+'%'};rg.oninput=set;set();
    st.title='left: '+b.label+' · right: '+a.label;
  }else{
    st.className='stage side';rg.hidden=true;
    [a,b].forEach(function(s){var f=document.createElement('figure');f.appendChild(el(s));var cap=document.createElement('figcaption');cap.textContent=s.label;f.appendChild(cap);st.appendChild(f)});
  }
}
function openCmp(c,aId,bId){
  var cmp=$('.cmp',c),d=data(c),A=$('.sel-a',c),B=$('.sel-b',c);
  if(!A.options.length){d.forEach(function(s){[A,B].forEach(function(sel){var o=document.createElement('option');o.value=s.id;o.textContent=s.label;sel.appendChild(o)})});
    A.onchange=B.onchange=function(){draw(c)};
    $$('.mode',c).forEach(function(m){m.onclick=function(){$$('.mode',c).forEach(function(x){x.setAttribute('aria-pressed',x===m?'true':'false')});draw(c)}})}
  A.value=aId;B.value=bId;cmp.hidden=false;draw(c)
}
function vers(c){return data(c).filter(function(s){return s.id.indexOf('ref:')!==0})}
function toggle(c,kind){
  var cmp=$('.cmp',c);if(!cmp)return;
  var same=cmp.dataset.kind===kind;
  if(!cmp.hidden&&same){cmp.hidden=true;return}
  cmp.dataset.kind=kind;var v=vers(c),cur=curTag(c);
  if(!cur||cur.indexOf('ref:')===0)cur=v[v.length-1].id;
  if(kind==='ref'){var r=data(c).filter(function(s){return s.id.indexOf('ref:')===0})[0];openCmp(c,r.id,cur);var a=$('.sel-a',c);a.value=r.id;$('.sel-b',c).value=cur;draw(c)}
  else{var i=v.map(function(s){return s.id}).indexOf(cur);var prev=v[i>0?i-1:Math.max(0,v.length-2)].id;openCmp(c,cur,prev===cur?v[0].id:prev)}
}
$$('.card').forEach(function(c){
  tabs(c).forEach(function(t){t.onclick=function(){setV(c,t.dataset.v)}});
  $$('.act',c).forEach(function(b){b.onclick=function(){toggle(c,b.dataset.act)}});
  var mk=function(){active=c;$$('.card.active').forEach(function(x){x.classList.remove('active')});c.classList.add('active')};
  c.addEventListener('pointerenter',mk);c.addEventListener('focusin',mk);c.addEventListener('click',mk)
});
function nearest(){var best=null,bd=1e9,mid=innerHeight/2;$$('.card').forEach(function(c){var r=c.getBoundingClientRect();if(r.height&&r.bottom>0&&r.top<innerHeight){var d=Math.abs((r.top+r.bottom)/2-mid);if(d<bd){bd=d;best=c}}});return best}
document.addEventListener('keydown',function(ev){
  if(ev.altKey||ev.ctrlKey||ev.metaKey||ev.shiftKey)return;
  if(ev.key!=='ArrowLeft'&&ev.key!=='ArrowRight')return;
  var t=ev.target&&ev.target.tagName;if(t==='INPUT'||t==='SELECT'||t==='TEXTAREA'||t==='VIDEO'||t==='AUDIO')return;
  var c=active&&document.body.contains(active)?active:nearest();if(!c)return;
  ev.preventDefault();step(c,ev.key==='ArrowLeft'?-1:1)
});
})();
"""
