#!/usr/bin/env python3
"""Write the 1600x900 animated hero stage: the terminal and the web dashboard, side by side.

    python3 site-src/hero_stage.py OUT.html [--theme light|dark]

Open OUT.html in a browser to watch it loop; add ?t=4.6 to freeze one moment.
site-src/record_hero.py turns it into hero.gif / hero.mp4.

Nothing on the stage is typed by hand. The story is the captures in
docs/assets/shots/raw, in order: before, step1, step2, ..., after. Each is what
`host-headroom` printed (STEP.txt, colored by term_svg's own rules) and what
`host-headroom --html` wrote (STEP.html, embedded unchanged in an iframe) at that
moment. Between two captures exactly one printed fix was run: the `$ ` line the
earlier text has and the later one does not. The script only moves things: camera,
captions, the tap on that fix's Copy button (whose "Copied" label is the page's
own), the paste and the re-run, then one wipe across both panes to the next
capture, because host-headroom does not live-update: it changes only when you run
it again. Then a heading with what the fix saved (the difference between the two
pages' own tiles) lands and flies into the tile that changed.
"""
import argparse
import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, "docs", "assets", "shots", "raw")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import host_headroom  # noqa: E402
import term_svg  # noqa: E402
from checks import CHECKS  # noqa: E402

COMMAND = "host-headroom"
TITLE = "Room for another agent?"
CAPTIONS = (("c-same", "Same answer, two views."),)
END_LINE = "In the terminal and the web dashboard."
# Seconds. The intro (question, verdict, two views) runs to T0; each fix then
# takes STEP_SECS; the end card holds END_SECS. The beats inside are in JS below.
T0, STEP_SECS, END_SECS = 5.6, 6.5, 5.0
LH, ROW0 = 22, 56          # terminal line height and first row's top, px

# Stage tokens: the docs site's Ceiling palette (site-src/site.css) and the terminal
# colors the README SVGs use (term_svg.THEMES).
TOKENS = {
    # save: the dashboard's own ok green (--ok in render_html), darkened in light
    # mode so a big title on a light panel keeps its contrast.
    "light": {"bg": "#eceef2", "surf": "#ffffff", "ink": "#1d1d1f", "mut": "#6e6e73",
              "acc": "#0071e3", "save": "#116b33", "shadow": "0 24px 60px rgba(29,29,31,.16)"},
    "dark": {"bg": "#0b0d10", "surf": "#1d2025", "ink": "#f5f5f7", "mut": "#a1a1a6",
             "acc": "#4ba3ff", "save": "#4ade80", "shadow": "0 24px 60px rgba(0,0,0,.6)"},
}


def read(name):
    with open(os.path.join(RAW, name), encoding="utf-8") as f:
        return f.read()


def step_names(raw=RAW):
    """before, step1, step2, ..., after: the captures that make up the story."""
    steps = sorted((n[:-4] for n in os.listdir(raw) if re.match(r"step\d+\.txt$", n)),
                   key=lambda n: int(n[4:]))
    return ["before"] + steps + ["after"]


def fix_commands(text):
    """The commands host-headroom printed for you to run: its `$ ` lines."""
    return [ln.strip()[2:] for ln in text.splitlines() if ln.strip().startswith("$ ")]


def fix_run(prev_text, next_text):
    """The one printed fix run between two captures: printed before, gone after."""
    # Distinct commands: one fix can be printed under two problems (a stuck run whose
    # agent has exited is both a stuck test run and an orphan, with the same kill).
    gone = sorted(set(fix_commands(prev_text)) - set(fix_commands(next_text)))
    if len(gone) != 1:
        raise ValueError("each step must run exactly one printed fix; found %r" % (gone,))
    return gone[0]


# -- what the --html pages say
_TILE = re.compile(
    r'<div class="tile (\w+)"><div class="k">([^<]*)</div><div class="v \w+">([\d.]+) GB</div>'
    r'<div class="meter"[^>]*><i style="width:(\d+)%;background:var\(--\w+\)"></i></div>'
    r'<div class="keys">of ([\d.]+) GB</div></div>')


def tiles(page):
    """[(label, status, GB shown, bar width %, total GB)] from a --html page."""
    return [(html.unescape(k), st, float(v), int(w), float(tot))
            for st, k, v, w, tot in _TILE.findall(page)]


def todos(page):
    """[(problem name, its heading text, [Copy commands])] in page order."""
    out = []
    for chunk in page.split('<div class="todo ')[1:]:
        head = re.search(r"<span>(([^<:]+):[^<]*)</span></b>", chunk)
        cmds = [html.unescape(c) for c in re.findall(r'class="cp" data-cmd="([^"]*)"', chunk)]
        out.append((head.group(2), html.unescape(head.group(1)), cmds))
    return out


