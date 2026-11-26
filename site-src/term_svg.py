#!/usr/bin/env python3
"""Render plain terminal text as a clean SVG for the README and docs site.

    python3 site-src/term_svg.py IN.txt OUT-light.svg OUT-dark.svg --title T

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


def render_svg(text, *, title, theme, cols=88):
    if theme not in THEMES:
        raise ValueError("theme must be 'light' or 'dark', got %r" % (theme,))
    c = THEMES[theme]
    rows = _wrap(text.splitlines(), cols)
    while rows and not rows[-1][0]:
        rows.pop()
    classes = _classify(rows)
    width = int(round(cols * CHAR_W + 2 * PAD_X))
    height = BAR_H + PAD_TOP + len(rows) * LINE_H + PAD_BOTTOM
    css = (
        "text{font-family:%s;font-size:%dpx;fill:%s;white-space:pre}"
        ".dim{fill:%s}.red{fill:%s;font-weight:700}.amber{fill:%s;font-weight:700}"
        ".green{fill:%s;font-weight:700}"
        ".title{fill:%s;font-size:13px;text-anchor:middle}"
    ) % (FONT, FONT_SIZE, c["fg"], c["dim"], c["red"], c["amber"], c["green"], c["dim"])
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
    for i, (line, _cont) in enumerate(rows):
        if not line:
            continue
        y = BAR_H + PAD_TOP + i * LINE_H + 16
        cls = ' class="%s"' % classes[i] if classes[i] else ""
        out.append('<text%s x="%d" y="%d" xml:space="preserve" textLength="%s" '
                   'lengthAdjust="spacing">%s</text>' % (
                       cls, PAD_X, y, round(len(line) * CHAR_W, 2), escape(line)))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description="Render terminal text as light and dark SVGs.")
    p.add_argument("input")
    p.add_argument("light")
    p.add_argument("dark")
    p.add_argument("--title", required=True)
    p.add_argument("--cols", type=int, default=88)
    a = p.parse_args(argv)
    with open(a.input, encoding="utf-8") as f:
        text = f.read()
    for path, theme in ((a.light, "light"), (a.dark, "dark")):
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_svg(text, title=a.title, theme=theme, cols=a.cols))
    return 0


if __name__ == "__main__":
    sys.exit(main())
