import os
import tempfile
import unittest

from host_headroom import (GB, MB, DEFAULT_AGENT_PATTERNS,
                           DEFAULT_SERVER_PATTERNS, DEFAULT_TEST_PATTERNS,
                           Config, ConfigError, Env, Watch, disk_floor_for,
                           load_config, parse_size, parse_toml_subset)

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

SAMPLE = r'''
# a comment
roots = ["~/code", '~/src']   # trailing comment
port_range = [3000, 9999]
disabled = ["chrome_copies"]
idle_default = "0.8GB"
ratio = 1.5
flag = true
quoted = "say \"hi\" \\ done\n"
literal = 'C:\path\(a|b)'
multi = [
  "one",   # first
  "two",
  3,
]

[agents]
mytool = '(^|/)mytool( |$)'
other = "x"

[thresholds]
stuck_test_secs = 100

[[watch]]
label = "One"
paths = ["~/a/*/cache"]
warn = "600MB"

[[watch]]
label = "Two"
paths = ["~/b"]
warn = 5
'''


def write(text):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "config.toml")
    with open(p, "w") as f:
        f.write(text)
    return p


def default_config():
    """load_config(None) with no env var and an empty HOME: the default path."""
    saved = {k: os.environ.get(k) for k in ("HOME", "HOST_HEADROOM_CONFIG")}
    os.environ["HOME"] = tempfile.mkdtemp()
    os.environ.pop("HOST_HEADROOM_CONFIG", None)
    try:
        return load_config(None)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestConfig(unittest.TestCase):
    def test_named_missing_file_is_an_error(self):
        gone = os.path.join(tempfile.mkdtemp(), "typo.toml")
        with self.assertRaises(ConfigError) as cm:
            load_config(gone)
        self.assertIn("not found", str(cm.exception))
        old = os.environ.get("HOST_HEADROOM_CONFIG")
        os.environ["HOST_HEADROOM_CONFIG"] = gone
        try:
            with self.assertRaises(ConfigError) as cm:
                load_config(None)
            self.assertIn("not found", str(cm.exception))
        finally:
            if old is None:
                del os.environ["HOST_HEADROOM_CONFIG"]
            else:
                os.environ["HOST_HEADROOM_CONFIG"] = old

    def test_defaults_without_file(self):
        cfg = default_config()
        self.assertIsInstance(cfg, Config)
        self.assertEqual(cfg.port_range, (3000, 9999))
        self.assertEqual(cfg.idle_default, int(0.8 * GB))
        self.assertEqual(cfg.tests_default, 3 * GB)
        self.assertEqual(cfg.mem_floor_pct, 15)
        self.assertIsNone(cfg.disk_floor)
        self.assertEqual(cfg.thresholds, {
            "stuck_test_secs": 7200, "server_secs": 43200, "stray_browser_secs": 3600,
            "log_bytes": 100 * MB, "worktree_stale_days": 7,
            "memory_index_lines": 180, "instructions_bytes": 20 * 1024,
            "pr_stale_days": 7})
        self.assertEqual(cfg.test_patterns, DEFAULT_TEST_PATTERNS)
        self.assertEqual(cfg.server_patterns, DEFAULT_SERVER_PATTERNS)
        self.assertEqual(cfg.agent_patterns, DEFAULT_AGENT_PATTERNS)
        self.assertEqual(cfg.disabled, set())
        self.assertEqual(cfg.watches, [])
        for r in cfg.roots:
            self.assertTrue(os.path.isdir(r))

    def test_brief_always_is_a_boolean(self):
        from host_headroom import _build
        self.assertFalse(_build({}).brief_always)
        self.assertTrue(_build({"brief_always": True}).brief_always)
        self.assertTrue(_build(parse_toml_subset("brief_always = true\n")).brief_always)
        with self.assertRaises(ConfigError):
            _build({"brief_always": "yes"})

    def test_none_path_uses_env_var(self):
        p = write('mem_floor_pct = 22\n')
        old = os.environ.get("HOST_HEADROOM_CONFIG")
        os.environ["HOST_HEADROOM_CONFIG"] = p
        try:
            self.assertEqual(load_config(None).mem_floor_pct, 22)
        finally:
            if old is None:
                del os.environ["HOST_HEADROOM_CONFIG"]
            else:
                os.environ["HOST_HEADROOM_CONFIG"] = old

    def test_disk_floor_for(self):
        cfg = default_config()
        mk = lambda k: Env(k, "x", GB, GB, 1)
        self.assertEqual(disk_floor_for(cfg, mk("macos")), 15 * GB)
        self.assertEqual(disk_floor_for(cfg, mk("linux")), 15 * GB)
        self.assertEqual(disk_floor_for(cfg, mk("container")), 5 * GB)
        cfg.disk_floor = 2 * GB
        self.assertEqual(disk_floor_for(cfg, mk("macos")), 2 * GB)

    def test_disk_floor_scales_with_disk_size(self):
        cfg = default_config()
        mk = lambda k, disk: Env(k, "x", GB, GB, 1, disk)
        # 20% of the disk, at least 2 GB and at most 15 GB
        for disk_gb, floor_gb in ((10, 2), (50, 10), (113, 15), (5, 2), (500, 15)):
            for kind in ("macos", "linux"):
                self.assertEqual(disk_floor_for(cfg, mk(kind, disk_gb * GB)), floor_gb * GB,
                                 (kind, disk_gb))
        self.assertEqual(disk_floor_for(cfg, mk("container", 10 * GB)), 5 * GB)
        self.assertEqual(disk_floor_for(cfg, mk("macos", None)), 15 * GB)
        cfg.disk_floor = 9 * GB
        self.assertEqual(disk_floor_for(cfg, mk("macos", 10 * GB)), 9 * GB)

    def test_subset_parser_matches_tomllib_on_sample(self):
        got = parse_toml_subset(SAMPLE)
        self.assertEqual(got["multi"], ["one", "two", 3])
        self.assertEqual(got["quoted"], 'say "hi" \\ done\n')
        self.assertEqual(got["literal"], r'C:\path\(a|b)')
        self.assertEqual(got["watch"][1]["warn"], 5)
        self.assertEqual(got["ratio"], 1.5)
        self.assertIs(got["flag"], True)
        if tomllib is None:
            self.skipTest("tomllib not available; subset parser checked above")
        self.assertEqual(got, tomllib.loads(SAMPLE))

    def test_subset_parser_rejects_unsupported(self):
        for bad in ('a = {b = 1}', 'a = """x"""', 'a.b = 1', 'a = 2026-01-01',
                    'a = [1, [2]]', 'a = 0x10', '[a.]', 'a = "x', 'a = 1 2'):
            with self.assertRaises(ConfigError, msg=bad):
                parse_toml_subset(bad)

    def test_watch_entry(self):
        p = write('[[watch]]\nlabel = "Firefox cache"\n'
                  'paths = ["~/Library/Caches/Firefox/Profiles/*/cache2"]\n'
                  'warn = "600MB"\nred = "2GB"\nfix = "rm -rf <path>"\n')
        w = load_config(p).watches[0]
        self.assertIsInstance(w, Watch)
        self.assertEqual(w.label, "Firefox cache")
        self.assertEqual(w.paths, [os.path.expanduser(
            "~/Library/Caches/Firefox/Profiles/*/cache2")])
        self.assertEqual((w.warn_bytes, w.red_bytes), (600 * MB, 2 * GB))
        self.assertEqual(w.fix, "rm -rf <path>")
        self.assertEqual(w.cmd, "")

    def test_watch_requires_fields(self):
        with self.assertRaises(ConfigError):
            load_config(write('[[watch]]\nlabel = "x"\n'))

    def test_size_strings(self):
        self.assertEqual(parse_size("500MB"), 500 * MB)
        self.assertEqual(parse_size("1.5GB"), int(1.5 * GB))
        self.assertEqual(parse_size("2 gb"), 2 * GB)
        self.assertEqual(parse_size("1tb"), 1024 * GB)
        self.assertEqual(parse_size("3KB"), 3072)
        self.assertEqual(parse_size("7B"), 7)
        self.assertEqual(parse_size(1234), 1234)
        for bad in ("lots", "5XB", "", "-1GB", -5, True, 1.5, None):
            with self.assertRaises(ConfigError, msg=repr(bad)):
                parse_size(bad)

    def test_bad_config_reports_line(self):
        with self.assertRaises(ConfigError) as cm:
            parse_toml_subset('a = 1\nb = 2\nc = {oops}\n')
        self.assertIn("line 3", str(cm.exception))
        with self.assertRaises(ConfigError) as cm:
            load_config(write('a = 1\nb = = 2\n'))
        self.assertIn("line", str(cm.exception))

    def test_overrides(self):
        p = write('mem_floor_pct = 10\nunused = 1\n')
        with self.assertRaises(ConfigError) as cm:
            load_config(p)
        self.assertIn("unused", str(cm.exception))
        p = write('port_range = [4000, 4100]\ndisk_floor = "9GB"\n'
                  'test_patterns = ["mytest"]\nroots = ["/no/such/dir"]\n'
                  '[agents]\nmytool = "mytool"\n'
                  '[thresholds]\nserver_secs = 60\n')
        cfg = load_config(p)
        self.assertEqual(cfg.port_range, (4000, 4100))
        self.assertEqual(cfg.disk_floor, 9 * GB)
        self.assertEqual(cfg.test_patterns, ["mytest"])
        self.assertEqual(cfg.roots, ["/no/such/dir"])
        self.assertEqual(cfg.thresholds["server_secs"], 60)
        self.assertEqual(cfg.thresholds["stuck_test_secs"], 7200)
        self.assertIn("mytool", cfg.agent_patterns)
        self.assertIn("claude", cfg.agent_patterns)

    def test_unknown_threshold_and_bad_values(self):
        for text, word in (('[thresholds]\nbogus = 1\n', "bogus"),
                           ('port_range = [9, 1]\n', "port_range"),
                           ('mem_floor_pct = "x"\n', "mem_floor_pct"),
                           ('test_patterns = ["("]\n', "test_patterns"),
                           ('disabled = "x"\n', "disabled")):
            with self.assertRaises(ConfigError, msg=text) as cm:
                load_config(write(text))
            self.assertIn(word, str(cm.exception))


if __name__ == "__main__":
    unittest.main()