def _by_label(before_page, after_page):
    """[(label, before tile, after tile)] for the tiles on both pages, paired by label,
    so a tile added or dropped between two runs never shifts the others."""
    after = {t[0]: t for t in tiles(after_page)}
    return [(t[0], t, after[t[0]]) for t in tiles(before_page) if t[0] in after]


SAVED_KINDS = {"Memory free": "Memory", "Disk free": "Disk"}


def savings(before_page, after_page):
    """What the fix saved, from the two pages' own tiles, paired by label:
    [("+1.2 GB", "Memory", "Memory free", 1.2)]."""
    out = []
    for label, (_, _, v0, _, _), (_, _, v1, _, _) in _by_label(before_page, after_page):
        if label in SAVED_KINDS and v1 > v0:
            out.append(("+%.1f GB" % (v1 - v0), SAVED_KINDS[label], label, round(v1 - v0, 1)))
    return out


def saved_lines(saved):
    """The heading's exact lines: ["+1.2 GB Memory"]; a fix that frees both memory
    and disk gets one line each. Empty when the fix freed neither."""
    return ["%s %s" % (amount, kind) for amount, kind, _, _ in saved]


def saved_tile(saved):
    """The tile the heading flies into: the larger saving's (None: nothing saved)."""
    return max(saved, key=lambda x: x[3])[2] if saved else None


def settles(before_page, after_page):
    """[[tile label, bar % before, bar % after]] for the tiles whose bar moved, paired
    by label: after the wipe, the new page's bar eases the last few px into place."""
    return [[label, b[3], a[3]] for label, b, a in _by_label(before_page, after_page)
            if b[3] != a[3]]


def step_data(prev_text, next_text, prev_page, next_page):
    fix = fix_run(prev_text, next_text)
    name = next(n for n, _, cmds in todos(prev_page) if fix in cmds)
    cid = next((c for c, e in CHECKS.items() if e["title"] == name), None)
    saved = savings(prev_page, next_page)
    return {
        "fix": fix, "phrase": host_headroom._FIX_PHRASE.get(cid, "fix " + name.lower()),
        "saved": saved_lines(saved), "savedTile": saved_tile(saved),
        "settle": settles(prev_page, next_page),
    }


def saved_html(k, lines):
    """Step k's savings heading, or nothing when the fix freed no memory or disk."""
    if not lines:
        return ""
    return ('<div class="saved" id="saved%d"><span class="mask"><span class="txt">%s</span></span>'
            '<span class="ul"></span></div>' % (k, "".join(
                '<span class="line">%s</span>' % html.escape(ln) for ln in lines)))


# -- terminal screens
def _row(i, text, cls="", attrs=""):
    cls = (" " + cls) if cls else ""
    return '<div class="row%s" style="top:%dpx"%s>%s</div>' % (
        cls, ROW0 + i * LH, attrs, html.escape(text, quote=False) or "&nbsp;")


def _prompt(i, rid, cmd):
    return ('<div class="row prompt" style="top:%dpx" id="%s"><span class="ps">$</span> '
            '<span class="typed" data-cmd="%s"></span><span class="cur"></span></div>'
            % (ROW0 + i * LH, rid, html.escape(cmd, quote=True)))


def _screen(sid, text, next_fix=None):
    """One terminal screen: `$ host-headroom`, its output, then (if a fix comes next)
    that fix pasted at the prompt and `$ host-headroom` again."""
    rows = term_svg._rows(text, 88)
    classes = term_svg._classify(rows)
    verdict = next(i for i, c in enumerate(classes) if c in ("red", "amber", "green"))
    marked = False      # a fix printed twice is highlighted once, where it first appears
    out = ['<div class="screen" id="%s"><div class="scroll">' % sid,
           _prompt(0, sid + "-p0", COMMAND)]
    for i, ((line, _cont), cls) in enumerate(zip(rows, classes)):
        attrs = ""
        if i == verdict:
            cls, attrs = cls + " verdict", ' id="%s-verdict"' % sid
        elif next_fix is not None and line.strip() == "$ " + next_fix and not marked:
            cls, attrs, marked = cls + " fixrow", ' id="%s-fix"' % sid, True
        out.append(_row(i + 1, line, cls, ' data-n="%d"%s' % (i, attrs)))
    if next_fix is not None:
        out.append(_prompt(len(rows) + 1, sid + "-p1", next_fix))
        out.append(_prompt(len(rows) + 2, sid + "-p2", COMMAND))
    out.append("</div></div>")
    return "".join(out)


