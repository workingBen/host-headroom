import contextlib
import io
import json
import os
import re
import tempfile
import time
import unittest

import host_headroom
from host_headroom import (GB, Probe, brief_readings, busy_worktree, main,
                           read_cache, readings, render_brief, render_html,
                           render_text, write_cache)

PS = "ps -axo pid=,ppid=,etime=,rss=,%cpu=,command="
LSOF_CWDS = "lsof -a -d cwd -Fpn"


def vm_stat(free_pages, inactive_pages):
    return ("Mach Virtual Memory Statistics: (page size of 4096 bytes)\n"
            "Pages free:  %d.\nPages active:  400000.\n"
            "Pages inactive:  %d.\nPages speculative:  0.\n"
            "Pages purgeable:  0.\n" % (free_pages, inactive_pages))


def ps_line(pid, ppid, etime, rss_kb, cpu, cmd):
    return "%d %d %s %d %.1f %s" % (pid, ppid, etime, rss_kb, cpu, cmd)


BUSY_PS = "\n".join([
    ps_line(100, 1, "03:00:00", 1024 * 1024, 3.0, "claude"),
    ps_line(200, 100, "21:00", int(2.3 * 1024 * 1024), 50.0, "bin/ci"),
    ps_line(300, 1, "05:00:00", 600 * 1024, 0.0, "claude --resume"),
    ps_line(400, 1, "03:00:00", 900 * 1024, 40.0, "bin/rails test test/models"),
]) + "\n"
IDLE_PS = ps_line(300, 1, "05:00:00", 600 * 1024, 0.0, "claude") + "\n"


class MacProbe(Probe):
    """A canned 8 GB Mac. Counts every command it is asked to run."""
    platform = "darwin"

    def __init__(self, ps=BUSY_PS, avail_pages=(500000, 300000), cwds=None,
                 memory=True):
        self.calls = []
        self.commands = {
            "sysctl -n hw.memsize": "8589934592\n",
            "sysctl -n hw.ncpu": "8\n",
            "sysctl vm.swapusage": "vm.swapusage: total = 2048.00M  used = 100.00M  free = 1948.00M\n",
            "sysctl -n kern.memorystatus_vm_pressure_level": "1\n",
            PS: ps,
            "lsof -nP -iTCP -sTCP:LISTEN -Fpn": "",
        }
        if memory:
            self.commands["vm_stat"] = vm_stat(*avail_pages)
        cwds = {100: "/Users/alex/code/wt-feature-x", 300: "/Users/alex/code/myapp",
                400: "/Users/alex/code/myapp"} if cwds is None else cwds
        self.commands[LSOF_CWDS] = "".join(
            "p%d\nfcwd\nn%s\n" % (pid, c) for pid, c in sorted(cwds.items()))

    def run(self, cmd, timeout=5):
        self.calls.append(" ".join(cmd))
        return self.commands.get(" ".join(cmd))

    def which(self, name):
        return None


def cfg(**extra):
    data = {"roots": [], "disabled": ["leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches", "chrome_copies"],
            "disk_floor": "1B"}
    data.update(extra)
    return host_headroom._build(data)


NOW = 1795000000.0


