"""README.md: images exist and fit, install lines match, results come from the export."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_SRC = os.path.join(ROOT, "site-src")
BUILD = os.path.join(SITE_SRC, "build.py")
README = os.path.join(ROOT, "README.md")
RESULTS = os.path.join(ROOT, "docs", "data", "wild-results.json")
SHOTS = os.path.join(ROOT, "docs", "assets", "shots")
sys.path.insert(0, ROOT)
sys.path.insert(0, SITE_SRC)

import build as site_build  # noqa: E402
import demo_capture  # noqa: E402
import host_headroom  # noqa: E402
import term_svg  # noqa: E402
from checks import CHECKS  # noqa: E402
try:
    from test_site import EMOJI, HOME  # noqa: E402
except ImportError:  # run as tests.test_readme
    from tests.test_site import EMOJI, HOME  # noqa: E402


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class ReadmeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(README)
        with open(RESULTS, encoding="utf-8") as f:
            cls.data = json.load(f)

    def local_images(self):
        refs = re.findall(r'\b(?:src|srcset)="([^"]+)"', self.text)
        refs += re.findall(r"!\[[^\]]*\]\(([^)\s]+)", self.text)
        return [r for r in refs if not re.match(r"(https?:)?//", r)]

    def test_readme_images_exist_and_fit(self):
        refs = self.local_images()
        self.assertTrue(refs)
        for ref in refs:
            path = os.path.join(ROOT, ref)
            self.assertTrue(os.path.isfile(path), ref)
            size = os.path.getsize(path)
            if ref.endswith(".gif"):
                self.assertLessEqual(size, 9 * 1024 * 1024, ref)
            if ref.endswith(".png"):
                self.assertLessEqual(size, 300 * 1024, ref)
            if ref.endswith(".svg"):
                self.assertLessEqual(size, 300 * 1024, ref)

    def test_install_commands_match_marketplace(self):
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json"), encoding="utf-8") as f:
            market = json.load(f)
        plugin, owner = market["plugins"][0]["name"], market["name"]
        pyproject = read(os.path.join(ROOT, "pyproject.toml"))
        name = re.search(r'^name\s*=\s*"([^"]+)"', pyproject, re.M).group(1)
        self.assertIn("/plugin marketplace add workingBen/%s\n" % owner, self.text)
        self.assertIn("/plugin install %s@%s\n" % (plugin, owner), self.text)
        self.assertIn("pipx install git+https://github.com/workingBen/%s\n" % name, self.text)

    def test_results_table_matches_export(self):
        self.assertEqual(site_build.update_readme(self.text, self.data), self.text,
                         "README is out of date: run python3 site-src/build.py --readme")
        block = self.text.split("<!-- results:start -->")[1].split("<!-- results:end -->")[0]
        t = self.data["totals"]
        self.assertIn("%d of %d" % (t["plants_named"], t["plants_applicable"]), block)
        for m in self.data["machines"]:
            for run in m["runs"]:
                for plant, status in run["plants"].items():
                    if status not in ("named", "n/a"):  # misses are shown
                        self.assertIn(site_build.PLANTS[plant][0], block)
        badge = re.search(r"in_the_wild-(\d+)%2F(\d+)_named_%C2%B7_(\d+)_false", self.text)
        self.assertIsNotNone(badge)
        self.assertEqual(tuple(map(int, badge.groups())),
                         (t["plants_named"], t["plants_applicable"], t["false_cleans"]))

    def test_readme_flag_rewrites_only_the_marked_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "README.md")
            stale = ("# top\n\nkeep me\n\n<!-- results:start -->\nold\n<!-- results:end -->\n"
                     "\nkeep me too ![x](y.png)\n<!-- wild-badge:start -->old<!-- wild-badge:end -->\n")
            with open(path, "w", encoding="utf-8") as f:
                f.write(stale)
            subprocess.run([sys.executable, BUILD, "--readme", path], check=True,
                           capture_output=True)
            new = read(path)
            self.assertTrue(new.startswith("# top\n\nkeep me\n\n<!-- results:start -->\n"))
            self.assertIn("<!-- results:end -->\n\nkeep me too ![x](y.png)\n", new)
            self.assertNotIn("\nold\n", new)
            self.assertNotIn("-->old<!--", new)
            subprocess.run([sys.executable, BUILD, "--readme", path], check=True,
                           capture_output=True)
            self.assertEqual(read(path), new)  # idempotent

    def test_readme_flag_refuses_without_markers(self):
        with self.assertRaises(ValueError):
            site_build.update_readme("# no markers\n", self.data)

    def test_no_style_tags(self):
        self.assertNotRegex(self.text, r"(?i)<style")
        self.assertNotIn("class=", self.text)

    def test_every_check_is_listed(self):
        for cid in host_headroom.CHECK_IDS:
            self.assertIn("checks.html#%s" % cid, self.text, cid)
            self.assertIn(CHECKS[cid]["title"], self.text, cid)

    def test_tests_badge_does_not_claim_push_ci(self):
        badges = re.findall(r'src="([^"]*ci\.yml/badge\.svg[^"]*)"', self.text)
        self.assertEqual(len(badges), 1)
        self.assertIn("event=workflow_dispatch", badges[0])
        ci = read(os.path.join(ROOT, ".github", "workflows", "ci.yml"))
        self.assertRegex(ci, r"(?m)^on: workflow_dispatch$")

    def test_clean_text(self):
        for user in HOME.findall(self.text):
            self.assertEqual(user, "alex")
        m = EMOJI.search(self.text)
        self.assertIsNone(m, "U+%04X" % ord(m.group()) if m else "")
        self.assertIsNone(re.search(
            r"\b(colour|behaviour|labelled|grey|organise|normalise|centre|licence)\b",
            self.text, re.I))


class ShotsTest(unittest.TestCase):
    """The terminal pictures are generated from raw/*.txt, never edited by hand."""

    def raw(self, name):
        return read(os.path.join(SHOTS, "raw", name + ".txt"))

    def test_static_shots_match_raw_text(self):
        for name in ("before", "after"):
            for theme in ("light", "dark"):
                self.assertEqual(read(os.path.join(SHOTS, "verdict-%s-%s.svg" % (name, theme))),
                                 term_svg.render_svg(self.raw(name), title="host-headroom",
                                                     theme=theme), (name, theme))

    @unittest.skipUnless(demo_capture.raw_is_demo(), demo_capture.DEMO_ONLY)
    def test_raw_text_is_the_demo_capture(self):
        # Until the real capture lands, the sample comes from host-headroom's own
        # rendering, never typed by hand.
        before, after = demo_capture.capture()
        self.assertEqual(self.raw("before"), before)
        self.assertEqual(self.raw("after"), after)

    @unittest.skipUnless(demo_capture.raw_is_demo(), demo_capture.DEMO_ONLY)
    def test_sample_story_is_consistent(self):
        # The arithmetic lives in test_demo_capture; this pins the words.
        before, after = self.raw("before"), self.raw("after")
        self.assertIn("ROOM IF YOU FREE 1.2 GB", before)
        self.assertIn("1 more agent fits after: stop the stuck test run (1.2 GB)", before)
        for cmd in ("$ kill 4242", "$ : > /Users/alex/code/shop/log/test.log", "$ kill 5150"):
            self.assertIn(cmd, before)
        self.assertIn("1.5 GB free of 8 GB", before)
        self.assertIn("ROOM FOR 1", self.raw("step1"))
        self.assertIn("ROOM FOR 2", self.raw("step2"))
        self.assertIn("ROOM FOR 3", after)
        self.assertIn("Nothing to fix.", after)
        running = lambda t: [ln.split()[0] for ln in t[t.index("Running now"):].splitlines()[1:]  # noqa: E731
                             if ln.startswith("  claude")]
        self.assertEqual(running(before), running(after))

    def test_animated_shots_match_raw_text(self):
        for theme in ("light", "dark"):
            self.assertEqual(read(os.path.join(SHOTS, "verdict-animated-%s.svg" % theme)),
                             term_svg.render_animated_svg(self.raw("before"), self.raw("after"),
                                                          title="host-headroom", theme=theme),
                             theme)


if __name__ == "__main__":
    unittest.main()
