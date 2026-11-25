#!/usr/bin/env python3
"""host-headroom: is there room for another AI coding agent on this machine?

Read-only, standard library only. Sections: probe, env, readings, config,
checks, verdict, outputs, guards, cli.
"""
import dataclasses
import os
import re
import subprocess
import sys

GB = 1024 ** 3


# ---------------------------------------------------------------- probe
class Probe:
    """Every reading of the machine goes through here, so tests can fake it."""

    platform = "darwin" if sys.platform == "darwin" else "linux"

    def run(self, cmd, timeout=5):
        """Output of a command, or None if it is missing, fails or times out."""
        try:
            done = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        return done.stdout if done.returncode == 0 else None

    def read(self, path):
        """Text of a file, or None if it cannot be read."""
        try:
            with open(path, errors="replace") as f:
                return f.read()
        except (OSError, ValueError):
            return None

    def exists(self, path):
        return os.path.exists(path)

    def cpu_count(self):
        return os.cpu_count() or 1


# ------------------------------------------------------------------ env
@dataclasses.dataclass
class Env:
    kind: str            # "macos" | "linux" | "container"
    label: str
    mem_total: int       # bytes; the limit when in a container
    host_mem_total: int  # bytes
    cpus: float


def _int(text):
    try:
        return int(text.strip().split()[0])
    except (AttributeError, ValueError, IndexError):
        return None


