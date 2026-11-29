import json
import os
import shutil
import tempfile
import unittest

import host_headroom
from host_headroom import (DEFAULT_AGENT_PATTERNS, DEFAULT_SERVER_PATTERNS,
                           DEFAULT_TEST_PATTERNS, Probe, cwd_of, fill_cwd,
                           find_agents, processes, read_procs_from_proc,
                           readings, test_runs)
from tests.fixture_probe import FixtureProbe

MB = 1024 ** 2
PS = """\
  100     1 1-02:03:04 600000  0.5 /usr/local/bin/claude --resume
  101   100    05:00 100  0.0 /bin/zsh
  102   101    04:00 2400000 40.0 ruby bin/ci
  103   102    04:00 400000 12.0 ruby worker.rb
  200     1       10:00 300000  1.0 codex
  201   200    09:00 50000  0.0 npm run dev
  300     1       01:00 1000  0.0 grep claude
  301     1       01:00 1000  0.0 pgrep -fl codex
  400   100       02:00 1000  0.0 claude -p nested
  401   400       01:00 77000  0.0 pytest tests
garbage line
  500     x       01:00 1000  0.0 oops
"""


class PsProbe(Probe):
    platform = "darwin"

    def __init__(self, ps=PS, lsof=None):
        self.ps, self.lsof = ps, lsof

    def run(self, cmd, timeout=5):
        if cmd[0] == "ps":
            return self.ps
        if cmd[0] == "lsof":
            return self.lsof
        return None


def agents(ps=PS):
    return find_agents(processes(PsProbe(ps)), DEFAULT_AGENT_PATTERNS,
                       DEFAULT_TEST_PATTERNS)


def by_pid(found):
    return {a.proc.pid: a for a in found}


class ParseTest(unittest.TestCase):
    def test_parses_fields_and_skips_malformed_lines(self):
        procs = {p.pid: p for p in processes(PsProbe())}
        self.assertNotIn(500, procs)
        self.assertEqual(len(procs), 10)
        p = procs[100]
        self.assertEqual((p.ppid, p.secs, p.rss, p.cpu),
                         (1, 86400 + 2 * 3600 + 3 * 60 + 4, 600000 * 1024, 0.5))
        self.assertEqual(p.cmd, "/usr/local/bin/claude --resume")
        self.assertEqual(procs[101].secs, 300)

    def test_ps_missing_gives_empty_list(self):
        self.assertEqual(processes(PsProbe(ps=None)), [])


class CwdTest(unittest.TestCase):
    def test_macos_lsof(self):
        probe = PsProbe(lsof="p100\nfcwd\nn/Users/alex/code/myapp\n")
        self.assertEqual(cwd_of(probe, 100), "/Users/alex/code/myapp")

    def test_linux_readlink(self):
        probe = FixtureProbe("procs-linux")
        self.assertEqual(cwd_of(probe, 100), "/home/alex/code/myapp")

    def test_vanished_process_is_skipped(self):
        procs = processes(PsProbe(lsof=None))
        self.assertIsNone(cwd_of(PsProbe(lsof=None), 100))
        self.assertIsNone(cwd_of(FixtureProbe("procs-linux"), 999))
        self.assertIsNone(fill_cwd(PsProbe(lsof=""), procs[0]))
        self.assertIsNone(procs[0].cwd)

    def test_fill_cwd_sets_it(self):
        procs = processes(PsProbe())
        fill_cwd(PsProbe(lsof="n/Users/alex/code/myapp\n"), procs[0])
        self.assertEqual(procs[0].cwd, "/Users/alex/code/myapp")


