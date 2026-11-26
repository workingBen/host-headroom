"""site-src/term_svg.py: plain terminal text becomes a clean, scannable SVG."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "site-src", "term_svg.py")
sys.path.insert(0, os.path.join(ROOT, "site-src"))

import term_svg  # noqa: E402

NS = "{http://www.w3.org/2000/svg}"
SAMPLE = (
    "host-headroom 1.0 · Mac, 8 GB · Nov 25, 9:25 PM\n"
    "\n"
    "ROOM IF YOU FREE 1.4 GB\n"
    "  1 more agent fits after: quit Chrome (1.4 GB)\n"
    "\n"
    "Problems\n"
    "  ✗ Disk space               2.1 GB free\n"
    "  ! Memory                   1.7 GB free of 8 GB\n"
    "      $ du -sh /Users/alex/code/shop\n"
)


def texts(svg):
    return [t for t in ET.fromstring(svg).iter(NS + "text")]


def content(t):
    return "".join(t.itertext())


class TermSvgTest(unittest.TestCase):
    def render(self, text=SAMPLE, theme="light", **kw):
        return term_svg.render_svg(text, title="host-headroom", theme=theme, **kw)

    def test_escapes_markup(self):
        svg = self.render("a < b && c > d\n")
        self.assertIn("a &lt; b &amp;&amp; c &gt; d", svg)
        ET.fromstring(svg)  # still well-formed

    def test_long_lines_wrap_or_clip_at_cols(self):
        svg = self.render("x" * 300 + "\nshort\n", cols=40)
        for t in texts(svg):
            self.assertLessEqual(len(content(t)), 40)

    def test_svg_text_is_scannable(self):
        svg = self.render()
        body = [content(t) for t in texts(svg)]
        for line in SAMPLE.splitlines():
            if line.strip():
                self.assertIn(line.rstrip(), body)

    def test_no_external_refs(self):
        for theme in ("light", "dark"):
            svg = self.render(theme=theme)
            stripped = svg.replace("http://www.w3.org/2000/svg", "")
            self.assertNotIn("http", stripped)
            self.assertNotIn("@import", svg)

    def test_verdict_colors(self):
        for head, cls in (("NO ROOM", "red"), ("ROOM IF YOU FREE 1.4 GB", "amber"),
                          ("ROOM FOR 2", "green")):
            svg = self.render("host-headroom 1.0\n\n%s\n  detail\n" % head)
            hit = [t for t in texts(svg) if content(t) == head]
            self.assertEqual(len(hit), 1)
            self.assertIn(cls, hit[0].get("class"))

    def test_problem_line_colors(self):
        svg = self.render()
        by = {content(t).strip()[:1]: t.get("class") for t in texts(svg)}
        self.assertIn("red", by["✗"])
        self.assertIn("amber", by["!"])

    def test_only_first_line_after_header_is_verdict(self):
        svg = self.render("header\n\nplain line\nNO ROOM here\n")
        for t in texts(svg):
            self.assertNotIn("red", t.get("class") or "")

    def test_themes_differ_and_title_shown(self):
        light, dark = self.render(theme="light"), self.render(theme="dark")
        self.assertNotEqual(light, dark)
        self.assertIn(">host-headroom<", light)
        self.assertEqual(light.count("<circle"), 3)

    def test_deterministic_and_fixed_line_height(self):
        self.assertEqual(self.render(), self.render())
        ys = [float(t.get("y")) for t in texts(self.render()) if t.get("class", "").find("title") < 0]
        steps = {round(b - a, 3) for a, b in zip(ys, ys[1:])}
        self.assertTrue(all(s % (min(steps)) == 0 for s in steps))

    def test_bad_theme_rejected(self):
        with self.assertRaises(ValueError):
            self.render(theme="sepia")

    def test_cli_writes_both_themes(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "in.txt")
            with open(src, "w") as f:
                f.write(SAMPLE)
            lo, da = os.path.join(d, "o-light.svg"), os.path.join(d, "o-dark.svg")
            subprocess.run([sys.executable, SCRIPT, src, lo, da, "--title", "T"], check=True)
            for p in (lo, da):
                ET.parse(p)
            with open(lo) as f:
                light = f.read()
            with open(da) as f:
                dark = f.read()
            self.assertNotEqual(light, dark)
            self.assertTrue(re.search(r">T<", light))


if __name__ == "__main__":
    unittest.main()
