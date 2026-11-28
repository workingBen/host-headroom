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


AFTER = (
    "host-headroom 1.0 · Mac, 8 GB · Nov 25, 9:31 PM\n"
    "\n"
    "ROOM FOR 2\n"
    "  2 idle sessions, or 1 that runs its tests\n"
    "\n"
    "Nothing to fix.\n"
)
BEFORE = SAMPLE + "      $ rm -rf /Users/alex/code/shop/node_modules/.cache\n"


def group(svg, gid):
    for g in ET.fromstring(svg).iter(NS + "g"):
        if g.get("id") == gid:
            return g
    raise AssertionError("no <g id=%r>" % gid)


def body_lines(g):
    """Output lines in a run group, without the typed prompt."""
    return [content(t) for t in g.iter(NS + "text") if "prompt" not in (t.get("class") or "")]


class AnimatedSvgTest(unittest.TestCase):
    def render(self, theme="light", before=BEFORE, after=AFTER):
        return term_svg.render_animated_svg(before, after, title="host-headroom", theme=theme)

    def test_well_formed_both_themes(self):
        for theme in ("light", "dark"):
            ET.fromstring(self.render(theme))

    def test_both_runs_are_scannable_text(self):
        svg = self.render()
        body = [content(t) for t in texts(svg)]
        for line in (BEFORE + AFTER).splitlines():
            if line.strip():
                self.assertIn(line.rstrip(), body)

    def test_final_frame_is_the_static_after_run(self):
        svg = self.render()
        static = [content(t) for t in texts(term_svg.render_svg(AFTER, title="host-headroom",
                                                                 theme="light"))
                  if t.get("class") != "title"]
        self.assertEqual(body_lines(group(svg, "after")), static)
        # Without animation (reduced motion, or a viewer that ignores CSS animation)
        # the before run is hidden and the after run shows.
        self.assertIn("#before{opacity:0}", svg)
        self.assertNotIn("#after{opacity:0}", svg)

    def test_static_lines_keep_their_colors(self):
        svg = self.render()
        verdicts = [t for t in group(svg, "after").iter(NS + "text") if content(t) == "ROOM FOR 2"]
        self.assertEqual(len(verdicts), 1)
        self.assertIn("green", verdicts[0].get("class"))
        before = {content(t).strip()[:1]: t.get("class") for t in group(svg, "before").iter(NS + "text")}
        self.assertIn("red", before["✗"])

    def test_reduced_motion_shows_the_final_frame(self):
        svg = self.render()
        m = re.search(r"@media \(prefers-reduced-motion: ?reduce\)\{([^}]*\})", svg)
        self.assertIsNotNone(m)
        self.assertIn("animation:none", m.group(1))

    def test_loop_length_and_hold(self):
        svg = self.render()
        durations = {float(d) for d in re.findall(r"animation:[a-z0-9]+ ([\d.]+)s", svg)}
        self.assertEqual(len(durations), 1, durations)
        total = durations.pop()
        self.assertTrue(10 <= total <= 16, total)
        self.assertGreaterEqual(term_svg.last_hold(BEFORE, AFTER), 2.8)

    def test_verdict_lands_big_and_holds(self):
        svg = self.render()
        for run in ("b", "a"):
            land = re.search(r"@keyframes k%s1\{(.*?)\}\}" % run, svg).group(1)
            stops = re.findall(r"([\d.]+)%\{[^}]*scale\(([\d.]+)\)", land)
            total = float(re.search(r"animation:kbefore ([\d.]+)s", svg).group(1))
            big = [float(p) * total / 100 for p, s in stops if float(s) == term_svg.LAND_SCALE]
            self.assertGreaterEqual(len(big), 2, land)
            self.assertGreaterEqual(big[-1] - big[0], 0.8 - 0.01)

    def test_fix_command_is_highlighted_in_mint(self):
        svg = self.render()
        bands = [r for r in group(svg, "before").iter(NS + "rect") if "fix" in (r.get("class") or "")]
        commands = [l for l in BEFORE.splitlines() if l.lstrip().startswith("$ ")]
        self.assertEqual(len(bands), len(commands))
        self.assertGreaterEqual(len(bands), 1)
        self.assertIn("#7FD3A8", svg)

    def test_self_contained(self):
        for theme in ("light", "dark"):
            svg = self.render(theme)
            self.assertNotIn("<script", svg)
            self.assertNotIn("href", svg)
            self.assertNotIn("http", svg.replace("http://www.w3.org/2000/svg", ""))
            self.assertNotIn("@import", svg)
            self.assertLessEqual(len(svg.encode("utf-8")), 300 * 1024)

    def test_every_class_has_a_rule(self):
        svg = self.render("dark")
        css = re.search(r"<style>(.*?)</style>", svg, re.S).group(1)
        defined = set(re.findall(r"\.([a-z][a-z0-9]*)\{", css))
        used = {c for el in ET.fromstring(svg).iter() for c in (el.get("class") or "").split()}
        self.assertEqual(used - defined - {"fix", "prompt"}, set())

    def test_deterministic(self):
        self.assertEqual(self.render(), self.render())
        self.assertNotEqual(self.render("light"), self.render("dark"))

    def test_cli_animate_writes_both_themes(self):
        with tempfile.TemporaryDirectory() as d:
            b, a = os.path.join(d, "before.txt"), os.path.join(d, "after.txt")
            for p, t in ((b, BEFORE), (a, AFTER)):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(t)
            lo, da = os.path.join(d, "o-light.svg"), os.path.join(d, "o-dark.svg")
            subprocess.run([sys.executable, SCRIPT, b, lo, da, "--title", "T", "--then", a],
                           check=True)
            with open(lo, encoding="utf-8") as f:
                self.assertEqual(f.read(), term_svg.render_animated_svg(
                    BEFORE, AFTER, title="T", theme="light"))
            ET.parse(da)


if __name__ == "__main__":
    unittest.main()