class AgentsTest(unittest.TestCase):
    def test_agent_memory_includes_descendants(self):
        a = by_pid(agents())[100]
        self.assertEqual(a.name, "claude")
        self.assertEqual(a.memory, (600000 + 100 + 2400000 + 400000) * 1024)
        self.assertEqual([c.pid for c in a.children], [101, 102, 103])

    def test_nested_agent_is_own_agent_and_not_double_counted(self):
        found = by_pid(agents())
        self.assertIn(400, found)
        self.assertNotIn(400, [c.pid for c in found[100].children])
        self.assertNotIn(401, [c.pid for c in found[100].children])
        self.assertEqual(found[400].memory, (1000 + 77000) * 1024)

    def test_test_run_attributed_to_agent(self):
        found = by_pid(agents())
        self.assertEqual([t.pid for t in found[100].tests], [102])
        self.assertEqual([t.pid for t in found[400].tests], [401])

    def test_servers_detected(self):
        found = by_pid(agents())
        self.assertEqual([s.pid for s in found[200].servers], [201])
        self.assertEqual(found[100].servers, [])

    def test_active_flag(self):
        found = by_pid(agents())
        self.assertTrue(found[100].active)   # descendant at 40% cpu
        self.assertFalse(found[200].active)  # idle codex with idle child
        self.assertFalse(found[400].active)

    def test_idle_agent_not_active(self):
        ps = "1 0 00:10 1000 1.9 claude\n2 1 00:10 1000 5.0 sleep 1\n"
        self.assertFalse(agents(ps)[0].active)
        ps = "1 0 00:10 1000 2.1 claude\n"
        self.assertTrue(agents(ps)[0].active)

    def test_agent_patterns_ignore_grep_lines(self):
        names = [a.proc.pid for a in agents()]
        self.assertNotIn(300, names)
        self.assertNotIn(301, names)

    def test_ignores_host_headroom_itself(self):
        ps = "1 0 00:10 1000 0.0 python3 host_headroom.py --agent claude\n"
        self.assertEqual(agents(ps), [])

    def test_noise_is_only_host_headroom_itself(self):
        from host_headroom import Proc, _is_noise
        def noise(cmd):
            return _is_noise(Proc(pid=999999, ppid=1, secs=0, rss=0, cpu=0.0, cmd=cmd))
        self.assertTrue(noise("python3 /x/host_headroom.py --json"))
        self.assertTrue(noise("python3 -u /x/host_headroom.py --json"))
        self.assertTrue(noise("/usr/local/bin/host-headroom --brief"))
        self.assertTrue(noise("/usr/local/bin/wt-headroom"))
        self.assertTrue(noise("/Library/Frameworks/Python.framework/Versions/3.12/Resources/"
                              "Python.app/Contents/MacOS/Python /x/host_headroom.py --json"))
        self.assertTrue(noise("python3 -X utf8 /x/host_headroom.py"))
        self.assertTrue(noise("python3 -m host_headroom"))
        self.assertTrue(noise("/usr/bin/env python3 /x/host-headroom"))
        self.assertTrue(noise("/usr/bin/env FOO=1 python3 -W ignore /x/host-headroom --brief"))
        self.assertTrue(noise("sh /x/wt-headroom"))
        self.assertFalse(noise("python3 /x/run.py host_headroom.py"))
        self.assertFalse(noise("node /tmp/host-headroom-demo/jest"))
        self.assertFalse(noise("node /tmp/host-headroom-demo/node_modules/.bin/jest"))
        self.assertFalse(noise("python3 /tmp/host-headroom-x/run_tests.py"))

    def test_names_come_from_pattern_keys(self):
        ps = "1 0 00:10 1000 0.0 /opt/bin/cursor-agent chat\n"
        self.assertEqual(agents(ps)[0].name, "cursor-agent")

    def test_server_patterns(self):
        import re
        for cmd in ["bin/rails s -p 3000", "bin/rails server", "puma 6.0",
                    "node next dev", "node_modules/.bin/vite", "npm run dev",
                    "astro dev", "python manage.py runserver", "uvicorn app:app",
                    "webpack serve"]:
            self.assertTrue(any(re.search(p, cmd) for p in DEFAULT_SERVER_PATTERNS), cmd)
        self.assertFalse(any(re.search(p, "bin/rails test") for p in DEFAULT_SERVER_PATTERNS))


