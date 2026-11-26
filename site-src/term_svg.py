#!/usr/bin/env python3
"""Render plain terminal text as a clean SVG for the README and docs site.

    python3 site-src/term_svg.py IN.txt OUT-light.svg OUT-dark.svg --title T
    python3 site-src/term_svg.py BEFORE.txt OUT-light.svg OUT-dark.svg --title T --then AFTER.txt

The second form writes one animated loop: BEFORE plays, a wipe, then AFTER, whose
static rendering is the final frame.

Stdlib only. The output is deterministic, uses real <text> nodes (so the privacy
scan can read them), a system monospace font stack, and no external references.
"""
import argparse
import sys
from xml.sax.saxutils import escape

FONT_SIZE = 15
CHAR_W = 9.0           # advance per column; each line is pinned to it with textLength
LINE_H = 22            # fixed line height
PAD_X = 24
PAD_TOP = 16
PAD_BOTTOM = 20
BAR_H = 40
FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace"

THEMES = {
    "light": {"win": "#ffffff", "bar": "#f1f3f5", "border": "#d0d7de", "fg": "#1f2328",
              "dim": "#656d76", "red": "#cf222e", "amber": "#9a6700", "green": "#1a7f37"},
    "dark": {"win": "#0d1117", "bar": "#161b22", "border": "#30363d", "fg": "#e6edf3",
             "dim": "#8b949e", "red": "#ff7b72", "amber": "#e3b341", "green": "#56d364"},
}
DOTS = ("#ff5f57", "#febc2e", "#28c840")
VERDICTS = (("NO ROOM", "red"), ("ROOM IF YOU FREE", "amber"), ("ROOM FOR", "green"))


def _wrap(lines, cols):
    """Hard-wrap each line at cols; returns list of (text, is_continuation)."""
    out = []
    for line in lines:
        line = line.expandtabs(4).rstrip()
        if not line:
            out.append(("", False))
            continue
        out.append((line[:cols], False))
        for i in range(cols, len(line), cols):
            out.append((line[i:i + cols], True))
    return out


def _classify(rows):
    """Class per row: header dim, verdict colored, problem markers colored."""
    classes = [""] * len(rows)
    seen_header = False
    verdict_done = False
    for i, (text, cont) in enumerate(rows):
        if cont or not text.strip():
            continue
        if not seen_header:
            seen_header = True
            classes[i] = "dim"
            continue
        if not verdict_done:
            verdict_done = True
            for prefix, color in VERDICTS:
                if text.startswith(prefix):
                    classes[i] = color
                    break
            continue
        lead = text.lstrip()[:1]
        if lead == "✗":
            classes[i] = "red"
        elif lead == "!":
            classes[i] = "amber"
    return classes


def _theme(theme):
    if theme not in THEMES:
        raise ValueError("theme must be 'light' or 'dark', got %r" % (theme,))
    return THEMES[theme]


def _rows(text, cols):
    rows = _wrap(text.splitlines(), cols)
    while rows and not rows[-1][0]:
        rows.pop()
    return rows


def _base_css(c):
    return (
        "text{font-family:%s;font-size:%dpx;fill:%s;white-space:pre}"
        ".dim{fill:%s}.red{fill:%s;font-weight:700}.amber{fill:%s;font-weight:700}"
        ".green{fill:%s;font-weight:700}"
        ".title{fill:%s;font-size:13px;text-anchor:middle}"
    ) % (FONT, FONT_SIZE, c["fg"], c["dim"], c["red"], c["amber"], c["green"], c["dim"])