def build_stage(theme="light"):
    if theme not in TOKENS:
        raise ValueError("theme must be 'light' or 'dark', got %r" % (theme,))
    names = step_names()
    texts = [read(n + ".txt") for n in names]
    pages = [read(n + ".html") for n in names]
    steps = [step_data(texts[k], texts[k + 1], pages[k], pages[k + 1])
             for k in range(len(names) - 1)]
    duration = round(T0 + STEP_SECS * len(steps) + END_SECS, 2)
    t, c = TOKENS[theme], term_svg.THEMES[theme]
    css = CSS % dict(t, win=c["win"], bar=c["bar"], border=c["border"], fg=c["fg"],
                     dim=c["dim"], red=c["red"], amber=c["amber"], green=c["green"], lh=LH)
    screens = "".join(_screen("s%d" % k, texts[k], steps[k]["fix"] if k < len(steps) else None)
                      for k in range(len(names)))
    frames = "".join('<iframe id="d%d" title="host-headroom --html, %s" srcdoc="%s"></iframe>'
                     % (k, html.escape(n), html.escape(p, quote=True))
                     for k, (n, p) in enumerate(zip(names, pages)))
    caps = "".join('<div class="cap" id="%s">%s</div>' % (cid, html.escape(text))
                   for cid, text in CAPTIONS)
    caps += "".join('<div class="cap low" id="c-step%d">Fix %d of %d: %s.</div>' % (
        k, k + 1, len(steps), html.escape(s["phrase"])) for k, s in enumerate(steps))
    saved = "".join(saved_html(k, s["saved"]) for k, s in enumerate(steps))
    dots = "".join('<i style="background:%s"></i>' % d for d in term_svg.DOTS)
    data = {"steps": steps, "t0": T0, "stepSecs": STEP_SECS, "lh": LH}
    return (
        '<!doctype html><html lang="en" data-theme="%(theme)s"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=1600">'
        '<title>host-headroom hero</title><style>%(css)s</style></head><body>'
        '<div id="stage"><div id="world">'
        '<div class="pane" id="term"><div class="tbar">%(dots)s<span>%(cmd)s</span></div>'
        '%(screens)s</div>'
        '<div class="pane" id="dash">%(frames)s</div>'
        '<svg id="ov" width="1600" height="900" viewBox="0 0 1600 900" aria-hidden="true">'
        '<rect class="ring" id="ring-t" rx="12"/><rect class="ring" id="ring-d" rx="14"/>'
        '<path class="link" id="link"/><circle id="ripple" r="10"/></svg>'
        '<div id="wipe"></div></div>'
        '<div class="title" id="title">%(title)s</div>%(caps)s%(saved)s'
        '<div id="end"><div class="lockup">%(mark)s<span>%(cmd)s</span></div>'
        '<div class="end-line">%(end)s</div></div>'
        '<div id="fade"></div></div>'
        '<script>const DURATION=%(dur)s,DATA=%(data)s;%(js)s</script></body></html>\n'
    ) % {
        "theme": theme, "css": css, "dots": dots, "cmd": html.escape(COMMAND),
        "screens": screens, "frames": frames, "title": html.escape(TITLE), "caps": caps,
        "saved": saved, "mark": host_headroom._MARK, "end": html.escape(END_LINE),
        "dur": duration, "data": json.dumps(data, sort_keys=True).replace("</", "<\\/"),
        "js": JS,
    }


