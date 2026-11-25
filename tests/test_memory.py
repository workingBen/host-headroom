import unittest

import host_headroom as hh
from host_headroom import (GB, Agent, Env, Memory, Probe, Proc, compute_verdict,
                           detect_env, read_memory)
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


def mac_vm_stat(**pages):
    names = [("free", "Pages free"), ("active", "Pages active"),
             ("inactive", "Pages inactive"), ("speculative", "Pages speculative"),
             ("wired", "Pages wired down"), ("purgeable", "Pages purgeable"),
             ("file", "File-backed pages"), ("anon", "Anonymous pages"),
             ("stored", "Pages stored in compressor"),
             ("occupied", "Pages occupied by compressor")]
    lines = ["Mach Virtual Memory Statistics: (page size of 4096 bytes)"]
    lines += ["%s:%s%d." % (label, " " * (40 - len(label)), pages[key])
              for key, label in names if key in pages]
    return "\n".join(lines) + "\n"


# vm_stat on Ben's 8 GB Mac just after wild run mac8-20261125-4, whose fit trial
# said "room" and then hit memory pressure 2 holding one 0.66 GB idle footprint.
RUN4_VM_STAT = mac_vm_stat(free=32688, active=536547, inactive=497055, speculative=36774,
                           wired=493995, purgeable=7299, file=399639, anon=670737,
                           stored=1463572, occupied=499866)
RUN4_FOOTPRINT = 712335360          # fit.json footprint_idle


class MacProbe(Probe):
    platform = "darwin"

    def __init__(self, vm_stat, swap="total = 2048.00M  used = 644.00M  free = 1404.00M",
                 pressure="1"):
        self.out = {"vm_stat": vm_stat, "sysctl vm.swapusage": "vm.swapusage: " + swap,
                    "sysctl -n kern.memorystatus_vm_pressure_level": pressure}

    def run(self, cmd, timeout=5):
        return self.out.get(" ".join(cmd))


def mac_env():
    return Env("macos", "MacBook, 8 GB", 8 * GB, 8 * GB, 8)


class MacAvailable(unittest.TestCase):
    """Inactive pages are not all reclaimable: the anonymous ones can only be
    compressed or swapped. Only free, speculative, purgeable and inactive pages up
    to the file-backed count (less speculative, which file-backed already holds)
    are counted."""

    def test_run4_snapshot_counts_only_file_backed_inactive(self):
        mem = read_memory(MacProbe(RUN4_VM_STAT), mac_env())
        # free + speculative + purgeable + min(inactive, file-backed - speculative)
        # = 32688 + 36774 + 7299 + min(497055, 362865) = 439626 pages
        self.assertEqual(mem.available, 439626 * 4096)
        self.assertEqual(mem.swap_used, 644 * MB)

    def test_run4_snapshot_says_no_room_for_one_footprint(self):
        mem = read_memory(MacProbe(RUN4_VM_STAT), mac_env())
        a = Agent(Proc(10, 1, 600, RUN4_FOOTPRINT, 1.0, "claude", "/x"), "claude",
                  [], [], [], [], RUN4_FOOTPRINT, False)
        v = compute_verdict(mac_env(), mem, 200 * GB, [a], [], [],
                            hh._build({"roots": []}), {})
        self.assertEqual(v.idle_fit, 0)
        self.assertNotEqual(v.kind, "room")
        # the compressor occupies 24% of RAM, so the raised 25% floor applies
        self.assertIn("memory is below the 25% safety floor "
                      "(memory is already heavily compressed)", v.reasons)

    def test_idle_mac_with_file_backed_inactive_still_has_room(self):
        idle = mac_vm_stat(free=600000, active=400000, inactive=300000, speculative=20000,
                           wired=400000, purgeable=5000, file=500000, anon=220000,
                           stored=100000, occupied=40000)
        mem = read_memory(MacProbe(idle), mac_env())
        self.assertEqual(mem.available, (600000 + 20000 + 5000 + 300000) * 4096)
        a = Agent(Proc(10, 1, 600, RUN4_FOOTPRINT, 1.0, "claude", "/x"), "claude",
                  [], [], [], [], RUN4_FOOTPRINT, False)
        v = compute_verdict(mac_env(), mem, 200 * GB, [a], [], [],
                            hh._build({"roots": []}), {})
        self.assertEqual(v.kind, "room")
        self.assertGreaterEqual(v.idle_fit, 2)

    def test_file_backed_below_speculative_counts_no_inactive(self):
        # file-backed - speculative < 0 must clamp to 0 inactive pages, not
        # subtract from free + speculative + purgeable.
        odd = mac_vm_stat(free=50000, inactive=120000, speculative=5000, purgeable=1000,
                          file=3000, anon=200000)
        self.assertEqual(read_memory(MacProbe(odd), mac_env()).available,
                         (50000 + 5000 + 1000) * 4096)

    def test_no_file_backed_line_keeps_the_old_sum(self):
        # vm_stat without the File-backed line (the bundled fixture): count all
        # inactive pages, as 1.0.3 did, rather than none.
        old = mac_vm_stat(free=50000, inactive=120000, speculative=5000, purgeable=10000)
        self.assertEqual(read_memory(MacProbe(old), mac_env()).available, 185000 * 4096)


