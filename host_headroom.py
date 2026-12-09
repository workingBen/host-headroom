#!/usr/bin/env python3
"""host-headroom: is there room for another AI coding agent on this machine?

Read-only, standard library only. Sections: probe, env, readings, config,
checks, verdict, outputs, guards, cli.
"""
import argparse
import dataclasses
import datetime
import glob
import html
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

GB = 1024 ** 3


# ---------------------------------------------------------------- probe
class Probe:
    """Every reading of the machine goes through here, so tests can fake it."""

    platform = "darwin" if sys.platform == "darwin" else "linux"
    proc_root = "/proc"      # where the Linux process reader looks

    def run(self, cmd, timeout=5):
        """Output of a command, or None if it is missing, fails or times out."""
        try:
            done = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                                  errors="replace", stdin=subprocess.DEVNULL,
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

    def readlink(self, path):
        """Target of a symlink, or None if it cannot be read."""
        try:
            return os.readlink(path)
        except (OSError, ValueError):
            return None

    def which(self, name):
        """Path of an executable on PATH, or None."""
        return shutil.which(name)

    def statvfs(self, path):
        """os.statvfs of a path, or None if it cannot be read."""
        try:
            return os.statvfs(path)
        except (OSError, ValueError):
            return None

    def cpu_count(self):
        return os.cpu_count() or 1

    def claude_scratch_root(self):
        """Claude Code's per-user scratch area: /tmp/claude-<uid> (/private/tmp on macOS)."""
        tmp = "/private/tmp" if self.platform == "darwin" else "/tmp"
        return "%s/claude-%d" % (tmp, os.getuid())


# ------------------------------------------------------------------ env
@dataclasses.dataclass
class Env:
    kind: str            # "macos" | "linux" | "container"
    label: str
    mem_total: int       # bytes; the limit when in a container
    host_mem_total: int  # bytes
    cpus: float
    disk_total: "int | None" = None  # bytes on the checked volume; None if unreadable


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


def _disk_volume(probe):
    """The volume the disk check reads: the Data volume on macOS, else /."""
    data = "/System/Volumes/Data"
    return data if probe.platform == "darwin" and probe.exists(data) else "/"


def _disk_total(probe):
    """Total bytes of the checked volume, or None."""
    s = probe.statvfs(_disk_volume(probe))
    return s.f_blocks * s.f_frsize if s else None


def detect_env(probe):
    """Work out where we are running. Never raises; falls back sensibly."""
    host_mem = _host_memory(probe)
    cpus = probe.cpu_count()
    disk = _disk_total(probe)
    if probe.platform == "darwin":
        cpus = _int(probe.run(["sysctl", "-n", "hw.ncpu"])) or cpus
        return Env("macos", "Mac, " + _gb(host_mem), host_mem, host_mem, cpus, disk)

    limit = _cgroup_limit(probe, host_mem)
    if limit is None and not _in_container_marker(probe):
        return Env("linux", "Linux, " + _gb(host_mem), host_mem, host_mem, cpus, disk)

    cpus = _cgroup_cpus(probe) or cpus
    if limit is None:
        label = "Container, no memory limit (host has %s)" % _gb(host_mem)
        return Env("container", label, host_mem, host_mem, cpus, disk)
    label = "Container, %s limit (host has %s)" % (_gb(limit), _gb(host_mem))
    return Env("container", label, limit, host_mem, cpus, disk)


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
    compressor: int = 0       # macOS: bytes of RAM the compressor occupies; 0 elsewhere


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


def _vm_stat_pages(text):
    """(page size, {line name: pages}) from vm_stat output; page 0 if unreadable."""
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
    return page, pages


def _vm_stat_compressor(text):
    page, pages = _vm_stat_pages(text)
    return page * pages.get("Pages occupied by compressor", 0)


def _vm_stat_available(text):
    page, pages = _vm_stat_pages(text)
    if not page or "Pages free" not in pages:
        return None
    free, spec = pages["Pages free"], pages.get("Pages speculative", 0)
    inactive = pages.get("Pages inactive", 0)
    # Inactive pages can be file-backed (dropped at once) or anonymous (only
    # compressed or swapped, which is what raises memory pressure). File-backed
    # also holds the speculative pages, so inactive file pages are at most
    # file-backed - speculative. Wild run mac8-20261125-4: inactive 2.0 GB but only
    # 1.4 GB of it could be file-backed, and counting all of it said "room" for an
    # agent that pushed pressure to warn. No File-backed line: count all inactive.
    if "File-backed pages" in pages:
        inactive = min(inactive, max(0, pages["File-backed pages"] - spec))
    return (free + spec + pages.get("Pages purgeable", 0) + inactive) * page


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
    swap_total = swap_used = compressor = 0
    if env.kind == "macos":
        vm_stat = probe.run(["vm_stat"])
        available = _vm_stat_available(vm_stat)
        compressor = _vm_stat_compressor(vm_stat)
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
    return Memory(total, available, swap_total, swap_used, pressure, oom, compressor)


# ------------------------------------------------------------ processes
DEFAULT_AGENT_PATTERNS = {
    "claude": r"(^|/)claude( |$)",
    "codex": r"(^|/)codex( |$)",
    "cursor-agent": r"cursor-agent",
    "aider": r"(^|/)aider( |$)",
    "gemini": r"(^|/)gemini( |$)",
    "opencode": r"(^|/)opencode( |$)",
}
DEFAULT_TEST_PATTERNS = [
    r"bin/rails test", r"rails test:system", r"(^|[ /])bin/ci( |$)",
    r"pytest", r"(^|[ /])jest( |$)", r"vitest", r"go test", r"cargo test",
    r"playwright test",
]
DEFAULT_SERVER_PATTERNS = [
    r"rails (s|server)( |$)", r"(^|[ /])puma( |$)", r"next dev",
    r"(^|[ /])vite( |$)", r"npm run dev", r"astro dev",
    r"manage\.py runserver", r"uvicorn", r"webpack serve",
]
_NOT_AGENTS = ("grep", "egrep", "fgrep", "pgrep", "rg")


@dataclasses.dataclass
class Proc:
    pid: int
    ppid: int
    secs: int               # elapsed seconds
    rss: int                # bytes
    cpu: float              # percent of one core
    cmd: str
    cwd: "str | None" = None


@dataclasses.dataclass
class TestRun:
    """One logical test run: the outermost matching process and its subtree."""
    __test__ = False        # not a unittest/pytest case
    root: Proc
    memory: int             # bytes: root plus every descendant, matching or not
    secs: int               # root's elapsed seconds
    procs: list             # root first, then descendants


@dataclasses.dataclass
class Agent:
    proc: Proc
    name: str
    children: list          # descendants, stopping at any nested agent
    tests: list             # raw matches: wrappers and forked workers included
    servers: list
    test_runs: list         # TestRun per logical run (matches nested in a match collapse)
    memory: int             # bytes: own + all descendants
    active: bool            # any descendant cpu > 5% or own > 2%


def _etime(text):
    """`[[dd-]hh:]mm:ss` to seconds."""
    days, _, rest = text.rpartition("-")
    parts = [int(x) for x in rest.split(":")]
    if not 2 <= len(parts) <= 3:
        raise ValueError(text)
    secs = 0
    for n in parts:
        secs = secs * 60 + n
    return secs + (int(days) * 86400 if days else 0)


def _parse_ps_line(line):
    fields = line.split(None, 5)
    if len(fields) < 6:
        return None
    try:
        return Proc(int(fields[0]), int(fields[1]), _etime(fields[2]),
                    int(fields[3]) * 1024, float(fields[4]), fields[5].strip())
    except ValueError:
        return None


def read_procs_from_proc(root="/proc", clk_tck=None, page=None):
    """Every process, read from a /proc tree (Linux without `ps`).

    Same fields as the `ps` reader; cpu is 0.0 because one read cannot
    measure it. A process that vanishes mid-read is skipped.
    """
    clk_tck = clk_tck or os.sysconf("SC_CLK_TCK")
    page = page or os.sysconf("SC_PAGE_SIZE")
    try:
        with open(os.path.join(root, "uptime")) as f:
            uptime = float(f.read().split()[0])
        names = os.listdir(root)
    except (OSError, ValueError, IndexError):
        return []
    procs = []
    for name in names:
        if not name.isdigit():
            continue
        base = os.path.join(root, name)
        try:
            with open(os.path.join(base, "stat"), errors="replace") as f:
                stat = f.read()
            # comm may hold spaces and parens: fields start after the last ")"
            rest = stat.rpartition(")")[2].split()
            ppid, start = int(rest[1]), int(rest[19])
            with open(os.path.join(base, "statm")) as f:
                rss = int(f.read().split()[1]) * page
            with open(os.path.join(base, "cmdline"), "rb") as f:
                raw = f.read()
        except (OSError, ValueError, IndexError):
            continue
        cmd = " ".join(a for a in raw.decode("utf-8", "replace").split("\0") if a)
        if not cmd:              # kernel threads have no cmdline
            continue
        try:
            cwd = os.readlink(os.path.join(base, "cwd"))
        except (OSError, ValueError):
            cwd = None
        procs.append(Proc(int(name), ppid, max(0, int(uptime - start / clk_tck)),
                          rss, 0.0, cmd, cwd))
    return procs


def processes(probe):
    """Every process, cwd unfilled (see fill_cwd). [] if ps is missing."""
    ps_missing = probe.platform != "darwin" and probe.which("ps") is None
    out = None if ps_missing else probe.run(
        ["ps", "-axo", "pid=,ppid=,etime=,rss=,%cpu=,command="])
    if out is None and probe.platform != "darwin":
        return read_procs_from_proc(probe.proc_root)
    procs = (_parse_ps_line(line) for line in (out or "").splitlines())
    return [p for p in procs if p]


def cwd_of(probe, pid):
    """Working directory of a process, or None (vanished, no permission)."""
    if probe.platform == "darwin":
        out = probe.run(["lsof", "-a", "-d", "cwd", "-Fn", "-p", str(pid)])
        for line in (out or "").splitlines():
            if line.startswith("n") and len(line) > 1:
                return line[1:]
        return None
    return probe.readlink("/proc/%d/cwd" % pid)


def fill_cwd(probe, proc):
    """Look up proc.cwd on demand (one lsof per call, so only for agents)."""
    proc.cwd = cwd_of(probe, proc.pid)
    return proc.cwd


_SELF_NAMES = ("host_headroom.py", "host-headroom", "wt-headroom")


_WRAPPERS = ("env", "sh", "bash", "zsh")


def _runs_host_headroom(cmd):
    """True when the program (or the script/module an interpreter runs) is host-headroom."""
    words = cmd.split()
    if not words:
        return False
    first = os.path.basename(words[0])
    if first in _SELF_NAMES:
        return True
    lead = first.lower()
    if not (lead.startswith("python") or lead in _WRAPPERS):
        return False
    i = 1
    while i < len(words):
        w = words[i]
        i += 1
        if w in ("-X", "-W"):
            i += 1                       # the option's value
        elif w == "-m":
            return i < len(words) and words[i] in ("host_headroom", "host-headroom")
        elif w == "-c":
            return False
        elif w.startswith("-") or ("=" in w and "/" not in w.split("=", 1)[0]):
            continue                     # option, or VAR=val
        else:
            base = os.path.basename(w)
            if base in _SELF_NAMES:
                return True
            low = base.lower()
            if not (low.startswith("python") or low in _WRAPPERS):
                return False
    return False


def _is_noise(proc):
    argv0 = os.path.basename(proc.cmd.split(None, 1)[0]) if proc.cmd else ""
    return (proc.pid == os.getpid() or argv0 in _NOT_AGENTS
            or _runs_host_headroom(proc.cmd))


def _match_agent(proc, agent_patterns):
    if _is_noise(proc):
        return None
    for name, pattern in agent_patterns.items():
        if re.search(pattern, proc.cmd):
            return name
    return None


def test_runs(procs, test_patterns, scope=None):
    """Collapse matching processes into logical runs.

    A match whose ancestor chain (within `scope`, default all of `procs`)
    holds no other match is a run root; wrappers (`sh -c jest`), chains
    (bin/ci -> bin/rails test) and forked workers fold into that root.
    Memory is the sum over the root's whole subtree in `procs`.
    """
    scope = procs if scope is None else scope
    by_pid = {p.pid: p for p in scope}
    kids = {}
    for p in procs:
        kids.setdefault(p.ppid, []).append(p)
    match = {p.pid: any(re.search(x, p.cmd) for x in test_patterns)
             and not _is_noise(p) for p in scope}
    runs = []
    for p in scope:
        if not match[p.pid]:
            continue
        up, seen, nested = by_pid.get(p.ppid), {p.pid}, False
        while up is not None and up.pid not in seen:
            seen.add(up.pid)
            if match[up.pid]:
                nested = True
                break
            up = by_pid.get(up.ppid)
        if nested:
            continue
        tree, seen, todo = [p], {p.pid}, list(kids.get(p.pid, []))
        while todo:
            c = todo.pop()
            if c.pid not in seen:
                seen.add(c.pid)
                tree.append(c)
                todo.extend(kids.get(c.pid, []))
        runs.append(TestRun(p, sum(c.rss for c in tree), p.secs, tree))
    return runs


def find_agents(procs, agent_patterns, test_patterns,
                server_patterns=DEFAULT_SERVER_PATTERNS):
    names = {p.pid: _match_agent(p, agent_patterns) for p in procs}
    kids = {}
    for p in procs:
        kids.setdefault(p.ppid, []).append(p)
    agents = []
    for p in procs:
        if not names[p.pid]:
            continue
        found, seen, todo = [], {p.pid}, list(kids.get(p.pid, []))
        while todo:
            c = todo.pop()
            if c.pid in seen or names[c.pid]:   # nested agent: its own Agent
                continue
            seen.add(c.pid)
            found.append(c)
            todo.extend(kids.get(c.pid, []))
        found.sort(key=lambda c: c.pid)
        hit = lambda pats, c: any(re.search(x, c.cmd) for x in pats)
        agents.append(Agent(
            p, names[p.pid], found,
            [c for c in found if hit(test_patterns, c)],
            [c for c in found if hit(server_patterns, c)],
            test_runs(procs, test_patterns, found),
            p.rss + sum(c.rss for c in found),
            p.cpu > 2 or any(c.cpu > 5 for c in found)))
    return agents


# ---------------------------------------------------------------- config
# $HOST_HEADROOM_CONFIG or ~/.config/host-headroom/config.toml; all optional.
#   roots = ["~/code"]    port_range = [3000, 9999]    disabled = ["chrome_copies"]
#   idle_default = "0.8GB"  tests_default = "3GB"  disk_floor = "15GB"  mem_floor_pct = 15
#   (disk_floor unset: 5 GB in a container, else 20% of the disk, from 2 GB up to 15 GB)
#   test_patterns = ["pytest"]    # server_patterns likewise; both replace defaults
#   [agents]                      # name = regex, added to the built-in agents
#   mytool = '(^|/)mytool( |$)'
#   [thresholds]                  # stuck_test_secs server_secs stray_browser_secs log_bytes
#                                 # worktree_stale_days
#   [[watch]]                     # label, paths (globs), warn, red; fix, cmd optional
#   label = "Cache"  paths = ["~/.cache/x/*"]  warn = "600MB"  red = "2GB"
# tomllib is used on Python 3.11+, else the small parser below (comments, bare
# keys, "basic"/'literal' strings, numbers, booleans, arrays, [table], [[array]]).
DEFAULT_ROOTS = ["~/code", "~/src", "~/projects", "~/Developer"]
DEFAULT_THRESHOLDS = {"stuck_test_secs": 2 * 3600, "server_secs": 12 * 3600,
                      "log_bytes": 100 * MB, "worktree_stale_days": 7,
                      "memory_index_lines": 180, "instructions_bytes": 20 * 1024,
                      "pr_stale_days": 7, "stray_browser_secs": 3600}
