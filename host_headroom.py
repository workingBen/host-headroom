#!/usr/bin/env python3
"""host-headroom: is there room for another AI coding agent on this machine?

Read-only, standard library only. Sections: probe, env, readings, config,
checks, verdict, outputs, guards, cli.
"""
import dataclasses
import glob
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time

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

    def readlink(self, path):
        """Target of a symlink, or None if it cannot be read."""
        try:
            return os.readlink(path)
        except (OSError, ValueError):
            return None

    def which(self, name):
        """Path of an executable on PATH, or None."""
        return shutil.which(name)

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


def processes(probe):
    """Every process, cwd unfilled (see fill_cwd). [] if ps is missing."""
    out = probe.run(["ps", "-axo", "pid=,ppid=,etime=,rss=,%cpu=,command="])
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


def _is_noise(proc):
    argv0 = os.path.basename(proc.cmd.split(None, 1)[0]) if proc.cmd else ""
    return (proc.pid == os.getpid() or argv0 in _NOT_AGENTS
            or "host_headroom" in proc.cmd or "host-headroom" in proc.cmd)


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
#   test_patterns = ["pytest"]    # server_patterns likewise; both replace defaults
#   [agents]                      # name = regex, added to the built-in agents
#   mytool = '(^|/)mytool( |$)'
#   [thresholds]                  # stuck_test_secs server_secs log_bytes worktree_stale_days
#   [[watch]]                     # label, paths (globs), warn, red; fix, cmd optional
#   label = "Cache"  paths = ["~/.cache/x/*"]  warn = "600MB"  red = "2GB"
# tomllib is used on Python 3.11+, else the small parser below (comments, bare
# keys, "basic"/'literal' strings, numbers, booleans, arrays, [table], [[array]]).
DEFAULT_ROOTS = ["~/code", "~/src", "~/projects", "~/Developer"]
DEFAULT_THRESHOLDS = {"stuck_test_secs": 2 * 3600, "server_secs": 12 * 3600,
                      "log_bytes": 100 * MB, "worktree_stale_days": 7}
_TOP_KEYS = {"roots", "port_range", "disabled", "idle_default",
             "tests_default", "disk_floor", "mem_floor_pct", "test_patterns",
             "server_patterns", "agents", "thresholds", "watch"}
_WATCH_KEYS = {"label", "paths", "warn", "red", "fix", "cmd"}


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


def disk_floor_for(cfg, env):
    if cfg.disk_floor is not None:
        return cfg.disk_floor
    return (5 if env.kind == "container" else 15) * GB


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
        _expect(_is_int(v) or k == "log_bytes", "thresholds." + k, "an integer")
        thresholds[k] = parse_size(v, "thresholds.log_bytes") if k == "log_bytes" else v
    agents = dict(DEFAULT_AGENT_PATTERNS)
    for name, rx in _table(data, "agents").items():
        agents[name] = _regexes([rx] if isinstance(rx, str) else rx,
                                "agents." + name)[0]
    pct = data.get("mem_floor_pct", 15)
    _expect(_is_int(pct) and 0 <= pct <= 100, "mem_floor_pct",
            "a percentage from 0 to 100")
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
        disabled=set(_str_list(data.get("disabled", []), "disabled")),
        watches=[_watch(w, n + 1) for n, w in enumerate(raw_watch)],
        idle_default=parse_size(data.get("idle_default", "0.8GB"), "idle_default"),
        tests_default=parse_size(data.get("tests_default", "3GB"), "tests_default"),
        disk_floor=(parse_size(data["disk_floor"], "disk_floor")
                    if "disk_floor" in data else None),
        mem_floor_pct=pct)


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


def _gb1(n):
    return "%.1f" % (n / GB)


def _gb0(n):
    return ("%d" % round(n / GB)) if abs(n / GB - round(n / GB)) < 0.05 else _gb1(n)


def _unknown(cid, name, what, group="now"):
    return Check(cid, name, group, "unknown", "unknown",
                 "couldn't check: " + what)


def check_memory(mem, env):
    if mem.available is None:
        return _unknown("memory", "Memory", "memory")
    pct = 100.0 * mem.available / mem.total if mem.total else 0.0
    swap = 100.0 * mem.swap_used / mem.swap_total if mem.swap_total else 0.0
    value = "%s GB free of %s GB" % (_gb1(mem.available), _gb0(mem.total))
    if mem.swap_total:
        value += " · swap %s/%s GB" % (_gb1(mem.swap_used), _gb1(mem.swap_total))
    if pct < 15 or swap > 90:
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