def _host_memory(probe):
    if probe.platform == "darwin":
        return _int(probe.run(["sysctl", "-n", "hw.memsize"])) or 0
    for line in (probe.read("/proc/meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            kb = _int(line.split(":", 1)[1])
            return kb * 1024 if kb else 0
    return 0


def _cgroup_limit(probe, host_mem):
    """Memory limit in bytes, or None if there is none (or none we can read)."""
    v2 = (probe.read("/sys/fs/cgroup/memory.max") or "").strip()
    if v2 and v2 != "max":
        limit = _int(v2)
        if limit and (not host_mem or limit < host_mem):
            return limit
    v1 = _int(probe.read("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
    if v1 and host_mem and v1 < host_mem:
        return v1
    return None


def _cgroup_cpus(probe):
    parts = (probe.read("/sys/fs/cgroup/cpu.max") or "").split()
    if len(parts) == 2 and parts[0] != "max":
        try:
            quota, period = float(parts[0]), float(parts[1])
            if quota > 0 and period > 0:
                return quota / period
        except ValueError:
            pass
    return None


def _in_container_marker(probe):
    if probe.exists("/.dockerenv"):
        return True
    environ = (probe.read("/proc/1/environ") or "").split("\0")
    return any(var.startswith("container=") for var in environ)


def _gb(n):
    """Human size: "64 GB", "1.5 GB" (one decimal under 10 GB), "512 MB" under 1 GB."""
    if n < GB:
        return "%d MB" % round(n / 1024 ** 2)
    gb = n / GB
    if gb < 10 and round(gb, 1) != round(gb):
        return "%.1f GB" % gb
    return "%d GB" % round(gb)


def detect_env(probe):
    """Work out where we are running. Never raises; falls back sensibly."""
    host_mem = _host_memory(probe)
    cpus = probe.cpu_count()
    if probe.platform == "darwin":
        cpus = _int(probe.run(["sysctl", "-n", "hw.ncpu"])) or cpus
        return Env("macos", "Mac, " + _gb(host_mem), host_mem, host_mem, cpus)

    limit = _cgroup_limit(probe, host_mem)
    if limit is None and not _in_container_marker(probe):
        return Env("linux", "Linux, " + _gb(host_mem), host_mem, host_mem, cpus)

    cpus = _cgroup_cpus(probe) or cpus
    if limit is None:
        label = "Container, no memory limit (host has %s)" % _gb(host_mem)
        return Env("container", label, host_mem, host_mem, cpus)
    label = "Container, %s limit (host has %s)" % (_gb(limit), _gb(host_mem))
    return Env("container", label, limit, host_mem, cpus)


# ------------------------------------------------------------- readings
MB = 1024 ** 2


@dataclasses.dataclass
class Memory:
    total: int                # bytes; the container limit when in a container
    available: "int | None"   # bytes; None means "could not be read", never 0
    swap_total: int           # bytes; 0 when unreadable
    swap_used: int            # bytes; 0 when unreadable
    pressure: "int | None"    # macOS level 1/2/4; None elsewhere or unreadable
    oom_kills: int            # OOM-killer count so far; 0 when unreadable


def _kv(text):
    """Parse "key value" / "key: value" lines into {key: first-token int}."""
    out = {}
    for line in (text or "").replace(":", " ").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                out[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return out


def _vm_stat_available(text):
    page = 0
    pages = {}
    for line in (text or "").splitlines():
        if "page size of" in line:
            digits = [w for w in line.split() if w.isdigit()]
            page = int(digits[0]) if digits else 0
        elif ":" in line:
            name, _, val = line.partition(":")
            val = val.strip().rstrip(".")
            if val.isdigit():
                pages[name.strip()] = int(val)
    wanted = ("Pages free", "Pages inactive", "Pages purgeable", "Pages speculative")
    if not page or "Pages free" not in pages:
        return None
    return sum(pages.get(k, 0) for k in wanted) * page


def _swap_macos(text):
    sizes = {}
    for key in ("total", "used"):
        m = re.search(r"\b%s\s*=\s*([\d.]+)([KMGT]?)" % key, text or "")
        if not m:
            return 0, 0
        unit = {"": 1, "K": 1024, "M": MB, "G": GB, "T": GB * 1024}[m.group(2)]
        sizes[key] = int(float(m.group(1)) * unit)
    return sizes["total"], sizes["used"]


def _container_available(probe, host_mem):
    """(limit, available) for a container with a memory limit; available may be None."""
    v2 = (probe.read("/sys/fs/cgroup/memory.max") or "").strip()
    if v2 and v2 != "max" and _int(v2):
        limit = _int(v2)
        current = _int(probe.read("/sys/fs/cgroup/memory.current"))
        if current is None:
            return limit, None
        inactive = _kv(probe.read("/sys/fs/cgroup/memory.stat")).get("inactive_file", 0)
        return limit, max(0, limit - current + inactive)
    limit = _int(probe.read("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
    usage = _int(probe.read("/sys/fs/cgroup/memory/memory.usage_in_bytes"))
    if usage is None or limit is None:
        return limit, None
    inactive = _kv(probe.read("/sys/fs/cgroup/memory/memory.stat")).get(
        "total_inactive_file", 0)
    return limit, max(0, limit - usage + inactive)


def read_memory(probe, env):
    """Current memory readings for this environment. Never raises."""
    total, available, pressure, oom = env.mem_total, None, None, 0
    swap_total = swap_used = 0
    if env.kind == "macos":
        available = _vm_stat_available(probe.run(["vm_stat"]))
        swap_total, swap_used = _swap_macos(probe.run(["sysctl", "vm.swapusage"]))
        pressure = _int(probe.run(
            ["sysctl", "-n", "kern.memorystatus_vm_pressure_level"]))
    else:
        info = _kv(probe.read("/proc/meminfo"))
        if "MemAvailable" in info:
            available = info["MemAvailable"] * 1024
        swap_total = info.get("SwapTotal", 0) * 1024
        swap_used = max(0, swap_total - info.get("SwapFree", 0) * 1024)
        oom = _kv(probe.read("/proc/vmstat")).get("oom_kill", 0)
        if env.kind == "container":
            if _cgroup_limit(probe, env.host_mem_total) is not None:
                available = _container_available(probe, env.host_mem_total)[1]
            oom = (_kv(probe.read("/sys/fs/cgroup/memory.events")).get("oom_kill")
                   or _kv(probe.read("/sys/fs/cgroup/memory/memory.oom_control"))
                   .get("oom_kill", 0))
    return Memory(total, available, swap_total, swap_used, pressure, oom)


# ------------------------------------------------------------------ cli
def main(argv=None):
    return 0  # placeholder; Task 8 replaces it


if __name__ == "__main__":
    sys.exit(main())