_SIZE_THRESHOLDS = ("log_bytes", "instructions_bytes")
_TOP_KEYS = {"roots", "port_range", "disabled", "idle_default",
             "tests_default", "disk_floor", "mem_floor_pct", "test_patterns",
             "server_patterns", "agents", "thresholds", "watch", "brief_always", "cloud"}
_CLOUD = ("daytona", "github")
_WATCH_KEYS = {"label", "paths", "warn", "red", "fix", "cmd"}
# Every check id `disabled` accepts (plus "watch:<label>" for a watched folder),
# in report order.
CHECK_IDS: tuple[str, ...] = (
    "memory", "stuck_tests", "suites_at_once", "servers", "orphans",
    "stray_browsers", "disk", "worktrees", "logs", "test_dbs", "chrome_copies", "leftovers", "claude_scratch",
    "agent_files", "context_files", "dev_caches", "sandboxes", "open_prs")


class ConfigError(Exception):
    pass


@dataclasses.dataclass
class Watch:
    label: str
    paths: list
    warn_bytes: int
    red_bytes: int
    fix: str = ""
    cmd: str = ""


@dataclasses.dataclass
class Config:
    roots: list
    agent_patterns: dict
    test_patterns: list
    server_patterns: list
    port_range: tuple
    thresholds: dict
    disabled: set
    watches: list
    idle_default: int
    tests_default: int
    disk_floor: object  # int bytes, or None = use the environment default
    mem_floor_pct: int
    brief_always: bool = False  # --brief prints memory + disk even when all is well
    cloud: list = dataclasses.field(default_factory=list)  # opt-in: "daytona", "github"


_UNITS = {"B": 1, "KB": 1024, "MB": MB, "GB": GB, "TB": 1024 * GB}
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB)\s*$", re.I)


