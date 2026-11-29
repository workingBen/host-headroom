"""Opt-in cloud leftovers: Daytona sandboxes and open GitHub PRs (1.2.0)."""
import datetime
import json
import unittest

import host_headroom as hh
from host_headroom import Probe

NOW = 1795000000.0
HOUR = 3600
DAY = 86400
LIST = "daytona sandbox list -o json"
SEARCH = ("gh search prs --author @me --state open --json repository,number,title,"
          "updatedAt --limit 50")


def iso(ago_secs):
    t = datetime.datetime.fromtimestamp(NOW - ago_secs, datetime.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Fake(Probe):
    def __init__(self, commands, have=("daytona", "gh")):
        self.commands, self.have, self.calls = commands, have, []

    def which(self, name):
        return "/usr/bin/" + name if name in self.have else None

    def run(self, cmd, timeout=5):
        self.calls.append((" ".join(cmd), timeout))
        return self.commands.get(" ".join(cmd))


def sandbox(id_, name, state="started", age=HOUR, cpu=4, memory=6, disk=7):
    return {"id": id_, "name": name, "state": state, "cpu": cpu, "memory": memory,
            "disk": disk, "createdAt": iso(age + DAY), "updatedAt": iso(age)}


class Sandboxes(unittest.TestCase):
    def check(self, items, **kw):
        out = json.dumps({"items": items, "incomplete": False})
        p = Fake({LIST: out}, **kw)
        return hh.check_sandboxes(p, now=NOW), p

    def test_registered_and_cloud_ids_exist(self):
        self.assertIn("sandboxes", hh.CHECK_IDS)
        self.assertIn("open_prs", hh.CHECK_IDS)

    def test_none_running_is_ok(self):
        c, _ = self.check([sandbox("a1", "old", state="stopped")])
        self.assertEqual((c.status, c.value), ("ok", "none running"))

    def test_short_running_sandbox_is_ok_and_described(self):
        c, p = self.check([sandbox("a1", "dev", age=2 * HOUR)])
        self.assertEqual((c.status, c.value, c.cmd), ("ok", "1 running", ""))
        self.assertIn("dev", c.why)
        self.assertIn("2 h", c.why)
        self.assertIn("4 vCPU", c.why)
        self.assertEqual(p.calls, [(LIST, 15)])

    def test_started_over_12h_warns_with_exact_delete(self):
        c, _ = self.check([sandbox("a1", "dev", age=13 * HOUR),
                           sandbox("b2", "new", age=HOUR)])
        self.assertEqual(c.status, "warn")
        self.assertEqual(c.cmd, "daytona sandbox delete a1 --yes")
        self.assertIn("dev", c.fix)

    def test_bare_list_shape_also_works(self):
        p = Fake({LIST: json.dumps([sandbox("a1", "dev", age=20 * HOUR)])})
        self.assertEqual(hh.check_sandboxes(p, now=NOW).status, "warn")

    def test_missing_cli_is_unknown_with_reason(self):
        c = hh.check_sandboxes(Fake({}, have=()), now=NOW)
        self.assertEqual(c.status, "unknown")
        self.assertIn("daytona CLI isn't installed", c.why)

    def test_failed_call_is_unknown_with_reason(self):
        c = hh.check_sandboxes(Fake({}), now=NOW)
        self.assertEqual(c.status, "unknown")
        self.assertIn("daytona login", c.why)

    def test_garbage_output_is_unknown(self):
        c = hh.check_sandboxes(Fake({LIST: "not json"}), now=NOW)
        self.assertEqual(c.status, "unknown")


def pr(n, repo, ago, title="A change"):
    return {"number": n, "title": title, "updatedAt": iso(ago),
            "repository": {"name": repo.split("/")[1], "nameWithOwner": repo}}


class OpenPrs(unittest.TestCase):
    def check(self, prs, **kw):
        p = Fake({SEARCH: json.dumps(prs)}, **kw)
        return hh.check_open_prs(p, hh._build({}), now=NOW), p

    def test_recent_prs_are_ok(self):
        c, p = self.check([pr(1, "acme/widgets", DAY)])
        self.assertEqual((c.status, c.value, c.cmd), ("ok", "1 open", ""))
        self.assertEqual(p.calls, [(SEARCH, 15)])

    def test_stale_prs_warn_and_list_urls_without_a_command(self):
        c, _ = self.check([pr(7, "acme/widgets", 9 * DAY, "Old one"),
                           pr(8, "acme/widgets", DAY)])
        self.assertEqual(c.status, "warn")
        self.assertEqual(c.value, "1 stale of 2 open")
        self.assertIn("https://github.com/acme/widgets/pull/7", c.fix)
        self.assertNotIn("/pull/8", c.fix)
        self.assertIn("Old one", c.why)
        self.assertEqual(c.cmd, "")

    def test_threshold_is_configurable(self):
        p = Fake({SEARCH: json.dumps([pr(1, "acme/widgets", 2 * DAY)])})
        conf = hh._build({"thresholds": {"pr_stale_days": 1}})
        self.assertEqual(hh.check_open_prs(p, conf, now=NOW).status, "warn")

    def test_no_open_prs(self):
        c, _ = self.check([])
        self.assertEqual((c.status, c.value), ("ok", "none open"))

    def test_missing_gh_and_failed_call_are_unknown(self):
        c = hh.check_open_prs(Fake({}, have=()), hh._build({}), now=NOW)
        self.assertEqual(c.status, "unknown")
        self.assertIn("gh isn't installed", c.why)
        c = hh.check_open_prs(Fake({}), hh._build({}), now=NOW)
        self.assertEqual(c.status, "unknown")
        self.assertIn("gh auth login", c.why)


class Wiring(unittest.TestCase):
    def test_cloud_defaults_to_off_and_validates(self):
        self.assertEqual(hh._build({}).cloud, [])
        self.assertEqual(hh._build({"cloud": ["daytona", "github"]}).cloud,
                         ["daytona", "github"])
        with self.assertRaises(hh.ConfigError):
            hh._build({"cloud": ["aws"]})

    def test_cloud_checks_run_only_when_opted_in_and_never_in_brief(self):
        from tests.test_outputs import MacProbe, NOW as ONOW
        base = {"roots": [], "disabled": ["leftovers", "agent_files", "claude_scratch",
                                          "chrome_copies", "context_files", "dev_caches"]}
        ids = lambda conf: [c["id"] for c in hh.readings(
            MacProbe(), hh._build(conf), cache={}, now=ONOW)["checks"]]
        self.assertNotIn("sandboxes", ids(base))
        self.assertNotIn("open_prs", ids(base))
        on = ids(dict(base, cloud=["daytona", "github"]))
        self.assertIn("sandboxes", on)
        self.assertIn("open_prs", on)
        off = ids(dict(base, cloud=["github"], disabled=base["disabled"] + ["open_prs"]))
        self.assertNotIn("sandboxes", off)
        self.assertNotIn("open_prs", off)
        b = hh.brief_readings(MacProbe(), hh._build(dict(base, cloud=["daytona", "github"])),
                              cache={}, now=ONOW)
        self.assertNotIn("sandboxes", [c["id"] for c in b["checks"]])


if __name__ == "__main__":
    unittest.main()
