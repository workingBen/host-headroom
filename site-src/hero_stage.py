#!/usr/bin/env python3
"""Write the 1600x900 animated hero stage: the terminal and the web dashboard, side by side.

    python3 site-src/hero_stage.py OUT.html [--theme light|dark]

Open OUT.html in a browser to watch it loop; add ?t=4.6 to freeze one moment.
site-src/record_hero.py turns it into hero.gif / hero.mp4.

Nothing on the stage is typed by hand. The terminal pane is docs/assets/shots/raw/
before.txt and after.txt (what `host-headroom` printed), colored by term_svg's own
rules, and the fix it runs is the `$ ` line in before.txt. The dashboard pane is
raw/before.html and raw/after.html (what `host-headroom --html` wrote for the same
readings), embedded unchanged in iframes. The script only moves things around:
camera, captions, the tap on Copy (whose "Copied" label is the page's own) and a
wipe from before to after.
"""
import argparse
import html
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, "docs", "assets", "shots", "raw")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import host_headroom  # noqa: E402
import term_svg  # noqa: E402

COMMAND = "host-headroom"
DURATION = 16.0     # one loop, seconds; the beat times live in the script below
TITLE = "Room for another agent?"
CAPTIONS = (        # (id, text); when each shows is in the script below
    ("c-same", "Same answer, two views."),
    ("c-fix", "Every problem comes with its fix."),
    ("c-run", "Run the fix. Ask again."),
)
END_LINE = "In the terminal and the web dashboard."

# Stage tokens: the docs site's Ceiling palette (site-src/site.css) and the terminal
# colors the README SVGs use (term_svg.THEMES).
TOKENS = {
    "light": {"bg": "#eceef2", "surf": "#ffffff", "ink": "#1d1d1f", "mut": "#6e6e73",
              "acc": "#0071e3", "shadow": "0 24px 60px rgba(29,29,31,.16)"},
    "dark": {"bg": "#0b0d10", "surf": "#1d2025", "ink": "#f5f5f7", "mut": "#a1a1a6",
             "acc": "#4ba3ff", "shadow": "0 24px 60px rgba(0,0,0,.6)"},
}


def read(name):
    with open(os.path.join(RAW, name), encoding="utf-8") as f:
        return f.read()


def fix_commands(text):
    """The commands host-headroom printed for you to run: its `$ ` lines."""
    return [ln.strip()[2:] for ln in text.splitlines() if ln.strip().startswith("$ ")]


def _row(i, text, cls="", attrs=""):
    cls = (" " + cls) if cls else ""
    return '<div class="row%s" style="top:%dpx"%s>%s</div>' % (
        cls, 60 + i * 28, attrs, html.escape(text, quote=False) or "&nbsp;")


def _prompt(i, rid, cmd):
    return ('<div class="row prompt" style="top:%dpx" id="%s"><span class="ps">$</span> '
            '<span class="typed" data-cmd="%s"></span><span class="cur"></span></div>'
            % (60 + i * 28, rid, html.escape(cmd, quote=True)))


def _screen(sid, text, prompts_after):
    """One terminal screen: `$ host-headroom`, its output, then the next prompts."""
    rows = term_svg._rows(text, 88)
    classes = term_svg._classify(rows)
    verdict = next(i for i, c in enumerate(classes) if c in ("red", "amber", "green"))
    fixes = set(fix_commands(text))
    out = ['<div class="screen" id="%s">' % sid, _prompt(0, sid + "-p0", COMMAND)]
    for i, ((line, _cont), cls) in enumerate(zip(rows, classes)):
        attrs = ""
        if i == verdict:
            cls, attrs = cls + " verdict", ' id="%s-verdict"' % sid
        elif line.strip()[2:] in fixes and line.strip().startswith("$ "):
            cls, attrs = cls + " fixrow", ' id="%s-fix"' % sid
        out.append(_row(i + 1, line, cls, ' data-n="%d"%s' % (i, attrs)))
    for n, cmd in enumerate(prompts_after):
        out.append(_prompt(len(rows) + 1 + n, "%s-p%d" % (sid, n + 1), cmd))
    out.append("</div>")
    return "".join(out)


