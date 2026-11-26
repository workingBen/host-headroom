#!/usr/bin/env python3
"""Write the SAMPLE before/after text for the README and site shots.

    python3 site-src/demo_capture.py docs/assets/shots/raw

writes before.txt / after.txt (`host-headroom`) and before.html / after.html
(`host-headroom --html`) for the same two readings.

Until the real capture on the clean account replaces them (capture.md), the shots
show a demo Mac. This makes that demo honest: the text is not typed by hand, it is
host-headroom's own readings() and render_text() run against canned readings, with
the real defaults (15 GB disk floor on a computer, 15% memory floor).

The story, one cause and one fix:
  before  8 GB Mac, two claude sessions in ~/code/shop, 5.0 GB of memory available,
          13.6 GB disk free (under the 15 GB floor), and a 3.6 GB development.log.
          -> ROOM IF YOU FREE 3.6 GB, the fix is `: > .../development.log`.
  after   the same sessions six minutes later, the log emptied, 17.2 GB free.
          -> ROOM FOR 2 (disk 2.2 GB above the floor at 1 GB an agent), with the
          disk still flagged as within twice the floor: true, and nothing to run.
The log is a sparse file in a temporary folder, so the real check_logs sizes it;
that folder is then shown as /Users/alex/code.
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import host_headroom as hh  # noqa: E402

GB = hh.GB
SHOWN_ROOT = "/Users/alex/code"
TZ = "America/Los_Angeles"
BEFORE_AT = 1795670700   # 2026-11-25 21:25 PT
AFTER_AT = BEFORE_AT + 6 * 60
LOG_BYTES = int(3.6 * GB)
FREE_BEFORE = int(13.6 * GB)
FREE_AFTER = FREE_BEFORE + LOG_BYTES
AVAILABLE = 5 * GB
DISK_TOTAL_GB = 256      # the demo Mac's disk; never this machine's own


def _etime(secs):
    days, rest = divmod(secs, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    return ("%d-" % days if days else "") + "%02d:%02d:%02d" % (h, m, s)


class DemoMac(hh.Probe):
    """An 8 GB Mac with two claude sessions in ~/code/shop."""
    platform = "darwin"

    def __init__(self, shop, later=0):
        ps = "\n".join("%d %d %s %d %.1f %s" % row for row in (
            (100, 1, _etime(26 * 3600 + later), int(0.6 * GB) // 1024, 3.0, "claude"),
            (300, 1, _etime(4 * 86400 + later), int(0.7 * GB) // 1024, 0.0, "claude"),
        )) + "\n"
        self.commands = {
            "sysctl -n hw.memsize": "%d\n" % (8 * GB),
            "sysctl -n hw.ncpu": "8\n",
            "sysctl vm.swapusage":
                "vm.swapusage: total = 2048.00M  used = 0.00M  free = 2048.00M\n",
            "sysctl -n kern.memorystatus_vm_pressure_level": "1\n",
            "vm_stat": "Mach Virtual Memory Statistics: (page size of 4096 bytes)\n"
                       "Pages free:  %d.\nPages active:  500000.\nPages inactive:  0.\n"
                       "Pages speculative:  0.\nPages purgeable:  0.\n" % (AVAILABLE // 4096),
            "ps -axo pid=,ppid=,etime=,rss=,%cpu=,command=": ps,
            "lsof -nP -iTCP -sTCP:LISTEN -Fpn": "",
            "lsof -a -d cwd -Fpn": "p100\nfcwd\nn%s\np300\nfcwd\nn%s\n" % (shop, shop),
        }

    def run(self, cmd, timeout=5):
        return self.commands.get(" ".join(cmd))

    def which(self, name):
        return None

    def exists(self, path):
        return False


def _readings(root, *, free, later, now):
    cfg = hh._build({"roots": [root],
                     # Checks that read this machine's own folders are off; the
                     # demo has nothing of theirs to show.
                     "disabled": ["worktrees", "test_dbs", "chrome_copies", "leftovers",
                                  "agent_files"]})
    real_free, real_total = hh.disk_free, hh._disk_total
    hh.disk_free = lambda probe, env: free
    hh._disk_total = lambda probe: DISK_TOTAL_GB * GB
    try:
        return hh.readings(DemoMac(os.path.join(root, "shop"), later), cfg, cache={}, now=now)
    finally:
        hh.disk_free, hh._disk_total = real_free, real_total


def _both(render):
    """(before, after) as rendered by host-headroom's own render_text or render_html."""
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = TZ
    time.tzset()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            log = os.path.join(root, "shop", "log", "development.log")
            os.makedirs(os.path.dirname(log))
            with open(log, "wb") as f:
                f.truncate(LOG_BYTES)          # sparse: no real disk is used
            before = render(_readings(root, free=FREE_BEFORE, later=0, now=BEFORE_AT))
            with open(log, "wb"):
                pass                           # the printed fix: `: > development.log`
            after = render(_readings(root, free=FREE_AFTER, later=AFTER_AT - BEFORE_AT,
                                     now=AFTER_AT))
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()
    return before.replace(root, SHOWN_ROOT), after.replace(root, SHOWN_ROOT)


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
