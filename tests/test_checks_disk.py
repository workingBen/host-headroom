import glob
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import host_headroom as hh
from host_headroom import (GB, MB, Env, Probe, Proc, Watch, check_agent_files,
                           check_chrome_copies, check_disk, check_leftovers,
                           check_logs, check_test_dbs, check_watches,
                           check_worktrees, disk_free, list_worktrees,
                           procs_in, size_of)

DAY = 86400


def pg_reply(cmd, out, sizes=True):
    """Answer check_test_dbs' two psql queries from one "name|size" listing:
    the names query gets the names alone, the sizes query gets the listing
    (or None when `sizes` is False, as if it timed out)."""
    if out is None:
        return None
    if "pg_database_size" in cmd[-1]:
        return out if sizes else None
    return "".join(line.rpartition("|")[0] + "\n" for line in out.splitlines() if line)


def cfg(**kw):
    c = hh._build({"roots": []})
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def env(kind="linux"):
    return Env(kind, "Linux", 8 * GB, 8 * GB, 4)


def write(path, size=10, age_days=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    if age_days:
        t = time.time() - age_days * DAY
        os.utime(path, (t, t))


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="hh-test-"))
        self.addCleanup(self._clean)

    def _clean(self):
        for dirpath, dirs, _ in os.walk(self.tmp):
            for d in dirs:
                try:
                    os.chmod(os.path.join(dirpath, d), 0o755)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)


class Sizes(TempCase):
    def test_sizes_paths_with_spaces(self):
        write(os.path.join(self.tmp, "my folder", "a b.txt"), 100)
        write(os.path.join(self.tmp, "my folder", "sub dir", "c.txt"), 50)
        self.assertEqual(size_of([os.path.join(self.tmp, "my folder")]),
                         (150, False))

    def test_symlinks_are_not_followed(self):
        write(os.path.join(self.tmp, "real", "big"), 1000)
        os.makedirs(os.path.join(self.tmp, "d"))
        os.symlink(os.path.join(self.tmp, "real"), os.path.join(self.tmp, "d", "ln"))
        size, partial = size_of([os.path.join(self.tmp, "d")])
        self.assertLess(size, 1000)
        self.assertFalse(partial)

    @unittest.skipIf(os.getuid() == 0, "root can read anything")
    def test_unreadable_path_is_partial(self):
        write(os.path.join(self.tmp, "w", "ok.txt"), 100)
        locked = os.path.join(self.tmp, "w", "locked")
        write(os.path.join(locked, "secret"), 500)
        os.chmod(locked, 0)
        self.assertEqual(size_of([os.path.join(self.tmp, "w")]), (100, True))
        c = check_watches(cfg(watches=[Watch(
            "Mine", [os.path.join(self.tmp, "w")], 10 * GB, 20 * GB)]))[0]
        self.assertIn("some folders couldn't be read", c.why)
        self.assertNotEqual(c.status, "ok")


class Watches(TempCase):
    def test_watch_over_red_is_red_with_fix(self):
        write(os.path.join(self.tmp, "cache", "f"), 3000)
        w = Watch("Cache", [os.path.join(self.tmp, "cache", "*")], 1000, 2000,
                  "Delete it", "rm -rf x")
        c = check_watches(cfg(watches=[w]))[0]
        self.assertEqual((c.id, c.status, c.fix, c.cmd, c.frees, c.frees_kind),
                         ("watch:Cache", "red", "Delete it", "rm -rf x", 3000, "disk"))

    def test_watch_warn_and_ok(self):
        write(os.path.join(self.tmp, "c", "f"), 1500)
        mk = lambda warn, red: check_watches(cfg(watches=[Watch(
            "C", [os.path.join(self.tmp, "c")], warn, red)]))[0].status
        self.assertEqual(mk(1000, 2000), "warn")
        self.assertEqual(mk(2000, 3000), "ok")


def git(*args, cwd=None):
    env_ = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@users.noreply.github.com",
                    "-c", "commit.gpgsign=false"] + list(args), cwd=cwd, env=env_,
                   check=True, capture_output=True)