def _listeners(probe):
    """{pid: [ports]} of TCP listeners, or None when lsof/ss cannot be read."""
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
        if out is None:
            return None
        for line in out.splitlines():
            cols = line.split()
            if len(cols) < 4 or not cols[3].rpartition(":")[2].isdigit():
                continue
            for pid in re.findall(r"pid=(\d+)", line):
                found.setdefault(int(pid), set()).add(int(cols[3].rpartition(":")[2]))
    return found


def check_servers(probe, procs, cfg):
    tool = "lsof" if probe.platform == "darwin" else "ss"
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


def check_orphans(procs, agents, cfg):
    by_pid = {p.pid: p for p in procs}
    kids = {}
    for p in procs:
        kids.setdefault(p.ppid, []).append(p)
    agent_pids = {a.proc.pid for a in agents}

    def orphaned(p):
        """True when no agent is above p and the chain reached ppid 1."""
        seen, up, reparented = {p.pid}, p, False
        while up is not None:
            if up.pid in agent_pids and up is not p:
                return False
            reparented = reparented or up.ppid == 1
            up = by_pid.get(up.ppid)
            if up is not None and up.pid in seen:
                break
            if up is not None:
                seen.add(up.pid)
        return reparented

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
    data = "/System/Volumes/Data"
    path = data if probe.platform == "darwin" and probe.exists(data) else "/"
    try:
        s = os.statvfs(path)
    except OSError:
        return None
    return s.f_bavail * s.f_frsize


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
    """Fill cwd for every proc not yet looked up: one bulk lsof on macOS."""
    todo = [p for p in procs if p.cwd is None and not getattr(p, "_cwd_tried", False)]
    bulk = _bulk_cwds(probe) if todo and probe.platform == "darwin" else None
    for p in todo:
        if bulk is not None:
            p.cwd = bulk.get(p.pid)
        else:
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


def _repos(roots):
    seen = []
    for root in roots:
        root = os.path.expanduser(root)
        for cand in [root] + sorted(glob.glob(os.path.join(glob.escape(root), "*"))):
            if os.path.isdir(os.path.join(cand, ".git")) and cand not in seen:
                seen.append(cand)
    return seen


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
            out.append(Worktree(path, branch, busy, last,
                                merged, clean, stale, repo))
    return out


def check_worktrees(probe, cfg, procs):
    days = cfg.thresholds["worktree_stale_days"]
    wts = list_worktrees(probe, cfg.roots, procs, days)
    if wts is None:
        return _unknown("worktrees", "Old worktrees", "git worktree", "disk")
    if wts and not _cwds_known(procs, probe):
        return _unknown("worktrees", "Old worktrees",
                        "which processes are in each worktree (lsof)", "disk")
    stale = [w for w in wts if w.stale]
    if not stale:
        return Check("worktrees", "Old worktrees", "disk", "ok",
                     "%d worktrees" % len(wts), "none are merged, clean and idle %d+ days" % days)
    names = ", ".join("%s (merged, clean, idle %d+ days)" % (os.path.basename(w.path), days)
                      for w in stale)
    return Check("worktrees", "Old worktrees", "disk", "warn", "%d stale" % len(stale),
                 "safe to remove: " + names,
                 "Remove worktrees whose branch is merged and that have no changes.",
                 "\n".join("git -C %s worktree remove %s" % (shlex.quote(w.repo), shlex.quote(w.path))
                           for w in stale),
                 sum(w.size for w in stale), "disk")


