import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _fake_path(with_fake=True):
    d = tempfile.mkdtemp()
    if with_fake:
        p = os.path.join(d, "host-headroom")
        with open(p, "w") as f:
            f.write('#!/bin/sh\necho "fake host-headroom $*"\n')
        os.chmod(p, 0o755)
    return d


def _run(args, with_fake=True):
    env = dict(os.environ, PATH=_fake_path(with_fake) + ":/usr/bin:/bin")
    return subprocess.run(["/bin/sh", os.path.join(ROOT, "wt-headroom")] + args,
                          capture_output=True, text=True, env=env)


class WtHeadroomTest(unittest.TestCase):
    def test_wt_headroom_prints_hook(self):
        r = _run(["install-hook"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('pre-remove.busy = "host-headroom worktree {{ worktree_path }}"', r.stdout)
        self.assertNotIn("[pre-remove]", r.stdout)

    def test_passes_args_through(self):
        r = _run(["--json"])
        self.assertIn("fake host-headroom --json", r.stdout)

    def test_help(self):
        r = _run(["--help"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("install-hook", r.stdout)

    def test_missing_host_headroom_exits_127(self):
        r = _run([], with_fake=False)
        self.assertEqual(r.returncode, 127)
        self.assertIn("pipx install git+https://github.com/workingBen/host-headroom", r.stderr)

    def test_executable(self):
        self.assertTrue(os.access(os.path.join(ROOT, "wt-headroom"), os.X_OK))


class PluginFilesTest(unittest.TestCase):
    def _load(self, *parts):
        with open(os.path.join(ROOT, *parts)) as f:
            return json.load(f)

    def test_plugin_json(self):
        p = self._load("plugin", ".claude-plugin", "plugin.json")
        self.assertEqual(p["name"], "host-headroom")
        self.assertEqual(p["version"], "1.0.6")
        self.assertEqual(p["license"], "MIT")

    def test_marketplace_points_at_plugin(self):
        m = self._load(".claude-plugin", "marketplace.json")
        self.assertEqual(m["plugins"][0]["source"], "./plugin")

    def test_hooks_json_runs_brief(self):
        h = self._load("plugin", "hooks", "hooks.json")
        entry = h["hooks"]["SessionStart"][0]
        self.assertEqual(entry["matcher"], "startup")
        cmd = entry["hooks"][0]["command"]
        self.assertIn("host-headroom --brief", cmd)
        self.assertTrue(cmd.endswith("|| true"))

    def test_hook_silent_when_missing(self):
        h = self._load("plugin", "hooks", "hooks.json")
        cmd = h["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        env = dict(os.environ, PATH=_fake_path(False) + ":/usr/bin:/bin")
        r = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout + r.stderr, "")

    def test_hook_uses_bundled_copy_when_missing(self):
        # A stand-in bundled copy proves the hook falls back to it when no
        # host-headroom is on PATH.
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "bin"))
        with open(os.path.join(root, "bin", "host-headroom"), "w") as f:
            f.write('import sys\nprint("bundled", *sys.argv[1:])\n')
        h = self._load("plugin", "hooks", "hooks.json")
        cmd = h["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        env = dict(os.environ, PATH=_fake_path(False) + ":/usr/bin:/bin", CLAUDE_PLUGIN_ROOT=root)
        r = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "bundled --brief\n")

    def test_hook_prefers_installed_command(self):
        h = self._load("plugin", "hooks", "hooks.json")
        cmd = h["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        env = dict(os.environ, PATH=_fake_path(True) + ":/usr/bin:/bin", CLAUDE_PLUGIN_ROOT="/nonexistent")
        r = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env)
        self.assertEqual(r.stdout, "fake host-headroom --brief\n")

    def test_bundled_copy_matches_source(self):
        # plugin/bin/host-headroom must be a byte-for-byte copy of host_headroom.py.
        # After editing host_headroom.py: cp host_headroom.py plugin/bin/host-headroom
        bundled = os.path.join(ROOT, "plugin", "bin", "host-headroom")
        with open(os.path.join(ROOT, "host_headroom.py"), "rb") as a, open(bundled, "rb") as b:
            self.assertEqual(a.read(), b.read(), "run: cp host_headroom.py plugin/bin/host-headroom")
        self.assertTrue(os.access(bundled, os.X_OK))

    def test_bundled_copy_runs(self):
        r = subprocess.run(["python3", os.path.join(ROOT, "plugin", "bin", "host-headroom"), "--version"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("host-headroom "))

    def test_skill_frontmatter(self):
        with open(os.path.join(ROOT, "plugin", "skills", "host-headroom", "SKILL.md")) as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: host-headroom\n"))
        self.assertIn("is there room for another agent", text)


if __name__ == "__main__":
    unittest.main()
