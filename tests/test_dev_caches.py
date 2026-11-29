"""Dev caches: old Playwright browsers, installs in stale worktrees and scratch (1.2.0)."""
import os
import time
import unittest
from unittest import mock

import host_headroom as hh
from host_headroom import GB, MB, Probe
from tests.test_checks_disk import DAY, GitCase, TempCase, cfg, git, write


class Mac(Probe):
    platform = "darwin"


class Lin(Probe):
    platform = "linux"


class Playwright(TempCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        p = mock.patch.dict(os.environ, {"HOME": self.home})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)

    def pw(self, probe, *names, size=10):
        base = ("Library/Caches" if probe.platform == "darwin" else ".cache")
        for n in names:
            write(os.path.join(self.home, base, "ms-playwright", n, "f"), size)
        return os.path.join(self.home, base, "ms-playwright")

    def test_registered(self):
        self.assertIn("dev_caches", hh.CHECK_IDS)

    def test_keeps_highest_revision_per_family_on_both_platforms(self):
        for probe in (Mac(), Lin()):
            base = self.pw(probe, "chromium-1100", "chromium-1200", "chromium_headless_shell-1100",
                           "chromium_headless_shell-1200", "firefox-1400", "webkit-2000",
                           "webkit-1900", "ffmpeg-1010", "ffmpeg-1011", ".links")
            with mock.patch.object(hh, "size_of", return_value=(GB, False)):
                c = hh.check_dev_caches(probe, cfg(), [], scratch_root=os.path.join(self.tmp, "no"))
            self.assertEqual(c.status, "warn")
            gone = sorted(l.split(base + "/")[1].strip("'") for l in c.cmd.splitlines())
            self.assertEqual(gone, ["chromium-1100", "chromium_headless_shell-1100",
                                    "ffmpeg-1010", "webkit-1900"])
            self.assertTrue(all(l.startswith("rm -rf ") for l in c.cmd.splitlines()))

    def test_multi_digit_revisions_compare_as_numbers(self):
        probe = Lin()
        base = self.pw(probe, "chromium-999", "chromium-1000")
        c = hh.check_dev_caches(probe, cfg(), [], scratch_root=os.path.join(self.tmp, "no"))
        self.assertIn("chromium-999", c.why)
        self.assertNotIn("chromium-1000", c.why)
        self.assertTrue(base)

    def test_under_1gb_is_ok_with_no_fix(self):
        probe = Lin()
        self.pw(probe, "chromium-1", "chromium-2")
        c = hh.check_dev_caches(probe, cfg(), [], scratch_root=os.path.join(self.tmp, "no"))
        self.assertEqual((c.status, c.cmd, c.fix), ("ok", "", ""))
        self.assertEqual(c.sizes[0][0], "Dev caches")

    def test_nothing_there_is_ok(self):
        c = hh.check_dev_caches(Lin(), cfg(), [], scratch_root=os.path.join(self.tmp, "no"))
        self.assertEqual((c.status, c.value), ("ok", "none"))

    def test_playwright_browsers_path_env_is_honored(self):
        custom = os.path.join(self.tmp, "browsers")
        for n in ("chromium-1", "chromium-2"):
            write(os.path.join(custom, n, "f"), 5)
        with mock.patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": custom}):
            c = hh.check_dev_caches(Lin(), cfg(), [], scratch_root=os.path.join(self.tmp, "no"))
        self.assertIn("chromium-1", c.why)

    def test_sizes_feed_the_disk_list(self):
        probe = Lin()
        self.pw(probe, "chromium-1", "chromium-2")
        with mock.patch.object(hh, "size_of", return_value=(3 * GB, False)):
            c = hh.check_dev_caches(probe, cfg(), [], scratch_root=os.path.join(self.tmp, "no"))
        self.assertEqual(c.sizes, [("Dev caches", 3 * GB)])
        self.assertEqual((c.frees, c.frees_kind), (3 * GB, "disk"))


class Installs(GitCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        self.scratch = os.path.join(self.tmp, "claude-501")
        with open(os.path.join(self.repo, ".gitignore"), "w") as f:
            f.write("node_modules/\n.venv/\nenv/\nplain/\n")
        git("add", ".gitignore", cwd=self.repo)
        git("commit", "-q", "-m", "ignore installs", cwd=self.repo)

    def make_installs(self, path):
        write(os.path.join(path, "node_modules", "x", "i.js"), 100)
        write(os.path.join(path, "node_modules", "x", "node_modules", "y.js"), 100)
        write(os.path.join(path, ".venv", "pyvenv.cfg"), 50)
        write(os.path.join(path, "tools", "env", "pyvenv.cfg"), 50)
        write(os.path.join(path, "plain", "dir", "f.txt"), 50)

    def run_check(self, procs=None, **kw):
        wts = hh.list_worktrees(self.probe, [self.root], procs=self.others if procs is None else procs)
        return hh.check_dev_caches(self.probe, cfg(roots=[self.root]), wts,
                                   scratch_root=self.scratch, **kw)

    def test_stale_worktree_installs_are_named_with_exact_rm(self):
        path = self.add_wt("wt-old")
        self.make_installs(path)
        self.age(path, 10)
        with mock.patch.object(hh, "size_of", return_value=(GB, False)):
            c = self.run_check()
        rm = sorted(c.cmd.splitlines())
        self.assertEqual(rm, sorted("rm -rf " + os.path.join(path, p) for p in
                                    ("node_modules", ".venv", "tools/env")))
        self.assertIn("wt-old", c.why)
        self.assertEqual(len(c.sizes), 1)

    def test_main_checkout_busy_and_unmerged_worktrees_are_never_listed(self):
        self.make_installs(self.repo)
        busy = self.add_wt("wt-busy")
        self.make_installs(busy)
        fresh = self.add_wt("wt-fresh", age_days=1)
        self.make_installs(fresh)
        unmerged = self.add_wt("wt-unmerged", merged=False)
        self.make_installs(unmerged)
        p = hh.Proc(1, 0, 60, GB, 1.0, "agent", cwd=busy)
        c = self.run_check([p] + self.others)
        self.assertEqual(c.cmd, "")
        self.assertEqual(c.status, "ok")

    def test_installs_in_stale_scratch_folders_are_listed(self):
        stale = os.path.join(self.scratch, "proj", "sess-old")
        self.make_installs(stale)
        old = time.time() - 3 * DAY
        for d, ds, fs in os.walk(self.scratch):
            for n in ds + fs:
                os.utime(os.path.join(d, n), (old, old))
            os.utime(d, (old, old))
        fresh = os.path.join(self.scratch, "proj", "sess-new")
        self.make_installs(fresh)
        with mock.patch.object(hh, "size_of", return_value=(GB, False)):
            c = self.run_check()
        self.assertIn("rm -rf " + os.path.join(stale, "node_modules"), c.cmd)
        self.assertNotIn("sess-new", c.cmd)

    def test_warns_at_1gb_of_leftovers(self):
        path = self.add_wt("wt-old")
        self.make_installs(path)
        self.age(path, 10)
        with mock.patch.object(hh, "size_of", return_value=(GB, False)):
            c = self.run_check()
        self.assertEqual(c.status, "warn")
        self.assertEqual(c.frees_kind, "disk")

    def test_worktree_list_missing_skips_that_part(self):
        c = hh.check_dev_caches(Lin(), cfg(), None, scratch_root=self.scratch)
        self.assertEqual(c.status, "ok")


if __name__ == "__main__":
    unittest.main()