class TestRunsTest(unittest.TestCase):
    def runs(self, ps):
        procs = processes(PsProbe(ps))
        return procs, test_runs(procs, DEFAULT_TEST_PATTERNS)

    def test_ci_chain_with_forked_workers_is_one_run(self):
        ps = ("1 0 10:00 1000 0.0 claude\n"
              "2 1 09:00 100 0.0 /bin/zsh\n"
              "3 2 08:00 1000 1.0 bash -c bin/ci\n"
              "4 3 08:00 2000 1.0 ruby bin/ci\n"
              "5 4 07:00 3000 9.0 ruby bin/rails test\n"
              "6 5 07:00 4000 9.0 ruby bin/rails test\n"
              "7 5 07:00 5000 9.0 ruby bin/rails test\n"
              "8 6 06:00 600 0.0 chrome --headless\n")
        procs, runs = self.runs(ps)
        self.assertEqual([r.root.pid for r in runs], [3])
        self.assertEqual(runs[0].memory, (1000 + 2000 + 3000 + 4000 + 5000 + 600) * 1024)
        self.assertEqual(runs[0].secs, 480)
        agent = agents(ps)[0]
        self.assertEqual(len(agent.tests), 5)
        self.assertEqual([r.root.pid for r in agent.test_runs], [3])
        self.assertEqual(agent.test_runs[0].memory, runs[0].memory)

    def test_npm_test_is_one_run(self):
        ps = ("1 0 10:00 1000 0.0 claude\n"
              "2 1 05:00 500 0.0 sh -c jest\n"
              "3 2 05:00 7000 20.0 node /Users/alex/code/myapp/node_modules/.bin/jest\n")
        _, runs = self.runs(ps)
        self.assertEqual([r.root.pid for r in runs], [2])
        self.assertEqual(runs[0].memory, 7500 * 1024)

    def test_separate_runs_and_orphans(self):
        ps = ("1 0 10:00 1000 0.0 pytest a\n"
              "2 0 10:00 2000 0.0 pytest b\n")
        _, runs = self.runs(ps)
        self.assertEqual(sorted(r.root.pid for r in runs), [1, 2])


if __name__ == "__main__":
    unittest.main()


FIX_PROC = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "fixtures", "proc")


class ProcFallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "proc")
        shutil.copytree(FIX_PROC, self.root)
        os.symlink("/home/alex/code/myapp", os.path.join(self.root, "42", "cwd"))

    def read(self):
        return {p.pid: p for p in read_procs_from_proc(self.root, 100, 4096)}

    def test_proc_fallback_reads_fixture(self):
        p = self.read()[42]
        self.assertEqual((p.ppid, p.secs, p.rss, p.cpu), (1, 500, 10485760, 0.0))
        self.assertEqual(p.cmd, "pytest -x")
        self.assertEqual(p.cwd, "/home/alex/code/myapp")

    def test_proc_fallback_handles_parens_in_comm(self):
        p = self.read()[43]
        self.assertEqual((p.ppid, p.secs), (7, 100))

    def test_proc_fallback_skips_vanished_pid(self):
        self.assertNotIn(44, self.read())

    def test_no_ps_on_linux_uses_proc(self):
        class NoPs(FixtureProbe):
            def which(self, name):
                return None
        probe = NoPs("linux-host")
        probe.proc_root = self.root
        with open(os.path.join(self.root, "42", "cmdline"), "w") as f:
            f.write("claude\0--resume\0")
        procs = processes(probe)
        self.assertIn(42, [p.pid for p in procs])
        r = readings(probe, host_headroom._build({"roots": [], "disabled": [
            "leftovers", "agent_files", "claude_scratch", "context_files", "dev_caches", "chrome_copies"]}), cache={}, now=1795000000.0)
        self.assertNotIn("couldn't list running processes", r["verdict"]["line"])
        self.assertIn("claude", json.dumps(r))
