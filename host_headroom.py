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

    def readlink(self, path):
        """Target of a symlink, or None if it cannot be read."""
        try:
            return os.readlink(path)
        except (OSError, ValueError):
            return None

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
# Config file: $HOST_HEADROOM_CONFIG or ~/.config/host-headroom/config.toml.
# Every key is optional; with no file everything has a working default.
#
#   roots = ["~/code", "~/work"]       # folders scanned for worktrees, logs
#   port_range = [3000, 9999]          # ports that count as dev servers
#   disabled = ["chrome_copies"]       # checks to switch off
#   idle_default = "0.8GB"             # assumed memory for an idle agent
#   tests_default = "3GB"              # assumed memory for a test run
#   disk_floor = "15GB"                # free-disk floor (default: 15GB, 5GB
#   mem_floor_pct = 15                 #   in a container); % memory to keep
#   test_patterns = ["pytest"]         # replaces the built-in list
#   server_patterns = ["vite"]         # replaces the built-in list
#
#   [agents]                           # name = regex; added to the built-ins
#   mytool = '(^|/)mytool( |$)'
#
#   [thresholds]                       # stuck_test_secs, server_secs,
#   server_secs = 21600                #   log_bytes, worktree_stale_days
#
#   [[watch]]                          # report on any folder you name
#   label = "Browser cache"
#   paths = ["~/.cache/browser/*/cache"]   # globs; ~ is expanded
#   warn = "600MB"                     # sizes: bytes, or "1.5GB" etc.
#   red = "2GB"
#   fix = "rm -rf ~/.cache/browser/*/cache"   # optional; only printed
#   cmd = ""                           # optional; shown next to the finding
#
# Read with tomllib on Python 3.11+, else the small parser below, which
# understands just what is above: comments, bare keys, "basic" and 'literal'
# strings, integers, floats, booleans, arrays of those, [table] and
# [[array.of.tables]].
DEFAULT_ROOTS = ["~/code", "~/src", "~/projects", "~/Developer"]
DEFAULT_THRESHOLDS = {
    "stuck_test_secs": 2 * 3600,
    "server_secs": 12 * 3600,
    "log_bytes": 100 * MB,
    "worktree_stale_days": 7,
}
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
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_INT = re.compile(r"[+-]?\d+$")
_FLOAT = re.compile(r"[+-]?\d+\.\d+([eE][+-]?\d+)?$")
_ESCAPES = {'"': '"', "\\": "\\", "n": "\n"}


