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

import demo_capture  # noqa: E402
import hero_stage  # noqa: E402

demo_only = unittest.skipUnless(demo_capture.raw_is_demo(), demo_capture.DEMO_ONLY)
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
        cls.names = hero_stage.step_names()
        cls.texts = [read(os.path.join(RAW, n + ".txt")) for n in cls.names]
        cls.pages = [read(os.path.join(RAW, n + ".html")) for n in cls.names]
        cls.stages = {t: hero_stage.build_stage(theme=t) for t in ("light", "dark")}

    def test_deterministic(self):
        self.assertEqual(hero_stage.build_stage(theme="light"), self.stages["light"])

    def test_the_story_runs_in_order(self):
        self.assertEqual(self.names[0], "before")
        self.assertEqual(self.names[-1], "after")
        dur = float(re.search(r"const DURATION=([\d.]+)", self.stages["light"]).group(1))
        self.assertGreaterEqual(dur, 25)
        self.assertLessEqual(dur, 30)

    def test_every_terminal_line_comes_from_the_raw_text(self):
        for theme, page in self.stages.items():
            for text in self.texts:
                for line in text.splitlines():
                    if line.strip():
                        self.assertIn(html.escape(line.rstrip(), quote=False), page, (theme, line))

    def test_the_dashboards_are_the_raw_html_unchanged(self):
        for page in self.stages.values():
            for name, doc in zip(self.names, self.pages):
                self.assertIn('srcdoc="%s"' % html.escape(doc, quote=True), page, name)

    def test_each_step_runs_one_printed_fix_that_has_a_copy_button(self):
        for k in range(len(self.names) - 1):
            fix = hero_stage.fix_run(self.texts[k], self.texts[k + 1])
            self.assertIn("$ " + fix, self.texts[k])
            self.assertIn('data-cmd="%s"' % html.escape(fix, quote=True), self.pages[k])
            self.assertNotIn('data-cmd="%s"' % html.escape(fix, quote=True), self.pages[k + 1])
        self.assertNotIn('class="cp"', self.pages[-1])

    def test_both_views_tell_the_same_story(self):
        # Generic, so it still holds once the real capture replaces the demo.
        for name, text, page in zip(self.names, self.texts, self.pages):
            lines = [ln for ln in text.splitlines() if ln.strip()]
            self.assertIn("<b>%s</b>" % html.escape(lines[1], quote=False), page, name)
            self.assertIn("<p>%s</p>" % html.escape(lines[2].strip(), quote=False), page, name)
            self.assertTrue(lines[0].startswith("host-headroom "))
            self.assertIn('<span class="meta">%s</span>' % lines[0][len("host-headroom "):],
                          html.unescape(page), name)       # same version, machine and time
            mem = re.search(r"Memory\s+([\d.]+ GB) free of", text) or re.search(
                r"Memory <small>([\d.]+ GB) free of", page)
            disk = re.search(r"Disk space\s+([\d.]+ GB) free", text) or re.search(
                r"Disk space <small>([\d.]+ GB) free", page)
            for label, _s, value, _w, _t in hero_stage.tiles(page):
                if label == "Memory free" and mem:
                    self.assertEqual("%.1f GB" % value, mem.group(1), name)
                if label == "Disk free" and disk:
                    self.assertEqual("%.1f GB" % value, disk.group(1), name)

    def test_a_fix_printed_under_two_problems_counts_once(self):
        # A stuck run whose agent exited is both a stuck test run and an orphan.
        prev = "ROOM IF\n  ! Stuck\n      $ kill 7\n  ! Orphans\n      $ kill 7\n  ! Logs\n      $ : > x\n"
        nxt = "ROOM FOR 1\n  ! Logs\n      $ : > x\n"
        self.assertEqual(hero_stage.fix_run(prev, nxt), "kill 7")
        with self.assertRaises(ValueError):
            hero_stage.fix_run(prev, "ROOM FOR 2\n")
        screen = hero_stage._screen("s0", prev, "kill 7")
        self.assertEqual(screen.count('id="s0-fix"'), 1)

    @demo_only
    def test_the_demo_steps(self):
        steps = [hero_stage.step_data(self.texts[k], self.texts[k + 1], self.pages[k],
                                      self.pages[k + 1]) for k in range(len(self.names) - 1)]
        self.assertEqual([s["fix"] for s in steps],
                         ["kill 4242", ": > /Users/alex/code/shop/log/test.log", "kill 5150"])
        self.assertEqual([s["phrase"] for s in steps],
                         ["stop the stuck test run", "empty the big logs", "stop the old dev servers"])
        self.assertEqual([[(a, k) for a, k, _ in s["saved"]] for s in steps],
                         [[("+1.2 GB", "memory")], [("+14.6 GB", "disk")], [("+0.6 GB", "memory")]])
        self.assertEqual([s["problems"] for s in steps], [4, 2, 0])

    @demo_only
    def test_meters_move_and_change_color_at_the_tools_thresholds(self):
        p = self.pages
        disk = next(m for m in hero_stage.meter_moves(p[1], p[2]) if m["label"] == "Disk free")
        self.assertEqual((disk["from"], disk["to"]), (16.2, 30.8))
        # check_disk turns green at twice the 15 GB floor: 13.8 of the 14.6 GB climb.
        self.assertEqual([st for _, st in disk["marks"]], ["warn", "ok"])
        self.assertAlmostEqual(disk["marks"][-1][0], 13.8 / 14.6, places=2)
        mem = next(m for m in hero_stage.meter_moves(p[2], p[3]) if m["label"] == "Memory free")
        self.assertEqual((mem["from"], mem["to"]), (2.7, 3.3))
        # check_memory turns green at 40% of 8 GB = 3.2 GB: 0.5 of the 0.6 GB climb.
        self.assertEqual([st for _, st in mem["marks"]], ["warn", "ok"])
        self.assertAlmostEqual(mem["marks"][-1][0], 0.5 / 0.6, places=2)
        self.assertGreater(mem["wFrom"], mem["wTo"])                  # used bar shrinks
        rows = hero_stage.row_moves(p[0], p[1])
        self.assertEqual(rows["moves"], [{"i": 2, "from": 1.9, "to": 0.7}])
        self.assertEqual(rows["gone"], [3])

    def test_savings_headings_are_big(self):
        css = self.stages["light"]
        for sel in (".saved", ".saved b"):
            m = re.search(r"%s\s*\{[^}]*font-size:\s*(\d+)px" % re.escape(sel), css)
            self.assertGreaterEqual(int(m.group(1)), 60, sel)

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
    @demo_only
    def test_raw_captures_are_the_demo_capture(self):
        # Until the real capture lands, every step comes from host-headroom's own
        # render_text and render_html, never edited by hand.
        steps = demo_capture.capture_steps()
        self.assertEqual(list(steps), hero_stage.step_names())
        for name, (text, page) in steps.items():
            self.assertEqual(read(os.path.join(RAW, name + ".txt")), text, name)
            self.assertEqual(read(os.path.join(RAW, name + ".html")), page, name)

    def test_the_demo_marker_is_there_exactly_when_raw_is_the_demo(self):
        # Without it the demo-only tests would skip on the sample and pass silently.
        steps = demo_capture.capture_steps()
        is_sample = all(read(os.path.join(RAW, n + "." + ext)) == body
                        for n, pair in steps.items() for ext, body in zip(("txt", "html"), pair)
                        if os.path.isfile(os.path.join(RAW, n + "." + ext)))
        self.assertEqual(demo_capture.raw_is_demo(), is_sample)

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
        self.assertLessEqual(os.path.getsize(gif), 9 * 1024 * 1024)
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
        if demo_capture.raw_is_demo():
            self.assertIn("Sample output on a demo Mac", readme)
        if "hero-dark.gif" in readme:
            self.assertTrue(os.path.isfile(os.path.join(SHOTS, "hero-dark.gif")))
            self.assertLessEqual(os.path.getsize(os.path.join(SHOTS, "hero-dark.gif")), 9 * 1024 * 1024)

    def test_site_hero_is_the_video_with_a_fallback(self):
        page = read(os.path.join(ROOT, "docs", "index.html"))
        video = re.search(r"<video([^>]*)>(.*?)</video>", page, re.S)
        self.assertIsNotNone(video)
        for attr in ("autoplay", "muted", "loop", "playsinline", 'poster="assets/shots/hero-poster.png"'):
            self.assertIn(attr, video.group(1))
        self.assertIn('<source src="assets/shots/hero.mp4" type="video/mp4">', video.group(2))
        self.assertIn('src="assets/shots/hero.gif"', video.group(2))
        self.assertIn("prefers-reduced-motion", page)
        if demo_capture.raw_is_demo():
            self.assertIn("Sample output on a demo Mac", page)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


if __name__ == "__main__":
    unittest.main()
