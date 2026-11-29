"""Never-pushed commits and uncommitted changes in worktrees (1.2.0)."""
import os
import subprocess
import time
import unittest

from host_headroom import GB, Probe, Proc, check_worktrees, list_worktrees
from tests.test_checks_disk import DAY, GitCase, cfg, git, write


class Unsaved(GitCase):
    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.tmp, "origin.git")
        git("init", "-q", "--bare", self.origin)
        git("remote", "add", "origin", self.origin, cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)

    def run_check(self, procs=None):
        return check_worktrees(self.probe, cfg(roots=[self.root]),
                               self.others if procs is None else procs)

    def wt(self, name):
        wts = self.by_name(list_worktrees(self.probe, [self.root], procs=self.others))
        return wts[name]

    def test_commit_with_no_remote_counts_as_never_pushed(self):
        self.add_wt("wt-unpushed", merged=False)
        w = self.wt("wt-unpushed")
        self.assertEqual(w.unpushed, 1)
        self.assertFalse(w.dirty)

    def test_idle_unpushed_work_warns_with_no_rm(self):
        self.add_wt("wt-unpushed", merged=False)
        c = self.run_check()
        self.assertEqual(c.status, "warn")
        self.assertIn("wt-unpushed", c.value)
        self.assertIn("wt-unpushed: 1 commit never pushed", c.fix)
        self.assertEqual(c.cmd, "")
        self.assertEqual(c.frees, 0)

    def test_uncommitted_tracked_changes_warn_with_age(self):
        path = self.add_wt("wt-dirty")
        write(os.path.join(path, "a.txt"), 9)
        self.age(path, 28)
        w = self.wt("wt-dirty")
        self.assertTrue(w.dirty)
        c = self.run_check()
        self.assertEqual(c.status, "warn")
        self.assertIn("wt-dirty: uncommitted changes, last touched 4 weeks ago", c.fix)
        self.assertEqual(c.cmd, "")

    def test_untracked_files_alone_are_not_unsaved(self):
        path = self.add_wt("wt-untracked")
        write(os.path.join(path, "scratch.txt"), 5, age_days=10)
        self.assertFalse(self.wt("wt-untracked").dirty)

    def test_recent_or_busy_unsaved_work_does_not_warn(self):
        self.add_wt("wt-fresh", age_days=1, merged=False)
        busy = self.add_wt("wt-busy", merged=False)
        p = Proc(1, 0, 60, GB, 1.0, "agent", cwd=busy)
        c = self.run_check([p] + self.others)
        self.assertEqual(c.status, "ok")

    def test_pushed_commit_is_not_unpushed(self):
        path = self.add_wt("wt-pushed", merged=False)
        git("push", "-q", "-u", "origin", "wt-pushed", cwd=path)
        w = self.wt("wt-pushed")
        self.assertEqual(w.unpushed, 0)
        self.assertEqual(self.run_check().status, "ok")

    def test_rewritten_history_does_not_look_unpushed(self):
        path = self.add_wt("wt-amend", merged=False)
        git("push", "-q", "-u", "origin", "wt-amend", cwd=path)
        # same patch, new hash: amend the message locally, force-push it
        git("commit", "-q", "--amend", "-m", "reworded", cwd=path)
        git("push", "-q", "-f", "origin", "wt-amend", cwd=path)
        # now rewrite locally again so the hashes differ but the patch matches
        git("commit", "-q", "--amend", "-m", "reworded again", cwd=path)
        local = subprocess.run(["git", "-C", path, "rev-list", "--count", "HEAD",
                                "--not", "--remotes"], capture_output=True, text=True).stdout
        self.assertEqual(local.strip(), "1")        # hash comparison would cry wolf
        self.assertEqual(self.wt("wt-amend").unpushed, 0)

    def test_gone_upstream_falls_back_to_all_remotes(self):
        path = self.add_wt("wt-gone", merged=False)
        git("push", "-q", "-u", "origin", "wt-gone", cwd=path)
        git("push", "-q", "origin", "--delete", "wt-gone", cwd=path)
        git("fetch", "-q", "--prune", cwd=path)
        self.assertEqual(self.wt("wt-gone").unpushed, 1)

    def test_git_failure_means_unknown_not_unsaved(self):
        self.add_wt("wt-x", merged=False)

        class Blind(Probe):
            def run(self, cmd, timeout=5):
                if "rev-list" in cmd or "cherry" in cmd or "--untracked-files=no" in cmd:
                    return None
                return super().run(cmd, timeout)
        w = {os.path.basename(x.path): x for x in
             list_worktrees(Blind(), [self.root], procs=self.others)}["wt-x"]
        self.assertIsNone(w.unpushed)
        self.assertIsNone(w.dirty)

    def test_stale_and_unsaved_are_reported_together(self):
        self.add_wt("wt-old")
        self.add_wt("wt-unpushed", merged=False)
        c = self.run_check()
        self.assertEqual(c.value, "1 stale · wt-old; 1 unsaved · wt-unpushed")
        self.assertEqual(c.cmd.count("worktree remove"), 1)
        self.assertIn("wt-old", c.cmd)

    def test_stale_worktree_with_unpushed_commits_gets_no_rm(self):
        # main is ahead of origin, so a worktree "merged" into it still holds
        # commits that exist nowhere else
        write(os.path.join(self.repo, "b.txt"), 5)
        git("add", "b.txt", cwd=self.repo)
        git("commit", "-q", "-m", "local only", cwd=self.repo)
        self.add_wt("wt-merged-unpushed")
        w = self.wt("wt-merged-unpushed")
        self.assertTrue(w.stale)
        self.assertEqual(w.unpushed, 1)
        c = self.run_check()
        self.assertEqual(c.cmd, "")
        self.assertIn("wt-merged-unpushed: 1 commit never pushed", c.fix)

    def test_repo_with_no_remote_at_all_is_unknown_not_unpushed(self):
        git("remote", "remove", "origin", cwd=self.repo)
        self.add_wt("wt-nowhere", merged=False)
        self.assertIsNone(self.wt("wt-nowhere").unpushed)
        self.assertEqual(self.run_check().status, "ok")


if __name__ == "__main__":
    unittest.main()