class TextOutput(unittest.TestCase):
    def test_text_matches_spec_sketch(self):
        r = readings(MacProbe(), cfg(), cache={}, now=NOW)
        t = render_text(r)
        lines = t.splitlines()
        self.assertTrue(lines[0].startswith("host-headroom %s · " % host_headroom.VERSION))
        self.assertRegex(lines[0], r"^host-headroom \d+\.\d+\.\d+ · Mac, 8 GB · "
                         r"[A-Z][a-z]{2} \d{1,2}, \d{1,2}:\d{2} [AP]M$")
        self.assertEqual(lines[1], "")
        self.assertRegex(lines[2], r"^(ROOM FOR \d|ROOM IF YOU FREE [\d.]+ GB|NO ROOM)")
        self.assertTrue(lines[3].startswith("  ") and lines[3].strip())
        self.assertLess(t.index(lines[2]), t.index("Running now"))
        self.assertLess(t.index("Running now"), t.index("Problems"))
        row = next(ln for ln in lines if "wt-feature-x" in ln)
        self.assertRegex(row, r"^  claude\s+[\d.]+ GB\s+wt-feature-x\s+3 h\s+active$")
        self.assertRegex(t, r"\n    └ bin/ci\s+2\.3 GB\s+21 min\n")
        self.assertRegex(t, r"\n  claude\s+0\.6 GB\s+myapp\s+5 h\s+idle\n")
        self.assertRegex(t, r"\n  ✗ Stuck test runs\s+1 stuck")
        self.assertRegex(t, r"\n  ! Orphaned processes\s+1 left behind")
        self.assertIn("kill 400", t)
        self.assertLess(t.index("✗ "), t.index("! "))   # red before warn

    def test_problem_lines_always_say_why_before_fix_and_cmd(self):
        r = {"checks": [{"status": "warn", "name": "Old worktrees",
                         "value": "1 stale · wt-old",
                         "why": "safe to remove: wt-old (merged, clean, idle 7+ days)",
                         "fix": "Remove worktrees whose branch is merged.",
                         "cmd": "git -C /r worktree remove /r/wt-old"}]}
        self.assertEqual(host_headroom._problem_lines(r), [
            "Problems",
            "  ! Old worktrees            1 stale · wt-old",
            "      safe to remove: wt-old (merged, clean, idle 7+ days)",
            "      Remove worktrees whose branch is merged.",
            "      $ git -C /r worktree remove /r/wt-old"])

    def test_room_line_names_both_numbers(self):
        r = readings(MacProbe(ps=IDLE_PS, avail_pages=(1500000, 300000)), cfg(),
                     cache={}, now=NOW)
        t = render_text(r)
        self.assertRegex(t, r"\nROOM FOR \d+\n  \d+ idle sessions?, or \d+ that runs its tests")
        self.assertIn("\nNothing to fix.", t)

    def test_couldnt_check_line(self):
        r = readings(MacProbe(ps=IDLE_PS, memory=False), cfg(), cache={}, now=NOW)
        t = render_text(r)
        self.assertIn("\nNO ROOM\n", t)
        self.assertRegex(t, r"\nCouldn't check: memory")

    def test_no_agents_running(self):
        ps = ps_line(50, 1, "05:00", 2048, 0.0, "/usr/sbin/syslogd") + "\n"
        r = readings(MacProbe(ps=ps), cfg(), cache={}, now=NOW)
        self.assertIn("no agents running", render_text(r))
        self.assertNotIn("processes (ps)", json.dumps(r))

    def test_ps_failure_is_couldnt_check_and_never_room(self):
        probe = MacProbe(avail_pages=(1500000, 300000))
        del probe.commands[PS]              # ps fails: run() returns None
        r = readings(probe, cfg(), cache={}, now=NOW)
        status = {c["id"]: c["status"] for c in r["checks"]}
        for cid in ("stuck_tests", "suites_at_once", "servers", "orphans", "worktrees"):
            self.assertEqual(status[cid], "unknown", cid)
        self.assertEqual(r["verdict"]["kind"], "no_room")
        self.assertTrue(r["verdict"]["line"].startswith(
            "No room: couldn't list running processes"))
        t = render_text(r)
        self.assertIn("\nNO ROOM\n", t)
        self.assertRegex(t, r"\nCouldn't check: .*Stuck test runs")


    def test_text_and_html_show_the_same_version(self):
        r = readings(MacProbe(), cfg(), cache={}, now=NOW)
        self.assertIn("host-headroom %s · " % host_headroom.VERSION, render_text(r))
        self.assertIn('<span class="meta">%s · ' % host_headroom.VERSION,
                      host_headroom.render_html(r))

    def test_room_if_says_how_many_fit_after_the_fix(self):
        r = readings(MacProbe(), cfg(), cache={}, now=NOW)
        v = r["verdict"]
        if v["kind"] != "room_if":
            self.skipTest("fixture verdict is %s" % v["kind"])
        n = v["fits_after"]
        self.assertGreaterEqual(n, 1)
        self.assertIn("\n  %d more %s after: " % (n, "agent fits" if n == 1 else "agents fit"),
                      render_text(r))