def _open(c, width, height, title, css):
    """The <svg> tag, the stylesheet and the window chrome (frame, bar, dots, title)."""
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" role="img" aria-label="%s">' % (
            width, height, width, height, escape(title, {'"': "&quot;"})),
        "<style>%s</style>" % css,
        '<rect x="0.5" y="0.5" width="%d" height="%d" rx="10" fill="%s" stroke="%s"/>' % (
            width - 1, height - 1, c["win"], c["border"]),
        '<path d="M0.5 %d V10.5 a10 10 0 0 1 10 -10 H%d a10 10 0 0 1 10 10 V%d Z" '
        'fill="%s" stroke="%s"/>' % (BAR_H, width - 10.5, BAR_H, c["bar"], c["border"]),
    ]
    for n, color in enumerate(DOTS):
        out.append('<circle cx="%d" cy="%d" r="6" fill="%s"/>' % (22 + n * 20, BAR_H // 2, color))
    out.append('<text class="title" x="%s" y="%d">%s</text>' % (
        width / 2, BAR_H // 2 + 5, escape(title)))
    return out


def _row_y(i):
    return BAR_H + PAD_TOP + i * LINE_H + 16


def _line(cls, i, line):
    cls = ' class="%s"' % cls if cls else ""
    return ('<text%s x="%d" y="%d" xml:space="preserve" textLength="%s" '
            'lengthAdjust="spacing">%s</text>' % (
                cls, PAD_X, _row_y(i), round(len(line) * CHAR_W, 2), escape(line)))


def render_svg(text, *, title, theme, cols=88):
    c = _theme(theme)
    rows = _rows(text, cols)
    classes = _classify(rows)
    width = int(round(cols * CHAR_W + 2 * PAD_X))
    height = BAR_H + PAD_TOP + len(rows) * LINE_H + PAD_BOTTOM
    out = _open(c, width, height, title, _base_css(c))
    for i, (line, _cont) in enumerate(rows):
        if line:
            out.append(_line(classes[i], i, line))
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ animated
# One loop: the command types in, the verdict lands, the problems slide in one by
# one, the fix command lights up in mint; a wipe; the command runs again and the
# verdict lands green; hold; loop. CSS @keyframes only (no script, no external
# refs), so it plays where GitHub shows README SVGs through <img>. Every element's
# resting style is the final frame (before run hidden, after run shown), which is
# what prefers-reduced-motion, and anything that ignores CSS animation, shows.
MINT = "#7FD3A8"
PROMPT_ROWS = 1          # the typed "$ command" row above the output
T_BLINK = 0.4            # cursor blinks before the first keystroke
T_KEY = (0.05, 0.03)    # seconds per keystroke: first run, second run
T_OUT = 0.3              # keystroke done -> first output line
LAND_SCALE = 2.2         # the verdict first shows this big, centered in the window
LAND_IN = 0.25           # pops in
LAND_HOLD = 0.8          # held big: the one thing on screen to read
LAND_MOVE = 0.4          # then settles into its row
GAP = {"show": 0.35, "land": 0.45, "detail": LAND_IN + LAND_HOLD + LAND_MOVE + 0.05,
       "block": 0.35, "item": 0.35}
T_FIX = 0.45             # last problem -> the fix command lights up
T_READ = 0.7             # time to read the lit fix before the wipe
T_WIPE = 0.4             # each half of the wipe (in, then out)
T_LABEL = 0.8            # the covered screen names the fix being run
T_SETTLE = 0.4           # the last beat's own motion
T_HOLD = 3.0             # final frame held before the loop restarts
T_FADE = 0.25            # final frame fades out at the very end
ANIM = {  # theme -> (verdict band alpha, fix band alpha, fix text turns mint)
    "light": (0.14, 0.55, False),
    "dark": (0.22, 0.2, True),
}


def _beats(rows, classes):
    """Split one run's output into beats: [(kind, [row indices])], in reading order.

    kinds: show (header, plain blocks), land (the verdict), detail (lines under the
    verdict), item (one problem with its indented lines), fix (a "$ " command line).
    """
    beats, fixes = [], []
    i, n = 0, len(rows)
    nonblank = [k for k in range(n) if rows[k][0].strip()]
    if not nonblank:
        return beats
    head = nonblank[0]
    beats.append(("show", [head]))
    verdict = next((k for k in nonblank if k > head), None)
    if verdict is None:
        return beats
    beats.append(("land", [verdict]))
    i = verdict + 1
    detail = []
    while i < n and rows[i][0].strip():
        detail.append(i)
        i += 1
    if detail:
        beats.append(("detail", detail))
    while i < n:
        while i < n and not rows[i][0].strip():
            i += 1
        block = []
        while i < n and rows[i][0].strip():
            block.append(i)
            i += 1
        if not block:
            break
        markers = [k for k in block if not rows[k][1] and rows[k][0].lstrip()[:1] in ("✗", "!")
                   and k != block[0]]
        if not markers:
            beats.append(("block", block))
            continue
        beats.append(("block", [k for k in block if k < markers[0]]))
        for m, start in enumerate(markers):
            end = markers[m + 1] if m + 1 < len(markers) else block[-1] + 1
            beats.append(("item", [k for k in block if start <= k < end]))
    for k in range(n):
        if rows[k][0].lstrip().startswith("$ ") and not rows[k][1]:
            fixes.append(k)
    if fixes:
        beats.append(("fix", fixes))
    return beats


def _schedule(beats, start):
    """Start time of each beat; returns (times, time the last beat settles)."""
    times, t = [], start
    for n, (kind, _rows) in enumerate(beats):
        if n:
            t += T_FIX if kind == "fix" else GAP.get(kind, GAP["show"])
        times.append(t)
    return times, t + T_SETTLE


def _timeline(before_rows, after_rows, command):
    """Every moment of the loop, in seconds."""
    tl = {"cmd": len(command)}
    tl["type1"] = T_BLINK
    tl["typed1"] = T_BLINK + len(command) * T_KEY[0]
    b = _beats(before_rows, _classify(before_rows))
    tl["before"], settled = _schedule(b, tl["typed1"] + T_OUT)
    tl["wipe_in"] = settled + T_READ
    tl["covered"] = tl["wipe_in"] + T_WIPE
    tl["swap"] = tl["covered"] + T_LABEL / 2
    tl["uncover"] = tl["covered"] + T_LABEL
    tl["wipe_out"] = tl["uncover"] + T_WIPE
    tl["type2"] = tl["wipe_out"] + 0.1
    tl["typed2"] = tl["type2"] + len(command) * T_KEY[1]
    a = _beats(after_rows, _classify(after_rows))
    tl["after"], tl["settled"] = _schedule(a, tl["typed2"] + T_OUT)
    tl["total"] = round(tl["settled"] + T_HOLD + T_FADE, 2)
    return b, a, tl


def last_hold(before, after, *, cols=88, command="host-headroom"):
    """Seconds the final frame is held, fully still, before the loop restarts."""
    _b, _a, tl = _timeline(_rows(before, cols), _rows(after, cols), command)
    return round(tl["total"] - T_FADE - tl["settled"], 2)


class _Frames:
    """Collects @keyframes; each stop is (seconds, declarations[, timing function])."""

    def __init__(self, total):
        self.total = total
        self.rules = []

    def pct(self, t):
        return "%.2f%%" % (max(0.0, min(t, self.total)) / self.total * 100)

    def add(self, name, stops):
        parts = []
        for stop in stops:
            t, decl = stop[0], stop[1]
            ease = ";animation-timing-function:%s" % stop[2] if len(stop) > 2 else ""
            key = "0%" if t == 0 else "100%" if t >= self.total else self.pct(t)
            parts.append("%s{%s%s}" % (key, decl, ease))
        self.rules.append("@keyframes %s{%s}" % (name, "".join(parts)))
        return "animation:%s %.2fs linear infinite" % (name, self.total)


EASE_OUT = "cubic-bezier(.2,.9,.3,1)"


def _beat_css(fr, name, kind, t, big=None):
    hide = "opacity:0"
    if kind == "land":
        dx, dy, s = big
        at = "transform:translate(%spx,%spx) scale(%s)" % (dx, dy, s)
        pop = "transform:translate(%spx,%spx) scale(%s)" % (dx, dy, round(s * 1.15, 3))
        settle = t + LAND_IN + LAND_HOLD
        return fr.add(name, [(0, "opacity:0;" + pop),
                             (t, "opacity:0;" + pop, EASE_OUT),
                             (t + LAND_IN, "opacity:1;" + at),
                             (settle, "opacity:1;" + at, "cubic-bezier(.5,0,.2,1)"),
                             (settle + LAND_MOVE, "opacity:1;transform:none"),
                             (fr.total, "opacity:1;transform:none")])
    if kind == "item":
        return fr.add(name, [(0, "opacity:0;transform:translateX(-32px)"),
                             (t, "opacity:0;transform:translateX(-32px)", EASE_OUT),
                             (t + 0.38, "opacity:1;transform:none"),
                             (fr.total, "opacity:1;transform:none")])
    return fr.add(name, [(0, hide), (t, hide), (t + 0.15, "opacity:1"),
                         (fr.total, "opacity:1")])


def _prompt(fr, out, run, command, t_type, t_typed, t_gone, c):
    """The typed "$ command" row: text, a cover that steps right, and the cursor."""
    n = len(command)
    x0 = PAD_X + 2 * CHAR_W
    top = BAR_H + PAD_TOP
    shift = round(n * CHAR_W, 2)
    out.append('<text class="prompt" x="%d" y="%d" xml:space="preserve" textLength="%s" '
               'lengthAdjust="spacing"><tspan class="dim">$</tspan> %s</text>' % (
                   PAD_X, _row_y(0), round((n + 2) * CHAR_W, 2), escape(command)))
    steps = "steps(%d,end)" % n
    move = fr.add("k%stype" % run, [(0, "transform:none"), (t_type, "transform:none", steps),
                                    (t_typed, "transform:translateX(%spx)" % shift),
                                    (fr.total, "transform:translateX(%spx)" % shift)])
    out.append('<g class="%stype"><rect x="%s" y="%d" width="%s" height="%d" fill="%s"/>' % (
        run, x0, top, round((n + 1) * CHAR_W, 2), LINE_H, c["win"]))
    blink = [(0, "opacity:1")]
    if run == "b":  # two blinks while it waits for the first keystroke
        for k in range(1, 4):
            blink.append((t_type * k / 4 - 0.01, "opacity:%d" % (k % 2)))
            blink.append((t_type * k / 4, "opacity:%d" % (k % 2 == 0)))
        blink.append((t_type - 0.01, "opacity:0"))
    blink += [(t_type, "opacity:1"), (t_gone - 0.01, "opacity:1"), (t_gone, "opacity:0"),
              (fr.total, "opacity:0")]
    vis = fr.add("k%scur" % run, blink)
    out.append('<rect class="%scur" x="%s" y="%d" width="%s" height="18" fill="%s"/></g>' % (
        run, x0, top + 2, CHAR_W - 1, c["fg"]))
    return {"%stype" % run: move + ";transform:translateX(%spx)" % shift,
            "%scur" % run: vis + ";opacity:0"}


def _big(line, row, stage):
    """translate and scale that put a verdict line, big, in the middle of the window."""
    width, top, bottom = stage
    w = len(line) * CHAR_W
    s = round(min(LAND_SCALE, (width - 2 * PAD_X) / w), 3)
    dx = round((width - s * w) / 2 - PAD_X, 1)
    dy = round((top + bottom) / 2 - (_row_y(row) - 5), 1)
    return dx, dy, s


def _run(fr, out, run, rows, beats, times, c, theme, rule, stage):
    """One run's output rows (shifted below the prompt) with their beat animations."""
    classes = _classify(rows)
    band_a, fix_a, fix_text = ANIM[theme]
    owner, mint = {}, {}
    for n, (kind, idx) in enumerate(beats):
        for k in idx:
            if kind != "fix":
                owner[k] = n
    for n, (kind, idx) in enumerate(beats):
        name = "%s%d" % (run, n)
        t = times[n]
        if kind == "land":
            k = idx[0]
            line = rows[k][0]
            landed = t + LAND_IN + LAND_HOLD + LAND_MOVE
            rule[name + "v"] = fr.add("k%sv" % name, [
                (0, "opacity:0"), (landed - 0.1, "opacity:0"),
                (landed + 0.1, "opacity:%s" % band_a),
                (landed + 1.3, "opacity:0"), (fr.total, "opacity:0")]) + ";opacity:0"
            out.append('<rect class="%sv" x="%d" y="%d" width="%s" height="%d" rx="5" '
                       'fill="%s"/>' % (name, PAD_X - 8, _row_y(k + PROMPT_ROWS) - 16,
                                        round(len(line) * CHAR_W + 16, 2), LINE_H,
                                        c[classes[k]] if classes[k] else c["fg"]))
        if kind == "fix":
            for k in idx:
                line = rows[k][0]
                lead = len(line) - len(line.lstrip())
                out.append('<rect class="fix %s" x="%s" y="%d" width="%s" height="%d" rx="4" '
                           'fill="%s"/>' % (name, round(PAD_X + lead * CHAR_W - 6, 2),
                                            _row_y(k + PROMPT_ROWS) - 16,
                                            round((len(line) - lead) * CHAR_W + 12, 2), LINE_H,
                                            MINT))
            rule[name] = fr.add("k" + name, [
                (0, "opacity:0"), (t, "opacity:0"), (t + 0.25, "opacity:%s" % fix_a),
                (t + 0.6, "opacity:%s" % round(fix_a * 0.4, 3)),
                (t + 0.95, "opacity:%s" % fix_a), (fr.total, "opacity:%s" % fix_a)])
            if fix_text:
                mint[name] = fr.add("k%st" % name, [
                    (0, "fill:%s" % c["fg"]), (t, "fill:%s" % c["fg"]),
                    (t + 0.25, "fill:%s" % MINT), (fr.total, "fill:%s" % MINT)])
            continue
        css = _beat_css(fr, "k" + name, kind, t,
                        _big(rows[idx[0]][0], idx[0] + PROMPT_ROWS, stage)
                        if kind == "land" else None)
        if kind == "land":
            css = "transform-box:fill-box;transform-origin:0 50%;" + css
        rule[name] = css
    fix_rows = {k for kind, idx in beats if kind == "fix" for k in idx}
    fix_name = {k: "%s%d" % (run, n) for n, (kind, idx) in enumerate(beats) if kind == "fix"
                for k in idx}
    for k, (line, _cont) in enumerate(rows):
        if not line:
            continue
        cls = [classes[k]] if classes[k] else []
        if k in owner:
            cls.append("%s%d" % (run, owner[k]))
        text = _line(" ".join(cls), k + PROMPT_ROWS, line)
        if k in fix_rows and fix_text:
            # Two animations on one line: its beat's entrance, then the mint fill.
            beat = "%s%d" % (run, owner[k])
            rule[beat + "f"] = ",".join([rule[beat], mint[fix_name[k]].split(":", 1)[1]])
            text = text.replace('class="%s"' % " ".join(cls),
                                'class="%s"' % " ".join(cls[:-1] + [beat + "f"]), 1)
        out.append(text)


def _wipe_label(rows, beats, c, theme, width, height):
    """While the wipe covers the screen, it names the fix being run (the lit lines)."""
    fixes = [rows[k][0].strip() for kind, idx in beats if kind == "fix" for k in idx][:2]
    if not fixes:
        return ""
    _band, fix_a, mint_text = ANIM[theme]
    mid = BAR_H + (height - BAR_H) / 2
    top = mid - (len(fixes) + 1) * LINE_H / 2
    out = ['<text class="dim wh" x="%s" y="%d">running the printed fix</text>' % (
        width / 2, round(top + 16))]
    for n, line in enumerate(fixes):
        y = round(top + (n + 1) * LINE_H + 16 + 6)
        w = round(len(line) * CHAR_W + 12, 2)
        out.append('<rect x="%s" y="%d" width="%s" height="%d" rx="4" fill="%s" '
                   'fill-opacity="%s"/>' % (round((width - w) / 2, 2), y - 16, w, LINE_H, MINT,
                                            fix_a))
        out.append('<text class="wl" x="%s" y="%d" xml:space="preserve" textLength="%s" '
                   'lengthAdjust="spacing">%s</text>' % (
                       round((width - len(line) * CHAR_W) / 2, 2), y,
                       round(len(line) * CHAR_W, 2), escape(line)))
    return "".join(out)


def render_animated_svg(before, after, *, title, theme, cols=88, command=None):
    """Both runs in one window: before, a wipe, after, hold, loop (see above)."""
    c = _theme(theme)
    command = command or title
    before_rows, after_rows = _rows(before, cols), _rows(after, cols)
    b_beats, a_beats, tl = _timeline(before_rows, after_rows, command)
    fr = _Frames(tl["total"])
    width = int(round(cols * CHAR_W + 2 * PAD_X))
    height = BAR_H + PAD_TOP + (PROMPT_ROWS + max(len(before_rows), len(after_rows))) * LINE_H \
        + PAD_BOTTOM
    body, rule = [], {}

    total = fr.total
    shown_before = fr.add("kbefore", [(0, "opacity:1"), (tl["swap"] - 0.01, "opacity:1"),
                                      (tl["swap"], "opacity:0"), (total, "opacity:0")])
    shown_after = fr.add("kafter", [(0, "opacity:0"), (tl["swap"] - 0.01, "opacity:0"),
                                    (tl["swap"], "opacity:1"), (total - T_FADE, "opacity:1"),
                                    (total, "opacity:0")])

    body.append('<g id="before">')
    rule.update(_prompt(fr, body, "b", command, tl["type1"], tl["typed1"],
                        tl["before"][0] if tl["before"] else tl["typed1"] + T_OUT, c))
    stage = (width, BAR_H, height)
    _run(fr, body, "b", before_rows, b_beats, tl["before"], c, theme, rule, stage)
    body.append("</g>")
    body.append('<g id="after">')
    rule.update(_prompt(fr, body, "a", command, tl["type2"], tl["typed2"],
                        tl["after"][0] if tl["after"] else tl["typed2"] + T_OUT, c))
    _run(fr, body, "a", after_rows, a_beats, tl["after"], c, theme, rule, stage)
    body.append("</g>")

    off = width + 8
    wipe = fr.add("kwipe", [
        (0, "transform:translateX(-%dpx)" % off),
        (tl["wipe_in"], "transform:translateX(-%dpx)" % off, "cubic-bezier(.6,0,.4,1)"),
        (tl["covered"], "transform:none"),
        (tl["uncover"], "transform:none", "cubic-bezier(.6,0,.4,1)"),
        (tl["wipe_out"], "transform:translateX(%dpx)" % off),
        (fr.total, "transform:translateX(%dpx)" % off)])
    body.append('<clipPath id="body"><rect x="1" y="%d" width="%d" height="%d" rx="9"/>'
                '</clipPath>' % (BAR_H + 1, width - 2, height - BAR_H - 2))
    body.append('<g clip-path="url(#body)"><g class="wipe">'
                '<rect x="0" y="%d" width="%d" height="%d" fill="%s"/>'
                '<rect x="0" y="%d" width="3" height="%d" fill="%s"/>'
                '<rect x="%d" y="%d" width="3" height="%d" fill="%s"/>' % (
                    BAR_H, width, height - BAR_H, c["win"], BAR_H, height - BAR_H, MINT,
                    width - 3, BAR_H, height - BAR_H, MINT)
                + _wipe_label(before_rows, b_beats, c, theme, width, height) + "</g></g>")

    css = [_base_css(c),
           "#before{opacity:0}",
           "#before{%s}" % shown_before,
           "#after{%s}" % shown_after,
           ".wipe{%s;transform:translateX(%dpx)}" % (wipe, off),
           ".wh{text-anchor:middle}.wl{fill:%s}" % (MINT if ANIM[theme][2] else c["fg"])]
    css += [".%s{%s}" % (k, v) for k, v in rule.items()]
    css += fr.rules
    css.append("@media (prefers-reduced-motion: reduce){*{animation:none!important}}")
    out = _open(c, width, height, title, "".join(css))
    out += body
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description="Render terminal text as light and dark SVGs.")
    p.add_argument("input")
    p.add_argument("light")
    p.add_argument("dark")
    p.add_argument("--title", required=True)
    p.add_argument("--cols", type=int, default=88)
    p.add_argument("--then", metavar="AFTER",
                   help="animate: play INPUT, wipe, then AFTER (the final frame)")
    a = p.parse_args(argv)
    with open(a.input, encoding="utf-8") as f:
        text = f.read()
    after = None
    if a.then:
        with open(a.then, encoding="utf-8") as f:
            after = f.read()
    for path, theme in ((a.light, "light"), (a.dark, "dark")):
        if after is None:
            svg = render_svg(text, title=a.title, theme=theme, cols=a.cols)
        else:
            svg = render_animated_svg(text, after, title=a.title, theme=theme, cols=a.cols)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