CSS = """
*{box-sizing:border-box}
:root{--acc:%(acc)s}
html,body{margin:0;background:%(bg)s;overflow:hidden}
#stage{position:relative;width:1600px;height:900px;overflow:hidden;background:%(bg)s;color:%(ink)s;
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
-webkit-font-smoothing:antialiased;transform-origin:0 0}
#world{position:absolute;left:0;top:0;width:1600px;height:900px;transform-origin:0 0}
.pane{position:absolute;top:170px;height:710px;border-radius:16px;overflow:hidden;box-shadow:%(shadow)s}
#term{left:48px;width:780px;background:%(win)s;border:1px solid %(border)s}
#dash{left:860px;width:692px;background:%(surf)s}
.tbar{z-index:2;height:44px;background:%(bar)s;border-bottom:1px solid %(border)s;position:relative;
display:flex;align-items:center;gap:9px;padding-left:18px}
.tbar i{width:13px;height:13px;border-radius:50%%;display:block}
.tbar span{position:absolute;left:0;right:0;text-align:center;font-size:15px;color:%(dim)s;pointer-events:none}
.screen{position:absolute;left:0;top:0;right:0;bottom:0;background:%(win)s;opacity:0}
.scroll{position:absolute;left:0;top:0;right:0;height:2000px}
.row{position:absolute;left:24px;height:%(lh)spx;white-space:pre;color:%(fg)s;
font:600 15px/%(lh)spx ui-monospace,SFMono-Regular,Menlo,Consolas,"DejaVu Sans Mono",monospace;transform-origin:0 50%%}
.row.dim{color:%(dim)s}.row.red{color:%(red)s;font-weight:700}.row.amber{color:%(amber)s;font-weight:700}
.row.green{color:%(green)s;font-weight:700}
.row.verdict{font-weight:800}
.row.fixrow{border-radius:6px}
.ps{color:%(acc)s;font-weight:700}
.cur{display:inline-block;width:9px;height:18px;margin-left:1px;vertical-align:-3px;background:%(fg)s}
#dash iframe{position:absolute;left:0;top:0;width:840px;height:1700px;border:0;transform-origin:0 0;
background:%(surf)s;opacity:0}
#ov{position:absolute;left:0;top:0;pointer-events:none;overflow:visible}
.ring{fill:none;stroke:%(acc)s;stroke-width:4;opacity:0}
.link{fill:none;stroke:%(acc)s;stroke-width:4;stroke-linecap:round;stroke-dasharray:2 12;opacity:0}
#ripple{fill:%(acc)s;opacity:0}
.title{position:absolute;left:0;top:0;white-space:nowrap;font-size:112px;font-weight:800;
letter-spacing:-.035em;line-height:1;transform-origin:0 0}
.cap{position:absolute;left:50%%;top:44px;white-space:nowrap;font-size:52px;font-weight:750;
letter-spacing:-.02em;line-height:1.15;padding:14px 38px;border-radius:999px;background:%(surf)s;
box-shadow:%(shadow)s;opacity:0}
.cap.low{top:770px}
#wipe{position:absolute;left:0;top:160px;width:6px;height:730px;margin-left:-3px;border-radius:3px;
background:%(acc)s;box-shadow:0 0 22px 6px color-mix(in srgb,%(acc)s 45%%,transparent);opacity:0}
.saved{position:absolute;left:0;top:0;white-space:nowrap;padding:34px 60px 40px;border-radius:34px;
background:color-mix(in srgb,%(surf)s 80%%,transparent);-webkit-backdrop-filter:blur(24px) saturate(1.3);
backdrop-filter:blur(24px) saturate(1.3);box-shadow:%(shadow)s;opacity:0;transform-origin:50%% 50%%}
.saved .mask{display:block;overflow:hidden;padding:4px 6px 10px}
.saved .line{display:block}
.saved .txt{display:block;font-size:116px;font-weight:800;letter-spacing:-.035em;line-height:1.02;color:%(save)s}
.saved .ul{display:block;height:9px;margin:12px 6px 0;border-radius:5px;background:%(save)s;
transform-origin:0 50%%;transform:scaleX(0)}
#end{position:absolute;left:0;right:0;top:40px;text-align:center;opacity:0}
.lockup{display:inline-flex;align-items:center;gap:22px;font-size:76px;font-weight:800;letter-spacing:-.03em;line-height:1}
.lockup .mk{width:92px;height:92px;color:%(ink)s}.lockup .up{color:%(acc)s}
.end-line{margin-top:28px;font-size:56px;font-weight:750;letter-spacing:-.02em;line-height:1.1}
.end-line{color:%(ink)s}
#fade{position:absolute;inset:0;background:%(bg)s;opacity:0;pointer-events:none}
"""

