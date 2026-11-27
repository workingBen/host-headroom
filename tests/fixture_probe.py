"""FixtureProbe: a Probe that reads a canned machine from tests/fixtures/<name>/.

Layout: `platform` (file, "darwin" or "linux"), `commands.json` (keys are the
command joined with single spaces; the special key "cpu_count" sets the CPU
count), and `fs/` (paths mirror the real filesystem, so /sys/fs/cgroup/memory.max
is fs/sys/fs/cgroup/memory.max). A missing key or file means None/False, except
"statvfs" ({"f_blocks", "f_bavail", "f_frsize"}): without it the real disk is read.
"""
import json
import os
import types

from host_headroom import Probe

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


class FixtureProbe(Probe):
    def __init__(self, name):
        self.root = os.path.join(FIXTURES, name)
        self.proc_root = os.path.join(self.root, "fs", "proc")
        with open(os.path.join(self.root, "platform")) as f:
            self.platform = f.read().strip()
        path = os.path.join(self.root, "commands.json")
        self.commands = {}
        if os.path.exists(path):
            with open(path) as f:
                self.commands = json.load(f)

    def run(self, cmd, timeout=5):
        return self.commands.get(" ".join(cmd))

    def _fs(self, path):
        return os.path.join(self.root, "fs", path.lstrip("/"))

    def read(self, path):
        try:
            with open(self._fs(path)) as f:
                return f.read()
        except OSError:
            return None

    def exists(self, path):
        return os.path.exists(self._fs(path))

    def readlink(self, path):
        return self.commands.get("links", {}).get(path)

    def statvfs(self, path):
        fake = self.commands.get("statvfs")
        return types.SimpleNamespace(**fake) if fake else super().statvfs(path)

    def claude_scratch_root(self):
        return self._fs(super().claude_scratch_root())

    def cpu_count(self):
        return self.commands.get("cpu_count") or super().cpu_count()
