import unittest

import host_headroom
from host_headroom import (GB, Agent, Check, Env, Memory, Proc, TestRun,
                           Worktree, compute_verdict)


def cfg():
    return host_headroom._build({"roots": []})


def mac(total_gb=8):
    return Env("macos", "MacBook, %d GB" % total_gb, total_gb * GB, total_gb * GB, 8)


def mem(total, available, swap_used=0, swap_total=2 * GB):
    return Memory(total, available, swap_total, swap_used, 1, 0)


def agent(pid, rss, runs=()):
    p = Proc(pid, 1, 600, rss, 1.0, "claude", "/Users/alex/code/myapp")
    return Agent(p, "claude", [], [], [], list(runs), rss + sum(r.memory for r in runs), False)


def run(pid, memory, secs=600):
    root = Proc(pid, 1, secs, memory, 50.0, "bin/rails test", "/Users/alex/code/myapp")
    return TestRun(root, memory, secs, [root])


def check(cid, name, status="ok", frees=0, kind="", group="disk", pids=None):
    return Check(cid, name, group, status, "", "", "fix", "cmd", frees, kind,
                 dict(pids or {}))


def worktree(path, size):
    w = Worktree(path, "wt-feature-x", [], 0.0, False, True, False)
    w._sizes["size"] = size
    return w


BIG_DISK = 200 * GB