def build_stage(theme="light"):
    if theme not in TOKENS:
        raise ValueError("theme must be 'light' or 'dark', got %r" % (theme,))
    before, after = read("before.txt"), read("after.txt")
    fixes = fix_commands(before)
    if len(fixes) != 1:
        raise ValueError("the hero runs exactly one printed fix; before.txt has %d" % len(fixes))
    t, c = TOKENS[theme], term_svg.THEMES[theme]
    css = CSS % dict(t, win=c["win"], bar=c["bar"], border=c["border"], fg=c["fg"],
                     dim=c["dim"], red=c["red"], amber=c["amber"], green=c["green"])
    frames = "".join('<iframe id="%s" title="host-headroom --html, %s the fix" srcdoc="%s">'
                     '</iframe>' % (fid, when, html.escape(read(name), quote=True))
                     for fid, when, name in (("db", "before", "before.html"),
                                             ("da", "after", "after.html")))
    caps = "".join('<div class="cap" id="%s">%s</div>' % (cid, html.escape(text))
                   for cid, text in CAPTIONS)
    dots = "".join('<i style="background:%s"></i>' % d for d in term_svg.DOTS)
    return (
        '<!doctype html><html lang="en" data-theme="%(theme)s"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=1600">'
        '<title>host-headroom hero</title><style>%(css)s</style></head><body>'
        '<div id="stage"><div id="world">'
        '<div class="pane" id="term"><div class="tbar">%(dots)s<span>%(cmd)s</span></div>'
        '%(tb)s%(ta)s<div class="wipe" id="twipe"></div></div>'
        '<div class="pane" id="dash">%(frames)s<div class="wipe" id="dwipe"></div></div>'
        '<svg id="ov" width="1600" height="900" viewBox="0 0 1600 900" aria-hidden="true">'
        '<rect class="ring" id="ring-t" rx="14"/><rect class="ring" id="ring-d" rx="14"/>'
        '<path class="link" id="link"/><circle id="ripple" r="10"/></svg>'
        '</div>'
        '<div class="title" id="title">%(title)s</div>%(caps)s'
        '<div id="end"><div class="lockup">%(mark)s<span>%(cmd)s</span></div>'
        '<div class="end-line">%(end)s</div></div>'
        '<div id="fade"></div></div>'
        '<script>const DURATION=%(dur)s;%(js)s</script></body></html>\n'
    ) % {
        "theme": theme, "css": css, "dots": dots, "cmd": html.escape(COMMAND),
        "tb": _screen("tb", before, [fixes[0], COMMAND]), "ta": _screen("ta", after, []),
        "frames": frames, "title": html.escape(TITLE), "caps": caps,
        "mark": host_headroom._MARK, "end": html.escape(END_LINE), "dur": DURATION, "js": JS,
    }