def check_logs(cfg):
    limit = cfg.thresholds["log_bytes"]
    seen, big = set(), []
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
                if size > limit:
                    big.append((f, size))
    if not big:
        return Check("logs", "Big logs", "disk", "ok", "none", "no log is over %d MB" % (limit // MB))
    return Check("logs", "Big logs", "disk", "warn", "%d over %d MB" % (len(big), limit // MB),
                 ", ".join("%s (%s GB)" % (f, "%.2f" % (s / GB)) for f, s in big),
                 "Empty the log files you don't need; they grow without limit.",
                 "\n".join(": > " + shlex.quote(f) for f, _ in big),
                 sum(s for _, s in big), "disk")


def check_test_dbs(probe, cfg):
    if not probe.which("psql"):
        return None                      # Postgres is optional
    out = probe.run(["psql", "-Atqc", "select datname, pg_database_size(datname) "
                     "from pg_database where datname like '%test%'"])
    if out is None:
        return _unknown("test_dbs", "Test databases", "test databases", "disk")
    sizes = []
    for line in out.splitlines():
        _, _, n = line.rpartition("|")
        if n.strip().isdigit():
            sizes.append(int(n))
    n, total = len(sizes), sum(sizes)
    status = "warn" if n > 20 else "ok"
    why = ("%d test databases is a lot; drop the ones no worktree uses" % n
           if n > 20 else "%d test databases" % n)
    return Check("test_dbs", "Test databases", "disk", status,
                 "%d · %s GB" % (n, _gb1(total)), why)


def _glob_mine(pattern):
    return [p for p in sorted(glob.glob(pattern)) if _mine(p)]


def check_chrome_copies(probe, pattern="/private/var/folders/*/*/X/com.google.Chrome.code_sign_clone"):
    if probe.platform != "darwin":
        return None
    paths = _glob_mine(pattern)
    total, _, partial = _sized(paths)
    if not paths:
        return Check("chrome_copies", "Chrome leftover copies", "disk", "ok", "none",
                     "no leftover Chrome copies")
    status = "red" if total > GB else "warn"
    why = "Chrome left %d copies of itself" % len(paths) + (" (some folders couldn't be read)" if partial else "")
    return Check("chrome_copies", "Chrome leftover copies", "disk", status,
                 "%s GB" % _gb1(total), why,
                 "Quit Chrome, then delete the copies. To stop new ones, start Chrome "
                 "with --disable-features=MacAppCodeSignClone.",
                 "\n".join("rm -rf " + _dq(p) for p in paths), total, "disk")


def check_leftovers(probe):
    tmp = tempfile.gettempdir()
    paths = glob.glob(os.path.join(glob.escape(tmp), "remotion-*"))
    if probe.platform == "darwin":
        paths += _glob_mine("/private/var/folders/*/*/T/remotion-*")
    paths = sorted({os.path.realpath(p) for p in paths})
    total, note, partial = _sized(paths)
    home = os.path.expanduser("~")
    pw = [p for p in (os.path.join(home, "Library/Caches/ms-playwright"),
                      os.path.join(home, ".cache/ms-playwright")) if os.path.isdir(p)]
    pw_size = size_of(pw)[0]
    why = "%d Remotion render folders" % len(paths) + note
    if pw:
        why += "; Playwright browsers use %s GB (for information)" % _gb1(pw_size)
    status = "red" if total > 2 * GB else "warn" if total > 500 * MB else "ok"
    if partial and status == "ok":
        status = "unknown"
    return Check("leftovers", "Render leftovers", "disk", status, "%s GB" % _gb1(total), why,
                 "Delete old render folders once no render is running." if status != "ok" else "",
                 'rm -rf "$TMPDIR"/remotion-*' if status in ("warn", "red") else "",
                 total if status in ("warn", "red") else 0, "disk")


def check_agent_files():
    home, tmp = os.path.expanduser("~"), tempfile.gettempdir()
    paths = [os.path.join(home, ".claude"), os.path.join(home, ".codex")]
    paths += glob.glob(os.path.join(glob.escape(tmp), "claude-*"))
    total, note, partial = _sized([p for p in paths if os.path.exists(p)])
    status = "warn" if total > 8 * GB else "ok"
    if partial and status == "ok":
        status = "unknown"
    return Check("agent_files", "Agent files", "disk", status, "%s GB" % _gb1(total),
                 "~/.claude, ~/.codex and scratch folders hold %s GB%s" % (_gb1(total), note),
                 "Lower Claude Code's cleanupPeriodDays setting so old sessions are removed sooner."
                 if status == "warn" else "")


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
                            total if flagged else 0, "disk" if flagged else ""))
    return checks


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
    mem_room = (None if mem.available is None
                else mem.available - total * cfg.mem_floor_pct // 100)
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

    idle_fit = _fits(idle_fp, mem_room, disk_room, disk_per_agent)
    tests_fit = _fits(tests_fp, mem_room, disk_room, disk_per_agent)

    reasons = [phrase for _, phrase in stops]
    if mem_room is None or disk_room is None:
        reasons.append("couldn't read " + " or ".join(
            u for u in ("memory", "disk") if u in unknown))
    else:
        if mem_room < idle_fp:
            reasons.append("memory is below the %d%% safety floor" % cfg.mem_floor_pct
                           if mem_room <= 0 else
                           "not enough memory above the %d%% safety floor" % cfg.mem_floor_pct)
        if disk_room < disk_per_agent:
            reasons.append("disk is below the %s GB floor" % _gb0(floor)
                           if disk_room <= 0 else
                           "not enough disk above the %s GB floor" % _gb0(floor))

    kind, needs, freed = "no_room", [], 0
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
                    if _fits(idle_fp, mem_room + m, disk_room + d, disk_per_agent) >= 1:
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
                   estimated, line)


# ------------------------------------------------------------------ cli
def main(argv=None):
    return 0  # placeholder; Task 8 replaces it


if __name__ == "__main__":
    sys.exit(main())
