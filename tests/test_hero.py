"""The animated hero (terminal + dashboard side by side) is built from the raw captures.

"If it's shown, it happened": every terminal line comes from raw/before.txt and
raw/after.txt, and the dashboard pane is host-headroom's own --html page for the
same readings (raw/before.html, raw/after.html), embedded unchanged.
"""
import html
import os
import re
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_SRC = os.path.join(ROOT, "site-src")
SHOTS = os.path.join(ROOT, "docs", "assets", "shots")
RAW = os.path.join(SHOTS, "raw")
sys.path.insert(0, ROOT)
sys.path.insert(0, SITE_SRC)

import hero_stage  # noqa: E402
try:
    from test_site import EMOJI, HOME  # noqa: E402
except ImportError:  # run as tests.test_hero
    from tests.test_site import EMOJI, HOME  # noqa: E402


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class StageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before, cls.after = read(os.path.join(RAW, "before.txt")), read(os.path.join(RAW, "after.txt"))
        cls.stages = {t: hero_stage.build_stage(theme=t) for t in ("light", "dark")}

    def test_deterministic(self):
        self.assertEqual(hero_stage.build_stage(theme="light"), self.stages["light"])

    def test_every_terminal_line_comes_from_the_raw_text(self):
        for theme, page in self.stages.items():
            for text in (self.before, self.after):
                for line in text.splitlines():
                    if line.strip():
                        self.assertIn(html.escape(line.rstrip(), quote=False), page, (theme, line))

    def test_the_dashboards_are_the_raw_html_unchanged(self):
        for page in self.stages.values():
            for name in ("before", "after"):
                doc = read(os.path.join(RAW, name + ".html"))
                self.assertIn('srcdoc="%s"' % html.escape(doc, quote=True), page, name)

    def test_the_fix_the_terminal_runs_is_the_dashboard_copy_button(self):
        fixes = hero_stage.fix_commands(self.before)
        self.assertIn(len(fixes), (1, 2))
        dash = read(os.path.join(RAW, "before.html"))
        for cmd in fixes:
            self.assertIn('data-cmd="%s"' % html.escape(cmd, quote=True), dash)
        self.assertNotIn('class="cp"', read(os.path.join(RAW, "after.html")))

    def test_both_views_tell_the_same_story(self):
        # Generic, so it still holds once the real capture replaces the demo.
        for name in ("before", "after"):
            text, page = read(os.path.join(RAW, name + ".txt")), read(os.path.join(RAW, name + ".html"))
            lines = [ln for ln in text.splitlines() if ln.strip()]
            self.assertIn("<b>%s</b>" % html.escape(lines[1], quote=False), page, name)
            self.assertIn("<p>%s</p>" % html.escape(lines[2].strip(), quote=False), page, name)
            self.assertTrue(lines[0].startswith("host-headroom "))
            self.assertIn('<span class="meta">%s</span>' % lines[0][len("host-headroom "):],
                          html.unescape(page), name)       # same version, machine and time
            mem = re.search(r"Memory\s+([\d.]+ GB) free of", text) or re.search(
                r"Memory <small>([\d.]+ GB) free of", page)
            for label, value, _w, _t in [(k, v, w, tot) for k, _s, v, w, tot in hero_stage.tiles(page)]:
                if label == "Memory free" and mem:
                    self.assertEqual("%.1f GB" % value, mem.group(1), name)

    def test_meters_move_and_change_color_at_the_tools_threshold(self):
        moves = hero_stage.meter_moves(read(os.path.join(RAW, "before.html")),
                                       read(os.path.join(RAW, "after.html")))
        mem = next(m for m in moves if m["i"] == 0)                  # Memory free
        self.assertEqual((mem["from"], mem["to"]), (2.1, 3.3))
        self.assertEqual(mem["marks"][0][1], "warn")
        self.assertEqual(mem["marks"][-1][1], "ok")
        # check_memory turns green at 40% of 8 GB = 3.2 GB: 1.1 of the 1.2 GB climb.
        self.assertAlmostEqual(mem["marks"][-1][0], 1.1 / 1.2, places=2)
        self.assertGreater(mem["wFrom"], mem["wTo"])                  # used bar shrinks
        rows = hero_stage.row_moves(read(os.path.join(RAW, "before.html")),
                                    read(os.path.join(RAW, "after.html")))
        self.assertEqual(rows["moves"], [{"i": 1, "from": 1.9, "to": 0.7}])
        self.assertEqual(rows["gone"], [2])

    def test_captions_are_big(self):
        css = self.stages["light"]
        for sel in (".cap", ".title", ".end-line"):
            m = re.search(r"%s\s*\{[^}]*font-size:\s*(\d+)px" % re.escape(sel), css)
            self.assertIsNotNone(m, sel)
            self.assertGreaterEqual(int(m.group(1)), 40, sel)

    def test_clean_and_self_contained(self):
        for page in self.stages.values():
            self.assertNotRegex(page, r"""(?:src|href)=["'](?:https?:)?//""")
            self.assertNotIn("@import", page)
            self.assertNotIn("@font-face", page)
            for user in HOME.findall(page):
                self.assertEqual(user, "alex")
            m = EMOJI.search(page)
            self.assertIsNone(m, "U+%04X" % ord(m.group()) if m else "")
            self.assertIsNone(re.search(r"\b(colour|behaviour|labelled|grey|centre)\b", page, re.I))