CSS = """
*{box-sizing:border-box}
:root{--acc:%(acc)s}
html,body{margin:0;background:%(bg)s;overflow:hidden}
#stage{position:relative;width:1600px;height:900px;overflow:hidden;background:%(bg)s;color:%(ink)s;
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
-webkit-font-smoothing:antialiased;transform-origin:0 0}
#world{position:absolute;left:0;top:0;width:1600px;height:900px;transform-origin:0 0}
.pane{position:absolute;top:184px;height:672px;border-radius:16px;overflow:hidden;box-shadow:%(shadow)s}
#term{left:48px;width:780px;background:%(win)s;border:1px solid %(border)s}
#dash{left:860px;width:692px;background:%(surf)s}
.tbar{height:44px;background:%(bar)s;border-bottom:1px solid %(border)s;position:relative;
display:flex;align-items:center;gap:9px;padding-left:18px}
.tbar i{width:13px;height:13px;border-radius:50%%;display:block}
.tbar span{position:absolute;left:0;right:0;text-align:center;font-size:15px;color:%(dim)s;pointer-events:none}
.screen{position:absolute;left:0;top:0;right:0;bottom:0;background:%(win)s}
.row{position:absolute;left:28px;height:28px;line-height:28px;white-space:pre;color:%(fg)s;
font:600 18px/28px ui-monospace,SFMono-Regular,Menlo,Consolas,"DejaVu Sans Mono",monospace;transform-origin:0 50%%}
.row.dim{color:%(dim)s}.row.red{color:%(red)s;font-weight:700}.row.amber{color:%(amber)s;font-weight:700}
.row.green{color:%(green)s;font-weight:700}
.row.verdict{font-weight:800}
.row.fixrow{border-radius:6px}
.ps{color:%(acc)s;font-weight:700}
.cur{display:inline-block;width:10px;height:21px;margin-left:1px;vertical-align:-4px;background:%(fg)s}
.band{position:absolute;left:14px;right:14px;height:30px;border-radius:7px;background:%(acc)s;opacity:0}
#dash iframe{position:absolute;left:0;top:0;width:840px;height:1100px;border:0;transform-origin:0 0;
transform:scale(.8238);background:%(surf)s}
.wipe{position:absolute;top:0;bottom:0;width:10px;left:0;background:%(acc)s;opacity:0}
#ov{position:absolute;left:0;top:0;pointer-events:none;overflow:visible}
.ring{fill:none;stroke:%(acc)s;stroke-width:4;opacity:0}
.link{fill:none;stroke:%(acc)s;stroke-width:4;stroke-linecap:round;stroke-dasharray:2 12;opacity:0}
#ripple{fill:%(acc)s;opacity:0}
.title{position:absolute;left:0;top:0;white-space:nowrap;font-size:112px;font-weight:800;
letter-spacing:-.035em;line-height:1;transform-origin:0 0}
.cap{position:absolute;left:50%%;top:52px;white-space:nowrap;font-size:52px;font-weight:750;
letter-spacing:-.02em;line-height:1.15;padding:14px 38px;border-radius:999px;background:%(surf)s;
box-shadow:%(shadow)s;opacity:0}
#end{position:absolute;left:0;right:0;top:46px;text-align:center;opacity:0}
.lockup{display:inline-flex;align-items:center;gap:22px;font-size:76px;font-weight:800;letter-spacing:-.03em;line-height:1}
.lockup .mk{width:92px;height:92px;color:%(ink)s}.lockup .up{color:%(acc)s}
.end-line{margin-top:30px;font-size:56px;font-weight:750;letter-spacing:-.02em;line-height:1.1}
.end-line{color:%(ink)s}
#fade{position:absolute;inset:0;background:%(bg)s;opacity:0;pointer-events:none}
"""

