import os
import tempfile
import unittest

from host_headroom import (GB, Agent, Check, Env, Memory, Probe, Proc,
                           check_memory, check_orphans, check_servers,
                           check_stray_browsers, check_stuck_tests,
                           check_suites_at_once,
                           find_agents, read_listeners_from_proc)


def cfg():
    import host_headroom
    return host_headroom._build({"roots": []})


def proc(pid, ppid, cmd, secs=60, rss=GB, cwd=None):
    return Proc(pid, ppid, secs, rss, 1.0, cmd, cwd)


def env(total_gb):
    return Env("linux", "Linux", total_gb * GB, total_gb * GB, 4)


class FakeProbe(Probe):
    proc_root = "/nonexistent/proc"   # never the real /proc of the test machine

    def __init__(self, platform, commands=None, cwds=None):
        self.platform = platform
        self.commands = commands or {}
        self.cwds = cwds or {}

    def run(self, cmd, timeout=5):
        if cmd[:2] == ["lsof", "-a"]:
            pid = int(cmd[-1])
            c = self.cwds.get(pid)
            return "p%d\nfcwd\nn%s\n" % (pid, c) if c else None
        return self.commands.get(" ".join(cmd))

    def readlink(self, path):
        return self.cwds.get(int(path.split("/")[2]))


class MemoryCheck(unittest.TestCase):
    def mem(self, avail, swap_used=0, swap_total=2 * GB):
        return Memory(8 * GB, avail, swap_total, swap_used, None, 0)

    def test_ok_with_value(self):
        c = check_memory(self.mem(int(4.5 * GB)), env(8))
        self.assertEqual((c.id, c.group, c.status), ("memory", "now", "ok"))
        c = check_memory(self.mem(int(2.1 * GB), GB), env(8))
        self.assertEqual(c.value, "2.1 GB free of 8 GB · swap 1.0/2.0 GB")

    def test_warn_and_red(self):
        self.assertEqual(check_memory(self.mem(2 * GB), env(8)).status, "warn")
        self.assertEqual(check_memory(self.mem(GB), env(8)).status, "red")
        self.assertEqual(check_memory(self.mem(5 * GB, int(1.9 * GB)), env(8)).status, "red")
        self.assertEqual(check_memory(self.mem(5 * GB, int(1.2 * GB)), env(8)).status, "warn")

    def test_high_pressure_is_red(self):
        m = Memory(8 * GB, int(4.5 * GB), 2 * GB, 0, 2, 0)
        c = check_memory(m, env(8))
        self.assertEqual((c.status, c.why), ("red", "memory pressure is high"))
        m = Memory(8 * GB, int(4.5 * GB), 2 * GB, 0, 1, 0)
        self.assertEqual(check_memory(m, env(8)).status, "ok")

    def test_unreadable_is_unknown(self):
        c = check_memory(self.mem(None), env(8))
        self.assertEqual(c.status, "unknown")
        self.assertEqual(c.why, "couldn't check: memory")


