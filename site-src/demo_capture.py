#!/usr/bin/env python3
"""Write the SAMPLE captures for the README, site and hero shots.

    python3 site-src/demo_capture.py docs/assets/shots/raw

writes, for each step of the story, STEP.txt (`host-headroom`) and STEP.html
(`host-headroom --html`) for the same readings: before, step1, step2, after.

Until the real capture on the clean account replaces them (capture.md), the shots
show a demo Mac. This makes that demo honest: nothing is typed by hand. It is
host-headroom's own readings(), render_text() and render_html() run against canned
process rows, memory figures and a planted (sparse) log, with the real defaults
(15 GB disk floor on a computer, 15% memory floor).

The story: three problems, three one-line fixes, each run in turn, and each step's
readings are the last step's plus exactly what that fix frees
(tests/test_demo_capture.py holds it to the bytes):
  before  8 GB Mac, 256 GB disk, two claude sessions in ~/code/shop. Under the idle
          one a `bin/rails test` has been hung for 3 days holding 1.2 GB; under the
          other a `bin/rails s` has been up for 2 days holding 0.6 GB; the shop's
          log/test.log has grown to 14.6 GB. Memory free 1.5 GB, disk free 16.2 GB.
          -> ROOM IF YOU FREE 1.2 GB (the stuck run is a hard stop)
  step1   `kill 4242`:            memory free 1.5 + 1.2 = 2.7 GB  -> ROOM FOR 1 (disk binds)
  step2   `: > .../test.log`:     disk free 16.2 + 14.6 = 30.8 GB -> ROOM FOR 2 (memory binds)
  after   `kill 5150`:            memory free 2.7 + 0.6 = 3.3 GB  -> ROOM FOR 3, nothing to fix
Later runs see the largest test run the first one cached, as the real tool would.

It also writes OUT_DIR/DEMO, the marker that says these captures are the sample.
The tests that pin the sample's numbers run only while it is there, so a real
capture (which clears raw/ first, see capture.md) needs no test edits.
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import host_headroom as hh  # noqa: E402

GB = hh.GB
RAW = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "docs", "assets", "shots", "raw")
MARKER = "DEMO"
DEMO_ONLY = "raw/ holds a real capture, not the demo (no raw/DEMO marker)"
PAGE = 4096
SHOWN_ROOT = "/Users/alex/code"
TZ = "America/Los_Angeles"
BEFORE_AT = 1795670700   # 2026-11-25 21:25 PT
AFTER_AT = BEFORE_AT + 60
STEPS = ("before", "step1", "step2", "after")
STUCK_PID, SERVER_PID = 4242, 5150
STUCK_RSS = int(1.2 * GB) // PAGE * PAGE          # whole pages, so the sums are exact
SERVER_RSS = int(0.6 * GB) // PAGE * PAGE
LOG_BYTES = int(14.6 * GB)
AVAILABLE_BEFORE = int(1.5 * GB) // PAGE * PAGE
DISK_FREE_BEFORE = int(16.2 * GB)
DISK_TOTAL_GB = 256      # the demo Mac's disk; never this machine's own


def _etime(secs):
    days, rest = divmod(secs, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    return ("%d-" % days if days else "") + "%02d:%02d:%02d" % (h, m, s)


class DemoMac(hh.Probe):
    """An 8 GB Mac with two claude sessions in ~/code/shop, and what hangs off them."""
    platform = "darwin"

    def __init__(self, shop, *, later, available, stuck, server):
        rows = [
            (100, 1, _etime(26 * 3600 + later), int(0.6 * GB) // 1024, 3.0, "claude"),
            (300, 1, _etime(4 * 86400 + later), int(0.7 * GB) // 1024, 0.0, "claude"),
        ]
        if stuck:
            rows.append((STUCK_PID, 300, _etime(3 * 86400 + 2 * 3600 + later),
                         STUCK_RSS // 1024, 0.0, "bin/rails test"))
        if server:
            rows.append((SERVER_PID, 100, _etime(2 * 86400 + 2 * 3600 + later),
                         SERVER_RSS // 1024, 0.1, "bin/rails s"))
        ps = "\n".join("%d %d %s %d %.1f %s" % row for row in rows) + "\n"
        cwds = [100, 300] + ([STUCK_PID] if stuck else [])
        self.commands = {
            "sysctl -n hw.memsize": "%d\n" % (8 * GB),
            "sysctl -n hw.ncpu": "8\n",
            "sysctl vm.swapusage":
                "vm.swapusage: total = 2048.00M  used = 0.00M  free = 2048.00M\n",
            "sysctl -n kern.memorystatus_vm_pressure_level": "1\n",
            "vm_stat": "Mach Virtual Memory Statistics: (page size of 4096 bytes)\n"
                       "Pages free:  %d.\nPages active:  500000.\nPages inactive:  0.\n"
                       "Pages speculative:  0.\nPages purgeable:  0.\n" % (available // PAGE),
            "ps -axo pid=,ppid=,etime=,rss=,%cpu=,command=": ps,
            "lsof -nP -iTCP -sTCP:LISTEN -Fpn":
                "p%d\nf12\nn*:3000\n" % SERVER_PID if server else "",
            "lsof -a -d cwd -Fpn": "".join("p%d\nfcwd\nn%s\n" % (pid, shop) for pid in cwds),
        }

    def run(self, cmd, timeout=5):
        return self.commands.get(" ".join(cmd))

    def which(self, name):
        return None

    def exists(self, path):
        return False


def _readings(root, probe, *, disk_free, now, cache):
    cfg = hh._build({"roots": [root],
                     # Checks that read this machine's own folders are off; the
                     # demo has nothing of theirs to show.
                     "disabled": ["worktrees", "test_dbs", "chrome_copies", "leftovers", "claude_scratch",
                                  "agent_files", "context_files", "dev_caches",
                                  # Keeps the recorded hero as is; the demo has no browsers.
                                  "stray_browsers"]})
    real_free, real_total = hh.disk_free, hh._disk_total
    hh.disk_free = lambda probe, env: disk_free
    hh._disk_total = lambda probe: DISK_TOTAL_GB * GB
    try:
        return hh.readings(probe, cfg, cache=cache, now=now)
    finally:
        hh.disk_free, hh._disk_total = real_free, real_total


# The version the README/site pictures (GIFs, hero video, SVGs) were recorded
# at. A release that doesn't change `host-headroom` or `--html` output keeps
# it, so the pictures stay true without re-recording; bump it on a re-shoot.
SHOT_VERSION = "1.0.5"


def _shown(value, root):
    """The temporary folder reads as /Users/alex/code, in text or nested readings."""
    if isinstance(value, str):
        return value.replace(root, SHOWN_ROOT)
    if isinstance(value, dict):
        return {k: _shown(v, root) for k, v in value.items()}
    if isinstance(value, list):
        return [_shown(v, root) for v in value]
    return value


def capture_readings():
    """[readings at each step of STEPS], as host-headroom --json would print them."""
    old_version, hh.VERSION = hh.VERSION, SHOT_VERSION
    try:
        return _capture_readings()
    finally:
        hh.VERSION = old_version


def _capture_readings():
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = TZ
    time.tzset()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            shop = os.path.join(root, "shop")
            log = os.path.join(shop, "log", "test.log")
            os.makedirs(os.path.dirname(log))
            with open(log, "wb") as f:
                f.truncate(LOG_BYTES)              # sparse: no real disk is used
            state = {"available": AVAILABLE_BEFORE, "disk_free": DISK_FREE_BEFORE,
                     "stuck": True, "server": True}
            out, cache = [], {}

            def run(i):
                probe = DemoMac(shop, later=i * 60, available=state["available"],
                                stuck=state["stuck"], server=state["server"])
                r = _readings(root, probe, disk_free=state["disk_free"],
                              now=BEFORE_AT + i * 60, cache=cache)
                cache["largest_test_run"] = max(cache.get("largest_test_run", 0),
                                                r["largest_test_run"])
                out.append(r)

            run(0)
            # step1, the printed `kill 4242`: the stuck run's memory comes back.
            state.update(stuck=False, available=state["available"] + STUCK_RSS)
            run(1)
            # step2, the printed `: > .../log/test.log`: the log's bytes come back.
            size = os.stat(log).st_size
            with open(log, "wb"):
                pass
            state["disk_free"] += size
            run(2)
            # after, the printed `kill 5150`: the server's memory comes back.
            state.update(server=False, available=state["available"] + SERVER_RSS)
            run(3)
            return [_shown(r, root) for r in out]
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()


def _both(render):
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = TZ        # render_text/render_html print local times
    time.tzset()
    try:
        old_version, hh.VERSION = hh.VERSION, SHOT_VERSION
        try:
            return [render(r) for r in capture_readings()]
        finally:
            hh.VERSION = old_version
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()


def capture_steps():
    """{step: (text, page)} for every step of STEPS."""
    return dict(zip(STEPS, zip(_both(hh.render_text), _both(hh.render_html))))


def capture():
    """(before text, after text): what `host-headroom` prints first and last."""
    texts = _both(hh.render_text)
    return texts[0], texts[-1]


def capture_html():
    """(before page, after page): what `host-headroom --html OUT` writes first and last."""
    pages = _both(hh.render_html)
    return pages[0], pages[-1]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: demo_capture.py OUT_DIR", file=sys.stderr)
        return 2
    for step, (text, page) in capture_steps().items():
        for ext, body in (("txt", text), ("html", page)):
            path = os.path.join(argv[0], "%s.%s" % (step, ext))
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
            print(path)
    with open(os.path.join(argv[0], MARKER), "w", encoding="utf-8", newline="\n") as f:
        f.write("The captures in this folder are demo_capture.py's sample, not a real run.\n"
                "Delete this folder's contents before a real capture (site-src/capture.md).\n")
    return 0


def raw_is_demo(raw=RAW):
    """True while raw/ holds the sample: the marker main() writes is there."""
    return os.path.isfile(os.path.join(raw, MARKER))


if __name__ == "__main__":
    sys.exit(main())