def _agent(rss=RUN4_FOOTPRINT):
    return Agent(Proc(10, 1, 600, rss, 1.0, "claude", "/x"), "claude",
                 [], [], [], [], rss, False)


def _verdict(mem, env=None):
    return compute_verdict(env or mac_env(), mem, 200 * GB, [_agent()], [], [],
                           hh._build({"roots": []}), {})


class HeavyCompressor(unittest.TestCase):
    """When the compressor already occupies a large share of RAM, a new agent's
    memory comes from compressing even more: the floor rises from 15% to 25%."""

    RUN4_OCCUPIED = 499866 * 4096          # 1.91 GiB, 24% of 8 GiB
    # report.json's own reading in run 4 (old rule, 2,508,574,720 B) with only
    # 0.45 GiB of it anonymous inactive: the reviewer's counter-case.
    COUNTER_AVAILABLE = 2508574720 - int(0.45 * GB)

    def test_reads_compressor_occupancy_from_vm_stat(self):
        mem = read_memory(MacProbe(RUN4_VM_STAT), mac_env())
        self.assertEqual(mem.compressor, self.RUN4_OCCUPIED)

    def test_counter_case_would_be_room_without_the_guard(self):
        mem = Memory(8 * GB, self.COUNTER_AVAILABLE, 2 * GB, 644 * MB, 1, 0)
        self.assertEqual(_verdict(mem).kind, "room")

    def test_counter_case_is_no_room_with_run4_compressor(self):
        mem = Memory(8 * GB, self.COUNTER_AVAILABLE, 2 * GB, 644 * MB, 1, 0,
                     compressor=self.RUN4_OCCUPIED)
        v = _verdict(mem)
        self.assertEqual(v.idle_fit, 0)
        self.assertNotEqual(v.kind, "room")
        self.assertIn("memory is below the 25% safety floor "
                      "(memory is already heavily compressed)", v.reasons)

    def test_run4_snapshot_is_no_room_with_clear_margin(self):
        mem = read_memory(MacProbe(RUN4_VM_STAT), mac_env())
        v = _verdict(mem)
        self.assertEqual(v.idle_fit, 0)
        self.assertNotEqual(v.kind, "room")

    def test_threshold_is_twenty_percent_of_ram(self):
        self.assertEqual((hh.COMPRESSOR_HEAVY_PCT, hh.COMPRESSED_FLOOR_PCT), (20, 25))
        avail = int(2.5 * GB)   # room 1.3 GiB at 15%, 0.5 GiB at 25%
        twenty = -(-8 * GB * 20 // 100)   # 20% of 8 GiB, rounded up to a whole byte
        under = Memory(8 * GB, avail, 2 * GB, 0, 1, 0, compressor=twenty - 4096)
        at = Memory(8 * GB, avail, 2 * GB, 0, 1, 0, compressor=twenty)
        self.assertEqual(_verdict(under).kind, "room")
        self.assertEqual(_verdict(at).idle_fit, 0)

    def test_idle_mac_with_small_compressor_still_has_room(self):
        idle = mac_vm_stat(free=600000, active=400000, inactive=300000, speculative=20000,
                           wired=400000, purgeable=5000, file=500000, anon=220000,
                           stored=100000, occupied=40000)
        v = _verdict(read_memory(MacProbe(idle), mac_env()))
        self.assertEqual(v.kind, "room")
        self.assertGreaterEqual(v.idle_fit, 2)

    def test_linux_ignores_the_compressor(self):
        linux = Env("linux", "Linux", 8 * GB, 8 * GB, 8)
        mem = Memory(8 * GB, int(2.5 * GB), 2 * GB, 0, None, 0, compressor=4 * GB)
        self.assertEqual(_verdict(mem, linux).kind, "room")

    def test_a_higher_configured_floor_wins(self):
        c = hh._build({"roots": [], "mem_floor_pct": 40})
        mem = Memory(8 * GB, int(4.0 * GB), 2 * GB, 0, 1, 0, compressor=2 * GB)
        v = compute_verdict(mac_env(), mem, 200 * GB, [_agent()], [], [], c, {})
        # 40% floor = 3.2 GiB, room 0.8 GiB: 1 fits (25% would give 2)
        self.assertEqual(v.idle_fit, 1)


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