class _Parser:
    def __init__(self, text):
        self.s = text
        self.i = 0

    def fail(self, msg, pos=None):
        pos = self.i if pos is None else pos
        raise ConfigError("line %d: %s" % (self.s.count("\n", 0, pos) + 1, msg))

    def skip_blank(self, newlines):
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c in " \t\r" or (newlines and c == "\n"):
                self.i += 1
            elif c == "#":
                while self.i < len(s) and s[self.i] != "\n":
                    self.i += 1
            else:
                break

    def end_of_line(self):
        self.skip_blank(False)
        if self.i < len(self.s) and self.s[self.i] != "\n":
            self.fail("unexpected text after value")

    def name(self):
        parts = []
        while True:
            self.skip_blank(False)
            m = _BARE_KEY.match(self.s, self.i)
            if not m:
                self.fail("expected a name")
            parts.append(m.group())
            self.i = m.end()
            self.skip_blank(False)
            if self.s.startswith(".", self.i):
                self.i += 1
            else:
                return parts

    def value(self):
        s = self.s
        c = s[self.i] if self.i < len(s) else ""
        if c == '"':
            return self.basic_string()
        if c == "'":
            end = s.find("'", self.i + 1)
            nl = s.find("\n", self.i)
            if end < 0 or (0 <= nl < end):
                self.fail("unterminated string")
            out = s[self.i + 1:end]
            self.i = end + 1
            return out
        if c == "[":
            return self.array()
        m = re.compile(r"[^\s,\]#]+").match(s, self.i)
        if not m:
            self.fail("expected a value")
        tok = m.group()
        if tok == "true" or tok == "false":
            out = tok == "true"
        elif _INT.match(tok):
            out = int(tok)
        elif _FLOAT.match(tok):
            out = float(tok)
        else:
            self.fail("unsupported value %r" % tok)
        self.i = m.end()
        return out

    def basic_string(self):
        s = self.s
        if s.startswith('"""', self.i):
            self.fail("multi-line strings are not supported")
        j = self.i + 1
        out = []
        while True:
            if j >= len(s) or s[j] == "\n":
                self.fail("unterminated string")
            c = s[j]
            if c == '"':
                break
            if c == "\\":
                j += 1
                esc = s[j] if j < len(s) else ""
                if esc not in _ESCAPES:
                    self.fail("unsupported escape \\%s" % esc, j)
                out.append(_ESCAPES[esc])
            else:
                out.append(c)
            j += 1
        self.i = j + 1
        return "".join(out)

    def array(self):
        self.i += 1
        items = []
        while True:
            self.skip_blank(True)
            if self.i >= len(self.s):
                self.fail("unterminated array")
            if self.s[self.i] == "]":
                self.i += 1
                return items
            if self.s[self.i] == "[":
                self.fail("nested arrays are not supported")
            items.append(self.value())
            self.skip_blank(True)
            if self.s.startswith(",", self.i):
                self.i += 1
            elif not self.s.startswith("]", self.i):
                self.fail("expected , or ] in array")

    def table(self, root, names, is_array):
        node = root
        for k in names[:-1]:
            node = node.setdefault(k, {})
            if isinstance(node, list):
                node = node[-1]
            if not isinstance(node, dict):
                self.fail("%s is not a table" % k)
        last = names[-1]
        if is_array:
            lst = node.setdefault(last, [])
            if not isinstance(lst, list):
                self.fail("%s is not an array of tables" % last)
            lst.append({})
            return lst[-1]
        if last in node:
            self.fail("table [%s] defined twice" % last)
        node[last] = {}
        return node[last]

    def parse(self):
        root = {}
        cur = root
        s = self.s
        while True:
            self.skip_blank(True)
            if self.i >= len(s):
                return root
            if s.startswith("[[", self.i):
                self.i += 2
                names = self.name()
                if not s.startswith("]]", self.i):
                    self.fail("expected ]]")
                self.i += 2
                self.end_of_line()
                cur = self.table(root, names, True)
            elif s[self.i] == "[":
                self.i += 1
                names = self.name()
                if not s.startswith("]", self.i):
                    self.fail("expected ]")
                self.i += 1
                self.end_of_line()
                cur = self.table(root, names, False)
            else:
                m = _BARE_KEY.match(s, self.i)
                if not m:
                    self.fail("expected a key")
                self.i = m.end()
                self.skip_blank(False)
                if not s.startswith("=", self.i):
                    self.fail("expected = after key %r" % m.group())
                self.i += 1
                self.skip_blank(False)
                key_pos = self.i
                if m.group() in cur:
                    self.fail("key %r defined twice" % m.group(), key_pos)
                cur[m.group()] = self.value()
                self.end_of_line()


def parse_toml_subset(text):
    return _Parser(text).parse()


# -- turning parsed data into a Config
def _expect(cond, key, what):
    if not cond:
        raise ConfigError("%s: expected %s" % (key, what))


def _str_list(value, key):
    _expect(isinstance(value, list)
            and all(isinstance(x, str) for x in value), key,
            "a list of strings")
    return list(value)


def _regexes(value, key):
    out = _str_list(value, key)
    for rx in out:
        try:
            re.compile(rx)
        except re.error as e:
            raise ConfigError("%s: bad regex %r (%s)" % (key, rx, e))
    return out


def _int_value(value, key):
    _expect(isinstance(value, int) and not isinstance(value, bool), key,
            "an integer")
    return value


def _watch(raw, n):
    where = "watch #%d" % n
    _expect(isinstance(raw, dict), where, "a table")
    for k in raw:
        if k not in _WATCH_KEYS:
            raise ConfigError("%s: unknown key %r" % (where, k))
    for k in ("label", "paths", "warn", "red"):
        if k not in raw:
            raise ConfigError("%s: missing %r" % (where, k))
    _expect(isinstance(raw["label"], str), where + " label", "a string")
    paths = raw["paths"]
    if isinstance(paths, str):
        paths = [paths]
    paths = _str_list(paths, where + " paths")
    for k in ("fix", "cmd"):
        _expect(isinstance(raw.get(k, ""), str), where + " " + k, "a string")
    return Watch(raw["label"], [os.path.expanduser(p) for p in paths],
                 parse_size(raw["warn"], where + " warn"),
                 parse_size(raw["red"], where + " red"),
                 raw.get("fix", ""), raw.get("cmd", ""))