class RawHtmlTest(unittest.TestCase):
    def test_raw_html_is_the_demo_capture(self):
        # Same rule as the raw text: until the real capture lands, the dashboards
        # come from host-headroom's own render_html, never edited by hand.
        import demo_capture
        before, after = demo_capture.capture_html()
        self.assertEqual(read(os.path.join(RAW, "before.html")), before)
        self.assertEqual(read(os.path.join(RAW, "after.html")), after)

    def test_demo_disk_total_is_canned(self):
        # The demo must never show this machine's own disk size.
        import demo_capture
        before, _ = demo_capture.capture_html()
        self.assertIn("of %d GB" % demo_capture.DISK_TOTAL_GB, before)


class OutputsTest(unittest.TestCase):
    def test_gif_poster_and_mp4_exist_and_fit(self):
        gif, mp4, poster = (os.path.join(SHOTS, n) for n in ("hero.gif", "hero.mp4", "hero-poster.png"))
        for path in (gif, mp4, poster):
            self.assertTrue(os.path.isfile(path), path)
        self.assertLessEqual(os.path.getsize(gif), 5 * 1024 * 1024)
        self.assertLessEqual(os.path.getsize(poster), 300 * 1024)
        self.assertEqual(read_bytes(gif)[:6], b"GIF89a")
        self.assertIn(b"NETSCAPE2.0", read_bytes(gif)[:2048])  # loops

    @unittest.skipUnless(shutil.which("ffprobe"), "ffprobe not installed")
    def test_mp4_plays_everywhere(self):
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=codec_name,pix_fmt,width,height,color_range", "-of", "default=nw=1",
             os.path.join(SHOTS, "hero.mp4")], capture_output=True, text=True, check=True).stdout
        self.assertIn("codec_name=h264", out)
        self.assertIn("pix_fmt=yuv420p", out)
        self.assertIn("width=1600", out)
        self.assertIn("height=900", out)
        self.assertIn("color_range=tv", out)
        head = read_bytes(os.path.join(SHOTS, "hero.mp4"))[:4096]
        self.assertLess(head.find(b"moov"), head.find(b"mdat") if b"mdat" in head else 1 << 30,
                        "not faststart: moov must come before mdat")
        self.assertIn(b"moov", head)


class PlacementTest(unittest.TestCase):
    def test_readme_leads_with_the_gif(self):
        readme = read(os.path.join(ROOT, "README.md"))
        first = re.search(r'<img src="([^"]+)"[^>]*alt="([^"]+)"', readme.split("## Quick start")[0]
                          .split("<h3")[1])
        self.assertEqual(first.group(1), "docs/assets/shots/hero.gif")
        before, after = (read(os.path.join(RAW, n + ".txt")) for n in ("before", "after"))
        for text in (before, after):
            self.assertIn([ln for ln in text.splitlines() if ln.strip()][1], first.group(2))
        self.assertIn("Sample output on a demo Mac", readme)
        if "hero-dark.gif" in readme:
            self.assertTrue(os.path.isfile(os.path.join(SHOTS, "hero-dark.gif")))
            self.assertLessEqual(os.path.getsize(os.path.join(SHOTS, "hero-dark.gif")), 5 * 1024 * 1024)

    def test_site_hero_is_the_video_with_a_fallback(self):
        page = read(os.path.join(ROOT, "docs", "index.html"))
        video = re.search(r"<video([^>]*)>(.*?)</video>", page, re.S)
        self.assertIsNotNone(video)
        for attr in ("autoplay", "muted", "loop", "playsinline", 'poster="assets/shots/hero-poster.png"'):
            self.assertIn(attr, video.group(1))
        self.assertIn('<source src="assets/shots/hero.mp4" type="video/mp4">', video.group(2))
        self.assertIn('src="assets/shots/hero.gif"', video.group(2))
        self.assertIn("prefers-reduced-motion", page)
        self.assertIn("Sample output on a demo Mac", page)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


if __name__ == "__main__":
    unittest.main()
