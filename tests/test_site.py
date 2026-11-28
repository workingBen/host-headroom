"""site-src/build.py: the docs site in docs/ is generated, deterministic and clean."""
import copy
import glob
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
DOCS = os.path.join(ROOT, "docs")
sys.path.insert(0, ROOT)
sys.path.insert(0, SITE_SRC)

import host_headroom  # noqa: E402
from checks import CHECKS  # noqa: E402

PAGES = ("index.html", "checks.html", "results.html")

EXPORT = {
    "generated": "2026-11-25",
    "host_headroom_version": "1.0.4",
    "machines": [{
        "machine": "testbox", "environment": "linux", "status": "not yet",
        "runs": [{
            "run_id": "testbox-20261125-1", "date": "2026-11-25", "full": True,
            "result": "FAIL",
            "plants": {"big_log": "named", "render_bundle": "flagged_unnamed",
                       "test_db": "known_gap", "chrome_copy": "n/a"},
            "fit": "correct", "false_clean": False}]}],
    "totals": {"full_runs": 1, "plants_named": 1, "plants_applicable": 3,
               "false_cleans": 0},
}

# Pictographic emoji, the Dingbats that default to emoji presentation, and the
# emoji joiners. The text-style cross U+2717 and check U+2713 that the CLI prints
# in its own output are not emoji and stay allowed.
_EMOJI_RANGES = ((0x1F000, 0x1FAFF), (0x2600, 0x26FF), (0xFE0F, 0xFE0F), (0x200D, 0x200D),
                 (0x2705, 0x2705), (0x270A, 0x270B), (0x2728, 0x2728), (0x274C, 0x274C),
                 (0x274E, 0x274E), (0x2753, 0x2755), (0x2757, 0x2757), (0x2795, 0x2797),
                 (0x27B0, 0x27B0), (0x27BF, 0x27BF))
EMOJI = re.compile("[%s]" % "".join("%s-%s" % (re.escape(chr(a)), re.escape(chr(b)))
                                    for a, b in _EMOJI_RANGES))
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-][A-Za-z0-9.-]*\.[A-Za-z]{2,}")
HOME = re.compile(r"/(?:Users|home)/([A-Za-z0-9_.-]*)")


