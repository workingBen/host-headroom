"""The sample story adds up: after = before + exactly what the printed fixes free.

The demo readings come from host-headroom's own readings() on canned process rows
(site-src/demo_capture.py). These tests hold the story to the tool's own numbers,
so a reader doing the arithmetic on the README hero never catches it out.
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "site-src"))

import demo_capture  # noqa: E402
import host_headroom as hh  # noqa: E402


def gb1(n):
    return float(hh._gb1(n))


class StoryAddsUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before, cls.after = demo_capture.capture_readings()
        cls.fixes = [c for c in cls.before["checks"]
                     if c["status"] in ("red", "warn") and c["cmd"]]

    def test_one_or_two_fixes(self):
        self.assertIn(len(self.fixes), (1, 2))

    def test_memory_rises_by_exactly_what_the_fixes_free(self):
        freed = sum(n for c in self.fixes if c["frees_kind"] == "memory"
                    for n in (c["frees_pids"].values() or [c["frees"]]))
        b, a = self.before["memory"]["available"], self.after["memory"]["available"]
        self.assertGreater(freed, 0)
        self.assertEqual(a, b + freed)
        self.assertAlmostEqual(gb1(a), gb1(b) + gb1(freed), places=6)   # as displayed

    def test_disk_rises_by_exactly_what_the_fixes_free(self):
        freed = sum(c["frees"] for c in self.fixes if c["frees_kind"] == "disk")
        self.assertEqual(self.after["disk"]["free"], self.before["disk"]["free"] + freed)
        self.assertEqual(self.after["disk"]["total"], demo_capture.DISK_TOTAL_GB * hh.GB)

    def test_killed_process_leaves_running_now(self):
        killed = {int(p) for c in self.fixes for p in re.findall(r"\bkill (\d+)", c["cmd"])}
        self.assertTrue(killed)
        runs = lambda r: {t["root"]["pid"] for a in r["agents"] for t in a["test_runs"]}  # noqa: E731
        self.assertTrue(killed <= runs(self.before))
        self.assertFalse(killed & runs(self.after))
        agents = lambda r: [(a["proc"]["pid"], a["proc"]["rss"]) for a in r["agents"]]  # noqa: E731
        self.assertEqual(agents(self.before), agents(self.after))

    def test_problem_count_drops_and_the_verdict_follows(self):
        bad = lambda r: [c["id"] for c in r["checks"] if c["status"] in ("red", "warn")]  # noqa: E731
        self.assertLess(len(bad(self.after)), len(bad(self.before)))
        for c in self.fixes:
            self.assertNotIn(c["id"], bad(self.after))
        vb, va = self.before["verdict"], self.after["verdict"]
        self.assertEqual(vb["kind"], "room_if")
        self.assertEqual(va["kind"], "room")
        self.assertEqual(vb["needs"], [c["id"] for c in self.fixes])
        self.assertEqual(vb["fits_after"], va["idle_fit"])   # "N more fit after" comes true

    def test_the_demo_machine(self):
        for r in (self.before, self.after):
            self.assertEqual(r["env"]["mem_total"], 8 * hh.GB)
            self.assertEqual(r["disk"]["total"], 256 * hh.GB)


if __name__ == "__main__":
    unittest.main()
