#!/usr/bin/env python3
"""host-headroom: is there room for another AI coding agent on this machine?

Read-only, standard library only. Sections: probe, env, readings, config,
checks, verdict, outputs, guards, cli.
"""
import dataclasses
import os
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
    return "container=" in (probe.read("/proc/1/environ") or "").replace("\0", "\n")


def _gb(n):
    return "%d GB" % round(n / GB)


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


# ------------------------------------------------------------------ cli
def main(argv=None):
    return 0  # placeholder; Task 8 replaces it


if __name__ == "__main__":
    sys.exit(main())
