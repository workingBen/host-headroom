import unittest

from host_headroom import GB, Probe, detect_env
from tests.fixture_probe import FixtureProbe


class NothingProbe(Probe):
    """A machine where every reading fails."""
    platform = "linux"

    def run(self, cmd, timeout=5):
        return None

    def read(self, path):
        return None

    def exists(self, path):
        return False

    def statvfs(self, path):
        return None


class EnvTest(unittest.TestCase):
    def test_macos_label(self):
        env = detect_env(FixtureProbe("macos"))
        self.assertEqual((env.kind, env.mem_total), ("macos", 8 * GB))
        self.assertEqual(env.label, "Mac, 8 GB")
        self.assertEqual(env.cpus, 8)

    def test_linux_host(self):
        env = detect_env(FixtureProbe("linux-host"))
        self.assertEqual((env.kind, env.mem_total), ("linux", 64 * GB))
        self.assertEqual(env.label, "Linux, 64 GB")

    def test_disk_total_comes_from_the_probe(self):
        probe = FixtureProbe("linux-host")
        probe.commands = dict(probe.commands, statvfs={
            "f_blocks": 10 * GB // 4096, "f_bavail": 3 * GB // 4096, "f_frsize": 4096})
        self.assertEqual(detect_env(probe).disk_total, 10 * GB)
        self.assertIsNone(detect_env(NothingProbe()).disk_total)

    def test_container_v2_limit(self):
        env = detect_env(FixtureProbe("container-v2"))
        self.assertEqual((env.kind, env.mem_total, env.host_mem_total),
                         ("container", 6 * GB, 64 * GB))
        self.assertEqual(env.label, "Container, 6 GB limit (host has 64 GB)")
        self.assertEqual(env.cpus, 2)

    def test_container_without_limit_uses_host_memory(self):
        env = detect_env(FixtureProbe("container-v2-nolimit"))
        self.assertEqual((env.kind, env.mem_total), ("container", env.host_mem_total))
        self.assertEqual(env.label, "Container, no memory limit (host has 64 GB)")
        self.assertEqual(env.cpus, 8)  # cpu.max "max" falls back to the CPU count

    def test_cgroup_v1_limit(self):
        env = detect_env(FixtureProbe("container-v1"))
        self.assertEqual((env.kind, env.mem_total), ("container", 4 * GB))

    def test_never_raises_when_everything_is_missing(self):
        env = detect_env(NothingProbe())
        self.assertEqual(env.kind, "linux")
        self.assertEqual(env.mem_total, 0)
        self.assertGreaterEqual(env.cpus, 1)

    def test_probe_defaults_are_safe(self):
        p = Probe()
        self.assertIsNone(p.run(["definitely-not-a-command-xyz"]))
        self.assertIsNone(p.read("/definitely/not/a/file"))
        self.assertFalse(p.exists("/definitely/not/a/file"))

    def test_probe_run_survives_non_utf8_output(self):
        # One stray byte in ps output must not read as "ps failed".
        import sys
        out = Probe().run([sys.executable, "-c",
                           "import sys; sys.stdout.buffer.write(b'ok \\xff end\\n')"])
        self.assertIsNotNone(out)
        self.assertTrue(out.startswith("ok "))
        self.assertTrue(out.rstrip().endswith("end"))

    def test_probe_run_does_not_wait_on_stdin(self):
        import sys
        out = Probe().run([sys.executable, "-c",
                           "import sys; print(repr(sys.stdin.read()))"])
        self.assertEqual(out.strip(), "''")


if __name__ == "__main__":
    unittest.main()