def _build(data):
    for k in data:
        if k not in _TOP_KEYS:
            raise ConfigError("unknown key %r" % k)
    if "roots" in data:
        roots = [os.path.expanduser(r) for r in _str_list(data["roots"], "roots")]
    else:
        roots = [r for r in (os.path.expanduser(p) for p in DEFAULT_ROOTS)
                 if os.path.isdir(r)]
    port = data.get("port_range", [3000, 9999])
    _expect(isinstance(port, list) and len(port) == 2
            and all(isinstance(p, int) and not isinstance(p, bool)
                    for p in port) and 0 < port[0] <= port[1] <= 65535,
            "port_range", "[low, high] with 1 <= low <= high <= 65535")
    thresholds = dict(DEFAULT_THRESHOLDS)
    raw_th = data.get("thresholds", {})
    _expect(isinstance(raw_th, dict), "thresholds", "a table")
    for k, v in raw_th.items():
        if k not in DEFAULT_THRESHOLDS:
            raise ConfigError("thresholds: unknown key %r" % k)
        thresholds[k] = (parse_size(v, "thresholds.log_bytes")
                         if k == "log_bytes" else _int_value(v, "thresholds." + k))
    agents = dict(DEFAULT_AGENT_PATTERNS)
    raw_agents = data.get("agents", {})
    _expect(isinstance(raw_agents, dict), "agents", "a table")
    for name, rx in raw_agents.items():
        agents[name] = _regexes([rx] if isinstance(rx, str) else rx,
                                "agents." + name)[0]
    pct = _int_value(data.get("mem_floor_pct", 15), "mem_floor_pct")
    _expect(0 <= pct <= 100, "mem_floor_pct", "a percentage from 0 to 100")
    raw_watch = data.get("watch", [])
    _expect(isinstance(raw_watch, list), "watch", "[[watch]] tables")
    return Config(
        roots=roots,
        agent_patterns=agents,
        test_patterns=(_regexes(data["test_patterns"], "test_patterns")
                       if "test_patterns" in data
                       else list(DEFAULT_TEST_PATTERNS)),
        server_patterns=(_regexes(data["server_patterns"], "server_patterns")
                         if "server_patterns" in data
                         else list(DEFAULT_SERVER_PATTERNS)),
        port_range=(port[0], port[1]),
        thresholds=thresholds,
        disabled=set(_str_list(data.get("disabled", []), "disabled")),
        watches=[_watch(w, n + 1) for n, w in enumerate(raw_watch)],
        idle_default=parse_size(data.get("idle_default", "0.8GB"),
                                "idle_default"),
        tests_default=parse_size(data.get("tests_default", "3GB"),
                                 "tests_default"),
        disk_floor=(parse_size(data["disk_floor"], "disk_floor")
                    if "disk_floor" in data else None),
        mem_floor_pct=pct)


def load_config(path=None):
    """Defaults when there is no file; ConfigError when the file is bad."""
    if path is None:
        path = os.environ.get("HOST_HEADROOM_CONFIG") or os.path.expanduser(
            "~/.config/host-headroom/config.toml")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return _build({})
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError("%s: cannot read (%s)" % (path, e))
    try:
        import tomllib
    except ImportError:
        tomllib = None
    try:
        data = tomllib.loads(text) if tomllib else parse_toml_subset(text)
    except ConfigError as e:
        raise ConfigError("%s: %s" % (path, e))
    except ValueError as e:  # tomllib.TOMLDecodeError
        raise ConfigError("%s: %s" % (path, e))
    return _build(data)


# ------------------------------------------------------------------ cli
def main(argv=None):
    return 0  # placeholder; Task 8 replaces it


if __name__ == "__main__":
    sys.exit(main())
