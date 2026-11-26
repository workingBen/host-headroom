#!/usr/bin/env python3
"""Write the SAMPLE before/after captures for the README, site and hero shots.

    python3 site-src/demo_capture.py docs/assets/shots/raw

writes before.txt / after.txt (`host-headroom`) and before.html / after.html
(`host-headroom --html`) for the same two readings.

Until the real capture on the clean account replaces them (capture.md), the shots
show a demo Mac. This makes that demo honest: nothing is typed by hand. It is
host-headroom's own readings(), render_text() and render_html() run against canned
process rows and memory figures, with the real defaults (15 GB disk floor on a
computer, 15% memory floor).

The story, one cause and one fix (tests/test_demo_capture.py holds it to the numbers):
  before  8 GB Mac, two claude sessions in ~/code/shop. Under the idle one, a
          `bin/rails test` has been hung for 3 days holding 1.2 GB. 2.1 GB of
          memory is available (26%, amber), disk is fine (41.6 GB of 256 GB free).
          -> the stuck run is a hard stop: ROOM IF YOU FREE 1.2 GB, and the fix is
          `kill 4242`.
  after   a minute later, that pid is gone and nothing else changed: memory
          available is 2.1 + 1.2 = 3.3 GB (41%, green), disk is the same.
          -> ROOM FOR 3, nothing to fix, which is the "3 more agents fit after"
          the before run promised.
The after run sees the largest-test-run memory the before run cached, as the real
tool would (it keeps that in ~/.cache/host-headroom).
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import host_headroom as hh  # noqa: E402

GB = hh.GB
PAGE = 4096
SHOWN_ROOT = "/Users/alex/code"
TZ = "America/Los_Angeles"
BEFORE_AT = 1795670700   # 2026-11-25 21:25 PT
AFTER_AT = BEFORE_AT + 60
STUCK_PID = 4242
STUCK_RSS = int(1.2 * GB) // PAGE * PAGE          # whole pages, so the sums are exact
AVAILABLE_BEFORE = int(2.1 * GB) // PAGE * PAGE
AVAILABLE_AFTER = AVAILABLE_BEFORE + STUCK_RSS    # the kill frees exactly its memory
DISK_FREE = int(41.6 * GB)                        # the fix frees no disk
DISK_TOTAL_GB = 256      # the demo Mac's disk; never this machine's own


def _etime(secs):
    days, rest = divmod(secs, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    return ("%d-" % days if days else "") + "%02d:%02d:%02d" % (h, m, s)


class DemoMac(hh.Probe):
    """An 8 GB Mac with two claude sessions in ~/code/shop, and maybe a hung test run."""
    platform = "darwin"

    def __init__(self, shop, *, later, available, stuck):
        rows = [
            (100, 1, _etime(26 * 3600 + later), int(0.6 * GB) // 1024, 3.0, "claude"),
            (300, 1, _etime(4 * 86400 + later), int(0.7 * GB) // 1024, 0.0, "claude"),
        ]
        cwds = [100, 300]
        if stuck:
            rows.append((STUCK_PID, 300, _etime(3 * 86400 + 2 * 3600 + later),
                         STUCK_RSS // 1024, 0.0, "ruby bin/rails test"))
            cwds.append(STUCK_PID)
        ps = "\n".join("%d %d %s %d %.1f %s" % row for row in rows) + "\n"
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
            "lsof -nP -iTCP -sTCP:LISTEN -Fpn": "",
            "lsof -a -d cwd -Fpn": "".join("p%d\nfcwd\nn%s\n" % (pid, shop) for pid in cwds),
        }

    def run(self, cmd, timeout=5):
        return self.commands.get(" ".join(cmd))

    def which(self, name):
        return None

    def exists(self, path):
        return False


def _readings(root, probe, *, now, cache):
    cfg = hh._build({"roots": [root],
                     # Checks that read this machine's own folders are off; the
                     # demo has nothing of theirs to show.
                     "disabled": ["worktrees", "test_dbs", "chrome_copies", "leftovers",
                                  "agent_files"]})
    real_free, real_total = hh.disk_free, hh._disk_total
    hh.disk_free = lambda probe, env: DISK_FREE
    hh._disk_total = lambda probe: DISK_TOTAL_GB * GB
    try:
        return hh.readings(probe, cfg, cache=cache, now=now)
    finally:
        hh.disk_free, hh._disk_total = real_free, real_total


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
    """(before readings, after readings) as host-headroom --json would print them."""
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = TZ
    time.tzset()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            shop = os.path.join(root, "shop")
            os.makedirs(os.path.join(shop, "log"))
            before = _readings(root, DemoMac(shop, later=0, available=AVAILABLE_BEFORE,
                                             stuck=True), now=BEFORE_AT, cache={})
            # The printed fix: `kill 4242`. The real tool caches the largest test run.
            cache = {"largest_test_run": before["largest_test_run"]}
            after = _readings(root, DemoMac(shop, later=AFTER_AT - BEFORE_AT,
                                            available=AVAILABLE_AFTER, stuck=False),
                              now=AFTER_AT, cache=cache)
            return _shown(before, root), _shown(after, root)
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
        return tuple(render(r) for r in capture_readings())
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()


def capture():
    """(before text, after text): what `host-headroom` prints."""
    return _both(hh.render_text)


def capture_html():
    """(before page, after page): what `host-headroom --html OUT` writes."""
    return _both(hh.render_html)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: demo_capture.py OUT_DIR", file=sys.stderr)
        return 2
    (before, after), (before_html, after_html) = capture(), capture_html()
    for name, text in (("before.txt", before), ("after.txt", after),
                       ("before.html", before_html), ("after.html", after_html)):
        path = os.path.join(argv[0], name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