def parse_size(value, what="size"):
    """Bytes from an int, or a string like "500MB" / "1.5 GB" (1024-based)."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str):
        m = _SIZE_RE.match(value)
        if m:
            return int(float(m.group(1)) * _UNITS[m.group(2).upper()])
    raise ConfigError("%s: %r is not a size (use bytes or e.g. \"500MB\")"
                      % (what, value))


DISK_FLOOR_PCT = 20                 # of the volume's total size, outside containers
DISK_FLOOR_MIN = 2 * GB
DISK_FLOOR_MAX = 15 * GB
CONTAINER_DISK_FLOOR = 5 * GB


def disk_floor_for(cfg, env):
    """Free space a new agent needs: config disk_floor if set; 5 GB in a container;
    else 20% of the disk, at least 2 GB and at most 15 GB (15 GB if the size is
    unknown). A fixed 15 GB was most of a small VM's disk (wild run, 10 GB disk)."""
    if cfg.disk_floor is not None:
        return cfg.disk_floor
    if env.kind == "container":
        return CONTAINER_DISK_FLOOR
    total = getattr(env, "disk_total", None)
    if not total:
        return DISK_FLOOR_MAX
    return min(DISK_FLOOR_MAX, max(DISK_FLOOR_MIN, total * DISK_FLOOR_PCT // 100))


# -- the TOML subset parser
_KEY = re.compile(r"[A-Za-z0-9_-]+")
_BASIC = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_LITERAL = re.compile(r"'([^'\n]*)'")
_TOKEN = re.compile(r"[^\s,\]#]+")
_INT = re.compile(r"[+-]?\d+$")
_FLOAT = re.compile(r"[+-]?\d+\.\d+([eE][+-]?\d+)?$")
_ESCAPES = {'"': '"', "\\": "\\", "n": "\n"}


class _Parser:
    def __init__(self, text):
        self.s = text
        self.i = 0

    def fail(self, msg):
        raise ConfigError("line %d: %s" % (self.s.count("\n", 0, self.i) + 1, msg))

    def at(self, text):
        return self.s.startswith(text, self.i)

    def skip(self, newlines=False):
        """Skip spaces and comments (and newlines when allowed)."""
        m = re.compile(r"(?:[ \t\r%s]|#[^\n]*)*" % ("\n" if newlines else "")
                       ).match(self.s, self.i)
        self.i = m.end()

    def take(self, rx, what):
        m = (rx if hasattr(rx, "match") else re.compile(re.escape(rx))
             ).match(self.s, self.i)
        if not m:
            self.fail("expected " + what)
        self.i = m.end()
        return m

    def eol(self):
        self.skip()
        if self.i < len(self.s) and self.s[self.i] != "\n":
            self.fail("unexpected text after value")

    def value(self):
        s = self.s
        if self.at("["):
            return self.array()
        for rx, esc in ((_BASIC, True), (_LITERAL, False)):
            m = rx.match(s, self.i)
            if m:
                self.i = m.end()
                return (re.sub(r"\\(.?)", self.unescape, m.group(1))
                        if esc else m.group(1))
        m = _TOKEN.match(s, self.i)
        tok = m.group() if m else ""
        if tok in ("true", "false"):
            out = tok == "true"
        elif _INT.match(tok):
            out = int(tok)
        elif _FLOAT.match(tok):
            out = float(tok)
        else:
            self.fail("unsupported value %r" % tok if tok else "expected a value")
        self.i = m.end()
        return out

    def unescape(self, m):
        if m.group(1) not in _ESCAPES:
            self.fail("unsupported escape")
        return _ESCAPES[m.group(1)]

    def array(self):
        self.i += 1
        items = []
        while True:
            self.skip(True)
            if self.at("]"):
                self.i += 1
                return items
            if self.i >= len(self.s):
                self.fail("unterminated array")
            if self.at("["):
                self.fail("nested arrays are not supported")
            items.append(self.value())
            self.skip(True)
            if self.at(","):
                self.i += 1
            elif not self.at("]"):
                self.fail("expected , or ] in array")

    def parse(self):
        root = cur = {}
        while True:
            self.skip(True)
            if self.i >= len(self.s):
                return root
            is_array = self.at("[[")
            if self.at("["):
                self.take("[[" if is_array else "[", "[")
                self.skip()
                name = self.take(_KEY, "a table name").group()
                self.skip()
                self.take("]]" if is_array else "]", "]")
                self.eol()
                if is_array:
                    lst = root.setdefault(name, [])
                    if not isinstance(lst, list):
                        self.fail("%s is not an array of tables" % name)
                    cur = {}
                    lst.append(cur)
                elif name in root:
                    self.fail("table [%s] defined twice" % name)
                else:
                    cur = root[name] = {}
            else:
                key = self.take(_KEY, "a key").group()
                self.skip()
                self.take("=", "=")
                self.skip()
                if key in cur:
                    self.fail("key %r defined twice" % key)
                cur[key] = self.value()
                self.eol()


def parse_toml_subset(text):
    return _Parser(text).parse()


# -- turning parsed data into a Config
def _expect(cond, key, what):
    if not cond:
        raise ConfigError("%s: expected %s" % (key, what))


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _str_list(value, key):
    _expect(isinstance(value, list) and all(isinstance(x, str) for x in value),
            key, "a list of strings")
    return list(value)


def _disabled(value):
    ids = _str_list(value, "disabled")
    for cid in ids:
        _expect(cid in CHECK_IDS or (cid.startswith("watch:") and len(cid) > 6),
                "disabled", "check ids (%s, or watch:<label>), not %r"
                % (", ".join(CHECK_IDS), cid))
    return set(ids)


def _regexes(value, key):
    out = _str_list(value, key)
    for rx in out:
        try:
            re.compile(rx)
        except re.error as e:
            raise ConfigError("%s: bad regex %r (%s)" % (key, rx, e))
    return out


def _watch(raw, n):
    where = "watch #%d" % n
    _expect(isinstance(raw, dict), where, "a table")
    for k in raw:
        if k not in _WATCH_KEYS:
            raise ConfigError("%s: unknown key %r" % (where, k))
    for k in ("label", "paths", "warn", "red"):
        if k not in raw:
            raise ConfigError("%s: missing %r" % (where, k))
    for k in ("label", "fix", "cmd"):
        _expect(isinstance(raw.get(k, ""), str), where + " " + k, "a string")
    paths = raw["paths"]
    paths = _str_list([paths] if isinstance(paths, str) else paths,
                      where + " paths")
    return Watch(raw["label"], [os.path.expanduser(p) for p in paths],
                 parse_size(raw["warn"], where + " warn"),
                 parse_size(raw["red"], where + " red"),
                 raw.get("fix", ""), raw.get("cmd", ""))


def _table(data, key):
    raw = data.get(key, {})
    _expect(isinstance(raw, dict), key, "a table")
    return raw


def _build(data):
    for k in data:
        if k not in _TOP_KEYS:
            raise ConfigError("unknown key %r" % k)
    if "roots" in data:
        roots = [os.path.expanduser(r) for r in _str_list(data["roots"], "roots")]
    else:
        roots = [r for r in map(os.path.expanduser, DEFAULT_ROOTS)
                 if os.path.isdir(r)]
    port = data.get("port_range", [3000, 9999])
    _expect(isinstance(port, list) and len(port) == 2
            and all(_is_int(p) for p in port) and 0 < port[0] <= port[1] <= 65535,
            "port_range", "[low, high] with 1 <= low <= high <= 65535")
    thresholds = dict(DEFAULT_THRESHOLDS)
    for k, v in _table(data, "thresholds").items():
        if k not in DEFAULT_THRESHOLDS:
            raise ConfigError("thresholds: unknown key %r" % k)
        size = k in _SIZE_THRESHOLDS
        _expect(_is_int(v) or size, "thresholds." + k, "an integer")
        thresholds[k] = parse_size(v, "thresholds." + k) if size else v
    agents = dict(DEFAULT_AGENT_PATTERNS)
    for name, rx in _table(data, "agents").items():
        agents[name] = _regexes([rx] if isinstance(rx, str) else rx,
                                "agents." + name)[0]
    pct = data.get("mem_floor_pct", 15)
    _expect(_is_int(pct) and 0 <= pct <= 100, "mem_floor_pct",
            "a percentage from 0 to 100")
    always = data.get("brief_always", False)
    _expect(isinstance(always, bool), "brief_always", "true or false")
    cloud = _str_list(data["cloud"], "cloud") if "cloud" in data else []
    for c in cloud:
        _expect(c in _CLOUD, "cloud", "a list of %s" % " and/or ".join(map(repr, _CLOUD)))
    raw_watch = data.get("watch", [])
    _expect(isinstance(raw_watch, list), "watch", "[[watch]] tables")
    patterns = {}
    for key, default in (("test_patterns", DEFAULT_TEST_PATTERNS),
                         ("server_patterns", DEFAULT_SERVER_PATTERNS)):
        patterns[key] = (_regexes(data[key], key) if key in data
                         else list(default))
    return Config(
        roots=roots, agent_patterns=agents,
        test_patterns=patterns["test_patterns"],
        server_patterns=patterns["server_patterns"],
        port_range=(port[0], port[1]), thresholds=thresholds,
        disabled=_disabled(data.get("disabled", [])),
        watches=[_watch(w, n + 1) for n, w in enumerate(raw_watch)],
        idle_default=parse_size(data.get("idle_default", "0.8GB"), "idle_default"),
        tests_default=parse_size(data.get("tests_default", "3GB"), "tests_default"),
        disk_floor=(parse_size(data["disk_floor"], "disk_floor")
                    if "disk_floor" in data else None),
        mem_floor_pct=pct, brief_always=always, cloud=cloud)


def load_config(path=None):
    """Defaults when the default file is absent; ConfigError when a named
    file (argument or $HOST_HEADROOM_CONFIG) is missing or bad."""
    explicit = path or os.environ.get("HOST_HEADROOM_CONFIG")
    path = explicit or os.path.expanduser("~/.config/host-headroom/config.toml")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        if explicit:
            raise ConfigError("%s: config file not found" % path)
        return _build({})
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError("%s: cannot read (%s)" % (path, e))
    try:
        import tomllib
    except ImportError:
        tomllib = None
    try:
        data = tomllib.loads(text) if tomllib else parse_toml_subset(text)
    except ValueError as e:  # ConfigError and tomllib.TOMLDecodeError
        raise ConfigError("%s: %s" % (path, e))
    return _build(data)


# --------------------------------------------------------------- checks
@dataclasses.dataclass
class Check:
    id: str
    name: str
    group: str               # "now" | "disk"
    status: str              # "ok" | "warn" | "red" | "unknown"
    value: str
    why: str
    fix: str = ""            # human sentence(s); one line per thing to stop
    cmd: str = ""            # printed for the user to run; never run here
    frees: int = 0           # bytes the fix would free
    frees_kind: str = ""     # "memory" | "disk"
    # pid -> bytes freed by stopping it; lets the verdict count a process two
    # checks both name (a stuck run that is also an extra suite) only once.
    frees_pids: dict = dataclasses.field(default_factory=dict)
    # (label, bytes) of space users this check measured, warn line or not; the
    # disk check lists the biggest when space is short. Not part of --json.
    sizes: list = dataclasses.field(default_factory=list)


def _gb1(n):
    return "%.1f" % (n / GB)


def _gb0(n):
    return ("%d" % round(n / GB)) if abs(n / GB - round(n / GB)) < 0.05 else _gb1(n)


def _unknown(cid, name, what, group="now"):
    return Check(cid, name, group, "unknown", "unknown",
                 "couldn't check: " + what)


def high_pressure(mem):
    """macOS reports pressure 1 (normal), 2 (warn) or 4 (critical)."""
    return mem.pressure is not None and mem.pressure >= 2


def check_memory(mem, env):
    if mem.available is None:
        return _unknown("memory", "Memory", "memory")
    pct = 100.0 * mem.available / mem.total if mem.total else 0.0
    swap = 100.0 * mem.swap_used / mem.swap_total if mem.swap_total else 0.0
    value = "%s GB free of %s GB" % (_gb1(mem.available), _gb0(mem.total))
    if mem.swap_total:
        value += " · swap %s/%s GB" % (_gb1(mem.swap_used), _gb1(mem.swap_total))
    if high_pressure(mem):
        status, why = "red", "memory pressure is high"
    elif pct < 15 or swap > 90:
        status, why = "red", "%d%% of memory is available; a new agent could push the machine into swap" % pct
    elif pct < 40 or swap > 50:
        status, why = "warn", "%d%% of memory is available; room is getting tight" % pct
    else:
        status, why = "ok", "%d%% of memory is available" % pct
    return Check("memory", "Memory", "now", status, value, why)


def _where(probe, proc):
    cwd = fill_cwd(probe, proc) if probe is not None else proc.cwd
    return " in %s" % cwd if cwd else ""


def _age(secs):
    return "%dh" % (secs // 3600) if secs >= 3600 else "%dm" % (secs // 60)


def check_stuck_tests(procs, cfg, probe=None):
    limit = cfg.thresholds["stuck_test_secs"]
    stuck = [r for r in test_runs(procs, cfg.test_patterns) if r.secs > limit]
    if not stuck:
        return Check("stuck_tests", "Stuck test runs", "now", "ok", "none",
                     "no test run has been going over %s" % _age(limit))
    lines = ["Stop `%s` (pid %d)%s, running %s, holding %s GB" % (
        r.root.cmd[:60], r.root.pid, _where(probe, r.root), _age(r.secs),
        _gb1(r.memory)) for r in stuck]
    return Check("stuck_tests", "Stuck test runs", "now", "red",
                 "%d stuck" % len(stuck),
                 "a test run has been going over %s, so it is probably hung" % _age(limit),
                 "\n".join(lines), "; ".join("kill %d" % r.root.pid for r in stuck),
                 sum(r.memory for r in stuck), "memory",
                 {r.root.pid: r.memory for r in stuck})


def check_suites_at_once(procs, env, cfg):
    runs = test_runs(procs, cfg.test_patterns)
    value = "%d running" % len(runs)
    if len(runs) <= 1 or env.mem_total > 16 * GB:
        return Check("suites_at_once", "Test suites at once", "now", "ok", value,
                     "no memory pressure from parallel suites")
    runs.sort(key=lambda r: r.memory, reverse=True)
    rest = runs[1:]
    return Check("suites_at_once", "Test suites at once", "now", "red", value,
                 "%d full suites at once on a %s GB machine" % (
                     len(runs), _gb0(env.mem_total)),
                 "Run one suite at a time; stop " + ", ".join(
                     "`%s` (pid %d)" % (r.root.cmd[:40], r.root.pid) for r in rest),
                 "; ".join("kill %d" % r.root.pid for r in rest),
                 sum(r.memory for r in rest), "memory",
                 {r.root.pid: r.memory for r in rest})


def _is_server(p, cfg):
    """A dev-server process: matches server_patterns and is not tool noise."""
    return (not _is_noise(p)
            and any(re.search(x, p.cmd) for x in cfg.server_patterns))


_SHELLS = ("sh", "bash", "zsh", "fish", "dash", "env")


def _server_root(p, by_pid, cfg):
    """The dev-server command that owns listener `p`, or None. Looks at p and
    its ancestors through shells (npm run dev spawns node), then takes the
    outermost server-matching ancestor."""
    cur, found = p, None
    for _ in range(8):
        if _is_server(cur, cfg):
            found = cur
        up = by_pid.get(cur.ppid)
        if up is None or up.pid == cur.pid or up.pid <= 1:
            break
        base = os.path.basename(up.cmd.split(None, 1)[0]) if up.cmd else ""
        if not (_is_server(up, cfg) or (found is None and base.lstrip("-") in _SHELLS)):
            break
        cur = up
    return found


_SOCKET_LINK = re.compile(r"^socket:\[(\d+)\]$")


def read_listeners_from_proc(root="/proc"):
    """{pid: {ports}} of TCP listeners, read from a /proc tree (Linux without `ss`).

    Listening sockets (state 0A) come from net/tcp and net/tcp6; each socket's
    inode is matched to a process through its /proc/<pid>/fd/* links. A process
    whose fds can't be read (another user's, or gone mid-read) is skipped. None
    only when /proc itself can't be read.
    """
    inodes, readable = {}, False
    for name in ("tcp", "tcp6"):
        try:
            with open(os.path.join(root, "net", name), errors="replace") as f:
                lines = f.read().splitlines()[1:]
        except OSError:
            continue
        readable = True
        for line in lines:
            cols = line.split()
            if len(cols) < 10 or cols[3] != "0A":
                continue
            try:
                port = int(cols[1].rpartition(":")[2], 16)
                inode = int(cols[9])
            except ValueError:
                continue
            if inode:
                inodes[inode] = port
    if not readable:
        return None
    try:
        names = os.listdir(root) if inodes else []
    except OSError:
        return None
    found = {}
    for name in names:
        if not name.isdigit():
            continue
        fd_dir = os.path.join(root, name, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                m = _SOCKET_LINK.match(os.readlink(os.path.join(fd_dir, fd)))
            except OSError:
                continue
            if m and int(m.group(1)) in inodes:
                found.setdefault(int(name), set()).add(inodes[int(m.group(1))])
    return found


def _listeners(probe):
    """{pid: [ports]} of TCP listeners, or None when lsof/ss (or /proc) cannot be read."""
    found = {}
    if probe.platform == "darwin":
        out = probe.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn"])
        if out is None:
            return None
        pid = None
        for line in out.splitlines():
            if line.startswith("p") and line[1:].isdigit():
                pid = int(line[1:])
            elif line.startswith("n") and pid is not None:
                port = line.rpartition(":")[2]
                if port.isdigit():
                    found.setdefault(pid, set()).add(int(port))
    else:
        out = probe.run(["ss", "-ltnpH"])
        if out is None:               # no ss (slim images): read /proc instead
            return read_listeners_from_proc(probe.proc_root)
        for line in out.splitlines():
            cols = line.split()
            if len(cols) < 4 or not cols[3].rpartition(":")[2].isdigit():
                continue
            for pid in re.findall(r"pid=(\d+)", line):
                found.setdefault(int(pid), set()).add(int(cols[3].rpartition(":")[2]))
    return found


def check_servers(probe, procs, cfg):
    tool = "lsof" if probe.platform == "darwin" else "ss or /proc/net/tcp"
    listeners = _listeners(probe)
    if listeners is None:
        return _unknown("servers", "Dev servers left running", tool)
    lo, hi = cfg.port_range
    limit = cfg.thresholds["server_secs"]
    by_pid = {p.pid: p for p in procs}
    mine = {}                      # server root pid -> (root, ports)
    for pid in sorted(listeners):
        ports = [x for x in listeners[pid] if lo <= x <= hi]
        p = by_pid.get(pid)
        root = _server_root(p, by_pid, cfg) if p is not None and ports else None
        if root is not None:
            mine.setdefault(root.pid, (root, set()))[1].update(ports)
    count = len(mine)
    old = [(r, sorted(ports)) for r, ports in mine.values() if r.secs > limit]
    value = "%d listening" % count
    if not old:
        return Check("servers", "Dev servers left running", "now", "ok", value,
                     "nothing in ports %d-%d has been up over %s" % (lo, hi, _age(limit)))
    lines = ["Stop `%s` (pid %d)%s on port %s, up %s, holding %s GB" % (
        p.cmd[:40], p.pid, _where(probe, p), ", ".join(map(str, ports)),
        _age(p.secs), _gb1(p.rss)) for p, ports in old]
    return Check("servers", "Dev servers left running", "now", "warn", value,
                 "a server has been up over %s, likely forgotten" % _age(limit),
                 "\n".join(lines), "; ".join("kill %d" % p.pid for p, _ in old),
                 sum(p.rss for p, _ in old), "memory",
                 {p.pid: p.rss for p, _ in old})


_RUNNERS = ("npm", "npx", "yarn", "pnpm")


def _is_wrapper(p, cfg):
    """A parent that only runs something else: a shell running `-c`, a package
    runner, or a server or test command. Interactive shells are not."""
    words = p.cmd.split()
    if not words:
        return False
    base = os.path.basename(words[0])
    if base == "node" and len(words) > 1:
        base = os.path.basename(words[1])
    if base in _SHELLS:
        return base == "env" or "-c" in words[1:]
    return (base in _RUNNERS or _is_server(p, cfg)
            or any(re.search(x, p.cmd) for x in cfg.test_patterns))


def check_orphans(procs, agents, cfg):
    by_pid = {p.pid: p for p in procs}
    kids = {}
    for p in procs:
        kids.setdefault(p.ppid, []).append(p)
    agent_pids = {a.proc.pid for a in agents}

    def orphaned(p):
        """True when p, or p reached through wrapper parents only, has ppid 1.
        Terminal apps, tmux, sshd and editors also sit at ppid 1, so the walk
        stops (not orphaned) at an interactive shell or any other parent."""
        seen, cur = {p.pid}, p
        while True:
            if cur.ppid == 1:
                return True
            up = by_pid.get(cur.ppid)
            if (up is None or up.pid in seen or up.pid in agent_pids
                    or not _is_wrapper(up, cfg)):
                return False
            seen.add(up.pid)
            cur = up

    def subtree(p):
        seen, todo, total = set(), [p], 0
        while todo:
            c = todo.pop()
            if c.pid not in seen:
                seen.add(c.pid)
                total += c.rss
                todo.extend(kids.get(c.pid, []))
        return total, seen

    roots, covered = [], set()
    for run in test_runs(procs, cfg.test_patterns):
        covered.update(c.pid for c in run.procs)
        if orphaned(run.root):
            roots.append((run.root, run.memory, "test run"))
    for p in procs:
        if p.pid in covered or not _is_server(p, cfg):
            continue
        up = by_pid.get(p.ppid)
        if up is not None and _is_server(up, cfg):
            continue                      # folded into the outer server
        if orphaned(p):
            roots.append((p, subtree(p)[0], "server"))
    if not roots:
        return Check("orphans", "Orphaned processes", "now", "ok", "none",
                     "every test run and server still has its agent")
    lines = ["Stop %s `%s` (pid %d), its agent is gone, holding %s GB" % (
        kind, p.cmd[:40], p.pid, _gb1(mem)) for p, mem, kind in roots]
    return Check("orphans", "Orphaned processes", "now", "warn",
                 "%d left behind" % len(roots),
                 "work was left running after its agent exited",
                 "\n".join(lines), "; ".join("kill %d" % p.pid for p, _, _ in roots),
                 sum(m for _, m, _ in roots), "memory",
                 {p.pid: m for p, m, _ in roots})


_BROWSER_EXE = re.compile(
    r"(?:^|/)(chrome-headless-shell|headless_shell|headless shell"
    r"|google chrome[^/]*|chromium[^/]*|chrome)$")
_BROWSER_ALWAYS_HEADLESS = ("chrome-headless-shell", "headless_shell", "headless shell")


def _headless_browser(p):
    """True for the top process of a headless Chrome/Chromium (not its --type= children)."""
    low = p.cmd.lower()
    if " --type=" in low:
        return False
    m = _BROWSER_EXE.search(low.split(" --")[0].split(" about:")[0].strip())
    if not m:
        return False
    return m.group(1) in _BROWSER_ALWAYS_HEADLESS or " --headless" in low


def _browser_tool(p):
    """Which tool launched a headless browser, from its path and profile folder."""
    low = p.cmd.lower()
    for name, label in (("remotion", "Remotion"), ("playwright", "Playwright"),
                        ("puppeteer", "Puppeteer")):
        if name in low:
            return label
    return "headless"


def check_stray_browsers(procs, cfg):
    """Headless browsers left behind by a render or script that died (ppid 1)."""
    limit = cfg.thresholds["stray_browser_secs"]
    kids = {}
    for p in procs:
        kids.setdefault(p.ppid, []).append(p)
    strays = []                    # (top, tool, memory)
    for p in procs:
        if p.ppid != 1 or p.secs <= limit or not _headless_browser(p):
            continue
        seen, todo, total = set(), [p], 0
        while todo:
            c = todo.pop()
            if c.pid not in seen:
                seen.add(c.pid)
                total += c.rss
                todo.extend(kids.get(c.pid, []))
        strays.append((p, _browser_tool(p), total))
    if not strays:
        return Check("stray_browsers", "Stray render browsers", "now", "ok", "none",
                     "no headless browser has been orphaned over %s" % _age(limit))
    strays.sort(key=lambda s: s[0].pid)
    lines = []
    for tool in sorted({t for _, t, _ in strays}):
        group = [s for s in strays if s[1] == tool]
        lines.append("Stop %d stray %s browser%s (oldest %s), holding %s GB" % (
            len(group), tool, "" if len(group) == 1 else "s",
            _words(max(p.secs for p, _, _ in group)), _gb1(sum(m for _, _, m in group))))
    total = sum(m for _, _, m in strays)
    return Check("stray_browsers", "Stray render browsers", "now", "warn",
                 "%d left behind" % len(strays),
                 "headless browsers outlived the render that started them",
                 "\n".join(lines), "kill " + " ".join(str(p.pid) for p, _, _ in strays),
                 total, "memory", {p.pid: m for p, _, m in strays})


# ---------------------------------------------------------- disk checks
_IGNORED_DIRS = {"log", "tmp", "node_modules", ".git", "dist", "build", "coverage"}
_IGNORED_REL = {"app/assets/builds"}


def _walk_files(path, skip_ignored=False):
    """Yield (stat, error) for every file under path; never follows symlinks."""
    stack = [(path, "")]
    while stack:
        top, rel = stack.pop()
        try:
            with os.scandir(top) as it:
                entries = list(it)
        except OSError:
            yield None, True
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    sub = (rel + "/" + e.name).lstrip("/")
                    if skip_ignored and (e.name in _IGNORED_DIRS or sub in _IGNORED_REL):
                        continue
                    stack.append((e.path, sub))
                else:
                    yield e.stat(follow_symlinks=False), False
            except OSError:
                yield None, True


def size_of(paths):
    """(bytes, partial) under paths. Unreadable paths are skipped, partial=True."""
    total, partial = 0, False
    for path in paths:
        try:
            st = os.lstat(path)
        except OSError:
            partial = True
            continue
        if not stat.S_ISDIR(st.st_mode):
            total += st.st_size
            continue
        for st, err in _walk_files(path):
            partial = partial or err
            total += st.st_size if st else 0
    return total, partial


def _last_edit(path):
    """Newest file mtime, ignoring log/ tmp/ node_modules/ .git/ and build folders."""
    newest = 0.0
    for st, _ in _walk_files(path, skip_ignored=True):
        if st:
            newest = max(newest, st.st_mtime)
    if not newest:
        try:
            newest = os.stat(path).st_mtime
        except OSError:
            pass
    return newest


def _sized(paths):
    """(bytes, note, partial); the note says when some folders couldn't be read."""
    total, partial = size_of(paths)
    return total, (" (some folders couldn't be read)" if partial else ""), partial


def _dq(path):
    return '"%s"' % re.sub(r'(["\\$`])', r"\\\1", path)


def _mine(path):
    try:
        return os.lstat(path).st_uid == os.getuid()
    except OSError:
        return False


def disk_free(probe, env):
    """Free bytes on the machine's main volume, or None."""
    s = probe.statvfs(_disk_volume(probe))
    return s.f_bavail * s.f_frsize if s else None


def check_disk(probe, env, cfg):
    free = disk_free(probe, env)
    if free is None:
        return _unknown("disk", "Disk space", "disk space", "disk")
    floor = disk_floor_for(cfg, env)
    if free < floor:
        status, why = "red", "under the %s GB floor for a new agent's installs and logs" % _gb0(floor)
    elif free < 2 * floor:
        status, why = "warn", "free space is within twice the %s GB floor" % _gb0(floor)
    else:
        status, why = "ok", "well above the %s GB floor" % _gb0(floor)
    return Check("disk", "Disk space", "disk", status, "%s GB free" % _gb1(free), why)


def _bulk_cwds(probe):
    """{pid: cwd} from one lsof call, cached on the probe; None if it fails."""
    if not hasattr(probe, "_bulk_cwd_map"):
        out = probe.run(["lsof", "-a", "-d", "cwd", "-Fpn"], timeout=15)
        cwds = None
        if out is not None:
            cwds, pid = {}, None
            for line in out.splitlines():
                if line.startswith("p") and line[1:].isdigit():
                    pid = int(line[1:])
                elif line.startswith("n") and pid is not None and len(line) > 1:
                    cwds.setdefault(pid, line[1:])
        probe._bulk_cwd_map = cwds
    return probe._bulk_cwd_map


def _fill_cwds(probe, procs):
    """Fill cwd for every proc not yet looked up: one bulk lsof on macOS. If
    that fails, cwds stay unknown (no per-pid lsof for hundreds of processes);
    elsewhere each cwd is a cheap /proc readlink."""
    todo = [p for p in procs if p.cwd is None and not getattr(p, "_cwd_tried", False)]
    mac = probe.platform == "darwin"
    bulk = _bulk_cwds(probe) if todo and mac else None
    for p in todo:
        if bulk is not None:
            p.cwd = bulk.get(p.pid)
        elif not mac:
            fill_cwd(probe, p)
        p._cwd_tried = True


def _cwds_known(procs, probe):
    """True if any process's folder could be read (else busy can't be known)."""
    _fill_cwds(probe, procs)
    return any(p.cwd for p in procs)


def procs_in(path, procs, probe):
    """Processes whose working folder is inside path (cwd looked up on demand)."""
    base = os.path.realpath(path)
    found = []
    _fill_cwds(probe, procs)
    for p in procs:
        if not p.cwd:
            continue
        cwd = os.path.realpath(p.cwd)
        if cwd == base or cwd.startswith(base.rstrip(os.sep) + os.sep):
            found.append(p)
    return found


@dataclasses.dataclass
class Worktree:
    path: str
    branch: str
    busy: list
    last_edit: float
    merged: bool
    clean: bool
    stale: bool
    repo: str = ""
    unpushed: "int | None" = None   # commits on no remote; None = couldn't tell
    dirty: "bool | None" = None     # uncommitted changes to tracked files
    _sizes: dict = dataclasses.field(default_factory=dict, repr=False)

    def _measure(self, key, path):
        if key not in self._sizes:
            self._sizes[key] = size_of([path])[0]
        return self._sizes[key]

    @property
    def size(self):
        """Bytes in the worktree, measured on first use (a walk can take seconds)."""
        return self._measure("size", self.path)

    @property
    def log_size(self):
        return self._measure("log", os.path.join(self.path, "log"))


def _is_repo(path):
    return os.path.isdir(os.path.join(path, ".git"))


def _subdirs(path):
    """Sorted child directories, skipping hidden ones and node_modules."""
    found = sorted(glob.glob(os.path.join(glob.escape(path), "*")))
    return [c for c in found if os.path.isdir(c)
            and os.path.basename(c) != "node_modules"]


def _repos(roots):
    """Repos at root, root/*, or root/*/* (only inside a real folder that isn't a repo).

    Deduped by real path, so a symlink alias never lists a repo twice.
    """
    seen, out = set(), []
    for root in roots:
        root = os.path.expanduser(root)
        cands = [root]
        for child in _subdirs(root):
            cands.append(child)
            if not _is_repo(child) and not os.path.islink(child):
                cands.extend(_subdirs(child))
        for cand in cands:
            real = os.path.realpath(cand)
            if _is_repo(cand) and real not in seen:
                seen.add(real)
                out.append(cand)
    return out


def _default_branch(probe, repo):
    ref = (probe.run(["git", "-C", repo, "symbolic-ref", "--short",
                      "refs/remotes/origin/HEAD"]) or "").strip()
    if ref:
        return ref[7:] if ref.startswith("origin/") else ref
    for name in ("main", "master"):
        if probe.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet",
                      "refs/heads/" + name]):
            return name
    return None


def _unpushed(probe, path, has_remote):
    """Commits in a worktree that exist on no remote, or None if git can't say.

    With an upstream, compare by patch (`git cherry`, "+" lines), so a rebase
    or amend that was pushed does not look unpushed. With none, or one that is
    gone, count commits reachable from no remote branch. A repo with no remote
    at all has nothing to push to, so it is not reported.
    """
    if not has_remote:
        return None
    up = probe.run(["git", "--no-optional-locks", "-C", path, "rev-parse",
                    "--abbrev-ref", "--symbolic-full-name", "@{u}"])
    if up and up.strip():
        text = probe.run(["git", "--no-optional-locks", "-C", path, "cherry", "@{u}", "HEAD"])
        if text is not None:
            return sum(1 for ln in text.splitlines() if ln.startswith("+"))
    text = probe.run(["git", "--no-optional-locks", "-C", path, "rev-list", "--count",
                      "HEAD", "--not", "--remotes"])
    return int(text) if text and text.strip().isdigit() else None


def list_worktrees(probe, roots, procs=(), stale_days=7, now=None):
    """Linked worktrees under roots with a verdict; None if git can't list them."""
    now = time.time() if now is None else now
    out, known = [], None
    for repo in _repos(roots):
        text = probe.run(["git", "-C", repo, "worktree", "list", "--porcelain"])
        if text is None:
            return None
        default = _default_branch(probe, repo)
        merged_out = probe.run(["git", "-C", repo, "branch", "--merged", default]) if default else None
        merged_set = {ln.strip().lstrip("*+ ").strip() for ln in (merged_out or "").splitlines()}
        has_remote = bool((probe.run(["git", "-C", repo, "remote"]) or "").strip())
        for block in text.strip().split("\n\n")[1:]:
            info = dict(ln.partition(" ")[::2] for ln in block.splitlines())
            path = info.get("worktree")
            if not path:
                continue
            branch = info.get("branch", "").replace("refs/heads/", "")
            status = probe.run(["git", "--no-optional-locks", "-C", path,
                                "status", "--porcelain"])
            if known is None:
                known = _cwds_known(procs, probe)
            busy = procs_in(path, procs, probe)
            last = _last_edit(path)
            merged = bool(branch) and branch in merged_set
            clean = status is not None and status.strip() == ""
            stale = (known and merged and clean and not busy
                     and now - last >= stale_days * 86400)
            tracked = probe.run(["git", "--no-optional-locks", "-C", path, "status",
                                 "--porcelain", "--untracked-files=no"])
            out.append(Worktree(path, branch, busy, last, merged, clean, stale, repo,
                                _unpushed(probe, path, has_remote),
                                None if tracked is None else tracked.strip() != ""))
    return out


def _stale_value(names):
    """"3 stale · wt-a, wt-b, wt-c": up to four names, then "and N more"."""
    shown = ", ".join(names[:4])
    if len(names) > 4:
        shown += " and %d more" % (len(names) - 4)
    return "%d stale · %s" % (len(names), shown)


def _ago(secs):
    """"3 days", "4 weeks", "2 months": how long ago, in one coarse unit."""
    days = int(secs // 86400)
    if days < 1:
        return "under a day" if secs < 7200 else "%d hours" % (secs // 3600)
    if days < 14:
        return "%d day%s" % (days, "" if days == 1 else "s")
    if days < 60:
        return "%d weeks" % (days // 7)
    return "%d months" % (days // 30)


def _unsaved(w, days, now):
    """What an idle worktree holds that exists nowhere else, as a phrase; "" if
    nothing is at risk. Busy or recently touched work is somebody's current job."""
    if w.busy or now - w.last_edit < days * 86400:
        return ""
    bits = []
    if w.unpushed:
        bits.append("%d commit%s never pushed" % (w.unpushed, "" if w.unpushed == 1 else "s"))
    if w.dirty:
        bits.append("uncommitted changes, last touched %s ago" % _ago(now - w.last_edit))
    return "; ".join(bits)


def check_worktrees(probe, cfg, procs, wts=None, now=None):
    """wts: an already-made list_worktrees() result, so a full run lists once."""
    now = time.time() if now is None else now
    days = cfg.thresholds["worktree_stale_days"]
    if not cfg.roots:
        return _no_roots("worktrees", "Old worktrees")
    if wts is None:
        wts = list_worktrees(probe, cfg.roots, procs, days, now)
    if wts is None:
        return _unknown("worktrees", "Old worktrees", "git worktree", "disk")
    if wts and not _cwds_known(procs, probe):
        return _unknown("worktrees", "Old worktrees",
                        "which processes are in each worktree (lsof)", "disk")
    unsaved = [(w, _unsaved(w, days, now)) for w in wts]
    unsaved = [(w, what) for w, what in unsaved if what]
    risky = {w.path for w, _ in unsaved}
    stale = [w for w in wts if w.stale and w.path not in risky]
    if not stale and not unsaved:
        return Check("worktrees", "Old worktrees", "disk", "ok",
                     "%d worktrees" % len(wts), "none are merged, clean and idle %d+ days" % days)
    value, why, fix, cmd = [], [], [], ""
    if stale:
        value.append(_stale_value([os.path.basename(w.path) for w in stale]))
        why.append("safe to remove: " + ", ".join(
            "%s (merged, clean, idle %d+ days)" % (os.path.basename(w.path), days) for w in stale))
        fix.append("Remove worktrees whose branch is merged and that have no changes.")
        cmd = "\n".join("git -C %s worktree remove %s" % (shlex.quote(w.repo), shlex.quote(w.path))
                        for w in stale)
    if unsaved:
        names = [os.path.basename(w.path) for w, _ in unsaved]
        shown = ", ".join(names[:4]) + (" and %d more" % (len(names) - 4) if len(names) > 4 else "")
        value.append("%d unsaved · %s" % (len(names), shown))
        why.append("idle %d+ days with work that exists nowhere else" % days)
        fix += ["%s: %s" % (os.path.basename(w.path), what) for w, what in unsaved]
        fix.append("Push the branch and open a PR, or review the changes. Nothing here "
                   "is safe to remove.")
    return Check("worktrees", "Old worktrees", "disk", "warn", "; ".join(value),
                 "; ".join(why), "\n".join(fix), cmd,
                 sum(w.size for w in stale) if stale else 0, "disk" if stale else "")


def _no_roots(cid, name):
    """No roots: none of the default folders exist (a fresh VM) or roots = [].
    Nothing exists to check, which is not a failed probe, so this is ok; the
    why says how to point it at repos that live elsewhere."""
    return Check(cid, name, "disk", "ok", "no repos",
                 "no repo folders to scan (by default, whichever of %s exist); if "
                 "your repos live elsewhere, set roots in ~/.config/host-headroom/config.toml"
                 % ", ".join(DEFAULT_ROOTS))


def check_logs(cfg):
    if not cfg.roots:
        return _no_roots("logs", "Big logs")
    limit = cfg.thresholds["log_bytes"]
    seen, big, sizes = set(), [], []
    for root in cfg.roots:
        root = glob.escape(os.path.expanduser(root))
        for pat in ("log/*.log", "*/log/*.log", "*/*/log/*.log"):
            for f in sorted(glob.glob(os.path.join(root, pat))):
                real = os.path.realpath(f)
                if real in seen or os.path.islink(f):
                    continue
                seen.add(real)
                try:
                    size = os.stat(f).st_size
                except OSError:
                    continue
                sizes.append((f, size))
                if size > limit:
                    big.append((f, size))
    if not big:
        return Check("logs", "Big logs", "disk", "ok", "none", "no log is over %d MB" % (limit // MB),
                     sizes=sizes)
    return Check("logs", "Big logs", "disk", "warn", "%d over %d MB" % (len(big), limit // MB),
                 ", ".join("%s (%s GB)" % (f, "%.2f" % (s / GB)) for f, s in big),
                 "Empty the log files you don't need; they grow without limit.",
                 "\n".join(": > " + shlex.quote(f) for f, _ in big),
                 sum(s for _, s in big), "disk", sizes=sizes)


_UNSET = object()
_WT_DB = re.compile(r"^(.+?)_test_wt_(.+)$")


def _leftover_dbs(dbs, wts, repos, roots=()):
    """(leftover, not_judged) test DBs.

    The app prefix only decides WHETHER a DB is judged (it must match a scanned
    repo's folder name). Once judged, it is alive if its topic, with or without a
    trailing _N, names a linked worktree of ANY scanned repo, or a wt-<topic>
    folder exists beside a listed worktree or at most one level under a root.
    Doubt means not leftover.
    """
    apps = {os.path.basename(r).replace("-", "_") for r in repos}
    alive = {os.path.basename(r).replace("-", "_") for r in repos}
    alive |= {os.path.basename(w.path).replace("-", "_") for w in wts}
    parents = {os.path.dirname(w.path) for w in wts}
    for root in roots:
        root = os.path.expanduser(root)
        parents.add(root)
        parents.update(_subdirs(root))
    gone, unjudged = [], []
    for name, size in dbs:
        m = _WT_DB.match(name)
        if not m:
            continue
        if m.group(1) not in apps:
            unjudged.append((name, size))
            continue
        topic = m.group(2)
        topics = {topic, re.sub(r"_\d+$", "", topic)}
        if any("wt_" + t in alive for t in topics):
            continue
        folders = {"wt-" + t.replace("_", "-") for t in topics} | {"wt-" + t for t in topics}
        if any(os.path.isdir(os.path.join(d, f)) for d in parents for f in folders):
            continue
        gone.append((name, size))
    return gone, unjudged


# Naming and sizing are two queries. The names are a plain catalog read (0.8 s
# idle, mostly psql starting up). pg_database_size walks every database's files:
# 12 s on a Mac busy writing files (wild run mac8-20261125-2), past 20 s in run 4,
# so sizing gets its own time limit and failing it only loses the sizes. Names
# get at most 8 s; sizes get whatever is left of 1.0.3's single 20 s limit.
PSQL_NAMES_TIMEOUT = 8
PSQL_BUDGET = 20
_clock = time.monotonic                  # tests replace it
_TEST_DB_WHERE = "from pg_database where datname like '%test%'"


def _psql(probe, sql, timeout):
    return probe.run(["psql", "-w", "-d", "postgres", "-Atqc", sql], timeout=timeout)


def check_test_dbs(probe, cfg, wts=_UNSET):
    """wts: an already-made list_worktrees() result (None = couldn't list)."""
    if not probe.which("psql"):
        return None                      # Postgres is optional
    started = _clock()
    out = _psql(probe, "select datname " + _TEST_DB_WHERE, PSQL_NAMES_TIMEOUT)
    if out is None:
        return _unknown("test_dbs", "Test databases", "test databases", "disk")
    names = sorted({line.strip() for line in out.splitlines() if line.strip()})
    sized = False
    sizes = {}
    left = PSQL_BUDGET - (_clock() - started)
    if names and left >= 1:
        sized_out = _psql(probe, "select datname, pg_database_size(datname) " + _TEST_DB_WHERE,
                          left)
        if sized_out is not None:
            sized = True
            for line in sized_out.splitlines():
                name, _, n = line.rpartition("|")
                if n.strip().isdigit():
                    sizes[name.strip()] = int(n)
    # A database made between the two queries has no size: count it as 0.
    dbs = [(nm, sizes.get(nm, 0)) for nm in names]
    dbs.sort(key=lambda t: (-t[1], t[0]))
    n, total = len(dbs), sum(sz for _, sz in dbs)
    measured = [(nm, sz) for nm, sz in dbs if nm in sizes]
    value = "%d · %s GB" % (n, _gb1(total)) if sized or not names else "%d · size unknown" % n
    unsized = " (sizes couldn't be read)" if names and not sized else ""
    has_wt = any(_WT_DB.match(name) for name, _ in dbs)
    repos = _repos(cfg.roots) if has_wt else []
    if wts is _UNSET:
        wts = list_worktrees(probe, cfg.roots) if repos else None
    if not repos:
        wts = None                       # nothing scanned: can't call anything gone
    gone, unjudged = _leftover_dbs(dbs, wts, repos, cfg.roots) if wts is not None else ([], [])
    status = "warn" if gone or n > 20 else "ok"
    if gone:
        why = "%d leftover test database%s (their worktree is gone): %s" % (
            len(gone), "" if len(gone) == 1 else "s", ", ".join(nm for nm, _ in gone[:8]))
        if len(gone) > 8:
            why += ", +%d more" % (len(gone) - 8)
        why += unsized
        return Check("test_dbs", "Test databases", "disk", status, value, why,
                     "Drop the databases whose worktree is gone.",
                     "\n".join("dropdb --if-exists " + shlex.quote(nm) for nm, _ in gone),
                     sum(sz for _, sz in gone), "disk", sizes=measured)
    why = ("%d test databases is a lot; drop the ones no worktree uses" % n
           if n > 20 else "%d test databases" % n)
    if dbs:
        why += ": " + ", ".join(nm for nm, _ in dbs[:3])
    if has_wt and wts is None:
        why += " (couldn't list worktrees, so none are called leftover)"
    elif unjudged:
        why += " (%d worktree databases not judged: their repo isn't under roots)" % len(unjudged)
    return Check("test_dbs", "Test databases", "disk", status, value, why + unsized,
                 sizes=measured)


def _glob_mine(pattern):
    return [p for p in sorted(glob.glob(pattern)) if _mine(p)]


CHROME_CLONE_GLOB = "/private/var/folders/*/*/X/com.google.Chrome.code_sign_clone"
_CHROME_FIX = ("Quit Chrome, then delete the copies. To stop new ones, start Chrome "
               "with --disable-features=MacAppCodeSignClone.")


def _non_empty(path):
    try:
        with os.scandir(path) as it:
            return any(True for _ in it)
    except OSError:
        return True              # can't look inside: assume it holds a copy


def _copies(n):
    return "1 copy" if n == 1 else "%d copies" % n


def check_chrome_copies(probe, pattern=None, sized=True):
    """sized=False (for --brief) skips the size walk: a non-empty copy folder
    is reported red, since one Chrome copy is over a gigabyte."""
    if probe.platform != "darwin":
        return None
    paths = _glob_mine(pattern or CHROME_CLONE_GLOB)
    if not sized:
        full = [p for p in paths if _non_empty(p)]
        if not full:
            return Check("chrome_copies", "Chrome leftover copies", "disk", "ok", "none",
                         "no leftover Chrome copies")
        return Check("chrome_copies", "Chrome leftover copies", "disk", "red",
                     "%d found" % len(full),
                     "Chrome left %s of itself (not sized in --brief)" % _copies(len(full)),
                     _CHROME_FIX, "\n".join("rm -rf " + _dq(p) for p in full))
    total, _, partial = _sized(paths)
    if not paths:
        return Check("chrome_copies", "Chrome leftover copies", "disk", "ok", "none",
                     "no leftover Chrome copies")
    status = "red" if total > GB else "warn" if total > 300 * MB else "ok"
    why = "Chrome left %s of itself" % _copies(len(paths)) + (" (some folders couldn't be read)" if partial else "")
    sizes = [("Chrome leftover copies", total)]
    if status == "ok":
        if partial:
            status = "unknown"
        return Check("chrome_copies", "Chrome leftover copies", "disk", status,
                     "%s GB" % _gb1(total), why, sizes=sizes)
    return Check("chrome_copies", "Chrome leftover copies", "disk", status,
                 "%s GB" % _gb1(total), why, _CHROME_FIX,
                 "\n".join("rm -rf " + _dq(p) for p in paths), total, "disk", sizes=sizes)


def _tmpdir():
    """$TMPDIR or /tmp. Not tempfile.gettempdir(): that writes a probe file."""
    return os.environ.get("TMPDIR") or "/tmp"


def check_leftovers(probe):
    tmp = _tmpdir()
    paths = glob.glob(os.path.join(glob.escape(tmp), "remotion-*"))
    if probe.platform == "darwin":
        paths += _glob_mine("/private/var/folders/*/*/T/remotion-*")
    # Never follow the entry itself: skip symlinks, resolve only the parent folder.
    paths = sorted({os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))
                    for p in paths if not os.path.islink(p)})
    sized, partial = [], False
    for p in paths:
        n, part = size_of([p])
        sized.append((n, p))
        partial = partial or part
    total = sum(n for n, _ in sized)
    note = " (some folders couldn't be read)" if partial else ""
    home = os.path.expanduser("~")
    pw = [p for p in (os.path.join(home, "Library/Caches/ms-playwright"),
                      os.path.join(home, ".cache/ms-playwright")) if os.path.isdir(p)]
    pw_size = size_of(pw)[0]
    why = "%d Remotion render folders" % len(paths) + note
    if paths:
        ranked = sorted(sized, key=lambda t: (-t[0], t[1]))
        why += ": " + ", ".join("%s (%s GB)" % (os.path.basename(p), _gb1(n))
                                for n, p in ranked[:5])
        if len(ranked) > 5:
            why += ", +%d more" % (len(ranked) - 5)
    if pw:
        why += "; Playwright browsers use %s GB (for information)" % _gb1(pw_size)
    status = "red" if total > 2 * GB else "warn" if total > 500 * MB else "ok"
    if partial and status == "ok":
        status = "unknown"
    return Check("leftovers", "Render leftovers", "disk", status, "%s GB" % _gb1(total), why,
                 "Delete old render folders once no render is running." if status != "ok" else "",
                 "\n".join("rm -rf " + shlex.quote(p) for p in paths)
                 if status in ("warn", "red") else "",
                 total if status in ("warn", "red") else 0, "disk",
                 sizes=[(os.path.basename(p), n) for n, p in sized])


SCRATCH_STALE_SECS = 36 * 3600
SCRATCH_WARN_BYTES = GB


def _scan_tree(path):
    """(bytes, newest mtime, partial) for a folder; never follows symlinks.

    The newest mtime counts folders as well as files, so a file just made or
    deleted counts as a change. An entry that vanishes mid-walk is skipped,
    not an error: scratch folders churn while a session runs.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return 0, 0.0, False
    except OSError:
        return 0, 0.0, True
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size, st.st_mtime, False
    total, newest, partial, stack = 0, st.st_mtime, False, [path]
    while stack:
        top = stack.pop()
        try:
            with os.scandir(top) as it:
                entries = list(it)
        except FileNotFoundError:
            continue
        except OSError:
            partial = True
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                partial = True
                continue
            newest = max(newest, st.st_mtime)
            if stat.S_ISDIR(st.st_mode):
                stack.append(e.path)
            else:
                total += st.st_size
    return total, newest, partial


def _scratch_scan(root, now):
    """(total bytes, partial, stale) for a Claude Code scratch root, where stale
    is [(bytes, path)] of session folders unchanged for 36 h; None if the root
    can't be listed."""
    total, partial, stale = 0, False, []
    try:
        projects = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError:
        return None
    for proj in projects:
        try:
            is_dir = proj.is_dir(follow_symlinks=False)
            sessions = sorted(os.scandir(proj.path), key=lambda e: e.name) if is_dir else []
        except OSError:
            partial = True
            continue
        if not is_dir:
            n, _, part = _scan_tree(proj.path)
            total, partial = total + n, partial or part
            continue
        for sess in sessions:
            n, newest, part = _scan_tree(sess.path)
            total, partial = total + n, partial or part
            # A folder that couldn't be fully read is never called stale.
            if (not part and sess.is_dir(follow_symlinks=False)
                    and now - newest >= SCRATCH_STALE_SECS):
                stale.append((n, sess.path))
    stale.sort(key=lambda t: (-t[0], t[1]))
    return total, partial, stale


def check_claude_scratch(probe, root=None, now=None):
    """Claude Code scratch (root/<project>/<session>/): its size, and the
    session folders where nothing changed in 36 h, each with its own rm."""
    root = root or probe.claude_scratch_root()
    now = time.time() if now is None else now
    name = "Claude Code scratch"
    if not os.path.isdir(root) or os.path.islink(root):
        return Check("claude_scratch", name, "disk", "ok", "none",
                     "no Claude Code scratch folder at %s" % root)
    scan = _scratch_scan(root, now)
    if scan is None:
        return _unknown("claude_scratch", name, "Claude Code scratch (%s)" % root, "disk")
    total, partial, stale = scan
    stale_total = sum(n for n, _ in stale)
    note = " (some folders couldn't be read)" if partial else ""
    why = "%s holds %s GB%s" % (root, _gb1(total), note)
    if stale:
        why += "; %d session folder%s idle 36+ h: " % (len(stale), "" if len(stale) == 1 else "s")
        why += ", ".join("%s (%s GB)" % (os.path.relpath(p, root), _gb1(n)) for n, p in stale[:5])
        if len(stale) > 5:
            why += ", +%d more" % (len(stale) - 5)
    status = "warn" if stale_total >= SCRATCH_WARN_BYTES else "ok"
    if partial and status == "ok":
        status = "unknown"
    value = "%s GB" % _gb1(total) + (" · %d stale" % len(stale) if stale else "")
    sizes = [(name, total)]
    if status != "warn":
        return Check("claude_scratch", name, "disk", status, value, why, sizes=sizes)
    return Check("claude_scratch", name, "disk", status, value, why,
                 "Delete session folders where no file changed in 36 hours.",
                 "\n".join("rm -rf " + shlex.quote(p) for _, p in stale),
                 stale_total, "disk", sizes=sizes)


def check_agent_files(scratch_root=None):
    """scratch_root: Claude Code's scratch area, which has its own check."""
    home, tmp = os.path.expanduser("~"), _tmpdir()
    paths = [os.path.join(home, ".claude"), os.path.join(home, ".codex")]
    paths += glob.glob(os.path.join(glob.escape(tmp), "claude-*"))
    skip = os.path.realpath(scratch_root) if scratch_root else None
    paths = [p for p in paths if os.path.exists(p) and os.path.realpath(p) != skip]
    total, note, partial = _sized(paths)
    status = "warn" if total > 8 * GB else "ok"
    if partial and status == "ok":
        status = "unknown"
    return Check("agent_files", "Agent files", "disk", status, "%s GB" % _gb1(total),
                 "~/.claude, ~/.codex and scratch folders hold %s GB%s" % (_gb1(total), note),
                 "Lower Claude Code's cleanupPeriodDays setting so old sessions are removed sooner."
                 if status == "warn" else "", sizes=[("Agent files", total)])


def _dev_dirs(top):
    """Folders under top that are reinstallable: node_modules, and any folder
    holding a pyvenv.cfg (a Python virtualenv). Never follows symlinks, never
    looks inside .git or inside a folder it already named."""
    found, stack = [], [top]
    while stack:
        here = stack.pop()
        try:
            with os.scandir(here) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir(follow_symlinks=False) or e.name == ".git":
                    continue
            except OSError:
                continue
            if e.name == "node_modules" or os.path.isfile(os.path.join(e.path, "pyvenv.cfg")):
                found.append(e.path)
            else:
                stack.append(e.path)
    return found


def _playwright_dir(probe):
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom and custom != "0":
        return os.path.expanduser(custom)
    home = os.path.expanduser("~")
    return os.path.join(home, "Library/Caches/ms-playwright" if probe.platform == "darwin"
                        else ".cache/ms-playwright")


_PW_ENTRY = re.compile(r"^([a-z][a-z_]*)-(\d+)$")
DEV_CACHES_WARN_BYTES = GB


def _old_playwright(probe):
    """Paths of Playwright browser folders that a newer revision of the same
    family (chromium, firefox, webkit, ...) has replaced."""
    base = _playwright_dir(probe)
    try:
        names = os.listdir(base)
    except OSError:
        return []
    best = {}
    for n in names:
        m = _PW_ENTRY.match(n)
        if m:
            best[m.group(1)] = max(best.get(m.group(1), 0), int(m.group(2)))
    return sorted(os.path.join(base, n) for n in names
                  if _PW_ENTRY.match(n) and int(_PW_ENTRY.match(n).group(2))
                  < best[_PW_ENTRY.match(n).group(1)])


def check_dev_caches(probe, cfg, wts, scratch_root=None, now=None):
    """Reinstallable weight: old Playwright browser revisions, and node_modules
    and Python virtualenvs inside stale worktrees and stale Claude Code scratch
    folders. Each is named with its own rm. wts: list_worktrees() result, or
    None when it couldn't be made (the worktree part is skipped)."""
    now = time.time() if now is None else now
    name = "Dev caches"
    items = [(p, "Playwright " + os.path.basename(p)) for p in _old_playwright(probe)]
    for w in wts or []:
        if w.stale and not w.busy:
            items += [(p, "%s in %s" % (os.path.relpath(p, w.path), os.path.basename(w.path)))
                      for p in _dev_dirs(w.path)]
    root = scratch_root or probe.claude_scratch_root()
    scan = _scratch_scan(root, now) if os.path.isdir(root) and not os.path.islink(root) else None
    for _, sess in (scan[2] if scan else []):
        items += [(p, "%s in scratch %s" % (os.path.relpath(p, sess), os.path.relpath(sess, root)))
                  for p in _dev_dirs(sess)]
    sized, partial = [], False
    for path, label in items:
        n, part = size_of([path])
        sized.append((n, path, label))
        partial = partial or part
    sized.sort(key=lambda t: (-t[0], t[1]))
    total = sum(n for n, _, _ in sized)
    if not sized:
        return Check("dev_caches", name, "disk", "ok", "none",
                     "no old Playwright browsers, and no installs in stale worktrees or scratch",
                     sizes=[(name, 0)])
    why = "%d leftover%s: " % (len(sized), "" if len(sized) == 1 else "s") + ", ".join(
        "%s (%s GB)" % (label, _gb1(n)) for n, _, label in sized[:5])
    if len(sized) > 5:
        why += ", +%d more" % (len(sized) - 5)
    if partial:
        why += " (some folders couldn't be read)"
    status = "warn" if total >= DEV_CACHES_WARN_BYTES else "ok"
    value = "%s GB · %d leftover%s" % (_gb1(total), len(sized), "" if len(sized) == 1 else "s")
    if status != "warn":
        return Check("dev_caches", name, "disk", status, value, why, sizes=[(name, total)])
    return Check("dev_caches", name, "disk", status, value, why,
                 "Delete what a newer install replaced; node_modules and virtualenvs "
                 "can be rebuilt, old Playwright browsers re-download on demand.",
                 "\n".join("rm -rf " + shlex.quote(p) for _, p, _ in sized),
                 total, "disk", sizes=[(name, total)])


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def check_context_files(cfg):
    """Instruction files that load into every session. Claude Code reads only
    the first ~200 lines of a memory index (MEMORY.md), and a big CLAUDE.md
    costs context on every turn. None when there is no ~/.claude."""
    home = os.path.expanduser("~")
    claude = os.path.join(home, ".claude")
    if not os.path.isdir(claude):
        return None
    max_lines = cfg.thresholds["memory_index_lines"]
    max_bytes = cfg.thresholds["instructions_bytes"]
    over, count = [], 0
    for path in sorted(glob.glob(os.path.join(glob.escape(claude), "projects", "*",
                                              "memory", "MEMORY.md"))):
        text = _read_text(path)
        if text is None:
            continue
        count += 1
        n = len(text.splitlines())
        if n >= max_lines:
            project = os.path.basename(os.path.dirname(os.path.dirname(path)))
            over.append("%s: MEMORY.md is %d lines (Claude Code cuts it off near 200)"
                        % (project, n))
    files = [(os.path.join(claude, "CLAUDE.md"), "~/.claude/CLAUDE.md")]
    files += [(os.path.join(r, "CLAUDE.md"), "%s/CLAUDE.md" % os.path.basename(r))
              for r in _repos(cfg.roots)]
    for path, label in files:
        try:
            size = os.stat(path).st_size
        except OSError:
            continue
        count += 1
        if size > max_bytes:
            over.append("%s is %.1f KB and loads into every session" % (label, size / 1024))
    if not over:
        return Check("context_files", "Instruction files", "now", "ok",
                     "%d files" % count, "%d instruction files, none over the limits" % count)
    memory = any("MEMORY.md" in o for o in over)
    fix = []
    if memory:
        fix.append("Archive finished entries into one line or move detail into the "
                   "memory files.")
    if any("CLAUDE.md" in o for o in over):
        fix.append("Trim CLAUDE.md to what is needed before a task starts; move the rest "
                   "into files that are read on demand.")
    return Check("context_files", "Instruction files", "now", "warn",
                 "%d over the limit" % len(over), "; ".join(over), "\n".join(fix))


def _iso_age(text, now):
    """Seconds since an ISO-8601 timestamp, or None if it can't be read."""
    try:
        when = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return now - when.timestamp()


CLOUD_TIMEOUT = 15
SANDBOX_WARN_SECS = 12 * 3600


def _cloud_unknown(cid, name, why):
    return Check(cid, name, "now", "unknown", "unknown", "couldn't check: " + why)


def _json_or_none(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def check_sandboxes(probe, now=None):
    """Daytona sandboxes that are running (opt-in: config cloud = ["daytona"]).
    Warns when one has been started for more than 12 hours."""
    now = time.time() if now is None else now
    name = "Daytona sandboxes"
    if not probe.which("daytona"):
        return _cloud_unknown("sandboxes", name, "the daytona CLI isn't installed")
    out = probe.run(["daytona", "sandbox", "list", "-o", "json"], timeout=CLOUD_TIMEOUT)
    if out is None:
        return _cloud_unknown("sandboxes", name,
                              "`daytona sandbox list` failed (not logged in? run `daytona login`)")
    data = _json_or_none(out)
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return _cloud_unknown("sandboxes", name, "`daytona sandbox list` gave output I can't read")
    running = [s for s in items if isinstance(s, dict)
               and str(s.get("state", "")).lower() in ("started", "running")]
    if not running:
        return Check("sandboxes", name, "now", "ok", "none running",
                     "no Daytona sandbox is running")
    lines, old = [], []
    for s in running:
        sid = str(s.get("id", "?"))
        age = _iso_age(s.get("updatedAt") or s.get("createdAt"), now)
        spec = "/".join(p for p in (
            "%s vCPU" % s["cpu"] if s.get("cpu") else "",
            "%s GiB RAM" % s["memory"] if s.get("memory") else "",
            "%s GiB disk" % s["disk"] if s.get("disk") else "") if p)
        lines.append("%s (up %s%s)" % (s.get("name") or sid,
                                       _words(age) if age is not None else "?",
                                       ", " + spec if spec else ""))
        if age is not None and age >= SANDBOX_WARN_SECS:
            old.append((s.get("name") or sid, sid))
    why = "running: " + ", ".join(lines)
    if not old:
        return Check("sandboxes", name, "now", "ok", "%d running" % len(running), why)
    return Check("sandboxes", name, "now", "warn",
                 "%d running · %d over 12 h" % (len(running), len(old)), why,
                 "Delete sandboxes you are done with: " + ", ".join(n for n, _ in old) + ".",
                 "\n".join("daytona sandbox delete %s --yes" % shlex.quote(i) for _, i in old))


def check_open_prs(probe, cfg, now=None):
    """Your open GitHub pull requests (opt-in: config cloud = ["github"]); warns
    on any not updated for pr_stale_days. Lists URLs; there is nothing to run."""
    now = time.time() if now is None else now
    name = "Open pull requests"
    days = cfg.thresholds["pr_stale_days"]
    if not probe.which("gh"):
        return _cloud_unknown("open_prs", name, "gh isn't installed")
    out = probe.run(["gh", "search", "prs", "--author", "@me", "--state", "open", "--json",
                     "repository,number,title,updatedAt", "--limit", "50"],
                    timeout=CLOUD_TIMEOUT)
    if out is None:
        return _cloud_unknown("open_prs", name,
                              "`gh search prs` failed (not logged in? run `gh auth login`)")
    prs = _json_or_none(out)
    if not isinstance(prs, list):
        return _cloud_unknown("open_prs", name, "`gh search prs` gave output I can't read")
    if not prs:
        return Check("open_prs", name, "now", "ok", "none open", "no open pull requests")
    stale = []
    for p in prs:
        if not isinstance(p, dict):
            continue
        age = _iso_age(p.get("updatedAt"), now)
        if age is not None and age >= days * 86400:
            repo = (p.get("repository") or {}).get("nameWithOwner", "?")
            stale.append((age, repo, p.get("number"), str(p.get("title", ""))))
    if not stale:
        return Check("open_prs", name, "now", "ok", "%d open" % len(prs),
                     "none untouched for %d+ days" % days)
    stale.sort(key=lambda t: -t[0])
    return Check("open_prs", name, "now", "warn",
                 "%d stale of %d open" % (len(stale), len(prs)),
                 "not updated for %d+ days: " % days + "; ".join(
                     "%s#%s %s (%s)" % (r, n, t, _words(a)) for a, r, n, t in stale[:5]),
                 "Merge, close or update these pull requests:\n" + "\n".join(
                     "https://github.com/%s/pull/%s" % (r, n) for _, r, n, _ in stale))


def check_watches(cfg):
    checks = []
    for w in cfg.watches:
        paths = []
        for pat in w.paths:
            paths += glob.glob(os.path.expanduser(pat))
        total, note, partial = _sized(paths)
        status = "red" if total > w.red_bytes else "warn" if total > w.warn_bytes else "ok"
        if partial and status == "ok":
            status = "unknown"
        why = "%s uses %s GB%s" % (w.label, _gb1(total), note)
        flagged = status in ("warn", "red")
        checks.append(Check("watch:" + w.label, w.label, "disk", status, "%s GB" % _gb1(total),
                            why, w.fix if flagged else "", w.cmd if flagged else "",
                            total if flagged else 0, "disk" if flagged else "",
                            sizes=[(w.label, total)]))
    return checks


TOP_SPACE_USERS = 5


def explain_disk(checks, worktrees):
    """When disk is red or warn, add one line to the disk check naming the
    biggest space users this run already measured, under their own warn lines
    or not. Reuses sizes only: a worktree nobody sized is left out, not walked."""
    disk = next((c for c in checks if c.id == "disk"), None)
    if disk is None or disk.status not in ("red", "warn"):
        return
    users = [(n, label) for c in checks for label, n in c.sizes if n > 0]
    users += [(w._sizes["size"], "%s (worktree)" % os.path.basename(w.path))
              for w in worktrees if w._sizes.get("size")]
    if not users:
        return
    users.sort(key=lambda t: (-t[0], t[1]))
    line = "Biggest space users measured: " + ", ".join(
        "%s %s" % (label, _gb(n)) for n, label in users[:TOP_SPACE_USERS])
    disk.fix = (disk.fix + "\n" + line) if disk.fix else line


# --------------------------------------------------------------- verdict
_HARD_STOPS = ("stuck_tests", "suites_at_once")
_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
          8: "eight", 9: "nine"}


@dataclasses.dataclass
class Verdict:
    kind: str                # "room" | "room_if" | "no_room"
    idle_fit: int
    tests_fit: int
    needs: list              # Checks whose fixes make room, biggest first
    reasons: list            # plain phrases: why it isn't plain "room"
    unknown: list            # what could not be checked
    estimated: bool          # footprints are defaults: no agents to measure
    line: str
    footprint_idle: int = 0   # bytes per idle session the fit divided by
    footprint_tests: int = 0  # bytes per session that runs its tests
    fits_after: int = 0       # room_if: idle sessions that fit once `needs` are fixed


def _median(values):
    s = sorted(values)
    if not s:
        return None
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) // 2


def _fits(fp, mem_room, disk_room, disk_per_agent):
    if mem_room is None or disk_room is None:
        return 0
    return max(0, min(mem_room // fp, disk_room // disk_per_agent))


def _stuck_phrase(agents, cfg):
    limit = cfg.thresholds["stuck_test_secs"]
    secs = max([r.secs for a in agents for r in a.test_runs if r.secs > limit],
               default=0)
    if not secs:
        return "a test run is stuck"
    span = "%d h" % (secs // 3600) if secs >= 3600 else "%d min" % (secs // 60)
    return "a test run has been stuck for " + span


def _suites_phrase(agents, check, env):
    n = sum(len(a.test_runs) for a in agents)
    m = re.match(r"(\d+)", check.value or "")
    n = max(n, int(m.group(1)) if m else 0)
    size = _gb0(env.mem_total)
    article = "an" if size.startswith("8") or size in ("11", "18") else "a"
    count = _WORDS.get(n, "several") if n >= 2 else "several"
    return "%s full test suites are running on %s %s GB machine" % (count, article, size)


def _freed(checks):
    """(memory, disk) bytes freed by these fixes, counting each pid once."""
    pids, mem, disk = {}, 0, 0
    for c in checks:
        if c.frees_kind == "memory" and c.frees_pids:
            for pid, n in c.frees_pids.items():
                pids[pid] = max(pids.get(pid, 0), n)
        elif c.frees_kind == "memory":
            mem += c.frees
        elif c.frees_kind == "disk":
            disk += c.frees
    return mem + sum(pids.values()), disk


# macOS: when the compressor already occupies this share of RAM, a new agent's
# memory comes from compressing (or swapping) even more, so the safety floor
# rises. Wild run mac8-20261125-4 false "room": occupied 1.91 GiB of 8 GiB (24%).
COMPRESSOR_HEAVY_PCT = 20
COMPRESSED_FLOOR_PCT = 25


def _mem_floor_pct(env, mem, total, cfg):
    """(floor percent, True when raised because memory is heavily compressed)."""
    if (env.kind == "macos" and total
            and mem.compressor * 100 >= total * COMPRESSOR_HEAVY_PCT
            and COMPRESSED_FLOOR_PCT > cfg.mem_floor_pct):
        return COMPRESSED_FLOOR_PCT, True
    return cfg.mem_floor_pct, False


def compute_verdict(env, mem, disk_free, agents, worktrees, checks, cfg, cache):
    """Is there room for another agent? Pure: no probing, no I/O."""
    # Footprints: an idle session is the agent's own memory (no children).
    # A 0 rss is an unreadable sample, not a free session: leave it out.
    rss = [a.proc.rss for a in agents if a.proc.rss > 0]
    estimated = not agents
    idle_fp = max(1, _median(rss) if rss else cfg.idle_default)
    largest = max([cache.get("largest_test_run", 0) or 0] +
                  [r.memory for a in agents for r in a.test_runs])
    tests_fp = idle_fp + (largest if largest > 0 else cfg.tests_default)

    total = mem.total or env.mem_total   # the container limit inside a container
    floor_pct, compressed = _mem_floor_pct(env, mem, total, cfg)
    mem_room = (None if mem.available is None
                else mem.available - total * floor_pct // 100)
    floor = disk_floor_for(cfg, env)
    disk_room = None if disk_free is None else disk_free - floor
    # Per-agent disk cost: median worktree size. The spec also adds the median
    # test-database size, but those sizes aren't passed in here, so that term
    # is left out; 1 GB when there are no worktrees to measure.
    disk_per_agent = max(1, _median([w.size for w in worktrees]) or GB)

    unknown = []
    if mem_room is None:
        unknown.append("memory")
    if disk_room is None:
        unknown.append("disk")
    unknown += [c.name for c in checks if c.status == "unknown"
                and not (c.id == "memory" and mem_room is None)
                and not (c.id == "disk" and disk_room is None)]

    stops = []  # (check id or None, phrase)
    for c in checks:
        if c.status == "red" and c.id == "stuck_tests":
            stops.append((c.id, _stuck_phrase(agents, cfg)))
        elif c.status == "red" and c.id == "suites_at_once":
            stops.append((c.id, _suites_phrase(agents, c, env)))
    if mem.swap_total > 0 and mem.swap_used > 0.9 * mem.swap_total:
        stops.append((None, "swap is over 90% full"))
    if high_pressure(mem):
        stops.append((None, "memory pressure is high"))   # no fix clears it

    idle_fit = _fits(idle_fp, mem_room, disk_room, disk_per_agent)
    tests_fit = _fits(tests_fp, mem_room, disk_room, disk_per_agent)

    reasons = [phrase for _, phrase in stops]
    if mem_room is None or disk_room is None:
        reasons.append("couldn't read " + " or ".join(
            u for u in ("memory", "disk") if u in unknown))
    else:
        if mem_room < idle_fp:
            reasons.append(("memory is below the %d%% safety floor" % floor_pct
                            if mem_room <= 0 else
                            "not enough memory above the %d%% safety floor" % floor_pct)
                           + (" (memory is already heavily compressed)" if compressed else ""))
        if disk_room < disk_per_agent:
            reasons.append("disk is below the %s GB floor" % _gb0(floor)
                           if disk_room <= 0 else
                           "not enough disk above the %s GB floor" % _gb0(floor))

    kind, needs, freed, fits_after = "no_room", [], 0, 0
    if mem_room is not None and disk_room is not None:
        if idle_fit >= 1 and not stops:
            kind = "room"
        else:
            cands = sorted([c for c in checks if c.status in ("red", "warn")
                            and c.frees > 0], key=lambda c: c.frees, reverse=True)
            # Every hard stop must clear, and only its own check clears it
            # (swap has no check of its own, so it never clears). Seed with
            # those checks, then add the biggest other fixes until one fits.
            stop_ids = {cid for cid, _ in stops}
            chosen = [c for c in cands if c.id in stop_ids]
            if all(any(c.id == cid for c in chosen) for cid in stop_ids):
                rest = [c for c in cands if c.id not in stop_ids]
                while True:
                    m, d = _freed(chosen)
                    fits_after = _fits(idle_fp, mem_room + m, disk_room + d, disk_per_agent)
                    if fits_after >= 1:
                        kind, freed = "room_if", m + d
                        needs = sorted(chosen, key=lambda c: c.frees, reverse=True)
                        break
                    if not rest:
                        break
                    chosen.append(rest.pop(0))

    if kind == "room":
        line = "Room for %d idle %s, or %d that runs its tests" % (
            idle_fit, "session" if idle_fit == 1 else "sessions", tests_fit)
    elif kind == "room_if":
        line = "Room if you free %s GB: %s" % (
            _gb1(freed), ", ".join(c.name for c in needs))
    else:
        line = "No room: " + (reasons[0] if reasons else "no session fits")
    if estimated:
        line += " (estimated: no agents running to measure)"
    if unknown:
        line = line.rstrip(".") + ". Couldn't check: " + ", ".join(unknown)
    return Verdict(kind, idle_fit, tests_fit, needs, reasons, unknown,
                   estimated, line, int(idle_fp), int(tests_fp),
                   fits_after if kind == "room_if" else 0)


# --------------------------------------------------------------- outputs
VERSION = "1.3.0"
CACHE_FRESH_SECS = 30 * 60


def cache_path():
    """$HOST_HEADROOM_CACHE, else $XDG_CACHE_HOME or ~/.cache, /host-headroom/last.json."""
    if os.environ.get("HOST_HEADROOM_CACHE"):
        return os.environ["HOST_HEADROOM_CACHE"]
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "host-headroom", "last.json")


def read_cache(path):
    """The last full run's cache, or {} when missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_cache(path, r, now=None):
    """The only write a run makes. Failing to write is ignored."""
    prev = read_cache(path).get("largest_test_run", 0)
    data = {"verdict": {"line": r["verdict"]["line"], "kind": r["verdict"]["kind"]},
            "largest_test_run": max(prev if isinstance(prev, int) else 0,
                                    r.get("largest_test_run", 0)),
            "written_at": time.time() if now is None else now}
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


def _check_dict(c):
    d = dataclasses.asdict(c)
    d["frees_pids"] = {str(k): v for k, v in c.frees_pids.items()}
    del d["sizes"]
    return d


def _run_dict(t):
    return {"root": dataclasses.asdict(t.root), "memory": t.memory, "secs": t.secs,
            "pids": [p.pid for p in t.procs]}


def _agent_dict(a):
    child_servers = {p.pid for p in a.servers}
    by_pid = {p.pid: p for p in a.children}
    servers = [p for p in a.servers if p.ppid not in child_servers
               or by_pid.get(p.ppid) is None]
    return {"name": a.name, "proc": dataclasses.asdict(a.proc), "memory": a.memory,
            "active": a.active, "children": [dataclasses.asdict(p) for p in a.children],
            "test_runs": [_run_dict(t) for t in a.test_runs],
            "servers": [dataclasses.asdict(p) for p in servers]}


def _worktree_dict(w):
    d = {"path": w.path, "branch": w.branch, "busy": [p.pid for p in w.busy],
         "last_edit": w.last_edit, "merged": w.merged, "clean": w.clean,
         "stale": bool(w.stale), "repo": w.repo,
         "unpushed": w.unpushed, "uncommitted": w.dirty}
    if w.stale:
        d["size"] = w.size
    return d


def _on(cfg, cid):
    return cid not in cfg.disabled


def _stamp(now):
    return datetime.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")


_PS_CHECKS = {"stuck_tests": ("Stuck test runs", "now"),
              "suites_at_once": ("Test suites at once", "now"),
              "servers": ("Dev servers left running", "now"),
              "orphans": ("Orphaned processes", "now"),
              "stray_browsers": ("Stray render browsers", "now"),
              "worktrees": ("Old worktrees", "disk")}


def _no_ps(cid):
    name, group = _PS_CHECKS[cid]
    return _unknown(cid, name, "running processes (ps)", group)


def readings(probe, cfg, cache=None, now=None):
    """Every check, the verdict, and what they read, as a JSON-ready dict."""
    now = time.time() if now is None else now
    cache = read_cache(cache_path()) if cache is None else cache
    env = detect_env(probe)
    mem = read_memory(probe, env)
    procs = processes(probe)
    agents = find_agents(procs, cfg.agent_patterns, cfg.test_patterns,
                         cfg.server_patterns)
    _fill_cwds(probe, [a.proc for a in agents])
    days = cfg.thresholds["worktree_stale_days"]
    wts = (list_worktrees(probe, cfg.roots, procs, days, now)
           if _on(cfg, "worktrees") else [])
    makers = [
        ("memory", lambda: check_memory(mem, env)),
        ("stuck_tests", lambda: check_stuck_tests(procs, cfg, probe)),
        ("suites_at_once", lambda: check_suites_at_once(procs, env, cfg)),
        ("servers", lambda: check_servers(probe, procs, cfg)),
        ("orphans", lambda: check_orphans(procs, agents, cfg)),
        ("stray_browsers", lambda: check_stray_browsers(procs, cfg)),
        ("disk", lambda: check_disk(probe, env, cfg)),
        ("worktrees", lambda: check_worktrees(probe, cfg, procs, wts, now)),
        ("logs", lambda: check_logs(cfg)),
        ("test_dbs", lambda: check_test_dbs(probe, cfg, wts) if _on(cfg, "worktrees")
         else check_test_dbs(probe, cfg)),
        ("chrome_copies", lambda: check_chrome_copies(probe)),
        ("leftovers", lambda: check_leftovers(probe)),
        ("claude_scratch", lambda: check_claude_scratch(probe)),
        ("agent_files", lambda: check_agent_files(probe.claude_scratch_root())),
        ("context_files", lambda: check_context_files(cfg)),
        ("dev_caches", lambda: check_dev_caches(probe, cfg, wts if _on(cfg, "worktrees") else None,
                                                now=now)),
    ]
    if "daytona" in cfg.cloud:
        makers.append(("sandboxes", lambda: check_sandboxes(probe, now)))
    if "github" in cfg.cloud:
        makers.append(("open_prs", lambda: check_open_prs(probe, cfg, now)))
    if not procs:                # ps always lists itself: [] means ps failed
        for i, (cid, _) in enumerate(makers):
            if cid in _PS_CHECKS:
                makers[i] = (cid, lambda cid=cid: _no_ps(cid))
    checks = [c for cid, make in makers if _on(cfg, cid) for c in [make()] if c]
    checks += [c for c in check_watches(cfg) if _on(cfg, c.id)]
    free = disk_free(probe, env)
    v = compute_verdict(env, mem, free, agents, wts or [], checks, cfg, cache)
    explain_disk(checks, wts or [])     # after the verdict, which sizes the worktrees
    m, d = _freed(v.needs)
    verdict = dataclasses.asdict(v)
    verdict.update(needs=[c.id for c in v.needs], freed=m + d)
    if not procs:                # like unreadable memory: never "room"
        reason = "couldn't list running processes"
        verdict.update(kind="no_room", idle_fit=0, tests_fit=0, needs=[], freed=0,
                       fits_after=0, estimated=False, reasons=[reason] + verdict["reasons"])
        verdict["line"] = "No room: " + reason + (
            ". Couldn't check: " + ", ".join(v.unknown) if v.unknown else "")
    return {"version": VERSION, "checked_at": _stamp(now),
            "env": dataclasses.asdict(env), "memory": dataclasses.asdict(mem),
            "disk": {"free": free, "total": env.disk_total},
            "agents": [_agent_dict(a) for a in agents],
            "worktrees": [_worktree_dict(w) for w in wts or []],
            "largest_test_run": max([t.memory for t in test_runs(procs, cfg.test_patterns)],
                                    default=0),
            "checks": [_check_dict(c) for c in checks], "verdict": verdict}


# -- text
def _words(secs):
    if secs < 60:
        return "%d s" % secs
    if secs < 3600:
        return "%d min" % (secs // 60)
    if secs < 2 * 86400:
        return "%d h" % (secs // 3600)
    return "%d days" % (secs // 86400)


def _short(cmd, n=24):
    parts = cmd.split()
    while len(parts) > 1 and os.path.basename(parts[0]).rstrip("0123456789.") in (
            "ruby", "node", "python", "sh", "bash", "zsh", "env", "-c"):
        parts.pop(0)
    if parts and parts[0].startswith("/"):
        parts[0] = os.path.basename(parts[0])
    s = " ".join(parts) or cmd
    return s if len(s) <= n else s[:n - 1] + "…"


_FIX_PHRASE = {"chrome_copies": "delete the leftover Chrome copies",
               "stuck_tests": "stop the stuck test run",
               "suites_at_once": "run one test suite at a time",
               "servers": "stop the old dev servers",
               "orphans": "stop the orphaned processes",
               "stray_browsers": "stop the stray render browsers",
               "worktrees": "remove the stale worktrees", "logs": "empty the big logs",
               "leftovers": "delete the render leftovers",
               "claude_scratch": "delete the stale Claude Code scratch folders",
               "dev_caches": "delete the old dev caches"}


def _when(r):
    try:
        dt = datetime.datetime.fromisoformat(r["checked_at"])
    except (KeyError, TypeError, ValueError):
        return "?"
    hour = dt.hour % 12 or 12
    return "%s %d, %d:%s" % (dt.strftime("%b"), dt.day, hour, dt.strftime("%M %p"))


def _verdict_lines(r):
    v = r["verdict"]
    if v["kind"] == "room":
        head = "ROOM FOR %d" % v["idle_fit"]
        detail = "%d idle %s, or %d that runs its tests" % (
            v["idle_fit"], "session" if v["idle_fit"] == 1 else "sessions", v["tests_fit"])
    elif v["kind"] == "room_if":
        head = "ROOM IF YOU FREE %s GB" % _gb1(v["freed"])
        by_id = {c["id"]: c for c in r["checks"]}
        n = v.get("fits_after") or 1
        detail = "%d more %s after: " % (n, "agent fits" if n == 1 else "agents fit") + "; ".join(
            "%s (%s GB)" % (_FIX_PHRASE.get(cid, "clear " + by_id[cid]["name"]),
                            _gb1(by_id[cid]["frees"])) for cid in v["needs"])
    else:
        head = "NO ROOM"
        detail = "; ".join(v["reasons"]) or "no session fits"
        detail = detail[:1].upper() + detail[1:]
    out = [head, "  " + detail]
    if v["estimated"]:
        out.append("  (estimated: no agents running to measure)")
    return out


def _running_lines(r):
    out = ["%-17s %8s   %-22s %-7s %s" % ("Running now", "memory", "where", "age", "state")]
    if not r["agents"]:
        return out + ["  no agents running"]
    for a in r["agents"]:
        p = a["proc"]
        where = os.path.basename((p["cwd"] or "").rstrip("/")) or "?"
        out.append("  %-15s %8s   %-22s %-7s %s" % (
            a["name"], _gb1(a["memory"]) + " GB", where, _words(p["secs"]),
            "active" if a["active"] else "idle"))
        kids = [(t["root"]["cmd"], t["memory"], t["secs"]) for t in a["test_runs"]]
        kids += [(s["cmd"], s["rss"], s["secs"]) for s in a["servers"]]
        for cmd, memory, secs in kids:
            out.append(("    └ %-11s %8s   %-22s %s" % (
                _short(cmd), _gb1(memory) + " GB", "", _words(secs))).rstrip())
    return out


def _problem_lines(r):
    bad = ([c for c in r["checks"] if c["status"] == "red"]
           + [c for c in r["checks"] if c["status"] == "warn"])
    if not bad:
        return ["Nothing to fix."]
    out = ["Problems"]
    for c in bad:
        out.append("  %s %-24s %s" % ("✗" if c["status"] == "red" else "!",
                                      c["name"], c["value"]))
        lines = [c["why"]] + c["fix"].splitlines()
        out += ["      " + ln for ln in lines if ln]
        out += ["      $ " + ln for ln in c["cmd"].splitlines() if ln]
    return out


def render_text(r):
    out = ["host-headroom %s · %s · %s" % (VERSION, r["env"]["label"], _when(r)), ""]
    out += _verdict_lines(r) + [""] + _running_lines(r) + [""] + _problem_lines(r)
    if r["verdict"]["unknown"]:
        out += ["", "Couldn't check: " + ", ".join(r["verdict"]["unknown"])]
    return "\n".join(out) + "\n"


# -- brief (SessionStart hook)
def brief_readings(probe, cfg, cache=None, now=None):
    """The fast red checks only: one ps call, no lsof, no sizes, no git."""
    now = time.time() if now is None else now
    cache = read_cache(cache_path()) if cache is None else cache
    env = detect_env(probe)
    checks = []
    if _on(cfg, "memory"):
        checks.append(check_memory(read_memory(probe, env), env))
    if _on(cfg, "stuck_tests") or _on(cfg, "suites_at_once"):
        procs = processes(probe)
        if _on(cfg, "stuck_tests"):
            checks.append(check_stuck_tests(procs, cfg) if procs else _no_ps("stuck_tests"))
        if _on(cfg, "suites_at_once"):
            checks.append(check_suites_at_once(procs, env, cfg) if procs
                          else _no_ps("suites_at_once"))
    if _on(cfg, "disk"):
        checks.append(check_disk(probe, env, cfg))
    if _on(cfg, "chrome_copies"):
        checks.append(check_chrome_copies(probe, sized=False))
    cached, v = None, cache.get("verdict")
    written = cache.get("written_at")
    if (isinstance(v, dict) and isinstance(v.get("line"), str)
            and isinstance(written, (int, float)) and 0 <= now - written < CACHE_FRESH_SECS):
        cached = {"line": v["line"], "kind": v.get("kind"), "age_secs": int(now - written)}
    return {"version": VERSION, "checked_at": _stamp(now), "env": dataclasses.asdict(env),
            "checks": [_check_dict(c) for c in checks if c], "cached_verdict": cached,
            "always": bool(getattr(cfg, "brief_always", False))}


def _brief_summary(b):
    """'Memory 1.4 GB free of 8 GB · Disk 6.7 GB free' from the brief's own
    readings. A reading that couldn't be taken is left out, and so is a red
    one, since the warning that follows names it."""
    by = {c["id"]: c for c in b["checks"]}
    parts = ["%s %s" % (label, by[cid]["value"]) for cid, label in
             (("memory", "Memory"), ("disk", "Disk")) if cid in by
             and by[cid]["status"] not in ("unknown", "red")]
    return " · ".join(parts)


def render_brief(b):
    """SessionStart hook JSON when something is red, else None. With
    brief_always on, a green run still shows memory and disk to the user
    (systemMessage only: nothing goes into the agent's context)."""
    red = ["%s: %s" % (c["name"], c["value"]) for c in b["checks"] if c["status"] == "red"]
    cached = b.get("cached_verdict")
    summary = _brief_summary(b) if b.get("always") else ""
    if not red and not (cached and cached["kind"] == "no_room"):
        if summary:
            return json.dumps({"systemMessage": "host-headroom: %s." % summary})
        return None
    line = "; ".join(red) + "." if red else ""
    unknown = [c["name"] for c in b["checks"] if c["status"] == "unknown"]
    if unknown:
        line += " Couldn't check: %s." % ", ".join(unknown)
    if cached and cached["kind"] == "no_room":
        line += " Last full check (%s ago): %s." % (_words(cached["age_secs"]),
                                                     cached["line"].rstrip("."))
    line = " ".join(line.split())
    shown = "%s. %s" % (summary, line) if summary else line
    return json.dumps({"systemMessage": "host-headroom: " + shown,
                       "hookSpecificOutput": {
                           "hookEventName": "SessionStart",
                           "additionalContext": "host-headroom warning: %s Run "
                           "`host-headroom` for fixes; mention it to the user once." % line}})


# ----------------------------------------------------------- html output
# One self-contained page: verdict, gauges, running now, problems with fixes.
_CSS = """
:root{--bg:#f4f6f6;--surface:#fff;--fg:#1d2827;--muted:#56625f;--label:#36423f;--line:#dfe5e4;
--accent:#0d9488;--brand:#0071e3;--ok:#15803d;--warn:#b45309;--red:#b91c1c;--unknown:#6b7280;--meter:#e6eceb;
--font:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#111716;
--surface:#1a2221;--fg:#e6eceb;--muted:#9aa8a6;--label:#c9d3d1;--line:#2c3736;--accent:#2dd4bf;--brand:#4ba3ff;--ok:#4ade80;
--warn:#fbbf24;--red:#f87171;--unknown:#9ca3af;--meter:#24302e;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#111716;--surface:#1a2221;--fg:#e6eceb;--muted:#9aa8a6;--label:#c9d3d1;
--line:#2c3736;--accent:#2dd4bf;--brand:#4ba3ff;--ok:#4ade80;--warn:#fbbf24;--red:#f87171;--unknown:#9ca3af;
--meter:#24302e;color-scheme:dark}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--fg);font-family:var(--font);font-size:17px;line-height:1.5;margin:0}
.wrap{max-width:760px;margin:0 auto;padding:28px 16px 60px}
.bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:4px 16px;padding-bottom:10px;margin-bottom:14px;border-bottom:1px solid var(--line)}
.brand{display:inline-flex;align-items:center;gap:9px;font-size:20px;font-weight:700;line-height:1;letter-spacing:-.01em}
.mk{width:28px;height:28px;flex:none}.mk .up{color:var(--brand)}.meta{font-size:16px;color:var(--muted)}
.verdict{border-left:6px solid var(--unknown);background:var(--surface);padding:14px 16px;border-radius:0 12px 12px 0}
.verdict.ok{border-left-color:var(--ok)}.verdict.warn{border-left-color:var(--warn)}.verdict.red{border-left-color:var(--red)}
.verdict b{display:block;font-size:30px;line-height:1.2}.verdict.ok b{color:var(--ok)}.verdict.warn b{color:var(--warn)}.verdict.red b{color:var(--red)}.verdict p{margin:4px 0 0;color:var(--fg)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:18px;margin-top:22px}
.tile{min-width:0}
.k{font-size:16px;font-weight:600;color:var(--label);text-transform:uppercase;letter-spacing:.06em}
.v{font-size:26px;font-weight:700;font-variant-numeric:tabular-nums}
.v.ok{color:var(--ok)}.v.warn{color:var(--warn)}.v.red{color:var(--red)}.v.unknown{color:var(--unknown)}
.meter{height:12px;border-radius:6px;background:var(--meter);overflow:hidden;margin:6px 0}
.meter i{display:block;height:100%}.keys{font-size:16px;color:var(--muted)}
h2{font-size:16px;font-weight:700;text-transform:uppercase;letter-spacing:.07em;color:var(--label);margin:30px 0 6px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:16px}
td,th{text-align:left;padding:6px 8px 6px 0;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-weight:600}td.n{font-variant-numeric:tabular-nums}tr.kid td:first-child{padding-left:18px;color:var(--muted)}
.todo{border-left:5px solid var(--warn);background:var(--surface);padding:12px 14px;margin:10px 0;border-radius:0 12px 12px 0}
.todo.red{border-left-color:var(--red)}.todo b{font-size:19px;display:flex;align-items:flex-start;gap:8px}
.ic{width:20px;height:20px;flex:none}.todo b .ic{margin-top:3px;color:var(--warn)}.todo.red b .ic{color:var(--red)}
.todo p{margin:2px 0 0;color:var(--muted)}
.fix{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;margin-top:8px}
code{font-family:ui-monospace,Menlo,monospace;font-size:16px;background:var(--bg);border:1px solid var(--line);
border-radius:8px;padding:5px 9px;min-width:0;max-width:100%;overflow-wrap:anywhere}
.cp{font:inherit;font-size:16px;font-weight:700;color:var(--accent);background:none;border:1px solid var(--accent);
border-radius:8px;padding:4px 12px;cursor:pointer;display:inline-flex;align-items:center;gap:5px}.cp .ic{width:16px;height:16px}.cp:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.oks{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:6px 18px;color:var(--muted)}
.oks small{font-size:16px;color:var(--label);font-variant-numeric:tabular-nums}
.oks>span{display:inline-flex;align-items:center;gap:6px}.oks .ic{width:17px;height:17px;color:var(--ok)}
.none,.foot{color:var(--muted)}.foot{margin-top:34px;font-size:16px}
"""
_JS = """document.addEventListener('click',function(ev){var b=ev.target.closest('.cp');if(!b)return;
var l=b.querySelector('span')||b;var done=function(){l.textContent='Copied';setTimeout(function(){l.textContent='Copy'},2000)};
var pick=function(){var r=document.createRange();r.selectNodeContents(b.previousElementSibling);
var s=getSelection();s.removeAllRanges();s.addRange(r)};
try{navigator.clipboard.writeText(b.dataset.cmd).then(done,pick)}catch(err){pick()}});"""


_MARK = ('<svg class="mk" viewBox="0 0 64 64" aria-hidden="true"><path d="M6 7 H58" stroke="currentColor" '
         'stroke-width="4" stroke-linecap="round"/><path class="up" d="M32 13 V30 M27.5 17.5 L32 13 L36.5 17.5 '
         'M27.5 25.5 L32 30 L36.5 25.5" fill="none" stroke="currentColor" stroke-width="3.2" '
         'stroke-linecap="round" stroke-linejoin="round"/><rect x="10" y="37" width="44" height="8" rx="4" '
         'fill="none" stroke="currentColor" stroke-width="3.2" opacity=".5"/><rect x="10" y="49" width="44" '
         'height="10" rx="4" fill="none" stroke="currentColor" stroke-width="3.5"/></svg>')
_SVG = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" ' \
       'stroke-linecap="round" stroke-linejoin="round">%s</svg>'
_ICON = {
    "ok": _SVG % '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 10"/>',
    "red": _SVG % '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    "warn": _SVG % '<path d="M12 3.5L21.5 20h-19z"/><path d="M12 10v4.5M12 17.2v.3"/>',
    "copy": _SVG % '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>',
}


def _gauge(e, label, big, sub, used, total, status):
    pct = 100.0 * used / total if total else 0
    return ('<div class="tile %s"><div class="k">%s</div><div class="v %s">%s</div>'
            '<div class="meter" role="img" aria-label="%s %d%% used"><i style="width:%.0f%%;'
            'background:var(--%s)"></i></div><div class="keys">%s</div></div>'
            % (status, e(label), status, e(big), e(label), pct, pct, status, e(sub)))


def render_html(r):
    e = html.escape
    v, m, d = r["verdict"], r["memory"], r.get("disk") or {}
    status = {c["id"]: c["status"] for c in r["checks"]}
    head = _verdict_lines(r)
    vclass = {"room": "ok", "room_if": "warn"}.get(v["kind"], "red")
    gauges = []
    if m["available"] is not None and m["total"]:
        gauges.append(_gauge(e, "Memory free", _gb1(m["available"]) + " GB",
                             "of %s GB" % _gb0(m["total"]), m["total"] - m["available"],
                             m["total"], status.get("memory", "ok")))
    else:
        gauges.append(_gauge(e, "Memory free", "unknown", "couldn't read memory", 0, 0, "unknown"))
    swap_pct = 100.0 * m["swap_used"] / m["swap_total"] if m["swap_total"] else 0
    gauges.append(_gauge(e, "Swap used", _gb1(m["swap_used"]) + " GB",
                         "of %s GB" % _gb1(m["swap_total"]) if m["swap_total"] else "no swap",
                         m["swap_used"], m["swap_total"],
                         "red" if swap_pct > 90 else "warn" if swap_pct > 50 else "ok"))
    if d.get("free") is not None and d.get("total"):
        gauges.append(_gauge(e, "Disk free", _gb1(d["free"]) + " GB", "of %s GB" % _gb0(d["total"]),
                             d["total"] - d["free"], d["total"], status.get("disk", "ok")))
    else:
        gauges.append(_gauge(e, "Disk free", "unknown", "couldn't read disk", 0, 0, "unknown"))
    rows = []
    for a in r["agents"]:
        p = a["proc"]
        rows.append("<tr><td>%s</td><td class=n>%s GB</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            e(a["name"]), _gb1(a["memory"]), e(os.path.basename((p["cwd"] or "").rstrip("/")) or "?"),
            _words(p["secs"]), "active" if a["active"] else "idle"))
        kids = [(t["root"]["cmd"], t["memory"], t["secs"]) for t in a["test_runs"]]
        kids += [(s["cmd"], s["rss"], s["secs"]) for s in a["servers"]]
        rows += ['<tr class="kid"><td>└ %s</td><td class=n>%s GB</td><td></td><td>%s</td><td></td></tr>'
                 % (e(_short(c)), _gb1(mm), _words(s)) for c, mm, s in kids]
    table = ('<div class="scroll"><table><tr><th>Agent</th><th>Memory</th><th>Where</th>'
             '<th>Age</th><th>State</th></tr>%s</table></div>' % "".join(rows)
             if rows else '<p class="none">No agents running.</p>')

    def fix(c):
        parts = ["<span>%s</span>" % e(ln) for ln in c["fix"].splitlines() if ln]
        parts += ['<code>%s</code><button type="button" class="cp" data-cmd="%s">%s<span>Copy</span></button>'
                  % (e(ln), e(ln), _ICON["copy"]) for ln in c["cmd"].splitlines() if ln]
        return '<div class="fix">%s</div>' % "".join(parts) if parts else ""
    bad = ([c for c in r["checks"] if c["status"] == "red"]
           + [c for c in r["checks"] if c["status"] == "warn"])
    todo = "".join('<div class="todo %s"><b>%s<span>%s: %s</span></b><p>%s</p>%s</div>' % (
        c["status"], _ICON[c["status"]], e(c["name"]), e(c["value"]), e(c["why"]), fix(c)) for c in bad
    ) or '<p class="none">Nothing to fix.</p>'
    oks = "".join('<span title="%s">%s<span>%s <small>%s</small></span></span>' % (
        e(c["why"]), _ICON["ok"], e(c["name"]), e(c["value"])) for c in r["checks"] if c["status"] == "ok")
    unknown = ('<h2>Couldn\'t check</h2><p class="none">%s</p>' % e(", ".join(v["unknown"]))
               if v["unknown"] else "")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>host-headroom</title><style>%s</style></head><body><div class="wrap">'
            '<header class="bar"><span class="brand">%s<span>host-headroom</span></span>'
            '<span class="meta">%s · %s · %s</span></header>'
            '<div class="verdict %s"><b>%s</b>%s</div><div class="tiles">%s</div>'
            '<h2>Running now</h2>%s<h2>Problems (%d)</h2>%s%s<h2>OK</h2><div class="oks">%s</div>'
            '<p class="foot">Commands are printed for you to run; host-headroom never runs them.</p>'
            '</div><script>%s</script></body></html>\n') % (
        _CSS, _MARK, e(VERSION), e(r["env"]["label"]), e(_when(r)), vclass, e(head[0]),
        "".join("<p>%s</p>" % e(x.strip()) for x in head[1:]), "".join(gauges),
        table, len(bad), todo, unknown, oks, _JS)


# ---------------------------------------------------------------- guards
# Chrome no-copy guard. On macOS, Chrome copies its whole app (~1 GB or more) into
# $TMPDIR/../X/com.google.Chrome.code_sign_clone at launch and deletes the copy
# only on a clean quit; a killed or crashed run leaks one. The flag below stops it.
# One-off scripts never live in a repo, so this checks the command text and any
# script file the command runs.
CHROME_FLAG = "MacAppCodeSignClone"
# Playwright / Puppeteer launch calls; they count only in text that loads one of those.
_CG_LAUNCH = re.compile(
    r"""channel\s*[:=]\s*['"]chrome|"""
    r"""chromium\s*\.\s*launch(?:_persistent_context|PersistentContext)?\s*\(|"""
    r"""puppeteer\s*\.\s*launch\s*\(""")
_CG_LIBRARY = re.compile(r"playwright|puppeteer")
# The Chrome program itself. In a script file any mention counts (shell scripts keep it
# in a variable); in a command it counts only where it is the thing being run.
_CG_BIN = re.compile(r"(?:Google Chrome|Chromium)\.app/Contents/MacOS")
_CG_BIN_HEAD = re.compile(
    r"""(?:^|&&|\|\||[;|\n(])\s*["']?/[^"'\n]*(?:Google Chrome|Chromium)\.app/Contents/MacOS""")
_CG_SCRIPT = re.compile(r"\.(?:c|m)?js$|\.ts$|\.py$|\.sh$|\.rb$")
# Local files a script loads (`require('./launch.cjs')`, `import ... from '../x.mjs'`);
# one that passes the flag makes the script's launch flagged. One level deep only.
_CG_LOCAL_IMPORT = re.compile(
    r"""(?:require|import|from)\s*\(?\s*['"](\.\.?/[^'"\n]+?\.(?:c|m)?js|\.\.?/[^'"\n]+?\.(?:ts|py))['"]""")
_CG_INTERPRETERS = {"node", "python", "python3", "bash", "sh", "zsh", "ruby", "bun", "deno",
                    "tsx", "ts-node"}
# Commands that only read or mention text; a Chrome pattern in their arguments is no launch.
_CG_READ_ONLY = {"grep", "rg", "git", "gh", "cat", "sed", "awk", "head", "tail", "ls", "find",
                 "echo", "printf", "wc", "diff", "less"}


def _cg_run_targets(cmd):
    """Script paths the command RUNS: `node x.cjs`, `bash x.sh`, `./x.sh` (not `git add x.sh`)."""
    out = []
    for seg in re.split(r"&&|\|\||[;|\n]", cmd):
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            words = seg.split()
        while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):  # FOO=bar node x.js
            words.pop(0)
        if words and words[0] in ("npx", "exec", "env", "time", "nice"):
            words.pop(0)
        if not words:
            continue
        head = os.path.basename(words[0])
        if head in _CG_INTERPRETERS:
            if "-n" in words or "--check" in words:  # syntax check only, nothing runs
                continue
            rest = [w for w in words[1:] if not w.startswith("-")]
            if rest:
                out.append(rest[0])
        elif _CG_SCRIPT.search(words[0]):
            out.append(words[0])
    return out


def _cg_script_files(cmd, cwd):
    dirs = [cwd]
    for m in re.finditer(r"(?:^|[;&|]\s*)cd\s+([^;&|]+)", cmd):
        d = os.path.expanduser(m[1].strip().strip("\"'"))
        dirs.append(d if os.path.isabs(d) else os.path.join(cwd, d))
    found = []
    for w in _cg_run_targets(cmd):
        if "$" in w or not _CG_SCRIPT.search(w) or "/node_modules/" in w:
            continue
        for d in dirs:
            p = os.path.join(d, os.path.expanduser(w))
            if os.path.isfile(p) and os.path.getsize(p) < 2_000_000 and p not in found:
                found.append(p)
                break
    return found


def _cg_helpers_flagged(text, script):
    """True if a local file the script loads passes the flag."""
    base = os.path.dirname(script)
    for rel in _CG_LOCAL_IMPORT.findall(text):
        p = os.path.normpath(os.path.join(base, rel))
        try:
            if os.path.isfile(p) and os.path.getsize(p) < 2_000_000:
                with open(p, errors="replace") as f:
                    if CHROME_FLAG in f.read():
                        return True
        except OSError:
            pass
    return False


def _cg_offends(text, is_command=False):
    if CHROME_FLAG in text:
        return False
    if _CG_LIBRARY.search(text) and _CG_LAUNCH.search(text):
        return True
    return bool((_CG_BIN_HEAD if is_command else _CG_BIN).search(text))


def chrome_guard(cmd, cwd, platform=None):
    """None when the command may run; otherwise the refusal message. A no-op off macOS."""
    if (platform or sys.platform) != "darwin" or not cmd:
        return None
    cwd = cwd or os.getcwd()
    culprits = []
    first = (cmd.split() or [""])[0]
    if os.path.basename(first) not in _CG_READ_ONLY and _cg_offends(cmd, is_command=True):
        culprits.append("this command")
    for p in _cg_script_files(cmd, cwd):
        try:
            with open(p, errors="replace") as f:
                text = f.read()
            if _cg_offends(text) and not _cg_helpers_flagged(text, p):
                culprits.append(p)
        except OSError:
            pass
    if not culprits:
        return None
    return ("host-headroom Chrome guard: " + ", ".join(culprits) + " launches Chrome without "
            "--disable-features=MacAppCodeSignClone. Every killed or crashed run then leaves a "
            "copy of Chrome (1 GB or more) in $TMPDIR/../X. Add the flag, e.g. "
            "chromium.launch({ channel: 'chrome', args: ['--disable-features=MacAppCodeSignClone'] }) "
            "or pass it on the Chrome command line, then run again.")


def _guard_chrome_cli():
    """PreToolUse hook: JSON on stdin; exit 2 with the message on stderr to refuse.
    Anything unparseable or not a Bash command is let through."""
    try:
        data = json.load(sys.stdin)
        tool_input = data.get("tool_input")
        cmd = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
        cwd = data.get("cwd")
        if not isinstance(cmd, str) or not isinstance(cwd or "", str):
            return 0
        msg = chrome_guard(cmd, cwd or os.getcwd())
    except (ValueError, AttributeError, OSError):
        return 0
    if msg:
        print(msg, file=sys.stderr)
        return 2
    return 0


# ------------------------------------------------------------------ cli
def _ancestors(procs):
    """This process and every parent above it (the shell, `wt`, the hook)."""
    by_pid = {p.pid: p for p in procs}
    mine, pid = set(), os.getpid()
    while pid > 1 and pid not in mine:
        mine.add(pid)
        p = by_pid.get(pid)
        pid = p.ppid if p else (os.getppid() if pid == os.getpid() else 0)
    return mine | {os.getppid()}


def busy_worktree(probe, path):
    """Processes working inside path, minus the caller and its parents.
    None when no process's folder could be read (so busy can't be known)."""
    procs = processes(probe)
    if not procs or not _cwds_known(procs, probe):
        return None
    skip = _ancestors(procs)
    return [p for p in procs_in(path, procs, probe) if p.pid not in skip]


def _busy_message(path, found):
    out = ["%s is in use:" % path]
    for p in found:
        how = ("end that agent session, or: kill %d" % p.pid
               if _match_agent(p, DEFAULT_AGENT_PATTERNS) else "kill %d" % p.pid)
        out.append("  pid %d  %s  (to end it: %s)" % (p.pid, p.cmd[:80], how))
    out.append("If the worktree was just created, a Worktrunk post-start build may "
               "still be running; wait for it to finish, then try again.")
    return "\n".join(out)


def _parser():
    ap = argparse.ArgumentParser(
        prog="host-headroom",
        description="Is there room for another AI coding agent on this machine? Read-only.",
        epilog="host-headroom worktree PATH: exit 1 and list processes if PATH is in use. "
               "host-headroom guard chrome: PreToolUse hook, reads JSON on stdin, "
               "exit 2 refuses a Chrome launch without the no-copy flag.")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true", help="everything, as JSON")
    out.add_argument("--html", metavar="OUT", help="write the dashboard page to OUT")
    out.add_argument("--brief", action="store_true",
                     help="Claude Code SessionStart hook JSON; silent unless something is red")
    ap.add_argument("--config", metavar="PATH", help="config file (default "
                    "~/.config/host-headroom/config.toml)")
    ap.add_argument("--version", action="store_true", help="print the version")
    ap.add_argument("command", nargs="?", choices=["worktree", "guard"])
    ap.add_argument("target", nargs="?", help="worktree path, or `chrome` for guard")
    return ap


def main(argv=None, probe=None):
    ap = _parser()
    args = ap.parse_args(argv)
    if args.version:
        print("host-headroom " + VERSION)
        return 0
    probe = probe or Probe()
    if args.command == "guard":
        if args.target != "chrome":
            ap.error("usage: host-headroom guard chrome")
        return _guard_chrome_cli()
    if args.command == "worktree":
        if not args.target:
            ap.error("usage: host-headroom worktree PATH")
        found = busy_worktree(probe, args.target)
        if found is None:
            print("couldn't check which processes are in %s; not safe to remove it "
                  "until that can be checked" % args.target)
            return 1
        if found:
            print(_busy_message(args.target, found))
            return 1
        return 0
    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        print("host-headroom: %s" % e, file=sys.stderr)
        return 2
    path = cache_path()
    if args.brief:
        out = render_brief(brief_readings(probe, cfg, read_cache(path)))
        if out:
            print(out)
        return 0
    r = readings(probe, cfg, read_cache(path))
    write_cache(path, r)
    if args.json:
        print(json.dumps(r, indent=1))
    elif args.html:
        try:
            with open(args.html, "w", encoding="utf-8") as f:
                f.write(render_html(r))
        except OSError as e:
            print("host-headroom: can't write %s (%s)" % (args.html, e), file=sys.stderr)
            return 1
        print("host-headroom: wrote %s" % args.html)
        print(r["verdict"]["line"])
    else:
        sys.stdout.write(render_text(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