class StuckTests(unittest.TestCase):
    def test_stuck_run_red_with_kill_cmd(self):
        procs = [proc(10, 1, "bin/rails test", secs=8000, rss=GB),
                 proc(11, 10, "ruby worker", secs=8000, rss=GB // 2)]
        c = check_stuck_tests(procs, cfg(), FakeProbe("linux", cwds={10: "/work/app"}))
        self.assertEqual((c.id, c.status), ("stuck_tests", "red"))
        self.assertEqual(c.cmd, "kill 10")
        self.assertEqual(c.frees, GB + GB // 2)
        self.assertEqual(c.frees_kind, "memory")
        self.assertEqual(c.frees_pids, {10: GB + GB // 2})
        self.assertIn("/work/app", c.fix)

    def test_several_join(self):
        procs = [proc(10, 1, "pytest", secs=9000), proc(20, 1, "cargo test", secs=9000)]
        c = check_stuck_tests(procs, cfg(), FakeProbe("linux"))
        self.assertEqual(c.cmd, "kill 10; kill 20")
        self.assertEqual(c.frees, 2 * GB)

    def test_young_run_ok(self):
        c = check_stuck_tests([proc(10, 1, "pytest", secs=600)], cfg(), FakeProbe("linux"))
        self.assertEqual(c.status, "ok")


class Suites(unittest.TestCase):
    procs = [proc(10, 1, "pytest", rss=2 * GB), proc(20, 1, "bin/rails test", rss=GB)]

    def test_two_suites_on_8gb_red(self):
        c = check_suites_at_once(self.procs, env(8), cfg())
        self.assertEqual(c.status, "red")
        self.assertEqual(c.frees, GB)
        self.assertEqual(c.frees_kind, "memory")
        self.assertEqual(c.frees_pids, {20: GB})

    def test_two_suites_on_64gb_ok(self):
        self.assertEqual(check_suites_at_once(self.procs, env(64), cfg()).status, "ok")

    def test_one_run_many_processes_is_one(self):
        procs = [proc(10, 1, "bin/ci"), proc(11, 10, "bin/rails test"),
                 proc(12, 11, "bin/rails test worker")]
        self.assertEqual(check_suites_at_once(procs, env(8), cfg()).status, "ok")


LSOF = "p100\nfcwd\nn*:3000\np200\nn127.0.0.1:4000\nn[::1]:4000\n"
SS = ('LISTEN 0 511 127.0.0.1:3000 0.0.0.0:* users:(("ruby",pid=100,fd=10))\n'
      'LISTEN 0 4096 [::]:22 [::]:* \n')


class Servers(unittest.TestCase):
    def test_server_older_than_12h_names_folder_and_port(self):
        procs = [proc(100, 1, "rails server", secs=50000, rss=GB // 2),
                 proc(200, 1, "puma", secs=100)]
        probe = FakeProbe("darwin", {"lsof -nP -iTCP -sTCP:LISTEN -Fpn": LSOF},
                          {100: "/work/app"})
        c = check_servers(probe, procs, cfg())
        self.assertEqual((c.id, c.status), ("servers", "warn"))
        self.assertIn("/work/app", c.fix + c.why)
        self.assertIn("3000", c.fix + c.why)
        self.assertEqual(c.cmd, "kill 100")
        self.assertEqual(c.frees, GB // 2)
        self.assertEqual(c.frees_kind, "memory")
        self.assertEqual(c.frees_pids, {100: GB // 2})

    def test_linux_ss(self):
        procs = [proc(100, 1, "rails server", secs=50000)]
        probe = FakeProbe("linux", {"ss -ltnpH": SS}, {100: "/work/app"})
        c = check_servers(probe, procs, cfg())
        self.assertEqual(c.status, "warn")
        self.assertIn("3000", c.fix)

    def test_young_server_ok(self):
        procs = [proc(100, 1, "rails server", secs=100)]
        probe = FakeProbe("linux", {"ss -ltnpH": SS})
        self.assertEqual(check_servers(probe, procs, cfg()).status, "ok")

    def test_databases_and_system_listeners_are_not_dev_servers(self):
        out = ("p300\nn127.0.0.1:5432\np301\nn*:7000\n")
        procs = [proc(300, 1, "/usr/local/bin/postgres -D data", secs=900000),
                 proc(301, 1, "/System/ControlCenter", secs=900000)]
        probe = FakeProbe("darwin", {"lsof -nP -iTCP -sTCP:LISTEN -Fpn": out})
        c = check_servers(probe, procs, cfg())
        self.assertEqual((c.status, c.cmd, c.frees), ("ok", "", 0))
        self.assertEqual(c.value, "0 listening")

    def test_child_listener_uses_wrapper_root_age_and_pid(self):
        out = "p501\nn*:5173\n"
        procs = [proc(500, 1, "npm run dev", secs=50000),
                 proc(501, 500, "node /x/server.js", secs=40000)]
        probe = FakeProbe("darwin", {"lsof -nP -iTCP -sTCP:LISTEN -Fpn": out})
        c = check_servers(probe, procs, cfg())
        self.assertEqual((c.status, c.cmd), ("warn", "kill 500"))

    def test_unlisted_pid_not_counted(self):
        probe = FakeProbe("linux", {"ss -ltnpH": SS})
        self.assertEqual(check_servers(probe, [], cfg()).value, "0 listening")

    def test_missing_tool_is_unknown_not_ok(self):
        c = check_servers(FakeProbe("darwin"), [], cfg())
        self.assertEqual(c.status, "unknown")
        self.assertIn("couldn't check: lsof", c.why)
        c = check_servers(FakeProbe("linux"), [], cfg())
        self.assertIn("couldn't check: ss", c.why)


# /proc/net/tcp columns: sl local rem st ... uid timeout inode. 0A is LISTEN.
TCP = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt"
       "   uid  timeout inode\n"
       "   0: 0100007F:0BB8 00000000:0000 0A 00000000:00000000 00:00000000 00000000"
       "     0        0 555 1 0000000000000000 100 0 0 10 0\n"
       "   1: 0100007F:0BB8 0100007F:D431 01 00000000:00000000 00:00000000 00000000"
       "     0        0 556 1 0000000000000000 20 4 30 10 -1\n")
TCP6 = ("  sl  local_address                         remote_address"
        "                        st tx_queue rx_queue tr tm->when retrnsmt"
        "   uid  timeout inode\n"
        "   0: 00000000000000000000000000000000:1435 00000000000000000000000000000000:0000"
        " 0A 00000000:00000000 00:00000000 00000000     0        0 777 1 0 100 0 0 10 0\n")


class ProcListeners(unittest.TestCase):
    """Linux without `ss`: listeners come from /proc/net/tcp{,6} and fd links."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "proc")
        os.makedirs(os.path.join(self.root, "net"))
        with open(os.path.join(self.root, "net", "tcp"), "w") as f:
            f.write(TCP)
        with open(os.path.join(self.root, "net", "tcp6"), "w") as f:
            f.write(TCP6)
        self.fds(100, {"3": "socket:[555]", "4": "socket:[556]", "5": "/dev/null"})
        self.fds(101, {"7": "socket:[777]"})
        os.makedirs(os.path.join(self.root, "102"))    # fd folder unreadable: skipped

    def fds(self, pid, links):
        d = os.path.join(self.root, str(pid), "fd")
        os.makedirs(d)
        for fd, target in links.items():
            os.symlink(target, os.path.join(d, fd))

    def probe(self):
        p = FakeProbe("linux")
        p.proc_root = self.root
        return p

    def test_reads_listen_sockets_and_owners(self):
        self.assertEqual(read_listeners_from_proc(self.root), {100: {3000}, 101: {5173}})

    def test_unreadable_proc_is_none(self):
        self.assertIsNone(read_listeners_from_proc(os.path.join(self.root, "missing")))

    def test_no_ss_falls_back_to_proc(self):
        procs = [proc(100, 1, "rails server", secs=50000),
                 proc(101, 1, "vite", secs=100)]
        c = check_servers(self.probe(), procs, cfg())
        self.assertEqual((c.status, c.value, c.cmd), ("warn", "2 listening", "kill 100"))
        self.assertIn("3000", c.fix)

    def test_ss_still_preferred(self):
        p = self.probe()
        p.commands = {"ss -ltnpH": SS}
        c = check_servers(p, [proc(100, 1, "rails server", secs=50000)], cfg())
        self.assertEqual(c.value, "1 listening")


class Orphans(unittest.TestCase):
    def agents(self, procs):
        c = cfg()
        return find_agents(procs, c.agent_patterns, c.test_patterns)

    def test_orphan_test_run_whose_agent_exited(self):
        procs = [proc(10, 1, "pytest", rss=GB), proc(11, 10, "python w", rss=GB)]
        c = check_orphans(procs, self.agents(procs), cfg())
        self.assertEqual((c.id, c.status), ("orphans", "warn"))
        self.assertEqual(c.cmd, "kill 10")
        self.assertEqual(c.frees, 2 * GB)
        self.assertEqual(c.frees_pids, {10: 2 * GB})

    def test_orphan_server(self):
        procs = [proc(10, 1, "next dev")]
        self.assertEqual(check_orphans(procs, [], cfg()).cmd, "kill 10")

    def test_live_agent_is_never_orphan(self):
        procs = [proc(5, 1, "claude"), proc(10, 5, "pytest"),
                 proc(12, 5, "sh"), proc(13, 12, "next dev")]
        c = check_orphans(procs, self.agents(procs), cfg())
        self.assertEqual(c.status, "ok")

    def test_not_orphan_when_parent_alive_non_agent(self):
        procs = [proc(4, 3, "zsh"), proc(3, 2, "term"), proc(2, 100, "x"),
                 proc(10, 4, "pytest")]
        self.assertEqual(check_orphans(procs, [], cfg()).status, "ok")

    def test_hand_started_work_in_a_terminal_is_not_orphaned(self):
        # Terminal apps, tmux servers, sshd and editors all have ppid 1; work
        # under their interactive shell is the user's, not a dead agent's.
        procs = [proc(2, 1, "/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal"),
                 proc(3, 2, "login -pf alex"), proc(4, 3, "-zsh"),
                 proc(10, 4, "pytest"), proc(11, 10, "python w"),
                 proc(20, 4, "ruby bin/rails server")]
        c = check_orphans(procs, [], cfg())
        self.assertEqual(c.status, "ok")

    def test_tmux_and_ssh_shells_are_not_orphans(self):
        procs = [proc(2, 1, "tmux new -s dev"), proc(3, 2, "bash"),
                 proc(10, 3, "next dev"),
                 proc(5, 1, "sshd: alex@pts/0"), proc(6, 5, "bash -l"),
                 proc(30, 6, "cargo test")]
        self.assertEqual(check_orphans(procs, [], cfg()).status, "ok")

    def test_orphan_through_wrappers_only(self):
        # sh -c / npm wrappers left at ppid 1 still count as orphaned.
        procs = [proc(2, 1, "npm exec start-ui"),
                 proc(3, 2, "node /x/node_modules/.bin/vite"),
                 proc(7, 1, "/bin/sh -c ./run_checks.sh"), proc(8, 7, "pytest -x")]
        c = check_orphans(procs, [], cfg())
        self.assertEqual(c.status, "warn")
        self.assertEqual(sorted(c.frees_pids), [3, 8])

    def test_unknown_parent_is_not_orphaned(self):
        procs = [proc(10, 999, "pytest")]
        self.assertEqual(check_orphans(procs, [], cfg()).status, "ok")


REMOTION = ("/w/video/node_modules/.remotion/chrome-headless-shell/mac-x64/"
            "chrome-headless-shell-mac-x64/chrome-headless-shell about:blank "
            "--headless=old --user-data-dir=/var/folders/T/puppeteer_dev_chrome_profile-kPt8bC")
PLAYWRIGHT = ("/Users/a/Library/Caches/ms-playwright/chromium-1100/chrome-mac/Chromium.app/"
              "Contents/MacOS/Chromium --headless --remote-debugging-pipe")
DAY = 86400


class StrayBrowsers(unittest.TestCase):
    def test_orphaned_remotion_browser_with_children(self):
        procs = [proc(10, 1, REMOTION, secs=4 * DAY, rss=GB),
                 proc(11, 10, REMOTION.split(" about")[0] + " --type=gpu-process", rss=GB),
                 proc(12, 10, REMOTION.split(" about")[0] + " --type=utility", rss=GB)]
        c = check_stray_browsers(procs, cfg())
        self.assertEqual((c.id, c.status, c.value), ("stray_browsers", "warn", "1 left behind"))
        self.assertEqual(c.cmd, "kill 10")
        self.assertEqual(c.frees, 3 * GB)
        self.assertEqual(c.frees_pids, {10: 3 * GB})
        self.assertIn("1 stray Remotion browser (oldest 4 days), holding 3.0 GB", c.fix)

    def test_several_browsers_one_kill_line_grouped_by_tool(self):
        procs = [proc(30, 1, PLAYWRIGHT, secs=2 * 3600), proc(10, 1, REMOTION, secs=DAY),
                 proc(20, 1, REMOTION, secs=2 * DAY)]
        c = check_stray_browsers(procs, cfg())
        self.assertEqual(c.value, "3 left behind")
        self.assertEqual(c.cmd, "kill 10 20 30")
        self.assertIn("Stop 1 stray Playwright browser (oldest 2 h)", c.fix)
        self.assertIn("Stop 2 stray Remotion browsers (oldest 2 days)", c.fix)

    def test_live_parent_is_an_active_render(self):
        procs = [proc(5, 2, "node render.mjs"), proc(10, 5, REMOTION, secs=4 * DAY)]
        self.assertEqual(check_stray_browsers(procs, cfg()).status, "ok")

    def test_young_orphan_is_left_alone_and_threshold_is_configurable(self):
        procs = [proc(10, 1, REMOTION, secs=1800)]
        self.assertEqual(check_stray_browsers(procs, cfg()).status, "ok")
        import host_headroom
        short = host_headroom._build({"roots": [], "thresholds": {"stray_browser_secs": 600}})
        self.assertEqual(check_stray_browsers(procs, short).status, "warn")

    def test_normal_chrome_is_never_flagged(self):
        procs = [proc(10, 1, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                      secs=9 * DAY),
                 proc(11, 10, "/Applications/Google Chrome.app/Contents/Frameworks/x/"
                      "Google Chrome Helper (Renderer) --type=renderer", secs=9 * DAY)]
        self.assertEqual(check_stray_browsers(procs, cfg()).status, "ok")

    def test_orphaned_child_alone_is_not_a_top_browser(self):
        procs = [proc(11, 1, REMOTION.split(" about")[0] + " --type=gpu-process",
                      secs=4 * DAY)]
        self.assertEqual(check_stray_browsers(procs, cfg()).status, "ok")

    def test_headless_chrome_binary_needs_the_flag(self):
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        procs = [proc(10, 1, chrome + " --headless=new --remote-debugging-port=9222",
                      secs=DAY)]
        c = check_stray_browsers(procs, cfg())
        self.assertEqual((c.status, c.cmd), ("warn", "kill 10"))
        self.assertIn("stray headless browser", c.fix)


if __name__ == "__main__":
    unittest.main()
