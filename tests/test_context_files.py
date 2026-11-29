"""Instruction files that load into every session (1.2.0)."""
import os
import unittest
from unittest import mock

import host_headroom as hh
from tests.test_checks_disk import TempCase, cfg, write


def lines(n):
    return "line\n" * n


class ContextFiles(TempCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        p = mock.patch.dict(os.environ, {"HOME": self.home})
        p.start()
        self.addCleanup(p.stop)

    def memory(self, project, n):
        path = os.path.join(self.home, ".claude", "projects", project, "memory", "MEMORY.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(lines(n))

    def test_skips_silently_without_claude_dir(self):
        os.rmdir(os.path.join(self.home, ".claude"))
        self.assertIsNone(hh.check_context_files(cfg()))

    def test_ok_when_everything_is_short(self):
        self.memory("-proj-a", 50)
        write(os.path.join(self.home, ".claude", "CLAUDE.md"), 1000)
        c = hh.check_context_files(cfg())
        self.assertEqual((c.id, c.status, c.fix, c.cmd), ("context_files", "ok", "", ""))

    def test_memory_index_warns_at_180_lines_and_names_the_project(self):
        self.memory("-proj-a", 179)
        self.memory("-proj-b", 180)
        c = hh.check_context_files(cfg())
        self.assertEqual(c.status, "warn")
        self.assertIn("-proj-b", c.why)
        self.assertIn("180 lines", c.why)
        self.assertNotIn("-proj-a", c.why)
        self.assertIn("Archive finished entries into one line or move detail into the "
                      "memory files.", c.fix)
        self.assertEqual(c.cmd, "")

    def test_claude_md_over_20kb_warns(self):
        write(os.path.join(self.home, ".claude", "CLAUDE.md"), 20 * 1024 + 1)
        c = hh.check_context_files(cfg())
        self.assertEqual(c.status, "warn")
        self.assertIn("~/.claude/CLAUDE.md", c.why)
        self.assertIn("20.0 KB", c.why)

    def test_repo_claude_md_is_scanned_under_roots(self):
        root = os.path.join(self.tmp, "code")
        os.makedirs(os.path.join(root, "app", ".git"))
        write(os.path.join(root, "app", "CLAUDE.md"), 30 * 1024)
        c = hh.check_context_files(cfg(roots=[root]))
        self.assertEqual(c.status, "warn")
        self.assertIn("app/CLAUDE.md", c.why)

    def test_thresholds_are_configurable(self):
        self.memory("-proj-a", 50)
        conf = hh._build({"roots": [], "thresholds": {
            "memory_index_lines": 40, "instructions_bytes": "1KB"}})
        self.assertEqual(conf.thresholds["instructions_bytes"], 1024)
        self.assertEqual(hh.check_context_files(conf).status, "warn")

    def test_defaults(self):
        t = hh._build({}).thresholds
        self.assertEqual((t["memory_index_lines"], t["instructions_bytes"]), (180, 20 * 1024))

    def test_registered(self):
        self.assertIn("context_files", hh.CHECK_IDS)


if __name__ == "__main__":
    unittest.main()
