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
own), the numbers and bars counting from one page's values to the next (changing
color where host-headroom's own thresholds fall), a heading with what the fix saved
(the difference between the two pages' tiles), and the change of screens.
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
T0, STEP_SECS, END_SECS = 5.6, 5.8, 5.0
LH, ROW0 = 22, 56          # terminal line height and first row's top, px

# Stage tokens: the docs site's Ceiling palette (site-src/site.css) and the terminal
# colors the README SVGs use (term_svg.THEMES).
TOKENS = {
    "light": {"bg": "#eceef2", "surf": "#ffffff", "ink": "#1d1d1f", "mut": "#6e6e73",
              "acc": "#0071e3", "save": "#1a7f37", "shadow": "0 24px 60px rgba(29,29,31,.16)"},
    "dark": {"bg": "#0b0d10", "surf": "#1d2025", "ink": "#f5f5f7", "mut": "#a1a1a6",
             "acc": "#4ba3ff", "save": "#56d364", "shadow": "0 24px 60px rgba(0,0,0,.6)"},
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
_ROW = re.compile(r'<tr( class="kid")?><td>([^<]*)</td><td class=n>([\d.]+) GB</td>')
_PROBLEMS = re.compile(r"<h2>Problems \((\d+)\)</h2>")


def tiles(page):
    """[(label, status, GB shown, bar width %, total GB)] from a --html page."""
    return [(k, st, float(v), int(w), float(tot)) for st, k, v, w, tot in _TILE.findall(page)]


def todos(page):
    """[(problem name, its heading text, [Copy commands])] in page order."""
    out = []
    for chunk in page.split('<div class="todo ')[1:]:
        head = re.search(r"<span>(([^<:]+):[^<]*)</span></b>", chunk)
        cmds = [html.unescape(c) for c in re.findall(r'class="cp" data-cmd="([^"]*)"', chunk)]
        out.append((head.group(2), html.unescape(head.group(1)), cmds))
    return out


def problem_count(page):
    m = _PROBLEMS.search(page)
    return int(m.group(1)) if m else 0


def _tile_status(label, gb, before):
    """The status host-headroom's own checks give this tile at `gb` (None: no rule)."""
    by = {k: (v, tot) for k, _, v, _, tot in before}
    G = host_headroom.GB
    if label == "Memory free":
        swap, swap_total = by.get("Swap used", (0.0, 0.0))
        mem = host_headroom.Memory(int(by[label][1] * G), int(gb * G), int(swap_total * G),
                                   int(swap * G), None, 0)
        return host_headroom.check_memory(mem, None).status
    if label == "Disk free":
        env = host_headroom.Env("macos", "", 0, 0, 1)
        real = host_headroom.disk_free
        host_headroom.disk_free = lambda probe, env: int(gb * G)
        try:
            return host_headroom.check_disk(None, env, host_headroom._build({})).status
        finally:
            host_headroom.disk_free = real
    return None


def meter_moves(before_page, after_page):
    """The tiles whose numbers change, with where each color change falls.

    marks are [fraction of the way from the before value to the after value, status],
    taken from host-headroom's own check thresholds, so a bar turns green exactly
    where the tool would call it green."""
    b, a = tiles(before_page), tiles(after_page)
    moves = []
    for i, ((k, st0, v0, w0, _), (k1, st1, v1, w1, _)) in enumerate(zip(b, a)):
        if k != k1 or (v0, w0, st0) == (v1, w1, st1):
            continue
        marks, last = [[0, st0]], st0
        for n in range(1, 401):
            f = n / 400
            st = _tile_status(k, v0 + (v1 - v0) * f, b) if n < 400 else st1
            st = st or (st0 if f < .5 else st1)
            if st != last:
                marks.append([round(f, 4), st])
                last = st
        moves.append({"i": i, "label": k, "from": v0, "to": v1, "wFrom": w0, "wTo": w1,
                      "marks": marks})
    return moves


def row_moves(before_page, after_page):
    """Running-now rows: memory changes by index, and the rows that are gone."""
    b, a = _ROW.findall(before_page), _ROW.findall(after_page)
    agents_b = [(i, float(m)) for i, (kid, _, m) in enumerate(b) if not kid]
    agents_a = [float(m) for kid, _, m in a if not kid]
    kids_a = {name for kid, name, _ in a if kid}
    moves = [{"i": i, "from": m0, "to": m1} for (i, m0), m1 in zip(agents_b, agents_a) if m0 != m1]
    gone = [i for i, (kid, name, _) in enumerate(b) if kid and name not in kids_a]
    return {"moves": moves, "gone": gone}


def savings(before_page, after_page):
    """What the fix saved, from the two pages' own tiles: [("+1.2 GB", "memory", tile)]."""
    kinds = {"Memory free": "memory", "Disk free": "disk"}
    out = []
    for i, ((k, _, v0, _, _), (_, _, v1, _, _)) in enumerate(zip(tiles(before_page),
                                                                tiles(after_page))):
        if k in kinds and v1 > v0:
            out.append(("+%.1f GB" % (v1 - v0), kinds[k], i))
    return out


def step_data(prev_text, next_text, prev_page, next_page):
    fix = fix_run(prev_text, next_text)
    name = next(n for n, _, cmds in todos(prev_page) if fix in cmds)
    cid = next((c for c, e in CHECKS.items() if e["title"] == name), None)
    phrase = host_headroom._FIX_PHRASE.get(cid, "fix " + name.lower())
    after = {n: head for n, head, _ in todos(next_page)}
    return {
        "fix": fix, "phrase": phrase,
        "tiles": meter_moves(prev_page, next_page), "rows": row_moves(prev_page, next_page),
        "gone": [n for n, _, _ in todos(prev_page) if n not in after],
        "retext": [[n, after[n]] for n, head, _ in todos(prev_page) if n in after and after[n] != head],
        "problems": problem_count(next_page),
        "saved": savings(prev_page, next_page),
    }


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
    saved = "".join('<div class="saved" id="saved%d">%s</div>' % (k, "".join(
        '<span><b>%s</b> %s</span>' % (html.escape(amount), html.escape(kind))
        for amount, kind, _ in s["saved"])) for k, s in enumerate(steps))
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
        '</div>'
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
.saved{position:absolute;left:0;top:0;white-space:nowrap;display:flex;gap:40px;padding:26px 56px;
border-radius:36px;background:%(surf)s;box-shadow:%(shadow)s;opacity:0;transform-origin:50%% 50%%;
font-size:64px;font-weight:750;letter-spacing:-.02em;line-height:1;color:%(ink)s}
.saved b{color:%(save)s;font-size:120px;font-weight:800;letter-spacing:-.04em;margin-right:6px}
.saved span{display:flex;align-items:baseline}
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
const E={io:x=>x<.5?4*x*x*x:1-Math.pow(-2*x+2,3)/2,out:x=>1-Math.pow(1-x,3),lin:x=>x};
function K(t,keys,e){e=E[e||'io'];if(t<=keys[0][0])return keys[0][1];
  for(let i=1;i<keys.length;i++){if(t<=keys[i][0]){const[t0,v0]=keys[i-1],[t1,v1]=keys[i];
    return v0+(v1-v0)*e((t-t0)/(t1-t0));}}return keys[keys.length-1][1];}
const W=(t,a,b,fi,fo)=>K(t,[[a-fi,0],[a,1],[b,1],[b+fo,0]],'out');   // window: fade in/out
const PANE={term:{x:48,y:170,w:780,h:710},dash:{x:860,y:170,w:692,h:710}},DK=692/840;
const VH=PANE.dash.h/DK;                     // dashboard css px visible in the pane
const S=DATA.steps,NS=S.length,LH=DATA.lh,ROW0=56,CAP=Math.floor((PANE.term.h-ROW0)/LH);
const TS=k=>DATA.t0+k*DATA.stepSecs;         // start of fix k (0-based)
const T_FINAL=TS(NS),T_END=T_FINAL+.95,FADE=DURATION-.45;
// Inside a step, seconds from its start.
const U={cap:0,lit:.05,pushIn:.1,pushed:.9,tap:1.15,pullOut:1.7,back:2.4,paste:1.9,run:2.4,
  fx0:2.4,fx1:3.8,save:2.5,saveFly:3.5,saveGone:4.0,xf:3.95,clear:3.95,pop:4.3,popOut:5.0,capOut:4.4};
let M={};

function type(el,t0,per,t){const cmd=el.dataset.cmd;const n=Math.max(0,Math.min(cmd.length,Math.floor((t-t0)/per)));
  el.textContent=t<t0?'':cmd.slice(0,n);return n>=cmd.length;}
function cursor(row,on,t){const c=row.querySelector('.cur');c.style.opacity=on&&(Math.floor(t*2.4)%2===0)?1:0;}
function rectIn(el,sy){const r=el.getBoundingClientRect();     // stage coords, camera at rest
  return {x:PANE.dash.x+r.left*DK,y:PANE.dash.y+(r.top-(sy||0))*DK,w:r.width*DK,h:r.height*DK,top:r.top,el};}
function doc(k){return $('d'+k).contentDocument;}
function need(el,what){if(!el)throw new Error(what);return el;}

function measure(){
  M.title=$('title').getBoundingClientRect();
  M.v=[];for(let k=0;k<=NS;k++){const el=need($('s'+k+'-verdict'),'no verdict row in screen '+k);
    M.v.push({x:PANE.term.x+24,y:PANE.term.y+el.offsetTop,w:el.scrollWidth,h:LH,el});}
  M.dv=[];for(let k=0;k<=NS;k++)M.dv.push(rectIn(need(doc(k).querySelector('.verdict'),'no verdict in page '+k)));
  M.steps=S.map((s,k)=>{const d=doc(k);
    // The fix the terminal pastes is the one whose Copy button gets tapped, at any severity.
    const cp=need([...d.querySelectorAll('.cp')].find(b=>b.dataset.cmd===s.fix),'page '+k+' has no Copy button for: '+s.fix);
    const lab=cp.querySelector('span');lab.textContent='Copied';     // size for "Copied" up front,
    cp.style.minWidth=cp.getBoundingClientRect().width+'px';lab.textContent='Copy';   // so no reflow
    const todo=cp.closest('.todo'),tr=todo.getBoundingClientRect();
    const docH=d.documentElement.scrollHeight;
    const sy=Math.max(0,Math.min(docH-VH,tr.top+tr.height/2-VH*.5));   // scroll so the fix shows
    const tiles=[...d.querySelectorAll('.tile')],rows=[...d.querySelectorAll('table tr')].slice(1);
    const named=n=>[...d.querySelectorAll('.todo')].filter(td=>td.querySelector('b span').textContent.startsWith(n+':'));
    const nextTiles=[...doc(k+1).querySelectorAll('.tile')];
    return {sy,cp:rectIn(cp,sy),todo:rectIn(todo,sy),label:lab,btn:cp,
      tiles:s.tiles.map(m=>({m,el:tiles[m.i],v:tiles[m.i].querySelector('.v'),bar:tiles[m.i].querySelector('.meter i')})),
      rows:s.rows.moves.map(m=>({m,cell:rows[m.i].querySelector('td.n')})),goneRows:s.rows.gone.map(i=>rows[i]),
      gone:s.gone.flatMap(named),goneH:s.gone.flatMap(named).map(td=>td.offsetHeight),retext:s.retext.map(([n,txt])=>({els:named(n).map(td=>td.querySelector('b span')),txt})),
      h2:[...d.querySelectorAll('h2')].find(h=>/^Problems \(/.test(h.textContent)),
      verdict:d.querySelector('.verdict'),
      tail:[...d.querySelectorAll('h2')].filter(h=>h.textContent==='OK').concat([...d.querySelectorAll('.oks,.foot')]),
      savedTo:s.saved.length?rectIn(nextTiles[s.saved[0][2]]):null};});
  M.orig=M.steps.map(st=>({h2:st.h2?st.h2.textContent:'',retext:st.retext.map(r=>r.els.map(e=>e.textContent))}));
  document.querySelectorAll('.saved').forEach(el=>{el.dataset.w=el.offsetWidth;el.dataset.h=el.offsetHeight;});
}

function ring(id,r,pad,o,s){const py=id==='ring-t'?2:pad;
  const el=$(id);el.setAttribute('x',r.x-pad);el.setAttribute('y',r.y-py);
  el.setAttribute('width',r.w+2*pad);el.setAttribute('height',r.h+2*py);el.style.opacity=o;
  el.style.transformOrigin=(r.x+r.w/2)+'px '+(r.y+r.h/2)+'px';el.style.transform='scale('+s+')';}
function link(a,b,o){const L=$('link');const ax=a.x+a.w+10,ay=a.y+a.h/2,bx=b.x-8,by=b.y+b.h/2;
  L.setAttribute('d','M'+ax+' '+ay+' C'+(ax+120)+' '+ay+' '+(bx-120)+' '+by+' '+bx+' '+by);L.style.opacity=o;}
function status(marks,p){let st=marks[0][1];for(const[f,s]of marks)if(p>=f)st=s;return st;}
const gb=v=>v.toFixed(1)+' GB';

// The terminal verdict of screen k pops big in the middle of the pane, then settles.
function pop(k,t,tIn,tOut,scroll){const v=M.v[k].el,big=K(t,[[tIn-.15,0],[tIn+.2,1],[tOut,1],[tOut+.4,0]]);
  const vs=1+1.5*big,vw=v.scrollWidth,cy=PANE.term.h/2;
  v.style.transform='translate('+(((PANE.term.w-vw*vs)/2-24)*big)+'px,'+((cy-(v.offsetTop-scroll)-LH/2)*big)+'px) scale('+vs+')';
  return big;}

function seek(t){
  t=((t%DURATION)+DURATION)%DURATION;
  const cur=Math.max(0,Math.min(NS-1,Math.floor((t-DATA.t0)/DATA.stepSecs)));   // step in play
  const u=t-TS(cur);                                                             // its local time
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
  // ---- Terminal screens. Screen k is on from when fix k-1 ran until fix k runs.
  const on=k=>k===0?t<TS(0)+U.clear+.15:(t>=TS(k-1)+U.clear&&(k===NS||t<TS(k)+U.clear+.15));
  for(let k=0;k<=NS;k++){const sc=$('s'+k),start=k===0?2.75:TS(k-1)+U.clear+.15;
    // clear, then print: the old screen goes as the new one prints line by line
    const out=k<NS?K(t,[[TS(k)+U.clear,1],[TS(k)+U.clear+.15,0]]):1;
    sc.style.opacity=on(k)?(k===0?1:K(t,[[start-.15,0],[start,1]]))*out:0;
    if(!on(k))continue;
    if(k>0){const pk=$('s'+k+'-p0');pk.querySelector('.typed').textContent=pk.querySelector('.typed').dataset.cmd;cursor(pk,false,t);}
    const tIn=k===0?2.95:TS(k-1)+U.pop,tOut=k===0?3.75:TS(k-1)+U.popOut;
    const rows=[...sc.querySelectorAll('.row[data-n]')];
    let shown=1+rows.length;
    rows.forEach(r=>{const n=+r.dataset.n,vis=t>=start+n*.012?1:0;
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
    pop(k,t,tIn,tOut,scroll);}
  // ---- The dashboard: page k is on while screen k is.
  const dash=$('dash');
  dash.style.opacity=K(t,[[3.65,0],[4.15,1]]);
  dash.style.transform='translateX('+K(t,[[3.65,90],[4.25,0]],'out')+'px)';
  let sy=0;
  for(let k=0;k<=NS;k++){const f=$('d'+k);
    const inn=k===0?1:K(t,[[TS(k-1)+U.xf,0],[TS(k-1)+U.xf+.25,1]]);
    f.style.opacity=(k===0||t>=TS(k-1)+U.xf)&&(k===NS||t<TS(k)+U.xf+.3)?inn:0;
    f.style.zIndex=k;}
  // ---- Each fix: push in on its Copy button, tap, paste and run it, the numbers
  // move, the saving lands, then both views show the new run.
  let camX=800,camY=470,Z=1;
  S.forEach((s,k)=>{const st=TS(k),m=M.steps[k],lu=t-st;
    const push=K(t,[[st+U.pushIn,0],[st+U.pushed,1],[st+U.pullOut,1],[st+U.back,0]]);
    if(lu>-1&&lu<U.back+.1){sy=m.sy*push;
      const fx=m.todo.x+m.todo.w*.55,fy=m.todo.y+m.todo.h*.5;
      camX=800+(fx-800)*push;camY=470+(fy-470)*push;Z=1+1.05*push;}
    m.label.textContent=(t>=st+U.tap+.05&&t<st+U.tap+2.05)?'Copied':'Copy';   // the page's own 2 s
    m.btn.style.transform=(t>=st+U.tap&&t<st+U.tap+.18)?'scale(.94)':'';
    const P=K(t,[[st+U.fx0,0],[st+U.fx1,1]]);
    m.tiles.forEach(({m:d,el,v,bar})=>{const ss=status(d.marks,P);
      v.textContent=gb(d.from+(d.to-d.from)*P);bar.style.width=(d.wFrom+(d.wTo-d.wFrom)*P)+'%';
      el.className='tile '+ss;v.className='v '+ss;bar.style.background='var(--'+ss+')';});
    m.rows.forEach(({m:d,cell})=>{cell.textContent=gb(d.from+(d.to-d.from)*P);});
    // gone rows and cards fade, then fold away, so this page's layout is the next
    // page's by the time they cross-fade (no ghosts of moved content)
    const fade=K(t,[[st+U.fx0,1],[st+U.fx0+.5,0]]),col=1-K(t,[[st+U.fx0+.5,0],[st+U.fx1+.05,1]]);
    m.goneRows.forEach(r=>{r.style.opacity=fade;r.querySelectorAll('td').forEach(c=>{
      c.style.paddingTop=c.style.paddingBottom=(6*col)+'px';c.style.lineHeight=(1.5*col)+'';
      c.style.fontSize=(15*col)+'px';c.style.borderBottomWidth=col>0?'':'0';});});
    m.gone.forEach((td,i)=>{td.style.opacity=fade;td.style.overflow='hidden';
      td.style.maxHeight=(m.goneH[i]*col)+'px';td.style.marginTop=td.style.marginBottom=(10*col)+'px';
      td.style.paddingTop=td.style.paddingBottom=(12*col)+'px';td.style.borderLeftWidth=col>0?'':'0';});
    m.retext.forEach((r,j)=>r.els.forEach((e,i)=>{e.textContent=P>=.5?r.txt:M.orig[k].retext[j][i];}));
    if(m.h2)m.h2.textContent=P>=.5?'Problems ('+s.problems+')':M.orig[k].h2;
    const out=K(t,[[st+U.xf-.2,1],[st+U.xf,0]]);     // what differs on the next page leaves first
    m.verdict.style.opacity=out;m.tail.forEach(el=>{el.style.opacity=out;});
    // the saving: a big heading lands, then flies to the tile that moved
    const sv=$('saved'+k),w=+sv.dataset.w,h=+sv.dataset.h;
    const a=K(t,[[st+U.save,0],[st+U.save+.35,1]],'out'),fl=K(t,[[st+U.saveFly,0],[st+U.saveGone,1]]);
    const to=m.savedTo||{x:800,y:470,w:0,h:0};
    const cx=800+(to.x+to.w/2-800)*fl,cy=470+(to.y+to.h/2-470)*fl;
    sv.style.opacity=t<st+U.save||t>st+U.saveGone?0:a*(1-fl*fl);
    sv.style.transform='translate('+(cx-w/2)+'px,'+(cy-h/2)+'px) scale('+((1.5-.5*a)*(1-.8*fl))+')';
    $('c-step'+k).style.opacity=W(t,st+U.cap+.3,st+U.capOut,.3,.25);
    $('c-step'+k).style.transform='translate(-50%,'+((1-W(t,st+U.cap+.3,st+U.capOut,.3,.25))*18)+'px)';
    // the new page's verdict lands after the meters settle
    if(k+1<=NS){const nv=doc(k+1).querySelector('.verdict b');nv.style.transformOrigin='0 50%';
      nv.style.transform='scale('+(1+.18*K(t,[[st+U.xf+.25,0],[st+U.xf+.5,1],[st+U.xf+.9,0]]))+')';}});
  [...Array(NS+1).keys()].forEach(k=>{const f=$('d'+k);f.style.transform='translateY('+(-sy*DK)+'px) scale('+DK+')';});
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