class JsonOutput(unittest.TestCase):
    def test_json_roundtrip(self):
        r = readings(MacProbe(), cfg(), cache={}, now=NOW)
        self.assertEqual(json.loads(json.dumps(r)), r)
        for key in ("env", "memory", "agents", "checks", "verdict", "version",
                    "checked_at"):
            self.assertIn(key, r)
        self.assertEqual(r["version"], "1.2.0")
        self.assertEqual(r["env"]["label"], "Mac, 8 GB")
        self.assertIsInstance(r["memory"]["total"], int)
        a = next(a for a in r["agents"] if a["proc"]["pid"] == 100)
        self.assertEqual(a["proc"]["cwd"], "/Users/alex/code/wt-feature-x")
        self.assertEqual([t["root"]["cmd"] for t in a["test_runs"]], ["bin/ci"])
        self.assertTrue(r["verdict"]["line"])
        self.assertIn(r["verdict"]["kind"], ("room", "room_if", "no_room"))

    def test_disabled_checks_are_skipped(self):
        c = cfg(disabled=["servers", "orphans", "watch:Cache", "leftovers",
                          "agent_files", "claude_scratch", "context_files", "dev_caches", "chrome_copies"],
                watch=[{"label": "Cache", "paths": ["/nonexistent-hh/*"],
                        "warn": "1GB", "red": "2GB"}])
        ids = [x["id"] for x in readings(MacProbe(), c, cache={}, now=NOW)["checks"]]
        for gone in ("servers", "orphans", "watch:Cache", "chrome_copies"):
            self.assertNotIn(gone, ids)
        self.assertIn("memory", ids)


class Cache(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "sub", "last.json")

    def test_write_keeps_largest_test_run(self):
        r = readings(MacProbe(), cfg(), cache={}, now=NOW)
        write_cache(self.path, r, now=NOW)
        first = read_cache(self.path)
        self.assertEqual(first["verdict"]["line"], r["verdict"]["line"])
        self.assertEqual(first["verdict"]["kind"], r["verdict"]["kind"])
        self.assertEqual(first["written_at"], NOW)
        big = first["largest_test_run"]
        self.assertGreater(big, 2 * GB)
        r2 = readings(MacProbe(ps=IDLE_PS), cfg(), cache={}, now=NOW + 60)
        write_cache(self.path, r2, now=NOW + 60)
        self.assertEqual(read_cache(self.path)["largest_test_run"], big)

    def test_unwritable_is_silent_and_unreadable_is_empty(self):
        blocker = os.path.join(self.dir, "file")
        open(blocker, "w").close()
        write_cache(os.path.join(blocker, "last.json"),
                    readings(MacProbe(ps=IDLE_PS), cfg(), cache={}, now=NOW))
        self.assertEqual(read_cache(os.path.join(blocker, "last.json")), {})
        self.assertEqual(read_cache(blocker), {})

    def test_cache_path_env(self):
        old = dict(os.environ)
        try:
            os.environ.pop("HOST_HEADROOM_CACHE", None)
            os.environ["XDG_CACHE_HOME"] = "/x/cache"
            self.assertEqual(host_headroom.cache_path(),
                             "/x/cache/host-headroom/last.json")
            os.environ["HOST_HEADROOM_CACHE"] = "/y/last.json"
            self.assertEqual(host_headroom.cache_path(), "/y/last.json")
        finally:
            os.environ.clear()
            os.environ.update(old)