class GitCase(TempCase):
    def setUp(self):
        super().setUp()
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        patcher = mock.patch.dict(os.environ, {
            "HOME": home, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = os.path.join(self.tmp, "code")
        self.repo = os.path.join(self.root, "app")
        os.makedirs(self.repo)
        git("init", "-q", "-b", "main", cwd=self.repo)
        write(os.path.join(self.repo, "a.txt"), 5)
        git("add", "a.txt", cwd=self.repo)
        git("commit", "-q", "-m", "init", cwd=self.repo)
        self.probe = Probe()
        self.others = [Proc(2, 1, 60, GB, 0.0, "unrelated", cwd=self.tmp)]

    def add_wt(self, name, age_days=10, merged=True):
        path = os.path.join(self.root, name)
        git("worktree", "add", "-q", "-b", name, path, cwd=self.repo)
        if not merged:
            write(os.path.join(path, "new.txt"), 5)
            git("add", "new.txt", cwd=path)
            git("commit", "-q", "-m", "x", cwd=path)
        self.age(path, age_days)
        return path

    def age(self, path, days):
        t = time.time() - days * DAY
        for dirpath, dirs, files in os.walk(path):
            if ".git" in dirs:
                dirs.remove(".git")
            for f in files:
                os.utime(os.path.join(dirpath, f), (t, t))

    def by_name(self, wts):
        return {os.path.basename(w.path): w for w in wts}


class Worktrees(GitCase):
    def test_stale_needs_merged_clean_idle(self):
        self.add_wt("wt-old")
        self.add_wt("wt-fresh", age_days=1)
        self.add_wt("wt-unmerged", merged=False)
        dirty = self.add_wt("wt-dirty")
        write(os.path.join(dirty, "scratch.txt"), 5, age_days=10)
        wts = self.by_name(list_worktrees(self.probe, [self.root], procs=self.others))
        self.assertEqual(set(wts), {"wt-old", "wt-fresh", "wt-unmerged", "wt-dirty"})
        self.assertTrue(wts["wt-old"].stale)
        self.assertFalse(wts["wt-fresh"].stale)
        self.assertFalse(wts["wt-unmerged"].stale)
        self.assertFalse(wts["wt-unmerged"].merged)
        self.assertFalse(wts["wt-dirty"].clean)
        self.assertFalse(wts["wt-dirty"].stale)
        c = check_worktrees(self.probe, cfg(roots=[self.root]), self.others)
        self.assertEqual(c.status, "warn")
        self.assertIn("wt-old (merged, clean, idle 7+ days)", c.why)
        self.assertEqual(c.value, "1 stale · wt-old")
        self.assertNotIn("wt-fresh", c.why)
        self.assertEqual(c.cmd, "git -C %s worktree remove %s" % (
            self.repo, os.path.join(self.root, "wt-old")))
        self.assertEqual(c.frees_kind, "disk")
        self.assertGreater(c.frees, 0)

    def test_log_edits_dont_count_as_activity(self):
        path = self.add_wt("wt-logs")
        write(os.path.join(path, "log", "dev.log"), 10)       # fresh
        write(os.path.join(path, "node_modules", "x", "i.js"), 10)
        write(os.path.join(path, "tmp", "t"), 10)
        # untracked-but-ignored via info/exclude so the tree stays clean
        git("config", "core.excludesFile", "/dev/null", cwd=path)
        excl = subprocess.run(["git", "-C", path, "rev-parse", "--git-path", "info/exclude"],
                              capture_output=True, text=True).stdout.strip()
        excl = excl if os.path.isabs(excl) else os.path.join(path, excl)
        os.makedirs(os.path.dirname(excl), exist_ok=True)
        with open(excl, "a") as f:
            f.write("log/\nnode_modules/\ntmp/\n")
        w = self.by_name(list_worktrees(self.probe, [self.root], procs=self.others))["wt-logs"]
        self.assertTrue(w.clean)
        self.assertTrue(w.stale)
        self.assertGreater(time.time() - w.last_edit, 9 * DAY)
        self.assertGreater(w.log_size, 0)

    def test_busy_worktree_never_stale(self):
        path = self.add_wt("wt-busy")
        p = Proc(1, 0, 60, GB, 1.0, "agent", cwd=os.path.join(path, "sub"))
        wts = self.by_name(list_worktrees(self.probe, [self.root], procs=[p] + self.others))
        self.assertEqual(wts["wt-busy"].busy, [p])
        self.assertFalse(wts["wt-busy"].stale)
        self.assertEqual(check_worktrees(self.probe, cfg(roots=[self.root]), [p] + self.others).status, "ok")

    def test_procs_in_fills_cwd_and_skips_none(self):
        class P(Probe):
            def run(self, cmd, timeout=5):
                return None
            def readlink(self, path):
                return "/w/a/x" if path == "/proc/5/cwd" else None
        a, b, c = Proc(5, 1, 1, 1, 0, "a"), Proc(6, 1, 1, 1, 0, "b"), Proc(7, 1, 1, 1, 0, "c", "/w/ab")
        pr = P()
        pr.platform = "linux"
        self.assertEqual(procs_in("/w/a", [a, b, c], pr), [a])

    def test_unreadable_cwds_means_unknown_never_stale(self):
        self.add_wt("wt-old")
        blind = [Proc(2, 1, 60, GB, 0.0, "x", cwd=None)]
        class NoLsof(Probe):
            platform = "darwin"
            def run(self, cmd, timeout=5):
                return None if cmd[0] == "lsof" else Probe.run(self, cmd, timeout)
        pr = NoLsof()
        wts = list_worktrees(pr, [self.root], procs=blind)
        self.assertFalse(any(w.stale for w in wts))
        c = check_worktrees(pr, cfg(roots=[self.root]), blind)
        self.assertEqual((c.status, c.why), (
            "unknown", "couldn't check: which processes are in each worktree (lsof)"))

    def test_bulk_lsof_is_one_call_and_its_failure_is_not_retried_per_pid(self):
        calls = []
        class Mac(Probe):
            platform = "darwin"
            bulk = "p5\nfcwd\n n/x\np5\n".replace(" ", "") + "p6\nfcwd\nn/w/a/x\np7\nfcwd\nn/other\n"
            def run(self, cmd, timeout=5):
                calls.append(cmd)
                if cmd == ["lsof", "-a", "-d", "cwd", "-Fpn"]:
                    return self.bulk
                return None
        procs = [Proc(i, 1, 1, 1, 0, "c") for i in (6, 7, 8)]
        got = procs_in("/w/a", procs, Mac())
        self.assertEqual([p.pid for p in got], [6])
        self.assertEqual(len(calls), 1)
        # On macOS a failed bulk lsof means "couldn't check", fast: no
        # per-pid lsof for every process (hundreds of calls).
        calls.clear()
        class BulkFails(Probe):
            platform = "darwin"
            def run(self, cmd, timeout=5):
                calls.append(cmd)
                if "-p" in cmd:
                    return "p%s\nfcwd\nn/w/a\n" % cmd[-1]
                return None
        procs = [Proc(i, 1, 1, 1, 0, "c") for i in range(9, 60)]
        pr = BulkFails()
        self.assertEqual(procs_in("/w/a", procs, pr), [])
        self.assertFalse(hh._cwds_known(procs, pr))
        self.assertEqual(len(calls), 1)

    def test_git_missing_is_unknown(self):
        self.add_wt("wt-x")
        class NoGit(Probe):
            def run(self, cmd, timeout=5):
                return None
        c = check_worktrees(NoGit(), cfg(roots=[self.root]), self.others)
        self.assertEqual((c.status, c.why), ("unknown", "couldn't check: git worktree"))

    def test_stale_value_names_up_to_four(self):
        self.assertEqual(hh._stale_value(["a", "b", "c"]), "3 stale · a, b, c")
        self.assertEqual(hh._stale_value(["a", "b", "c", "d", "e", "f"]),
                         "6 stale · a, b, c, d and 2 more")

    def test_no_roots_is_ok_and_says_where_to_set_them(self):
        # A fresh VM has none of the default roots: nothing exists to check,
        # which is not a failed probe. The why still says how to point it at repos.
        for check in (lambda c: check_worktrees(self.probe, c, []), check_logs):
            c = check(cfg(roots=[]))
            self.assertEqual((c.status, c.value, c.cmd, c.frees), ("ok", "no repos", "", 0))
            self.assertIn("no repo folders to scan", c.why)
            self.assertIn("config.toml", c.why)

    def test_fresh_machine_with_no_roots_has_nothing_unknown_from_them(self):
        from tests.fixture_probe import FixtureProbe
        probe = FixtureProbe("linux-host")
        probe.commands = dict(probe.commands, **{
            "ps -axo pid=,ppid=,etime=,rss=,%cpu=,command=": "1 0 05:00 1000 0.0 init\n"})
        conf = hh._build({"roots": [], "disabled": ["leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches", "test_dbs",
                                                    "chrome_copies", "servers"]})
        r = hh.readings(probe, conf, cache={}, now=1795000000.0)
        self.assertNotIn("Old worktrees", r["verdict"]["unknown"])
        self.assertNotIn("Big logs", r["verdict"]["unknown"])

    def test_git_failure_with_roots_is_still_unknown(self):
        class NoGit(Probe):
            def run(self, cmd, timeout=5):
                return None
        c = check_worktrees(NoGit(), cfg(roots=[self.root]), self.others)
        self.assertEqual(c.status, "unknown")

    def test_no_repos_is_ok(self):
        c = check_worktrees(self.probe, cfg(roots=[os.path.join(self.tmp, "none")]), [])
        self.assertEqual(c.status, "ok")


class Logs(GitCase):
    def test_big_logs_warn_with_quoted_truncate(self):
        write(os.path.join(self.repo, "log", "big file.log"), 300)
        write(os.path.join(self.repo, "log", "small.log"), 10)
        c = check_logs(cfg(roots=[self.root], thresholds={"log_bytes": 100}))
        self.assertEqual((c.status, c.frees, c.frees_kind), ("warn", 300, "disk"))
        self.assertEqual(c.cmd, ": > '%s'" % os.path.join(self.repo, "log", "big file.log"))
        c = check_logs(cfg(roots=[self.root], thresholds={"log_bytes": 1000}))
        self.assertEqual(c.status, "ok")


class Disk(unittest.TestCase):
    def test_disk_levels(self):
        c = cfg(disk_floor=10 * GB)
        for free, status in ((5 * GB, "red"), (15 * GB, "warn"), (30 * GB, "ok")):
            with mock.patch.object(hh, "disk_free", return_value=free):
                self.assertEqual(check_disk(Probe(), env(), c).status, status)
        with mock.patch.object(hh, "disk_free", return_value=None):
            self.assertEqual(check_disk(Probe(), env(), c).status, "unknown")

    def test_disk_free_is_an_int(self):
        self.assertIsInstance(disk_free(Probe(), env()), int)


class DiskExplained(TempCase):
    """When disk is short, the disk check names the biggest things already sized."""

    def chk(self, cid, status="ok", sizes=()):
        return hh.Check(cid, cid, "disk", status, "", "", sizes=list(sizes))

    def test_red_disk_lists_top_five_biggest_first(self):
        wt = hh.Worktree("/w/wt-a", "b", [], 0, True, True, False, "/w/app")
        wt._sizes["size"] = 3 * GB
        unmeasured = hh.Worktree("/w/wt-b", "b", [], 0, True, True, False, "/w/app")
        checks = [self.chk("disk", "red"),
                  self.chk("claude_scratch", sizes=[("Claude Code scratch", int(4.9 * GB))]),
                  self.chk("watch:Cache", sizes=[("Cache", 200 * MB)]),
                  self.chk("logs", sizes=[("/w/app/log/dev.log", 90 * MB)]),
                  self.chk("leftovers", sizes=[("remotion-x", GB), ("remotion-y", 0)]),
                  self.chk("test_dbs", sizes=[("app_test", 500 * MB)]),
                  self.chk("agent_files", sizes=[("Agent files", 10 * MB)])]
        hh.explain_disk(checks, [wt, unmeasured])
        line = checks[0].fix
        self.assertEqual(line, "Biggest space users measured: Claude Code scratch 4.9 GB, "
                         "wt-a (worktree) 3 GB, remotion-x 1 GB, app_test 500 MB, Cache 200 MB")
        self.assertNotIn("wt-b", line)         # never measured: no new scan for this

    def test_ok_disk_is_left_alone(self):
        checks = [self.chk("disk", "ok"), self.chk("x", sizes=[("X", GB)])]
        hh.explain_disk(checks, [])
        self.assertEqual(checks[0].fix, "")
        checks[0].status = "warn"
        hh.explain_disk(checks, [])
        self.assertEqual(checks[0].fix, "Biggest space users measured: X 1 GB")

    def test_checks_record_what_they_sized(self):
        write(os.path.join(self.tmp, "cache", "f"), 3000)
        w = Watch("Cache", [os.path.join(self.tmp, "cache", "*")], 10 ** 9, 10 ** 10)
        self.assertEqual(check_watches(cfg(watches=[w]))[0].sizes, [("Cache", 3000)])
        write(os.path.join(self.tmp, "app", "log", "dev.log"), 50)
        os.makedirs(os.path.join(self.tmp, "app", ".git"))
        c = check_logs(cfg(roots=[self.tmp]))
        self.assertEqual(c.sizes, [(os.path.join(self.tmp, "app", "log", "dev.log"), 50)])
        write(os.path.join(self.tmp, "remotion-abc", "f"), 70)
        class _Linux(Probe):
            platform = "linux"
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp, "HOME": self.tmp}):
            self.assertEqual(check_leftovers(_Linux()).sizes,
                             [("remotion-abc", 70)])
        class Pg(Probe):
            def which(self, name):
                return "/bin/psql"
            def run(self, cmd, timeout=5):
                return pg_reply(cmd, "app_test|5000\n")
        self.assertEqual(check_test_dbs(Pg(), cfg(), wts=[]).sizes, [("app_test", 5000)])

    def test_readings_explains_a_red_disk(self):
        from tests.fixture_probe import FixtureProbe
        probe = FixtureProbe("linux-host")
        probe.commands = dict(probe.commands, **{
            "ps -axo pid=,ppid=,etime=,rss=,%cpu=,command=": "1 0 05:00 1000 0.0 init\n"})
        write(os.path.join(self.tmp, "cache", "f"), 3000)
        conf = hh._build({"roots": [], "disk_floor": "1000TB",
                          "disabled": ["leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches",
                                       "test_dbs", "chrome_copies", "servers"],
                          "watch": [{"label": "Cache", "paths": [os.path.join(self.tmp, "cache")],
                                     "warn": "1GB", "red": "2GB"}]})
        r = hh.readings(probe, conf, cache={}, now=1795000000.0)
        disk = [c for c in r["checks"] if c["id"] == "disk"][0]
        self.assertEqual(disk["status"], "red")
        self.assertIn("Biggest space users measured: Cache 0 MB", disk["fix"])
        self.assertNotIn("sizes", disk)