class Verdict(unittest.TestCase):
    def test_room_both_numbers(self):
        v = compute_verdict(mac(), mem(8 * GB, 3 * GB), BIG_DISK,
                            [agent(10, int(0.6 * GB))], [], [], cfg(),
                            {"largest_test_run": int(2.3 * GB)})
        self.assertEqual(v.kind, "room")
        self.assertEqual((v.idle_fit, v.tests_fit), (3, 0))
        self.assertFalse(v.estimated)
        self.assertEqual(v.line, "Room for 3 idle sessions, or 0 that runs its tests")

    def test_one_idle_session_is_singular(self):
        v = compute_verdict(mac(), mem(8 * GB, int(1.9 * GB)), BIG_DISK,
                            [agent(10, int(0.6 * GB))], [], [], cfg(),
                            {"largest_test_run": int(2.3 * GB)})
        self.assertEqual(v.line, "Room for 1 idle session, or 0 that runs its tests")

    def test_room_if_chrome_copy(self):
        c = cfg()
        floor = host_headroom.disk_floor_for(c, mac())
        chrome = check("chrome_copies", "Chrome leftover copies", "red",
                       GB * 14 // 10, "disk")
        v = compute_verdict(mac(), mem(8 * GB, 4 * GB), floor - GB * 4 // 10,
                            [agent(10, int(0.6 * GB))], [], [chrome], c, {})
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.needs, [chrome])
        self.assertEqual(v.line, "Room if you free 1.4 GB: Chrome leftover copies")

    def test_room_if_takes_smallest_greedy_prefix(self):
        c = cfg()
        floor = host_headroom.disk_floor_for(c, mac())
        big = check("logs", "Logs", "warn", 2 * GB, "disk")
        mid = check("chrome_copies", "Chrome leftover copies", "red", GB // 2, "disk")
        small = check("leftovers", "Render leftovers", "warn", GB // 4, "disk")
        ok_one = check("agent_files", "Agent files", "ok", 5 * GB, "disk")
        # disk room -1.5 GB: the 2 GB fix alone leaves 0.5 GB (< 1 GB per agent);
        # 2 + 0.5 brings it to 1.0 GB -> one agent fits; the 0.25 GB fix is not needed.
        v = compute_verdict(mac(), mem(8 * GB, 4 * GB), floor - GB * 3 // 2,
                            [agent(10, int(0.6 * GB))], [],
                            [small, ok_one, mid, big], c, {})
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.needs, [big, mid])
        self.assertEqual(v.line, "Room if you free 2.5 GB: Logs, Chrome leftover copies")

    def test_room_if_counts_what_fits_after_the_fixes(self):
        c = cfg()
        floor = host_headroom.disk_floor_for(c, mac())
        big = check("logs", "Logs", "warn", 2 * GB, "disk")
        # disk room -1.5 GB + 2 GB freed = 0.5 GB: not one; add 3 GB more -> 3.5 GB -> 3 fit.
        bigger = check("chrome_copies", "Chrome leftover copies", "red", 3 * GB, "disk")
        v = compute_verdict(mac(), mem(8 * GB, 6 * GB), floor - GB * 3 // 2,
                            [agent(10, int(0.6 * GB))], [], [big, bigger], c, {})
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.needs, [bigger])
        self.assertEqual(v.fits_after, 1)
        v = compute_verdict(mac(), mem(8 * GB, 6 * GB), floor - GB * 3 // 2,
                            [agent(10, int(0.6 * GB))], [],
                            [check("logs", "Logs", "warn", 5 * GB, "disk")], c, {})
        self.assertEqual(v.fits_after, 3)

    def test_memory_frees_count_toward_memory(self):
        server = check("servers", "Dev servers", "warn", GB, "memory", "now")
        v = compute_verdict(mac(), mem(8 * GB, int(1.3 * GB)), BIG_DISK,
                            [agent(10, int(0.6 * GB))], [], [server], cfg(), {})
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.needs, [server])

    def test_stuck_run_is_hard_stop(self):
        stuck_run = run(20, 2 * GB, secs=3 * 3600 + 60)
        stuck = check("stuck_tests", "Stuck test runs", "red", 2 * GB, "memory", "now")
        a = agent(10, int(0.6 * GB), [stuck_run])
        v = compute_verdict(mac(16), mem(16 * GB, 12 * GB), BIG_DISK,
                            [a], [], [stuck], cfg(), {})
        # The memory alone fits; the stuck run still has to be stopped first.
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.needs, [stuck])
        self.assertIn("a test run has been stuck for 3 h", v.reasons)

    def test_stuck_run_without_a_fix_is_no_room(self):
        stuck_run = run(20, 2 * GB, secs=3 * 3600 + 60)
        stuck = check("stuck_tests", "Stuck test runs", "red", 0, "", "now")
        v = compute_verdict(mac(16), mem(16 * GB, 12 * GB), BIG_DISK,
                            [agent(10, int(0.6 * GB), [stuck_run])], [], [stuck], cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.line, "No room: a test run has been stuck for 3 h")

    def test_suites_at_once_and_swap_are_hard_stops(self):
        suites = check("suites_at_once", "Test suites at once", "red", 0, "", "now")
        v = compute_verdict(mac(), mem(8 * GB, 4 * GB), BIG_DISK,
                            [agent(10, int(0.6 * GB), [run(20, GB), run(30, GB)])],
                            [], [suites], cfg(), {})
        self.assertEqual(v.line,
                         "No room: two full test suites are running on an 8 GB machine")
        v = compute_verdict(mac(), mem(8 * GB, 4 * GB, swap_used=int(1.9 * GB)),
                            BIG_DISK, [agent(10, int(0.6 * GB))], [], [], cfg(), {})
        self.assertEqual(v.line, "No room: swap is over 90% full")

    def test_high_memory_pressure_is_a_hard_stop_no_fix_clears(self):
        c = cfg()
        floor = host_headroom.disk_floor_for(c, mac())
        chrome = check("chrome_copies", "Chrome leftover copies", "red", 5 * GB, "disk")
        for level in (2, 4):
            m = Memory(8 * GB, 4 * GB, 2 * GB, 0, level, 0)
            v = compute_verdict(mac(), m, floor - GB // 2,
                                [agent(10, int(0.6 * GB))], [], [chrome], c, {})
            self.assertEqual(v.kind, "no_room")
            self.assertEqual(v.reasons[0], "memory pressure is high")
            self.assertEqual(v.needs, [])
        m = Memory(8 * GB, 4 * GB, 2 * GB, 0, 1, 0)
        v = compute_verdict(mac(), m, BIG_DISK, [agent(10, int(0.6 * GB))], [], [], c, {})
        self.assertEqual(v.kind, "room")

    def test_no_room_names_memory_floor(self):
        v = compute_verdict(mac(), mem(8 * GB, GB), BIG_DISK,
                            [agent(10, int(0.6 * GB))], [], [], cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.line, "No room: memory is below the 15% safety floor")

    def test_no_agents_uses_defaults_and_says_so(self):
        c = cfg()
        v = compute_verdict(mac(), mem(8 * GB, 3 * GB), BIG_DISK, [], [], [], c, {})
        self.assertTrue(v.estimated)
        # room = 3 - 1.2 = 1.8 GB; idle default 0.8 GB -> 2; tests 0.8 + 3 -> 0
        self.assertEqual((v.idle_fit, v.tests_fit), (2, 0))
        self.assertEqual(v.line, "Room for 2 idle sessions, or 0 that runs its tests"
                                 " (estimated: no agents running to measure)")

    def test_json_verdict_carries_footprints(self):
        import dataclasses
        c = cfg()
        v = compute_verdict(mac(16), mem(16 * GB, 8 * GB), BIG_DISK,
                            [agent(10, int(0.6 * GB)), agent(11, int(1.0 * GB))],
                            [], [], c, {"largest_test_run": int(2.0 * GB)})
        d = dataclasses.asdict(v)   # what --json emits as "verdict"
        self.assertEqual(d["footprint_idle"], int(0.8 * GB))
        self.assertEqual(d["footprint_tests"], int(2.8 * GB))
        self.assertIsInstance(d["footprint_idle"], int)
        v = compute_verdict(mac(16), mem(16 * GB, 8 * GB), BIG_DISK, [], [], [], c, {})
        self.assertEqual(v.footprint_idle, int(0.8 * GB))
        self.assertEqual(v.footprint_tests, int(3.8 * GB))

    def test_largest_current_run_beats_cache(self):
        a = agent(10, int(0.5 * GB), [run(20, int(1.5 * GB))])
        v = compute_verdict(mac(16), mem(16 * GB, 8 * GB), BIG_DISK,
                            [a], [], [], cfg(), {"largest_test_run": GB})
        # room = 8 - 2.4 = 5.6 GB; tests = 0.5 + 1.5 = 2 GB -> 2
        self.assertEqual((v.idle_fit, v.tests_fit), (11, 2))

    def test_unknown_check_named_in_verdict(self):
        dbs = Check("test_dbs", "Test databases", "disk", "unknown", "unknown",
                    "couldn't check: postgres")
        v = compute_verdict(mac(), mem(8 * GB, 3 * GB), BIG_DISK,
                            [agent(10, int(0.6 * GB))], [], [dbs], cfg(), {})
        self.assertEqual(v.kind, "room")
        self.assertEqual(v.unknown, ["Test databases"])
        self.assertTrue(v.line.endswith(
            "or 0 that runs its tests. Couldn't check: Test databases"))

    def test_unknown_memory_is_never_room(self):
        v = compute_verdict(mac(), mem(8 * GB, None), BIG_DISK,
                            [agent(10, int(0.6 * GB))], [],
                            [Check("memory", "Memory", "now", "unknown", "unknown", "")],
                            cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.unknown, ["memory"])
        self.assertEqual(v.line, "No room: couldn't read memory. Couldn't check: memory")

    def test_unknown_disk_is_never_room(self):
        v = compute_verdict(mac(), mem(8 * GB, 6 * GB), None,
                            [agent(10, int(0.6 * GB))], [], [], cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.unknown, ["disk"])
        self.assertTrue(v.line.startswith("No room: couldn't read disk"))

    def test_hard_stop_reason_beats_unknown(self):
        v = compute_verdict(mac(), mem(8 * GB, None, swap_used=int(1.9 * GB)), None,
                            [], [], [], cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.reasons[0], "swap is over 90% full")
        self.assertIn("couldn't read memory or disk", v.reasons)

    def test_overlapping_stops_count_a_shared_run_once(self):
        # Stuck run A (1 GB) is not the largest, so the suites check stops it
        # too. Killing A frees 1 GB once, not twice: nothing fits.
        a_run, b_run = run(20, GB, secs=3 * 3600 + 60), run(30, 2 * GB)
        stuck = check("stuck_tests", "Stuck test runs", "red", GB, "memory",
                      "now", {20: GB})
        suites = check("suites_at_once", "Test suites at once", "red", GB,
                       "memory", "now", {20: GB})
        v = compute_verdict(mac(), mem(8 * GB, GB // 5), BIG_DISK,
                            [agent(10, int(0.6 * GB), [a_run, b_run])], [],
                            [stuck, suites], cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.needs, [])

    def test_overlapping_stops_report_deduplicated_total(self):
        a_run, b_run = run(20, GB, secs=3 * 3600 + 60), run(30, 2 * GB)
        stuck = check("stuck_tests", "Stuck test runs", "red", GB, "memory",
                      "now", {20: GB})
        suites = check("suites_at_once", "Test suites at once", "red", GB,
                       "memory", "now", {20: GB})
        # room -0.2 GB; killing A once frees 1 GB -> 0.8 GB -> one 0.6 GB session.
        v = compute_verdict(mac(), mem(8 * GB, GB), BIG_DISK,
                            [agent(10, int(0.6 * GB), [a_run, b_run])], [],
                            [stuck, suites], cfg(), {})
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.line, "Room if you free 1.0 GB: "
                                 "Stuck test runs, Test suites at once")

    def test_stop_check_comes_before_a_bigger_unneeded_fix(self):
        stuck_run = run(20, GB // 10, secs=3 * 3600 + 60)
        stuck = check("stuck_tests", "Stuck test runs", "red", GB // 10,
                      "memory", "now", {20: GB // 10})
        chrome = check("chrome_copies", "Chrome leftover copies", "red", 5 * GB, "disk")
        v = compute_verdict(mac(16), mem(16 * GB, 12 * GB), BIG_DISK,
                            [agent(10, int(0.6 * GB), [stuck_run])], [],
                            [chrome, stuck], cfg(), {})
        self.assertEqual(v.kind, "room_if")
        self.assertEqual(v.needs, [stuck])
        self.assertEqual(v.line, "Room if you free 0.1 GB: Stuck test runs")

    def test_unknown_disk_with_a_memory_fix_stays_no_room(self):
        server = check("servers", "Dev servers", "warn", 4 * GB, "memory", "now",
                       {40: 4 * GB})
        v = compute_verdict(mac(), mem(8 * GB, GB), None,
                            [agent(10, int(0.6 * GB))], [], [server], cfg(), {})
        self.assertEqual(v.kind, "no_room")
        self.assertEqual(v.needs, [])

    def test_zero_rss_samples_are_ignored(self):
        v = compute_verdict(mac(), mem(8 * GB, 3 * GB), BIG_DISK,
                            [agent(10, 0), agent(11, int(0.6 * GB))], [], [],
                            cfg(), {"largest_test_run": int(2.3 * GB)})
        self.assertEqual(v.idle_fit, 3)  # median of [0.6 GB], not of [0, 0.6]
        v = compute_verdict(mac(), mem(8 * GB, 3 * GB), BIG_DISK,
                            [agent(10, 0)], [], [], cfg(), {})
        self.assertEqual(v.idle_fit, 2)  # idle default 0.8 GB
        self.assertFalse(v.estimated)

    def test_container_uses_limit_not_host(self):
        env = Env("container", "Container, 6 GB limit (host has 64 GB)",
                  6 * GB, 64 * GB, 4)
        # floor 15% of 6 GB = 0.9 GB -> room 1.1 GB -> 1 idle session.
        # (Against the 64 GB host, the floor alone would be 9.6 GB: no room.)
        v = compute_verdict(env, mem(6 * GB, 2 * GB), 6 * GB,
                            [agent(10, int(0.6 * GB))], [], [], cfg(), {})
        self.assertEqual(v.kind, "room")
        self.assertEqual(v.idle_fit, 1)  # disk: 6 - 5 GB container floor = 1 GB

    def test_disk_per_agent_is_median_worktree_size(self):
        wts = [worktree("/Users/alex/code/wt-a", 2 * GB),
               worktree("/Users/alex/code/wt-b", 4 * GB),
               worktree("/Users/alex/code/wt-c", 9 * GB)]
        c = cfg()
        floor = host_headroom.disk_floor_for(c, mac())
        v = compute_verdict(mac(64), mem(64 * GB, 40 * GB), floor + 9 * GB,
                            [agent(10, int(0.6 * GB))], wts, [], c, {})
        self.assertEqual(v.idle_fit, 2)  # 9 GB / median 4 GB


if __name__ == "__main__":
    unittest.main()