# Everything is a pure function of t (seconds into the loop): seek(t) sets every
# style from scratch, so a frame never depends on the one before it. That is what
# lets record_hero step through frames exactly, and ?t= freeze any moment.
JS = r"""
const $=id=>document.getElementById(id);
const E={io:x=>x<.5?4*x*x*x:1-Math.pow(-2*x+2,3)/2,out:x=>1-Math.pow(1-x,3),lin:x=>x,
  back:x=>1+2.70158*Math.pow(x-1,3)+1.70158*Math.pow(x-1,2)};
function K(t,keys,e){e=E[e||'io'];if(t<=keys[0][0])return keys[0][1];
  for(let i=1;i<keys.length;i++){if(t<=keys[i][0]){const[t0,v0]=keys[i-1],[t1,v1]=keys[i];
    return v0+(v1-v0)*e((t-t0)/(t1-t0));}}return keys[keys.length-1][1];}
const W=(t,a,b,fi,fo)=>K(t,[[a-fi,0],[a,1],[b,1],[b+fo,0]],'out');   // window: fade in/out
const PANE={term:{x:48,y:170,w:780,h:710},dash:{x:860,y:170,w:692,h:710}},DK=692/840;
const VH=PANE.dash.h/DK;                     // dashboard css px visible in the pane
const S=DATA.steps,NS=S.length,LH=DATA.lh,ROW0=56,CAP=Math.floor((PANE.term.h-ROW0)/LH);
const TS=k=>DATA.t0+k*DATA.stepSecs;         // start of fix k (0-based)
const T_FINAL=TS(NS),T_END=T_FINAL+.95,FADE=DURATION-.45;
const WX0=PANE.term.x-8,WX1=PANE.dash.x+PANE.dash.w+8;   // the wipe's sweep, both panes
// Inside a step, seconds from its start: push in on Copy, tap, pull out while the fix
// is pasted and run, host-headroom runs again, ONE wipe across both panes shows the
// new run (the tool does not live-update), then what the fix saved lands and flies
// into its tile.
const U={lit:.05,pushIn:.1,pushed:.9,tap:1.15,pullOut:1.7,back:2.4,paste:1.9,run:2.4,
  wipe:3.05,wipeEnd:3.85,settle:3.85,save:3.95,under:4.35,fly:5.25,flyEnd:5.75,pulse:5.7,bump:5.85,capOut:6.1};
let M={};

function type(el,t0,per,t){const cmd=el.dataset.cmd;const n=Math.max(0,Math.min(cmd.length,Math.floor((t-t0)/per)));
  el.textContent=t<t0?'':cmd.slice(0,n);return n>=cmd.length;}
function cursor(row,on,t){const c=row.querySelector('.cur');c.style.opacity=on&&(Math.floor(t*2.4)%2===0)?1:0;}
function rectIn(el,sy){const r=el.getBoundingClientRect();     // stage coords, camera at rest
  return {x:PANE.dash.x+r.left*DK,y:PANE.dash.y+(r.top-(sy||0))*DK,w:r.width*DK,h:r.height*DK,top:r.top,el};}
function doc(k){return $('d'+k).contentDocument;}
function need(el,what){if(!el)throw new Error(what);return el;}
const wipeOf=k=>K(t_,[[TS(k)+U.wipe,0],[TS(k)+U.wipeEnd,1]]);   // global sweep 0..1 of step k
let t_=0;
// How far the sweep of step k has crossed a pane, 0..1.
function crossed(k,p){const x=WX0+(WX1-WX0)*wipeOf(k);return Math.max(0,Math.min(1,(x-p.x)/p.w));}

function measure(){
  M.title=$('title').getBoundingClientRect();
  M.v=[];for(let k=0;k<=NS;k++){const el=need($('s'+k+'-verdict'),'no verdict row in screen '+k);
    M.v.push({x:PANE.term.x+24,y:PANE.term.y+el.offsetTop,w:el.scrollWidth,h:LH,el});}
  M.dv=[];for(let k=0;k<=NS;k++)M.dv.push(rectIn(need(doc(k).querySelector('.verdict'),'no verdict in page '+k)));
  M.steps=S.map((s,k)=>{const d=doc(k),n=doc(k+1);
    // The fix the terminal pastes is the one whose Copy button gets tapped, at any severity.
    const cp=need([...d.querySelectorAll('.cp')].find(b=>b.dataset.cmd===s.fix),'page '+k+' has no Copy button for: '+s.fix);
    const lab=cp.querySelector('span');lab.textContent='Copied';     // size for "Copied" up front,
    cp.style.minWidth=cp.getBoundingClientRect().width+'px';lab.textContent='Copy';   // so no reflow
    const todo=cp.closest('.todo'),tr=todo.getBoundingClientRect();
    const docH=d.documentElement.scrollHeight;
    const sy=Math.max(0,Math.min(docH-VH,tr.top+tr.height/2-VH*.5));   // scroll so the fix shows
    const nt=[...n.querySelectorAll('.tile')];
    const byLabel=l=>nt.find(t=>t.querySelector('.k').textContent===l);   // pair tiles by label
    const tile=s.savedTile==null?null:need(byLabel(s.savedTile),'page '+(k+1)+' has no tile '+s.savedTile);
    return {sy,cp:rectIn(cp,sy),todo:rectIn(todo,sy),label:lab,btn:cp,
      to:tile?rectIn(tile.querySelector('.v')):null,toV:tile?tile.querySelector('.v'):null,
      settle:s.settle.map(([l,w0,w1])=>({bar:need(byLabel(l),'no tile '+l).querySelector('.meter i'),w0,w1})),
      verdict:n.querySelector('.verdict b')};});
  document.querySelectorAll('.saved').forEach(el=>{el.dataset.w=el.offsetWidth;el.dataset.h=el.offsetHeight;});
}

function ring(id,r,pad,o,s){const py=id==='ring-t'?2:pad;
  const el=$(id);el.setAttribute('x',r.x-pad);el.setAttribute('y',r.y-py);
  el.setAttribute('width',r.w+2*pad);el.setAttribute('height',r.h+2*py);el.style.opacity=o;
  el.style.transformOrigin=(r.x+r.w/2)+'px '+(r.y+r.h/2)+'px';el.style.transform='scale('+s+')';}
function link(a,b,o){const L=$('link');const ax=a.x+a.w+10,ay=a.y+a.h/2,bx=b.x-8,by=b.y+b.h/2;
  L.setAttribute('d','M'+ax+' '+ay+' C'+(ax+120)+' '+ay+' '+(bx-120)+' '+by+' '+bx+' '+by);L.style.opacity=o;}

function seek(t){
  t=((t%DURATION)+DURATION)%DURATION;t_=t;
  // ---- Beat 1 (0-2.8): the question, big, flies into the terminal and becomes the command.
  const tx=K(t,[[3.6,362],[4.25,0]]);
  const term=$('term');
  term.style.opacity=K(t,[[1.05,0],[1.5,1]]);
  term.style.transform='translate('+tx+'px,'+K(t,[[1.05,40],[1.6,0]],'out')+'px)';
  const fly=K(t,[[1.15,0],[1.85,1]]);
  const T=$('title'),tw=M.title.width,th=M.title.height;
  const homeX=800-tw/2,homeY=430-th/2,PB=2.6;
  const ds=16*PB/112,dstX=PANE.term.x+tx+24+19*PB,dstY=PANE.term.y+ROW0+LH/2-th*ds/2;
  const s=K(t,[[0,.9],[.45,1]],'out')*(1+(ds-1)*fly);
  T.style.transform='translate('+(homeX+(dstX-homeX)*fly)+'px,'+(homeY+(dstY-homeY)*fly)+'px) scale('+s+')';
  T.style.opacity=Math.min(K(t,[[0,0],[.35,1]],'out'),K(t,[[1.55,1],[1.85,0]]));
  const p0=$('s0-p0');const done0=type(p0.querySelector('.typed'),1.8,.045,t);
  cursor(p0,t>1.6&&!done0||(done0&&t<2.45),t);
  p0.style.transform='scale('+K(t,[[2.45,PB],[2.8,1]])+')';
  // ---- Terminal screens and dashboard pages. Capture k is on from the wipe that
  // revealed it until the next wipe has crossed it; later ones sit on top (DOM order).
  for(let k=0;k<=NS;k++){
    const sc=$('s'+k),f=$('d'+k);
    const tc=k===0?1:crossed(k-1,PANE.term),dc=k===0?1:crossed(k-1,PANE.dash);
    const gone=k<NS&&crossed(k,PANE.term)>=1&&crossed(k,PANE.dash)>=1;
    sc.style.opacity=tc>0&&!gone?1:0;f.style.opacity=dc>0&&!gone?1:0;
    sc.style.clipPath=k===0?'':'inset(0 '+(100-100*tc)+'% 0 0)';
    f.style.clipPath=k===0?'':'inset(0 '+(100-100*dc)+'% 0 0)';
    if(sc.style.opacity==='0')continue;
    if(k>0){const pk=$('s'+k+'-p0');pk.querySelector('.typed').textContent=pk.querySelector('.typed').dataset.cmd;cursor(pk,false,t);}
    const rows=[...sc.querySelectorAll('.row[data-n]')];
    let shown=1+rows.length;
    // screen 0 prints line by line, then its verdict pops; later screens arrive whole
    const tIn=2.95,tOut=3.75;
    rows.forEach(r=>{const n=+r.dataset.n;
      if(k>0){r.style.opacity=1;return;}
      const vis=t>=2.75+n*.012?1:0;
      const dim=r.classList.contains('verdict')?1:K(t,[[tIn-.1,1],[tIn+.1,.12],[tOut,.12],[tOut+.35,1]]);
      r.style.opacity=vis*dim;});
    if(k<NS){const st=TS(k),p1=$('s'+k+'-p1'),p2=$('s'+k+'-p2');
      p1.style.opacity=t>=st+U.paste?1:0;
      p1.querySelector('.typed').textContent=t>=st+U.paste+.2?p1.querySelector('.typed').dataset.cmd:'';
      cursor(p1,t>=st+U.paste&&t<st+U.run,t);
      p2.style.opacity=t>=st+U.run?1:0;type(p2.querySelector('.typed'),st+U.run+.1,.04,t);cursor(p2,t>=st+U.run,t);
      shown+=(t>=st+U.paste?1:0)+(t>=st+U.run?1:0);
      const fx=$('s'+k+'-fix');if(fx){const lit=K(t,[[st+U.lit,0],[st+U.lit+.3,1],[st+U.paste,1],[st+U.paste+.3,0]]);
        const tint='color-mix(in srgb,var(--acc) '+(16*lit)+'%,transparent)';
        fx.style.color=lit>.5?'var(--acc)':'';fx.style.background=tint;fx.style.boxShadow='0 0 0 6px '+tint;}}
    const scroll=Math.max(0,shown-CAP)*LH;
    sc.firstChild.style.transform='translateY('+(-scroll)+'px)';
    const v=M.v[k].el;
    if(k===0){const big=K(t,[[tIn-.15,0],[tIn+.2,1],[tOut,1],[tOut+.4,0]]),vs=1+1.5*big,vw=v.scrollWidth;
      v.style.transform='translate('+(((PANE.term.w-vw*vs)/2-24)*big)+'px,'+((PANE.term.h/2-(v.offsetTop-scroll)-LH/2)*big)+'px) scale('+vs+')';}}
  // the wipe line: one sweep across both panes
  const wl=$('wipe');wl.style.opacity=0;
  S.forEach((_,k)=>{const g=wipeOf(k);if(g>0&&g<1){wl.style.opacity=1;wl.style.left=(WX0+(WX1-WX0)*g)+'px';}});
  const dash=$('dash');
  dash.style.opacity=K(t,[[3.65,0],[4.15,1]]);
  dash.style.transform='translateX('+K(t,[[3.65,90],[4.25,0]],'out')+'px)';
  // ---- Each fix.
  let camX=800,camY=470,Z=1,sy=0;
  S.forEach((s,k)=>{const st=TS(k),m=M.steps[k],lu=t-st;
    const push=K(t,[[st+U.pushIn,0],[st+U.pushed,1],[st+U.pullOut,1],[st+U.back,0]]);
    if(lu>-1&&lu<U.back+.1){sy=m.sy*push;
      const fx=m.todo.x+m.todo.w*.55,fy=m.todo.y+m.todo.h*.5;
      camX=800+(fx-800)*push;camY=470+(fy-470)*push;Z=1+1.05*push;}
    m.label.textContent=(t>=st+U.tap+.05&&t<st+U.tap+2.05)?'Copied':'Copy';   // the page's own 2 s
    m.btn.style.transform=(t>=st+U.tap&&t<st+U.tap+.18)?'scale(.94)':'';
    // the new page's moved bars ease their last few px into place
    const se=K(t,[[st+U.settle,0],[st+U.settle+.45,1]],'out');
    m.settle.forEach(({bar,w0,w1})=>{const d=Math.sign(w1-w0)*Math.min(4,Math.abs(w1-w0));
      bar.style.width=(w1-d*(1-se))+'%';});
    // what it saved: masked slide-up, a slight overshoot, an underline sweep, a hold,
    // then it flies and shrinks into the tile that changed
    const sv=$('saved'+k);
    if(sv){const w=+sv.dataset.w,h=+sv.dataset.h,a0=st+U.save;
      const inn=K(t,[[a0,0],[a0+.5,1]],'back'),op=K(t,[[a0,0],[a0+.18,1]]);
      const slide=K(t,[[a0+.05,1],[a0+.5,0]],'out');
      const fl=K(t,[[st+U.fly,0],[st+U.flyEnd,1]]);
      const to=m.to||{x:800,y:470,w:0,h:0};
      const cx=800+(to.x+to.w/2-800)*fl,cy=470+(to.y+to.h/2-470)*fl;
      sv.style.opacity=t<a0||t>st+U.flyEnd?0:op*(fl<.65?1:1-(fl-.65)/.35);
      sv.style.transform='translate('+(cx-w/2)+'px,'+(cy-h/2)+'px) scale('+((.9+.1*inn)*(1-.88*fl))+')';
      sv.querySelector('.txt').style.transform='translateY('+(slide*105)+'%)';
      sv.querySelector('.ul').style.transform='scaleX('+K(t,[[st+U.under,0],[st+U.under+.3,1]],'out')+')';
      if(m.toV){m.toV.style.transformOrigin='0 60%';
        m.toV.style.transform='scale('+(1+.16*K(t,[[st+U.pulse,0],[st+U.pulse+.15,1],[st+U.pulse+.45,0]]))+')';}}
    $('c-step'+k).style.opacity=W(t,st+.3,st+U.capOut,.3,.25);
    $('c-step'+k).style.transform='translate(-50%,'+((1-W(t,st+.3,st+U.capOut,.3,.25))*18)+'px)';
    m.verdict.style.transformOrigin='0 50%';
    m.verdict.style.transform='scale('+(1+.16*K(t,[[st+U.bump,0],[st+U.bump+.2,1],[st+U.bump+.5,0]]))+')';});
  for(let k=0;k<=NS;k++)$('d'+k).style.transform='translateY('+(-sy*DK)+'px) scale('+DK+')';
  // tap ripple
  const rip=$('ripple');rip.style.opacity=0;
  S.forEach((s,k)=>{const rt=(t-TS(k)-U.tap)/.55,m=M.steps[k];
    if(rt>0&&rt<1){rip.setAttribute('cx',m.cp.x+m.cp.w/2);rip.setAttribute('cy',m.cp.y+m.cp.h/2);
      rip.setAttribute('r',8+52*E.out(rt));rip.style.opacity=.38*(1-rt);}});
  // the end: the camera pulls back and down under the lockup
  const endK=K(t,[[T_END,0],[T_END+.7,1]]);Z*=1-.28*endK;
  $('world').style.transform='translate('+(800-camX*Z)+'px,'+(470-camY*Z+40*endK)+'px) scale('+Z+')';
  // rings: "same answer, two views", at the start and with the final answer
  const r1=K(t,[[4.3,0],[4.6,1],[5.35,1],[5.6,0]]),r1S=K(t,[[4.3,1.15],[4.6,1]],'out');
  const r2=K(t,[[T_FINAL,0],[T_FINAL+.25,1],[T_FINAL+.7,1],[T_FINAL+.95,0]]),r2S=K(t,[[T_FINAL,1.15],[T_FINAL+.25,1]],'out');
  const fin=t>=T_FINAL-.1,vi=fin?NS:0;
  ring('ring-t',M.v[vi],8,fin?r2:r1,fin?r2S:r1S);ring('ring-d',M.dv[vi],8,fin?r2:r1,fin?r2S:r1S);
  link(M.v[vi],M.dv[vi],fin?K(t,[[T_FINAL+.1,0],[T_FINAL+.3,1],[T_FINAL+.7,1],[T_FINAL+.95,0]]):K(t,[[4.45,0],[4.7,1],[5.35,1],[5.6,0]]));
  const c=$('c-same'),o=W(t,4.2,5.4,.3,.25);c.style.opacity=o;c.style.transform='translate(-50%,'+((1-o)*18)+'px)';
  const end=$('end');const eo=K(t,[[T_END+.3,0],[T_END+.8,1]],'out');end.style.opacity=eo;
  end.style.transform='translateY('+((1-eo)*24)+'px)';
  $('fade').style.opacity=K(t,[[FADE,0],[DURATION,1]]);
}

function setTheme(){const th=document.documentElement.dataset.theme;
  for(let k=0;k<=NS;k++)doc(k).documentElement.dataset.theme=th;}
function loaded(k){const d=doc(k);return d&&d.readyState==='complete'&&d.querySelector('.verdict');}
window.heroReady=new Promise((res,rej)=>{const go=()=>{if([...Array(NS+1).keys()].every(loaded)){setTheme();
  requestAnimationFrame(()=>{try{measure();res();}catch(err){rej(err);}});}else setTimeout(go,30);};go();});
window.seek=seek;
heroReady.then(()=>{const q=new URLSearchParams(location.search);
  const fit=()=>{const k=Math.min(innerWidth/1600,innerHeight/900);if(!q.has('record')&&k<1)$('stage').style.transform='scale('+k+')';};
  fit();addEventListener('resize',fit);
  if(q.has('t')){seek(parseFloat(q.get('t')));return;}
  if(q.has('record')){seek(0);return;}
  const t0=performance.now();const loop=()=>{seek((performance.now()-t0)/1000);requestAnimationFrame(loop);};loop();},
  err=>{document.title='hero stage error: '+err.message;console.error(err);});
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--theme", default="light", choices=sorted(TOKENS))
    a = ap.parse_args(argv)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(build_stage(a.theme))
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