def build(out, results=None):
    cmd = [sys.executable, BUILD, "--out", out]
    if results:
        cmd += ["--results", results]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Built(unittest.TestCase):
    """Builds once into a temp folder from the committed results export."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = cls.tmp.name
        build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def built_files(self):
        """Every generated text file, plus the committed docs/ when present."""
        files = [os.path.join(self.out, p) for p in PAGES + ("site.css",)]
        files += [f for f in glob.glob(os.path.join(DOCS, "**", "*"), recursive=True)
                  if os.path.isfile(f) and f.endswith((".html", ".css", ".svg", ".json"))]
        return files


class TestChecksDocumented(unittest.TestCase):
    def test_every_check_documented(self):
        self.assertEqual(set(CHECKS), set(host_headroom.CHECK_IDS))

    def test_check_entries_have_the_documented_keys(self):
        for cid, entry in CHECKS.items():
            self.assertEqual(set(entry), {"title", "what", "why_it_matters", "fix_kind",
                                          "platforms"}, cid)
            self.assertTrue(set(entry["platforms"]) <= {"macos", "linux", "container"})

    def test_config_rejects_an_unknown_disabled_id(self):
        cfg = host_headroom._build({"disabled": ["memory", "watch:Cache"]})
        self.assertEqual(cfg.disabled, {"memory", "watch:Cache"})
        with self.assertRaises(host_headroom.ConfigError) as cm:
            host_headroom._build({"disabled": ["chrome"]})
        self.assertIn("disabled", str(cm.exception))
        self.assertIn("chrome_copies", str(cm.exception))


class TestBuild(Built):
    def test_build_is_deterministic(self):
        with tempfile.TemporaryDirectory() as other:
            build(other)
            for page in PAGES + ("site.css",):
                with open(os.path.join(self.out, page), "rb") as a, \
                        open(os.path.join(other, page), "rb") as b:
                    self.assertEqual(a.read(), b.read(), page)

    def test_committed_docs_match_the_build(self):
        for page in PAGES + ("site.css", ".nojekyll"):
            self.assertTrue(os.path.exists(os.path.join(DOCS, page)), page)
        for page in PAGES + ("site.css",):
            self.assertEqual(read(os.path.join(DOCS, page)),
                             read(os.path.join(self.out, page)),
                             "%s is stale: run python3 site-src/build.py" % page)

    def test_every_page_has_a_link_preview(self):
        card = "https://workingben.github.io/host-headroom/assets/social-card.jpg"
        self.assertTrue(os.path.isfile(os.path.join(DOCS, "assets", "social-card.jpg")))
        for page in PAGES:
            html = read(os.path.join(self.out, page))
            title = re.search(r"<title>(.*?)</title>", html).group(1)
            self.assertIn('<meta property="og:title" content="%s">' % title, html)
            self.assertIn('<meta property="og:image" content="%s">' % card, html)
            self.assertIn('<meta property="og:image:width" content="1200">', html)
            self.assertIn('<meta property="og:image:height" content="630">', html)
            self.assertIn('<meta name="twitter:card" content="summary_large_image">', html)

    def test_every_check_has_a_section(self):
        html = read(os.path.join(self.out, "checks.html"))
        for cid in host_headroom.CHECK_IDS:
            self.assertIn('id="%s"' % cid, html)

    def test_local_links_and_images_exist(self):
        for page in PAGES:
            html = read(os.path.join(self.out, page))
            for ref in re.findall(r'(?:src|href|srcset|poster)="([^"#]+)', html):
                if re.match(r"[a-z]+:", ref):
                    continue
                target = ref.split("?")[0]
                where = self.out if target in PAGES + ("site.css",) else DOCS
                self.assertTrue(os.path.exists(os.path.join(where, target)),
                                "%s: %s" % (page, ref))

    def test_results_page_lists_misses(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "export.json")
            with open(src, "w") as f:
                json.dump(EXPORT, f)
            out = os.path.join(d, "out")
            build(out, src)
            html = read(os.path.join(out, "results.html"))
        self.assertIn("testbox", html)
        self.assertRegex(html, r'data-plant="render_bundle"[^>]*data-status="flagged_unnamed"')
        self.assertIn("Flagged, not named", html)
        self.assertIn("FAIL", html)

    def test_busy_worktree_reads_as_a_refusal(self):
        """It is graded by `host-headroom worktree PATH` refusing, not by a check
        naming it, so it must not read as "Named" (flagged for removal)."""
        data = copy.deepcopy(EXPORT)
        data["machines"][0]["runs"][0]["plants"]["busy_worktree"] = "named"
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "export.json")
            with open(src, "w") as f:
                json.dump(data, f)
            out = os.path.join(d, "out")
            build(out, src)
            html = read(os.path.join(out, "results.html"))
        self.assertIn("Busy worktree (must be refused)", html)
        cell = re.search(r'<td data-plant="busy_worktree"[^>]*>(.*?)</td>', html).group(1)
        self.assertIn("Refused, named it", cell)
        self.assertIn("refused and named the busy process", html)
        self.assertNotIn(">Named<", cell.replace("</svg>", ">"))
        self.assertIn('id="worktree-command"', html)
        self.assertIn("host-headroom worktree PATH", html)

    def test_results_page_says_what_is_still_to_come(self):
        html = read(os.path.join(self.out, "results.html"))
        self.assertIn("Linux", html)
        self.assertIn("still to come", html)

    def test_results_input_is_not_mutated(self):
        data = copy.deepcopy(EXPORT)
        import build as site_build  # noqa: E402
        site_build.render_results(data, "1.0.4")
        self.assertEqual(data, EXPORT)


class TestClean(Built):
    def test_no_private_paths_in_docs(self):
        for f in self.built_files():
            text = read(f)
            for user in HOME.findall(text):
                self.assertEqual(user, "alex", f)
            for addr in EMAIL.findall(text):
                self.assertTrue(addr.lower().startswith("noreply@")
                                or addr.lower().endswith("@users.noreply.github.com"),
                                "%s: an email address" % f)

    def test_no_emoji(self):
        for f in self.built_files():
            m = EMOJI.search(read(f))
            self.assertIsNone(m, "%s: U+%04X" % (f, ord(m.group())) if m else f)

    def test_no_external_scripts(self):
        for page in PAGES:
            html = read(os.path.join(self.out, page))
            for src in re.findall(r"<script[^>]*\ssrc=\"([^\"]*)\"", html):
                self.assertFalse(re.match(r"(https?:)?//", src), "%s: %s" % (page, src))
            for src in re.findall(r"<(?:video|source|img)[^>]*\s(?:src|poster)=\"([^\"]*)\"", html):
                self.assertFalse(re.match(r"(https?:)?//", src), "%s: %s" % (page, src))
            self.assertNotRegex(html, r"<link[^>]+href=\"(https?:)?//")
        css = read(os.path.join(self.out, "site.css"))
        self.assertNotIn("@import", css)
        self.assertNotIn("@font-face", css)
        self.assertNotRegex(css, r"url\(\s*['\"]?(https?:)?//")

    def test_base_font_size(self):
        css = read(os.path.join(self.out, "site.css"))
        body = re.search(r"(?:^|\})\s*body\s*\{([^}]*)\}", css)
        self.assertIsNotNone(body)
        size = re.search(r"font(?:-size)?\s*:[^;]*?(\d+(?:\.\d+)?)px", body.group(1))
        self.assertIsNotNone(size, "body sets no px font size")
        self.assertGreaterEqual(float(size.group(1)), 18)

    def test_no_british_spellings(self):
        words = re.compile(r"\b(colour|behaviour|labelled|grey|organise|normalise|centre)\b",
                           re.I)
        for page in PAGES:
            self.assertIsNone(words.search(read(os.path.join(self.out, page))), page)


if __name__ == "__main__":
    unittest.main()