# Everything is a pure function of t (seconds into the loop): seek(t) sets every
# style from scratch, so a frame never depends on the one before it. That is what
# lets record_hero step through frames exactly, and ?t= freeze any moment.
JS = r"""
const $=id=>document.getElementById(id);
const E={io:x=>x<.5?4*x*x*x:1-Math.pow(-2*x+2,3)/2,out:x=>1-Math.pow(1-x,3),lin:x=>x,
  back:x=>{const a=1.70158,b=a+1;return 1+b*Math.pow(x-1,3)+a*Math.pow(x-1,2)}};
function K(t,keys,e){e=E[e||'io'];if(t<=keys[0][0])return keys[0][1];
  for(let i=1;i<keys.length;i++){if(t<=keys[i][0]){const[t0,v0]=keys[i-1],[t1,v1]=keys[i];
    return v0+(v1-v0)*e((t-t0)/(t1-t0));}}return keys[keys.length-1][1];}
const W=(t,a,b,fi,fo)=>K(t,[[a-fi,0],[a,1],[b,1],[b+fo,0]],'out');   // window: fade in/out
const PANE={term:{x:48,y:184},dash:{x:860,y:184}},DK=.8238;
let M={};  // measured geometry, stage coords at camera rest

function type(el,t0,per,t){const cmd=el.dataset.cmd;const n=Math.max(0,Math.min(cmd.length,Math.floor((t-t0)/per)));
  el.textContent=t<t0?'':cmd.slice(0,n);return n>=cmd.length;}
function cursor(row,on,t){const c=row.querySelector('.cur');c.style.opacity=on&&(Math.floor(t*2.4)%2===0)?1:0;}
function dashRect(frame,sel){const el=$(frame).contentDocument.querySelector(sel);const r=el.getBoundingClientRect();
  return {x:PANE.dash.x+r.left*DK,y:PANE.dash.y+r.top*DK,w:r.width*DK,h:r.height*DK,el};}
function termRect(id){const el=$(id);const w=el.scrollWidth;return {x:PANE.term.x+28,y:PANE.term.y+el.offsetTop,w,h:28,el};}

function measure(){
  M.tv=termRect('tb-verdict');M.av=termRect('ta-verdict');M.tfix=termRect('tb-fix');
  M.dv=dashRect('db','.verdict');M.dav=dashRect('da','.verdict');
  M.cp=dashRect('db','.cp');M.todo=dashRect('db','.todo.warn');
  M.cpLabel=M.cp.el.querySelector('span');
  M.title=$('title').getBoundingClientRect();
  document.querySelectorAll('.cap').forEach(c=>{c.dataset.w=c.offsetWidth;});
}

function ring(id,r,pad,o,s){const py=id==='ring-t'?1:pad;   // terminal rows sit 28px apart
  const el=$(id);el.setAttribute('x',r.x-pad);el.setAttribute('y',r.y-py);
  el.setAttribute('width',r.w+2*pad);el.setAttribute('height',r.h+2*py);el.style.opacity=o;
  el.style.transformOrigin=(r.x+r.w/2)+'px '+(r.y+r.h/2)+'px';el.style.transform='scale('+s+')';}

function seek(t){
  t=((t%DURATION)+DURATION)%DURATION;
  // Beat 1 (0-2.4): the question, big, flies down into the terminal and becomes the command.
  const tx=K(t,[[3.6,362],[4.25,0]]);                     // terminal starts centered
  const term=$('term');
  term.style.opacity=K(t,[[1.05,0],[1.5,1]]);
  term.style.transform='translate('+tx+'px,'+K(t,[[1.05,40],[1.6,0]],'out')+'px)';
  const fly=K(t,[[1.15,0],[1.85,1]]);
  const T=$('title'),tw=M.title.width,th=M.title.height;
  const homeX=800-tw/2,homeY=430-th/2;
  const PB=2.4;   // the command first types header-big, then settles to terminal size
  const ds=19*PB/112,dstX=PANE.term.x+tx+28+22*PB,dstY=PANE.term.y+74-th*ds/2;
  const s=K(t,[[0,.9],[.45,1]],'out')*(1+(ds-1)*fly);
  T.style.transform='translate('+(homeX+(dstX-homeX)*fly)+'px,'+(homeY+(dstY-homeY)*fly)+'px) scale('+s+')';
  T.style.opacity=Math.min(K(t,[[0,0],[.35,1]],'out'),K(t,[[1.55,1],[1.85,0]]));
  // the command types where the question landed
  const p0=$('tb-p0');const done0=type(p0.querySelector('.typed'),1.8,.045,t);
  cursor(p0,t>1.6&&!done0||(done0&&t<2.45),t);
  p0.style.transform='scale('+K(t,[[2.45,PB],[2.8,1]])+')';
  // Beat 2 (2.4-5.4): the verdict lands big, then the dashboard says the same thing.
  const rows=[...document.querySelectorAll('#tb .row[data-n]')];
  const popIn=2.95,popOut=3.75;
  rows.forEach(r=>{const n=+r.dataset.n,on=2.75+n*.02;const shown=t>=on?1:0;
    const dim=r.classList.contains('verdict')?1:K(t,[[popIn-.1,1],[popIn+.1,.12],[popOut,.12],[popOut+.35,1]]);
    r.style.opacity=shown*dim;});
  const v=$('tb-verdict');
  const big=K(t,[[popIn-.2,0],[popIn+.15,1],[popOut,1],[popOut+.4,0]],'io');
  const vs=1+1.5*big,vw=v.scrollWidth;
  const cx=(780-vw*vs)/2-28;
  v.style.transform='translate('+(cx*big)+'px,'+((336-v.offsetTop-14)*big)+'px) scale('+vs+')';
  const dash=$('dash');
  dash.style.opacity=K(t,[[3.65,0],[4.15,1]]);
  dash.style.transform='translateX('+K(t,[[3.65,90],[4.25,0]],'out')+'px)';
  const rIn=K(t,[[4.3,0],[4.6,1],[5.45,1],[5.7,0]]),rS=K(t,[[4.3,1.15],[4.6,1]],'out');
  ring('ring-t',M.tv,10,rIn,rS);ring('ring-d',M.dv,8,rIn,rS);
  const L=$('link');const ax=M.tv.x+M.tv.w+10,ay=M.tv.y+14,bx=M.dv.x-8,by=M.dv.y+M.dv.h/2;
  L.setAttribute('d','M'+ax+' '+ay+' C'+(ax+120)+' '+ay+' '+(bx-120)+' '+by+' '+bx+' '+by);
  L.style.opacity=K(t,[[4.45,0],[4.7,1],[5.45,1],[5.7,0]]);
  // Beat 3 (5.4-8.4): the camera pushes into the dashboard's fix; tap Copy.
  const fixOn=K(t,[[5.5,0],[5.8,1],[9.0,1],[9.3,0]]);
  const fx=$('tb-fix'),tint='color-mix(in srgb,var(--acc) '+(16*fixOn)+'%,transparent)';
  fx.style.color=fixOn>.5?'var(--acc)':'';fx.style.background=tint;fx.style.boxShadow='0 0 0 7px '+tint;
  const push=K(t,[[5.75,0],[6.65,1],[7.85,1],[8.55,0]]);
  const fxp=M.todo.x+M.todo.w*.55,fyp=M.todo.y+M.todo.h*.62,S=1+1.05*push;
  const camX=(800+(fxp-800)*push),camY=(520+(fyp-520)*push);
  // Beat 5 (12.1-16): the camera pulls back and down under the end lockup.
  const endK=K(t,[[12.1,0],[12.8,1]]),Z=S*(1-.28*endK);
  const fxc=camX,fyc=camY;   // push and end never overlap, so one camera serves both
  $('world').style.transform='translate('+(800-fxc*Z)+'px,'+(520-fyc*Z+18*endK)+'px) scale('+Z+')';
  const rip=$('ripple');const rt=(t-7.0)/.55;
  if(rt>0&&rt<1){rip.setAttribute('cx',M.cp.x+M.cp.w/2);rip.setAttribute('cy',M.cp.y+M.cp.h/2);
    rip.setAttribute('r',8+52*E.out(rt));rip.style.opacity=.38*(1-rt);}else rip.style.opacity=0;
  M.cpLabel.textContent=(t>=7.05&&t<9.6)?'Copied':'Copy';   // what the page's own button says
  M.cp.el.style.transform=(t>=7.0&&t<7.18)?'scale(.94)':'';
  // Beat 4 (8.4-12.1): paste the fix, run it, ask again; both views wipe to after.
  const p1=$('tb-p1'),p2=$('tb-p2');
  p1.style.opacity=t>=8.5?1:0;p1.querySelector('.typed').textContent=t>=8.75?p1.querySelector('.typed').dataset.cmd:'';
  cursor(p1,t>=8.5&&t<9.05,t);
  p2.style.opacity=t>=9.05?1:0;const done2=type(p2.querySelector('.typed'),9.15,.04,t);cursor(p2,t>=9.05,t);
  const wipe=K(t,[[9.75,0],[10.25,1]]);
  $('ta').style.clipPath='inset(0 '+(100-100*wipe)+'% 0 0)';$('da').style.clipPath='inset(0 '+(100-100*wipe)+'% 0 0)';
  [['twipe',780],['dwipe',692]].forEach(([id,w])=>{const el=$(id);el.style.left=(w*wipe-5)+'px';el.style.opacity=wipe>0&&wipe<1?1:0;});
  $('ta-p0').querySelector('.typed').textContent=COMMAND_TEXT;cursor($('ta-p0'),false,t);
  const arows=[...document.querySelectorAll('#ta .row[data-n]')];
  const aIn=10.25,aOut=10.85;
  arows.forEach(r=>{r.style.opacity=r.classList.contains('verdict')?1:K(t,[[aIn-.1,1],[aIn+.05,.12],[aOut,.12],[aOut+.35,1]]);});
  const av=$('ta-verdict');const abig=K(t,[[aIn-.1,0],[aIn+.2,1],[aOut,1],[aOut+.4,0]]);const avs=1+1.5*abig,avw=av.scrollWidth;
  av.style.transform='translate('+(((780-avw*avs)/2-28)*abig)+'px,'+((336-av.offsetTop-14)*abig)+'px) scale('+avs+')';
  const r2=K(t,[[11.3,0],[11.55,1],[11.95,1],[12.2,0]]);
  ring('ring-t',t>9.7?M.av:M.tv,10,Math.max(rIn,r2),t>9.7?K(t,[[11.3,1.15],[11.55,1]],'out'):rS);
  ring('ring-d',t>9.7?M.dav:M.dv,8,Math.max(rIn,r2),t>9.7?K(t,[[11.3,1.15],[11.55,1]],'out'):rS);
  if(t>9.7){const ax2=M.av.x+M.av.w+10,ay2=M.av.y+14,bx2=M.dav.x-8,by2=M.dav.y+M.dav.h/2;
    L.setAttribute('d','M'+ax2+' '+ay2+' C'+(ax2+120)+' '+ay2+' '+(bx2-120)+' '+by2+' '+bx2+' '+by2);
    L.style.opacity=K(t,[[11.4,0],[11.6,1],[11.95,1],[12.2,0]]);}
  // captions: one idea per beat
  [['c-same',4.2,5.45],['c-fix',5.75,8.35],['c-run',8.6,11.95]].forEach(([id,a,b])=>{
    const c=$(id),o=W(t,a,b,.3,.25);c.style.opacity=o;
    c.style.transform='translate(-50%,'+((1-o)*18)+'px)';});
  const end=$('end');const eo=K(t,[[12.4,0],[12.9,1]],'out');end.style.opacity=eo;
  end.style.transform='translateY('+((1-eo)*24)+'px)';
  $('fade').style.opacity=K(t,[[15.55,0],[16,1]]);
}
const COMMAND_TEXT=document.querySelector('#ta-p0 .typed').dataset.cmd;

function setTheme(){const th=document.documentElement.dataset.theme;
  ['db','da'].forEach(id=>{$(id).contentDocument.documentElement.dataset.theme=th;});}
function loaded(f){const d=f.contentDocument;return d&&d.readyState==='complete'&&d.querySelector('.verdict');}
window.heroReady=new Promise(res=>{const go=()=>{if(['db','da'].every(id=>loaded($(id)))){setTheme();
  requestAnimationFrame(()=>{measure();res();});}else setTimeout(go,30);};go();});
window.seek=seek;
heroReady.then(()=>{const q=new URLSearchParams(location.search);
  const fit=()=>{const k=Math.min(innerWidth/1600,innerHeight/900);if(!q.has('record')&&k<1)$('stage').style.transform='scale('+k+')';};
  fit();addEventListener('resize',fit);
  if(q.has('t')){seek(parseFloat(q.get('t')));return;}
  if(q.has('record')){seek(0);return;}
  const t0=performance.now();const loop=()=>{seek((performance.now()-t0)/1000);requestAnimationFrame(loop);};loop();});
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
