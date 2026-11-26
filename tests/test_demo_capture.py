"""The sample story adds up: each step = the step before + exactly what its fix frees.

The demo readings come from host-headroom's own readings() on canned process rows
(site-src/demo_capture.py). These tests hold every step of the story to the tool's
own numbers, so a reader doing the arithmetic on the README hero never catches it out.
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

RAW = os.path.join(ROOT, "docs", "assets", "shots", "raw")


def gb1(n):
    return float(hh._gb1(n))


def bad(r):
    return [c for c in r["checks"] if c["status"] in ("red", "warn")]


def printed(r):
    """{command: check} for every `$` line this run printed."""
    return {cmd: c for c in bad(r) for cmd in c["cmd"].splitlines() if cmd}


def test_runs(r):
    return {t["root"]["pid"] for a in r["agents"] for t in a["test_runs"]}


def servers(r):
    return {s["pid"] for a in r["agents"] for s in a["servers"]}


class StoryAddsUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.steps = demo_capture.capture_readings()
        cls.pairs = list(zip(cls.steps, cls.steps[1:]))

    def fix(self, prev, nxt):
        ran = [cmd for cmd in printed(prev) if cmd not in printed(nxt)]
        self.assertEqual(len(ran), 1, ran)
        return ran[0], printed(prev)[ran[0]]

    def test_three_one_line_fixes_one_for_memory_one_for_disk(self):
        self.assertEqual(len(self.steps), 4)
        kinds = [self.fix(a, b)[1]["frees_kind"] for a, b in self.pairs]
        self.assertIn("memory", kinds)
        self.assertIn("disk", kinds)
        before_cmds = set(printed(self.steps[0]))
        self.assertEqual(len(before_cmds), 3)            # one line each, all printed up front
        for a, b in self.pairs:
            self.assertIn(self.fix(a, b)[0], before_cmds)

    def test_each_step_adds_exactly_what_its_fix_frees(self):
        for prev, nxt in self.pairs:
            cmd, check = self.fix(prev, nxt)
            pids = check["frees_pids"]
            freed = sum(pids.values()) if pids else check["frees"]
            mem = freed if check["frees_kind"] == "memory" else 0
            disk = freed if check["frees_kind"] == "disk" else 0
            self.assertGreater(freed, 0, cmd)
            a0, a1 = prev["memory"]["available"], nxt["memory"]["available"]
            d0, d1 = prev["disk"]["free"], nxt["disk"]["free"]
            self.assertEqual(a1, a0 + mem, cmd)
            self.assertEqual(d1, d0 + disk, cmd)
            # and as the pages show them, to one decimal
            self.assertAlmostEqual(gb1(a1), gb1(a0) + gb1(mem), places=6, msg=cmd)
            self.assertAlmostEqual(gb1(d1), gb1(d0) + gb1(disk), places=6, msg=cmd)

    def test_killed_processes_leave_running_now(self):
        for prev, nxt in self.pairs:
            cmd, _ = self.fix(prev, nxt)
            for pid in map(int, re.findall(r"\bkill (\d+)", cmd)):
                self.assertIn(pid, test_runs(prev) | servers(prev), cmd)
                self.assertNotIn(pid, test_runs(nxt) | servers(nxt), cmd)
            agents = lambda r: [(a["proc"]["pid"], a["proc"]["rss"]) for a in r["agents"]]  # noqa: E731
            self.assertEqual(agents(prev), agents(nxt))

    def test_the_room_count_climbs_one_step_at_a_time(self):
        v = [r["verdict"] for r in self.steps]
        self.assertEqual(v[0]["kind"], "room_if")
        self.assertEqual([x["kind"] for x in v[1:]], ["room"] * 3)
        self.assertEqual([x["idle_fit"] for x in v[1:]], [1, 2, 3])
        self.assertEqual(v[0]["fits_after"], v[1]["idle_fit"])   # "1 more fits after" comes true
        self.assertEqual(v[0]["needs"], [self.fix(*self.pairs[0])[1]["id"]])
        counts = [len(bad(r)) for r in self.steps]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertEqual(counts[-1], 0)
        for prev, nxt in self.pairs:
            self.assertNotIn(self.fix(prev, nxt)[1]["id"], [c["id"] for c in bad(nxt)])

    @unittest.skipUnless(demo_capture.raw_is_demo(), demo_capture.DEMO_ONLY)
    def test_each_steps_verdict_is_what_its_capture_shows(self):
        names = demo_capture.STEPS
        for name, r in zip(names, self.steps):
            with open(os.path.join(RAW, name + ".txt"), encoding="utf-8") as f:
                text = f.read()
            head = hh._verdict_lines(r)
            self.assertIn("\n%s\n%s\n" % (head[0], head[1]), text, name)

    def test_the_demo_machine(self):
        for r in self.steps:
            self.assertEqual(r["env"]["mem_total"], 8 * hh.GB)
            self.assertEqual(r["disk"]["total"], 256 * hh.GB)


if __name__ == "__main__":
    unittest.main()