class Brief(unittest.TestCase):
    GREEN = dict(ps=IDLE_PS, avail_pages=(1500000, 300000))
    LOW = dict(ps=IDLE_PS, avail_pages=(50000, 10000))

    def test_brief_silent_when_green(self):
        b = brief_readings(MacProbe(**self.GREEN), cfg(), cache={}, now=NOW)
        self.assertIsNone(render_brief(b))

    def test_brief_red_is_session_start_json(self):
        out = render_brief(brief_readings(MacProbe(**self.LOW), cfg(), cache={}, now=NOW))
        msg = json.loads(out)
        self.assertIn("Memory", msg["systemMessage"])
        self.assertEqual(len(msg["systemMessage"].splitlines()), 1)
        hso = msg["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "SessionStart")
        self.assertTrue(hso["additionalContext"].startswith("host-headroom warning: "))
        self.assertTrue(hso["additionalContext"].endswith(
            "Run `host-headroom` for fixes; mention it to the user once."))

    def test_brief_includes_fresh_cached_verdict(self):
        cache = {"verdict": {"line": "No room: swap is over 90% full", "kind": "no_room"},
                 "written_at": NOW - 600}
        out = render_brief(brief_readings(MacProbe(**self.LOW), cfg(), cache=cache, now=NOW))
        msg = json.loads(out)
        self.assertIn("No room: swap is over 90% full", msg["systemMessage"])
        self.assertIn("No room: swap is over 90% full",
                      msg["hookSpecificOutput"]["additionalContext"])

    def test_fresh_cached_no_room_alone_is_red(self):
        cache = {"verdict": {"line": "No room: disk is below the 15 GB floor",
                             "kind": "no_room"}, "written_at": NOW - 60}
        out = render_brief(brief_readings(MacProbe(**self.GREEN), cfg(), cache=cache, now=NOW))
        self.assertIn("disk is below", json.loads(out)["systemMessage"])

    def test_brief_appends_only_a_no_room_cached_verdict(self):
        cache = {"verdict": {"line": "Room for 2 idle sessions, or 1 that runs its tests",
                             "kind": "room"}, "written_at": NOW - 60}
        out = render_brief(brief_readings(MacProbe(**self.LOW), cfg(), cache=cache, now=NOW))
        self.assertNotIn("Room for 2", out)
        self.assertIsNone(render_brief(
            brief_readings(MacProbe(**self.GREEN), cfg(), cache=cache, now=NOW)))

    def test_brief_always_green_shows_memory_and_disk_to_the_user_only(self):
        c = cfg(); c.brief_always = True
        out = render_brief(brief_readings(MacProbe(**self.GREEN), c, cache={}, now=NOW))
        msg = json.loads(out)
        self.assertRegex(msg["systemMessage"],
                         r"^host-headroom: Memory .* GB free of .* GB.* · Disk .* GB free\.$")
        self.assertNotIn("hookSpecificOutput", msg)

    def test_brief_always_red_keeps_the_warning_and_skips_the_red_reading(self):
        c = cfg(); c.brief_always = True
        msg = json.loads(render_brief(
            brief_readings(MacProbe(**self.LOW), c, cache={}, now=NOW)))
        self.assertEqual(msg["systemMessage"].count("Memory"), 1)
        self.assertIn("Disk ", msg["systemMessage"])
        self.assertTrue(msg["hookSpecificOutput"]["additionalContext"].startswith(
            "host-headroom warning: Memory"))

    def test_brief_always_off_by_default(self):
        self.assertFalse(cfg().brief_always)
        self.assertIsNone(render_brief(
            brief_readings(MacProbe(**self.GREEN), cfg(), cache={}, now=NOW)))

    def test_brief_ps_failure_is_unknown_not_ok(self):
        probe = MacProbe(**self.LOW)
        del probe.commands[PS]
        b = brief_readings(probe, cfg(), cache={}, now=NOW)
        status = {c["id"]: c["status"] for c in b["checks"]}
        self.assertEqual(status["stuck_tests"], "unknown")
        self.assertEqual(status["suites_at_once"], "unknown")
        self.assertIn("Couldn't check: Stuck test runs", json.loads(render_brief(b))["systemMessage"])

    def test_brief_chrome_copy_is_red_without_sizing(self):
        root = tempfile.mkdtemp()
        clone = os.path.join(root, "a", "b", "X", "com.google.Chrome.code_sign_clone")
        os.makedirs(os.path.join(clone, "Google Chrome.app"))
        empty = os.path.join(root, "c", "d", "X", "com.google.Chrome.code_sign_clone")
        os.makedirs(empty)
        c = cfg(disabled=["leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches"])

        def no_walk(*a, **k):
            raise AssertionError("brief must not size anything")
        saved = (host_headroom.CHROME_CLONE_GLOB, host_headroom.size_of,
                 host_headroom._walk_files)
        host_headroom.CHROME_CLONE_GLOB = os.path.join(
            root, "*", "*", "X", "com.google.Chrome.code_sign_clone")
        host_headroom.size_of = host_headroom._walk_files = no_walk
        try:
            b = brief_readings(MacProbe(**self.GREEN), c, cache={}, now=NOW)
            chrome = next(x for x in b["checks"] if x["id"] == "chrome_copies")
            self.assertEqual((chrome["status"], chrome["value"]), ("red", "1 found"))
            self.assertIn(clone, chrome["cmd"])
            self.assertNotIn(empty, chrome["cmd"])
            self.assertIn("Chrome leftover copies", render_brief(b))
            os.rmdir(os.path.join(clone, "Google Chrome.app"))
            b = brief_readings(MacProbe(**self.GREEN), c, cache={}, now=NOW)
            self.assertIsNone(render_brief(b))
        finally:
            (host_headroom.CHROME_CLONE_GLOB, host_headroom.size_of,
             host_headroom._walk_files) = saved

    def test_brief_ignores_stale_cache(self):
        cache = {"verdict": {"line": "No room: old news", "kind": "no_room"},
                 "written_at": NOW - 31 * 60}
        self.assertIsNone(render_brief(
            brief_readings(MacProbe(**self.GREEN), cfg(), cache=cache, now=NOW)))
        out = render_brief(brief_readings(MacProbe(**self.LOW), cfg(), cache=cache, now=NOW))
        self.assertNotIn("old news", out)

    def test_brief_under_2s_with_fixture(self):
        probe = MacProbe(**self.LOW)
        start = time.time()
        out = render_brief(brief_readings(probe, cfg(), cache={}, now=NOW))
        self.assertLess(time.time() - start, 2.0)
        self.assertIsNotNone(out)
        self.assertEqual(sum(c.startswith("ps ") for c in probe.calls), 1)
        self.assertFalse([c for c in probe.calls if c.startswith("lsof")])
        self.assertFalse([c for c in probe.calls if c.startswith(("git", "psql"))])

    def test_brief_respects_disabled(self):
        c = cfg(disabled=["memory", "leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches", "chrome_copies"])
        self.assertIsNone(render_brief(brief_readings(MacProbe(**self.LOW), c,
                                                      cache={}, now=NOW)))


class LinuxProbe(Probe):
    platform = "linux"

    def __init__(self, ps, cwds):
        self.ps, self.cwds = ps, cwds

    def run(self, cmd, timeout=5):
        return self.ps if " ".join(cmd) == PS else None

    def readlink(self, path):
        return self.cwds.get(int(path.split("/")[2]))


class Busy(unittest.TestCase):
    WT = "/home/alex/code/wt-feature-x"

    def test_busy_ignores_vanished(self):
        ps = "\n".join([ps_line(700, 1, "10:00", 1000, 0.0, "claude"),
                        ps_line(701, 1, "10:00", 1000, 0.0, "vim notes.md")])
        found = busy_worktree(LinuxProbe(ps, {700: self.WT}), self.WT)
        self.assertEqual([p.pid for p in found], [700])

    def test_busy_skips_ancestors(self):
        me = os.getpid()
        ps = "\n".join([
            ps_line(me, 991, "00:01", 1000, 0.0, "python3 host_headroom.py worktree x"),
            ps_line(991, 992, "00:02", 1000, 0.0, "sh -c hook"),
            ps_line(992, 1, "00:03", 1000, 0.0, "wt remove"),
            ps_line(993, 1, "10:00", 1000, 0.0, "npm run dev"),
        ])
        cwds = {me: self.WT, 991: self.WT, 992: self.WT + "/app", 993: self.WT + "/web"}
        found = busy_worktree(LinuxProbe(ps, cwds), self.WT)
        self.assertEqual([p.pid for p in found], [993])

    def test_busy_unknown_when_no_folder_can_be_read(self):
        ps = ps_line(700, 1, "10:00", 1000, 0.0, "claude")
        self.assertIsNone(busy_worktree(LinuxProbe(ps, {}), self.WT))


class Html(unittest.TestCase):
    def test_html_has_both_themes(self):
        probe = MacProbe()
        # a test run under an agent: rendered as a child row and in the
        # suites-at-once fix text
        probe.commands[PS] += ps_line(210, 100, "01:00", 1000, 0.0,
                                      "jest <script>1</script>") + "\n"
        big = os.path.join(tempfile.mkdtemp(), "big")
        with open(big, "w") as f:
            f.write("x" * 100)
        c = cfg(watch=[{"label": "Cache", "paths": [big], "warn": "1B", "red": "1GB",
                        "fix": "<script>f</script>", "cmd": "echo '<script>c</script>'"}])
        page = render_html(readings(probe, c, cache={}, now=NOW))
        for raw in ("<script>1", "<script>f", "<script>c"):
            self.assertNotIn(raw, page)
        self.assertIn("└ jest &lt;script&gt;1&lt;/script&gt;", page)
        self.assertIn("&lt;script&gt;f&lt;/script&gt;", page)
        self.assertRegex(page, r'data-cmd="echo &#x27;&lt;script&gt;c&lt;/script&gt;&#x27;"')
        self.assertIn("`jest &lt;script&gt;1&lt;/script&gt;` (pid 210)", page)
        self.assertIn("prefers-color-scheme: dark", page)
        self.assertIn('[data-theme="dark"]', page)
        self.assertIn(':root:not([data-theme="light"])', page)
        self.assertRegex(page, r"body\s*\{[^}]*background")
        self.assertIn('name="viewport"', page)
        self.assertNotIn("<script>alert", page)
        self.assertNotRegex(page, r"(src|href)=\"https?:")
        self.assertLess(page.index("class=\"verdict"), page.index("<h2>Running now"))
        self.assertIn("kill 400", page)

    def page(self):
        probe = MacProbe()
        big = os.path.join(tempfile.mkdtemp(), "big")
        with open(big, "w") as f:
            f.write("x" * 100)
        c = cfg(watch=[{"label": "Cache", "paths": [big], "warn": "1B", "red": "1GB",
                        "fix": "Empty it.", "cmd": "rm -rf cache"}])
        return render_html(readings(probe, c, cache={}, now=NOW))

    def test_header_has_ceiling_mark_wordmark_and_meta(self):
        page = self.page()
        header = re.search(r'<header class="bar">(.*?)</header>', page, re.S)
        self.assertIsNotNone(header)
        self.assertRegex(header[1], r'<span class="brand"><svg class="mk"[^>]*aria-hidden="true"')
        self.assertIn('M6 7 H58', header[1])           # the Ceiling line
        self.assertIn("host-headroom</span>", header[1])
        self.assertRegex(header[1], r'<span class="meta">\d+\.\d+\.\d+ · ')
        self.assertNotIn("<h1>", page)

    def test_main_numbers_carry_their_state(self):
        page = self.page()
        values = re.findall(r'<div class="v ([a-z]+)">', page)
        self.assertEqual(len(values), 3)
        self.assertTrue(set(values) <= {"ok", "warn", "red", "unknown"})
        for st in ("ok", "warn", "red", "unknown"):
            self.assertRegex(page, r"\.v\.%s\{color:var\(--%s\)\}" % (st, st))

    def test_problem_rows_keep_left_bar_and_gain_an_icon(self):
        page = self.page()
        rows = re.findall(r'<div class="todo (red|warn)"><b><svg class="ic"', page)
        self.assertTrue(rows)
        self.assertEqual(len(rows), page.count('<div class="todo '))
        self.assertRegex(page, r"\.todo\{border-left:5px solid")
        self.assertNotRegex(page, r"[\U0001F300-\U0001FAFF☀-➿]")  # no emoji
        self.assertRegex(page, r'<button type="button" class="cp" data-cmd="[^"]*"><svg class="ic"')

    def test_labels_are_darker_and_heavier(self):
        page = self.page()
        self.assertRegex(page, r"\.k\{[^}]*font-weight:600[^}]*color:var\(--label\)")
        self.assertRegex(page, r"h2\{[^}]*font-weight:700[^}]*color:var\(--label\)")
        # a label token in light and both dark blocks, darker than --muted
        self.assertEqual(len(re.findall(r"--label:#[0-9a-f]{6}", page)), 3)
        self.assertIn("--label:#36423f", page)

    def test_no_colored_rules_between_the_cards(self):
        page = self.page()
        self.assertNotRegex(page, r"\.tile[^{]*\{[^}]*border-top")


class Cli(unittest.TestCase):
    def run_main(self, argv, probe=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv, probe=probe)
        return code, out.getvalue(), err.getvalue()

    def test_version(self):
        self.assertEqual(self.run_main(["--version"])[:2], (0, "host-headroom 1.2.0\n"))

    def test_bad_config_exits_2(self):
        code, _, err = self.run_main(["--config", "/nonexistent-hh/config.toml"])
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("host-headroom: "))

    def test_worktree_busy_and_clean(self):
        wt = Busy.WT
        ps = ps_line(993, 1, "10:00", 1000, 0.0, "npm run dev")
        code, out, _ = self.run_main(["worktree", wt], LinuxProbe(ps, {993: wt}))
        self.assertEqual(code, 1)
        self.assertIn("993", out)
        self.assertIn("npm run dev", out)
        self.assertIn("kill 993", out)
        self.assertIn("Worktrunk", out)
        code, out, _ = self.run_main(["worktree", wt],
                                     LinuxProbe(ps, {993: "/elsewhere"}))
        self.assertEqual((code, out), (0, ""))

    def test_worktree_unknown_refuses(self):
        ps = ps_line(993, 1, "10:00", 1000, 0.0, "npm run dev")
        code, out, _ = self.run_main(["worktree", Busy.WT], LinuxProbe(ps, {}))
        self.assertEqual(code, 1)
        self.assertIn("couldn't check which processes are in", out)

    def test_full_run_writes_cache_to_env_path(self):
        path = os.path.join(tempfile.mkdtemp(), "last.json")
        old = os.environ.get("HOST_HEADROOM_CACHE")
        cfg_path = os.path.join(tempfile.mkdtemp(), "config.toml")
        with open(cfg_path, "w") as f:
            f.write('roots = []\ndisk_floor = "1B"\n'
                    'disabled = ["leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches", "chrome_copies"]\n')
        os.environ["HOST_HEADROOM_CACHE"] = path
        try:
            code, out, _ = self.run_main(["--json", "--config", cfg_path], MacProbe())
        finally:
            if old is None:
                os.environ.pop("HOST_HEADROOM_CACHE")
            else:
                os.environ["HOST_HEADROOM_CACHE"] = old
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["verdict"]["line"],
                         read_cache(path)["verdict"]["line"])


if __name__ == "__main__":
    unittest.main()
