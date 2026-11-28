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
        # 5.6 s of intro, 6.5 s per fix, 5 s of end card, whatever the number of fixes
        expected = 5.6 + 6.5 * (len(self.names) - 1) + 5
        self.assertLessEqual(abs(dur - expected), 2, (dur, expected))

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
        self.assertEqual([s["saved"] for s in steps],
                         [["+1.2 GB Memory"], ["+14.6 GB Disk"], ["+0.6 GB Memory"]])
        self.assertEqual([s["savedTile"] for s in steps], ["Memory free", "Disk free", "Memory free"])
        # after each wipe only the moved bars settle, and only the ones that moved
        self.assertEqual([[l for l, _, _ in s["settle"]] for s in steps],
                         [["Memory free"], ["Disk free"], ["Memory free"]])

    def test_the_tool_does_not_live_update_so_steps_wipe(self):
        # The old page's numbers are never animated in place: the stage writes no
        # tile values, and each step changes captures with a wipe across both panes.
        page = self.stages["light"]
        self.assertIn('id="wipe"', page)
        self.assertNotIn("v.textContent", page)
        self.assertNotIn("cell.textContent", page)

    def test_savings_heading_is_one_string_in_one_color(self):
        steps = [hero_stage.step_data(self.texts[k], self.texts[k + 1], self.pages[k],
                                      self.pages[k + 1]) for k in range(len(self.names) - 1)]
        page = self.stages["light"]
        for k, step in enumerate(steps):
            for line in step["saved"]:
                self.assertRegex(line, r"^\+\d+\.\d GB (Memory|Disk)$")   # real spaces
            if step["saved"]:
                self.assertIn(hero_stage.saved_html(k, step["saved"]), page)
            else:
                self.assertNotIn('id="saved%d"' % k, page)
        self.assertEqual(page.count('<div class="saved"'), sum(1 for s in steps if s["saved"]))
        for theme, color in (("light", "#116b33"), ("dark", "#4ade80")):
            m = re.search(r"\.saved \.txt\{([^}]*)\}", self.stages[theme])
            self.assertIsNotNone(m, theme)
            self.assertIn("color:%s" % color, m.group(1))
            self.assertGreaterEqual(int(re.search(r"font-size:(\d+)px", m.group(1)).group(1)), 96)
            self.assertGreaterEqual(int(re.search(r"font-weight:(\d+)", m.group(1)).group(1)), 750)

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


def _tile(label, gb, width, total, status="ok"):
    return ('<div class="tile %s"><div class="k">%s</div><div class="v %s">%.1f GB</div>'
            '<div class="meter" role="img"><i style="width:%d%%;background:var(--%s)"></i></div>'
            '<div class="keys">of %.1f GB</div></div>' % (status, label, status, gb, width, status, total))


def _page(*tiles):
    return '<div class="tiles">%s</div>' % "".join(_tile(*t) for t in tiles)


class SavingsTest(unittest.TestCase):
    """The real capture can free nothing, both memory and disk, or add a tile."""

    MEM0, DISK0 = ("Memory free", 2.1, 74, 8.0), ("Disk free", 16.2, 94, 256.0)

    def test_a_fix_that_saves_nothing_has_no_heading(self):
        before = after = _page(self.MEM0, self.DISK0)
        saved = hero_stage.savings(before, after)
        self.assertEqual(saved, [])
        self.assertEqual(hero_stage.saved_lines(saved), [])
        self.assertIsNone(hero_stage.saved_tile(saved))
        self.assertEqual(hero_stage.saved_html(0, []), "")
        self.assertEqual(hero_stage.settles(before, after), [])

    def test_a_fix_that_frees_both_gets_a_line_each_and_flies_to_the_larger(self):
        before = _page(self.MEM0, self.DISK0)
        after = _page(("Memory free", 3.1, 61, 8.0), ("Disk free", 18.7, 93, 256.0))
        saved = hero_stage.savings(before, after)
        self.assertEqual(hero_stage.saved_lines(saved), ["+1.0 GB Memory", "+2.5 GB Disk"])
        self.assertEqual(hero_stage.saved_tile(saved), "Disk free")
        markup = hero_stage.saved_html(1, hero_stage.saved_lines(saved))
        self.assertEqual(markup.count('<span class="line">'), 2)
        self.assertIn('<span class="line">+2.5 GB Disk</span>', markup)

    def test_tiles_pair_by_label_when_the_after_page_has_one_more(self):
        before = _page(self.MEM0, self.DISK0)
        after = _page(("Memory free", 2.1, 74, 8.0), ("Swap used", 0.5, 25, 2.0),
                      ("Disk free", 30.8, 88, 256.0))
        saved = hero_stage.savings(before, after)
        self.assertEqual(hero_stage.saved_lines(saved), ["+14.6 GB Disk"])
        self.assertEqual(hero_stage.saved_tile(saved), "Disk free")
        self.assertEqual(hero_stage.settles(before, after), [["Disk free", 94, 88]])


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
