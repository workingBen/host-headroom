import unittest

from host_headroom import GB, Env, Memory, Probe, detect_env, read_memory
from tests.fixture_probe import FixtureProbe
from tests.test_env import NothingProbe

MB = 1024 ** 2


def read(name):
    probe = FixtureProbe(name)
    return read_memory(probe, detect_env(probe))


class DictProbe(Probe):
    platform = "linux"

    def __init__(self, files, exist=()):
        self.files, self.exist = files, exist

    def run(self, cmd, timeout=5):
        return None

    def read(self, path):
        return self.files.get(path)

    def exists(self, path):
        return path in self.exist


class MemoryTest(unittest.TestCase):
    def test_macos_available_counts_free_inactive_purgeable_speculative(self):
        mem = read("macos")
        self.assertEqual(mem.available, 185000 * 4096)
        self.assertEqual(mem.total, 8 * GB)

    def test_linux_uses_memavailable(self):
        mem = read("linux-host")
        self.assertEqual((mem.total, mem.available), (64 * GB, 40000000 * 1024))
        self.assertIsNone(mem.pressure)

    def test_container_available_is_limit_minus_current_plus_inactive_file(self):
        mem = read("container-v2")
        self.assertEqual(mem.total, 6 * GB)
        self.assertEqual(mem.available, 6 * GB - 5 * GB + 512 * MB)

    def test_container_v1_available(self):
        self.assertEqual(read("container-v1").available, 4 * GB - 3 * GB + 256 * MB)

    def test_container_without_limit_uses_host_memavailable(self):
        self.assertEqual(read("container-v2-nolimit").available, 30000000 * 1024)

    def test_container_reads_oom_kills(self):
        self.assertEqual(read("container-v2").oom_kills, 3)

    def test_linux_host_oom_kills_from_vmstat(self):
        self.assertEqual(read("linux-host").oom_kills, 4)

    def test_swap_parsed_macos(self):
        mem = read("macos")
        self.assertEqual((mem.swap_total, mem.swap_used), (3072 * MB, 2048 * MB))

    def test_swap_parsed_linux(self):
        mem = read("linux-host")
        self.assertEqual((mem.swap_total, mem.swap_used), (2 * GB, 1 * GB))

    def test_macos_pressure_level(self):
        mem = read("macos")
        self.assertEqual(mem.pressure, 2)
        self.assertEqual(mem.oom_kills, 0)

    def test_unreadable_pressure_is_none(self):
        class P(FixtureProbe):
            def run(self, cmd, timeout=5):
                if "kern.memorystatus_vm_pressure_level" in cmd:
                    return None
                return super().run(cmd, timeout)
        probe = P("macos")
        self.assertIsNone(read_memory(probe, detect_env(probe)).pressure)

    def test_unreadable_available_is_none_and_nothing_raises(self):
        probe = NothingProbe()
        mem = read_memory(probe, detect_env(probe))
        self.assertIsNone(mem.available)
        self.assertEqual((mem.swap_total, mem.swap_used, mem.oom_kills), (0, 0, 0))

    def test_unreadable_container_counters_are_none(self):
        probe = DictProbe({"/sys/fs/cgroup/memory.max": "1073741824\n",
                           "/proc/meminfo": "MemTotal: 67108864 kB\n"})
        mem = read_memory(probe, detect_env(probe))
        self.assertIsNone(mem.available)


class Task1FixesTest(unittest.TestCase):
    def label(self, limit):
        probe = DictProbe({"/sys/fs/cgroup/memory.max": "%d\n" % limit,
                           "/proc/meminfo": "MemTotal: 67108864 kB\n"})
        return detect_env(probe).label

    def test_small_limits_do_not_read_zero_gb(self):
        self.assertEqual(self.label(3 * GB // 2), "Container, 1.5 GB limit (host has 64 GB)")
        self.assertEqual(self.label(512 * MB), "Container, 512 MB limit (host has 64 GB)")
        self.assertEqual(self.label(6 * GB), "Container, 6 GB limit (host has 64 GB)")

    def test_container_marker_must_be_a_whole_variable(self):
        meminfo = "MemTotal: 67108864 kB\n"
        not_it = DictProbe({"/proc/meminfo": meminfo,
                            "/proc/1/environ": "PATH=/bin\0NOT_container=1\0"})
        self.assertEqual(detect_env(not_it).kind, "linux")
        it = DictProbe({"/proc/meminfo": meminfo,
                        "/proc/1/environ": "PATH=/bin\0container=podman\0"})
        self.assertEqual(detect_env(it).kind, "container")


if __name__ == "__main__":
    unittest.main()