class Others(TempCase):
    def test_chrome_copies_cmd_quotes_path(self):
        clone = os.path.join(self.tmp, "ab cd", "X", "com.google.Chrome.code_sign_clone")
        write(os.path.join(clone, "f"), 10)
        class Mac(Probe):
            platform = "darwin"
        c = check_chrome_copies(Mac(), pattern=os.path.join(self.tmp, "*", "X", "com.google.Chrome.code_sign_clone"))
        self.assertEqual((c.status, c.cmd, c.fix, c.frees), ("ok", "", "", 0))
        with mock.patch.object(hh, "_sized", return_value=(400 * MB, "", False)):
            c = check_chrome_copies(Mac(), pattern=os.path.join(self.tmp, "*", "X", "com.google.Chrome.code_sign_clone"))
        self.assertEqual(c.status, "warn")
        self.assertEqual(c.why, "Chrome left 1 copy of itself")
        self.assertEqual(c.cmd, 'rm -rf "%s"' % clone)
        self.assertIn("MacAppCodeSignClone", c.fix)
        with mock.patch.object(hh, "_sized", return_value=(2 * GB, "", False)):
            c = check_chrome_copies(Mac(), pattern=os.path.join(self.tmp, "*", "X", "com.google.Chrome.code_sign_clone"))
        self.assertEqual((c.status, c.frees), ("red", 2 * GB))
        class Lin(Probe):
            platform = "linux"
        self.assertIsNone(check_chrome_copies(Lin()))

    def test_chrome_copies_none_is_ok(self):
        class Mac(Probe):
            platform = "darwin"
        c = check_chrome_copies(Mac(), pattern=os.path.join(self.tmp, "none*"))
        self.assertEqual(c.status, "ok")

    def test_leftovers_thresholds(self):
        class _Linux(Probe):
            platform = "linux"
        write(os.path.join(self.tmp, "remotion-abc", "f"), 600 * MB // 1000)
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp}), \
                mock.patch.dict(os.environ, {"HOME": self.tmp}):
            self.assertEqual(check_leftovers(_Linux()).status, "ok")
            with mock.patch.object(hh, "size_of", return_value=(GB, False)):
                c = check_leftovers(_Linux())
            self.assertEqual(c.status, "warn")
            self.assertEqual(c.cmd, "rm -rf " + os.path.join(self.tmp, "remotion-abc"))
            with mock.patch.object(hh, "size_of", return_value=(3 * GB, False)):
                self.assertEqual(check_leftovers(_Linux()).status, "red")

    def test_agent_files(self):
        write(os.path.join(self.tmp, ".claude", "f"), 100)
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp}), \
                mock.patch.dict(os.environ, {"HOME": self.tmp}):
            c = check_agent_files()
            self.assertEqual((c.status, c.cmd), ("ok", ""))
            with mock.patch.object(hh, "size_of", return_value=(9 * GB, False)):
                c = check_agent_files()
        self.assertEqual(c.status, "warn")
        self.assertIn("cleanupPeriodDays", c.fix)

    def scratch(self, rel, size, age_hours):
        path = os.path.join(self.tmp, "claude-501", rel)
        write(path, size)
        t = time.time() - age_hours * 3600
        os.utime(path, (t, t))
        for d in (os.path.dirname(path), os.path.dirname(os.path.dirname(path))):
            os.utime(d, (t, t))     # folder mtimes count as changes too
        return path

    def test_claude_scratch_missing_is_ok(self):
        c = hh.check_claude_scratch(Probe(), os.path.join(self.tmp, "claude-501"))
        self.assertEqual((c.id, c.status, c.value, c.cmd), ("claude_scratch", "ok", "none", ""))

    def test_claude_scratch_names_stale_sessions_with_exact_rm(self):
        root = os.path.join(self.tmp, "claude-501")
        self.scratch("-Users-alex-code-app/sess-old/big.bin", 2000, 48)
        self.scratch("-Users-alex-code-app/sess-new/a.bin", 500, 1)
        self.scratch("-Users-alex-code-web/sess-mixed/old.bin", 3000, 72)
        self.scratch("-Users-alex-code-web/sess-mixed/sub/new.bin", 10, 2)
        with mock.patch.object(hh, "SCRATCH_WARN_BYTES", 1000):
            c = hh.check_claude_scratch(Probe(), root)
        self.assertEqual(c.status, "warn")
        stale = os.path.join(root, "-Users-alex-code-app", "sess-old")
        self.assertEqual(c.cmd, "rm -rf " + stale)       # one exact folder, no glob
        self.assertNotIn("*", c.cmd)
        self.assertNotIn("sess-mixed", c.cmd)            # a file changed 2 h ago
        self.assertNotIn("sess-new", c.cmd)
        self.assertEqual((c.frees, c.frees_kind), (2000, "disk"))
        self.assertIn("sess-old", c.why)
        self.assertEqual(c.sizes, [("Claude Code scratch", 5510)])

    def test_claude_scratch_under_1gb_stale_is_ok(self):
        root = os.path.join(self.tmp, "claude-501")
        self.scratch("p/sess-old/f", 2000, 48)
        c = hh.check_claude_scratch(Probe(), root)
        self.assertEqual((c.status, c.cmd, c.frees), ("ok", "", 0))
        self.assertIn("1 session folder idle 36+ h", c.why)

    def test_claude_scratch_loose_files_are_counted_not_unreadable(self):
        root = os.path.join(self.tmp, "claude-501")
        self.scratch("p/sess-old/f", 2000, 48)
        self.scratch("p/loose.json", 30, 48)
        write(os.path.join(root, "top.out"), 7)
        c = hh.check_claude_scratch(Probe(), root)
        self.assertEqual(c.status, "ok")
        self.assertNotIn("couldn't be read", c.why)
        self.assertEqual(c.sizes, [("Claude Code scratch", 2037)])
        self.assertNotIn("loose.json", c.why)          # only session folders are named

    def test_claude_scratch_default_root_uses_uid(self):
        class Mac(Probe):
            platform = "darwin"
        class Lin(Probe):
            platform = "linux"
        self.assertEqual(Mac().claude_scratch_root(), "/private/tmp/claude-%d" % os.getuid())
        self.assertEqual(Lin().claude_scratch_root(), "/tmp/claude-%d" % os.getuid())

    def test_agent_files_does_not_count_the_scratch_root_twice(self):
        write(os.path.join(self.tmp, "claude-%d" % os.getuid(), "p", "s", "f"), 700)
        write(os.path.join(self.tmp, ".claude", "f"), 100)
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp, "HOME": self.tmp}):
            c = check_agent_files(os.path.join(self.tmp, "claude-%d" % os.getuid()))
        self.assertEqual(c.sizes, [("Agent files", 100)])

    def test_checks_never_call_tempfile(self):
        # gettempdir() writes a probe file; the tool promises to be read-only.
        with mock.patch("tempfile.gettempdir", side_effect=AssertionError("tempfile")), \
                mock.patch.dict(os.environ, {"HOME": self.tmp, "TMPDIR": self.tmp}):
            check_leftovers(Probe())
            check_agent_files()
        with mock.patch("tempfile.gettempdir", side_effect=AssertionError("tempfile")), \
                mock.patch.dict(os.environ, {"HOME": self.tmp}):
            os.environ.pop("TMPDIR", None)
            check_leftovers(Probe())

    def test_test_dbs_never_prompts_and_uses_postgres_db(self):
        seen = []
        class Pg(Probe):
            def which(self, name):
                return "/bin/psql"
            def run(self, cmd, timeout=5):
                seen.append(cmd)
                return ""
        check_test_dbs(Pg(), cfg())
        self.assertEqual(seen[0][:5], ["psql", "-w", "-d", "postgres", "-Atqc"])

    def test_test_dbs(self):
        class Pg(Probe):
            def __init__(self, out):
                self.out = out
            def which(self, name):
                return "/bin/psql"
            def run(self, cmd, timeout=5):
                return pg_reply(cmd, self.out)
        lines = "".join("app_test%d|%d\n" % (i, MB) for i in range(25))
        self.assertEqual(check_test_dbs(Pg(lines), cfg()).status, "warn")
        self.assertEqual(check_test_dbs(Pg("app_test|1048576\n"), cfg()).status, "ok")
        self.assertEqual(check_test_dbs(Pg(None), cfg()).status, "unknown")
        class NoPg(Pg):
            def which(self, name):
                return None
        self.assertIsNone(check_test_dbs(NoPg(""), cfg()))

    def test_leftovers_names_the_biggest_folders(self):
        class _Linux(Probe):
            platform = "linux"
        write(os.path.join(self.tmp, "remotion-small", "f"), 10)
        write(os.path.join(self.tmp, "remotion-big", "f"), 5000)
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp, "HOME": self.tmp}):
            c = check_leftovers(_Linux())
        self.assertIn("remotion-big", c.why)
        self.assertIn("remotion-small", c.why)
        self.assertLess(c.why.index("remotion-big"), c.why.index("remotion-small"))
        self.assertIn("2 Remotion render folders", c.why)

    def test_leftovers_caps_names_at_five(self):
        class _Linux(Probe):
            platform = "linux"
        for i in range(7):
            write(os.path.join(self.tmp, "remotion-%d" % i, "f"), 10 + i)
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp, "HOME": self.tmp}):
            c = check_leftovers(_Linux())
        self.assertIn("+2 more", c.why)
        self.assertNotIn("remotion-0 ", c.why)

    def test_repos_search_depth_two(self):
        for d in ("org/repo", "plain", "plain/sub", "node_modules/x", ".hid/y"):
            os.makedirs(os.path.join(self.tmp, d, ".git"))
        self.assertEqual(hh._repos([self.tmp]),
                         [os.path.join(self.tmp, "org", "repo"),
                          os.path.join(self.tmp, "plain")])

    def _pg(self, out, sizes=True, seen=None):
        class Pg(Probe):
            def which(self, name):
                return "/bin/psql"
            def run(self, cmd, timeout=5):
                if seen is not None:
                    seen.append((cmd[-1], timeout))
                return pg_reply(cmd, out, sizes)
        return Pg()

    def test_test_dbs_names_query_does_not_size(self):
        """pg_database_size walks every database's files; under heavy disk
        writes it ran past 20 s (wild run mac8-20261125-4). The first query
        must be a plain catalog read so naming never waits on sizing."""
        seen = []
        check_test_dbs(self._pg("app_test|5\n", seen=seen), cfg(), wts=[])
        self.assertNotIn("pg_database_size", seen[0][0])
        self.assertIn("datname", seen[0][0])
        self.assertIn("pg_database_size", seen[1][0])

    def _timed_pg(self, names_secs, out="app_test|5\n"):
        """A psql fake on a fake clock: the names query takes `names_secs`."""
        now = [100.0]
        seen = []
        class Pg(Probe):
            def which(self, name):
                return "/bin/psql"
            def run(self, cmd, timeout=5):
                seen.append(timeout)
                if "pg_database_size" not in cmd[-1]:
                    now[0] += names_secs
                return pg_reply(cmd, out)
        return Pg(), seen, mock.patch.object(hh, "_clock", lambda: now[0])

    def test_test_dbs_budget_is_twenty_seconds_with_names_capped(self):
        """Two queries, but the worst case stays where 1.0.3's one 20 s query was."""
        self.assertEqual((hh.PSQL_NAMES_TIMEOUT, hh.PSQL_BUDGET), (8, 20))

    def test_test_dbs_sizes_get_what_is_left_of_the_budget(self):
        probe, seen, clock = self._timed_pg(0.8)
        with clock:
            c = check_test_dbs(probe, cfg(), wts=[])
        self.assertEqual(seen[0], hh.PSQL_NAMES_TIMEOUT)
        self.assertAlmostEqual(seen[1], 19.2)
        self.assertNotIn("sizes couldn't be read", c.why)

    def test_test_dbs_slow_names_leave_less_for_sizes(self):
        probe, seen, clock = self._timed_pg(7.5)
        with clock:
            check_test_dbs(probe, cfg(), wts=[])
        self.assertAlmostEqual(seen[1], 12.5)
        self.assertLessEqual(7.5 + seen[1], hh.PSQL_BUDGET)

    def test_test_dbs_no_budget_left_skips_sizing(self):
        probe, seen, clock = self._timed_pg(19.5)
        with clock:
            c = check_test_dbs(probe, cfg(), wts=[])
        self.assertEqual(len(seen), 1)
        self.assertIn("(sizes couldn't be read)", c.why)
        self.assertEqual(c.status, "ok")

    def test_test_dbs_no_databases_skips_the_sizes_query(self):
        seen = []
        c = check_test_dbs(self._pg("", seen=seen), cfg(), wts=[])
        self.assertEqual(len(seen), 1)
        self.assertEqual(c.status, "ok")

    def test_test_dbs_names_leftover_when_sizes_time_out(self):
        out = "app_test|1000\napp_test_wt_gone|5000\napp_test_wt_alive|9000\n"
        c = check_test_dbs(self._pg(out, sizes=False), self._app("app"),
                           wts=[self._wt("wt-alive")])
        self.assertEqual(c.status, "warn")
        self.assertIn("1 leftover test database (their worktree is gone): app_test_wt_gone",
                      c.why)
        self.assertIn("(sizes couldn't be read)", c.why)
        self.assertEqual(c.cmd, "dropdb --if-exists app_test_wt_gone")
        self.assertEqual(c.frees, 0)
        self.assertEqual(c.value, "3 · size unknown")

    def test_test_dbs_unsized_leftovers_sort_by_name(self):
        out = "app_test_wt_b|1\napp_test_wt_a|2\n"
        c = check_test_dbs(self._pg(out, sizes=False), self._app("app"), wts=[])
        self.assertEqual(c.cmd.splitlines(), ["dropdb --if-exists app_test_wt_a",
                                              "dropdb --if-exists app_test_wt_b"])

    def test_test_dbs_sized_leftovers_sort_largest_first(self):
        out = "app_test_wt_a|1\napp_test_wt_b|2\n"
        c = check_test_dbs(self._pg(out), self._app("app"), wts=[])
        self.assertEqual(c.cmd.splitlines(), ["dropdb --if-exists app_test_wt_b",
                                              "dropdb --if-exists app_test_wt_a"])
        self.assertEqual(c.frees, 3)

    def test_test_dbs_no_leftovers_when_sizes_time_out(self):
        c = check_test_dbs(self._pg("app_test|5\n", sizes=False), cfg(), wts=[])
        self.assertEqual(c.status, "ok")
        self.assertIn("(sizes couldn't be read)", c.why)

    def test_test_dbs_unknown_only_when_names_fail(self):
        self.assertEqual(check_test_dbs(self._pg(None), cfg(), wts=[]).status, "unknown")

    def _app(self, *names):
        """Real repo folders under self.tmp; returns a config scanning it."""
        for n in names:
            os.makedirs(os.path.join(self.tmp, n, ".git"))
        return cfg(roots=[self.tmp])

    def _wt(self, name, repo="app"):
        return hh.Worktree(os.path.join(self.tmp, "wts", name), "b", [], 0, True, True,
                           False, os.path.join(self.tmp, repo))

    def test_test_dbs_names_leftovers_of_gone_worktrees(self):
        out = ("app_test|1000\napp_test_wt_gone|5000\napp_test_wt_gone_2|3000\n"
               "app_test_wt_alive|9000\n")
        c = check_test_dbs(self._pg(out), self._app("app"), wts=[self._wt("wt-alive")])
        self.assertEqual(c.status, "warn")
        self.assertIn("2 leftover test databases (their worktree is gone): "
                      "app_test_wt_gone, app_test_wt_gone_2", c.why)
        self.assertNotIn("app_test_wt_alive", c.why)
        self.assertTrue(c.fix)
        self.assertEqual(c.cmd.splitlines(),
                         ["dropdb --if-exists app_test_wt_gone",
                          "dropdb --if-exists app_test_wt_gone_2"])
        self.assertEqual(c.frees, 8000)

    def test_test_dbs_one_leftover_is_singular(self):
        c = check_test_dbs(self._pg("app_test_wt_gone|5\n"), self._app("app"), wts=[])
        self.assertIn("1 leftover test database (", c.why)

    def test_test_dbs_worktrees_unlisted_claims_no_leftovers(self):
        c = check_test_dbs(self._pg("app_test_wt_gone|5000\n"), self._app("app"), wts=None)
        self.assertEqual((c.status, c.cmd), ("ok", ""))
        self.assertIn("couldn't list worktrees", c.why)

    def test_test_dbs_digit_topic_is_not_a_parallel_suffix(self):
        out = "app_test_wt_ttf_video_3|5\napp_test_wt_ttf_video_3_0|4\n"
        c = check_test_dbs(self._pg(out), self._app("app"),
                           wts=[self._wt("wt-ttf-video-3")])
        self.assertEqual((c.status, c.cmd), ("ok", ""))

    def test_test_dbs_parallel_suffix_still_matches_its_worktree(self):
        c = check_test_dbs(self._pg("app_test_wt_x_2|5\n"), self._app("app"),
                           wts=[self._wt("wt-x")])
        self.assertEqual(c.cmd, "")

    def test_test_dbs_no_roots_means_unlisted(self):
        c = check_test_dbs(self._pg("app_test_wt_gone|5\n"), cfg(), wts=[])
        self.assertEqual((c.status, c.cmd), ("ok", ""))
        self.assertIn("couldn't list worktrees", c.why)

    def test_readings_with_no_roots_never_prints_dropdb(self):
        from tests.fixture_probe import FixtureProbe
        class Pg(FixtureProbe):
            def which(self, name):
                return "/bin/psql" if name == "psql" else super().which(name)
            def run(self, cmd, timeout=5):
                if cmd[0] == "psql":
                    return pg_reply(cmd, "app_test_wt_gone|5000\n")
                return super().run(cmd, timeout)
        conf = hh._build({"roots": [], "disabled": ["leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches",
                                                    "chrome_copies"]})
        r = hh.readings(Pg("linux-host"), conf, cache={}, now=1795000000.0)
        c = [c for c in r["checks"] if c["id"] == "test_dbs"][0]
        self.assertNotIn("dropdb", json.dumps(c))
        self.assertEqual(c["status"], "ok")

    def test_test_dbs_only_judged_against_their_own_repo(self):
        out = "other_test_wt_x|5\napp_test_wt_x|4\n"
        c = check_test_dbs(self._pg(out), self._app("app", "other"),
                           wts=[self._wt("wt-x", "other")])
        # same topic, another clone's live worktree: doubt means not leftover
        self.assertEqual(c.cmd, "")

    def test_test_dbs_second_clone_with_other_name_keeps_db(self):
        c = check_test_dbs(self._pg("app_test_wt_foo|5\n"), self._app("app", "app-copy"),
                           wts=[self._wt("wt-foo", "app-copy")])
        self.assertEqual((c.status, c.cmd), ("ok", ""))

    def test_test_dbs_wt_folder_on_disk_keeps_db(self):
        cf = self._app("app")
        os.makedirs(os.path.join(self.tmp, "wt-foo-bar"))
        c = check_test_dbs(self._pg("app_test_wt_foo_bar|5\n"), cf, wts=[])
        self.assertEqual(c.cmd, "")
        os.makedirs(os.path.join(self.tmp, "wts", "wt-beside"))
        c = check_test_dbs(self._pg("app_test_wt_beside|5\n"), cf, wts=[self._wt("wt-x")])
        self.assertEqual(c.cmd, "")

    def test_test_dbs_unknown_app_is_not_judged(self):
        c = check_test_dbs(self._pg("stranger_test_wt_x|5\n"), self._app("app"), wts=[])
        self.assertEqual((c.status, c.cmd), ("ok", ""))
        self.assertIn("isn't under roots", c.why)

    def test_test_dbs_repo_with_git_file_is_not_scanned(self):
        os.makedirs(os.path.join(self.tmp, "sub"))
        with open(os.path.join(self.tmp, "sub", ".git"), "w") as f:
            f.write("gitdir: ../x")
        c = check_test_dbs(self._pg("sub_test_wt_x|5\n"), cfg(roots=[self.tmp]), wts=[])
        self.assertEqual(c.cmd, "")

    def test_test_dbs_needs_test_wt_not_just_wt(self):
        c = check_test_dbs(self._pg("hw_wt_tracker_test|5\n"), self._app("hw_wt_tracker"),
                           wts=[])
        self.assertEqual((c.status, c.cmd), ("ok", ""))

    def test_test_dbs_ok_names_largest_three(self):
        out = "a_test|1\nb_test|4\nc_test|3\nd_test|2\n"
        c = check_test_dbs(self._pg(out), cfg(), wts=[])
        self.assertIn("b_test, c_test, d_test", c.why)
        self.assertNotIn("a_test", c.why)

    def test_repos_dedupes_symlink_aliases(self):
        os.makedirs(os.path.join(self.tmp, "repo", ".git"))
        os.symlink(self.tmp, os.path.join(self.tmp, "link"))
        self.assertEqual(hh._repos([self.tmp]), [os.path.join(self.tmp, "repo")])

    def test_leftovers_skip_symlinks_and_dedupe_parents(self):
        class _Mac(Probe):
            platform = "darwin"
        real = os.path.join(self.tmp, "real")
        write(os.path.join(real, "remotion-a", "f"), 10)
        write(os.path.join(self.tmp, "elsewhere", "big", "f"), 10)
        os.symlink(os.path.join(self.tmp, "elsewhere", "big"), os.path.join(real, "remotion-x"))
        link = os.path.join(self.tmp, "link")
        os.symlink(real, link)
        with mock.patch.dict(os.environ, {"TMPDIR": link, "HOME": self.tmp}), \
                mock.patch.object(hh, "_glob_mine",
                                  return_value=[os.path.join(real, "remotion-a")]):
            c = check_leftovers(_Mac())
        self.assertIn("1 Remotion render folders", c.why)
        self.assertNotIn("remotion-x", c.why)
        with mock.patch.dict(os.environ, {"TMPDIR": link, "HOME": self.tmp}), \
                mock.patch.object(hh, "_glob_mine",
                                  return_value=[os.path.join(real, "remotion-a")]), \
                mock.patch.object(hh, "size_of", return_value=(GB, False)):
            c = check_leftovers(_Mac())
        self.assertEqual(c.cmd, "rm -rf " + os.path.join(real, "remotion-a"))

    def test_leftovers_sizes_each_folder_once(self):
        class _Linux(Probe):
            platform = "linux"
        write(os.path.join(self.tmp, "remotion-a", "f"), 10)
        calls = []
        real = hh.size_of
        def counting(paths):
            calls.append(list(paths))
            return real(paths)
        with mock.patch.dict(os.environ, {"TMPDIR": self.tmp, "HOME": self.tmp}), \
                mock.patch.object(hh, "size_of", counting):
            check_leftovers(_Linux())
        self.assertEqual(sum(1 for c in calls if any("remotion-a" in p for p in c)), 1)


if __name__ == "__main__":
    unittest.main()
