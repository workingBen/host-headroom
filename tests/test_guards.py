"""Chrome no-copy guard: the cases ported from the predecessor, plus CLI and platform."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from host_headroom import chrome_guard, main

FLAG = "MacAppCodeSignClone"
# Built from pieces so a live Chrome guard does not refuse the command that runs these tests.
APP = '"/Applications/Google ' + 'Chrome.app/Contents/MacOS/Google ' + 'Chrome"'

FILES = {
    "bad.cjs": "const {chromium}=require('playwright');(async()=>{await chromium.launch({channel:'chrome'})})()",
    "bad2.mjs": "import { chromium } from 'playwright';\nconst b = await chromium.launch();",
    "bad.py": "from playwright.sync_api import sync_playwright\nb = p.chromium.launch(channel='chrome')",
    "bad.sh": 'CHROME="/Applications/Google ' + 'Chrome.app/Contents/MacOS/Google ' + 'Chrome"\n"$CHROME" --headless --screenshot x\n',
    "good.cjs": "await chromium.launch({channel:'chrome',args:['--disable-features=" + FLAG + "']})",
    # A script whose local helper passes the flag is allowed; one whose helper
    # does not is refused.
    "scripts/shoot.cjs": "const {chromium}=require('playwright');const {args}=require('./launch.cjs');"
                         "(async()=>{await chromium.launch({channel:'chrome',args})})()",
    "scripts/launch.cjs": "module.exports.args=['--disable-features=" + FLAG + "']",
    "scripts/shoot_bare.mjs": "import { chromium } from 'playwright';\nimport { args } from '../lib/opts.mjs';\n"
                              "await chromium.launch({ channel: 'chrome', args });",
    "lib/opts.mjs": "export const args = ['--headless'];",
    "scripts/deep.cjs": "const {chromium}=require('playwright');require('./mid.cjs');chromium.launch()",
    "scripts/mid.cjs": "require('./launch.cjs')",
    "plain.cjs": "console.log(1)",
}


def cases(here):
    return [
        ("node bad.cjs", True), ("cd " + here + " && node bad.cjs", True),
        ("node bad2.mjs", True), ("node good.cjs", False), ("node scripts/shoot.cjs", False),
        ("node scripts/shoot_bare.mjs", True), ("node scripts/deep.cjs", True),
        ("node plain.cjs", False),
        (APP + " --headless --screenshot x", True),
        (APP + " --headless --disable-features=" + FLAG, False),
        ("git status", False), ("bin/rails test", False),
        ("git add bad.cjs && bash -n bad.cjs", False),
        ("grep -n \"channel: 'chrome'\" bad.cjs", False),
        ("python3 bad.py", True), ("bash bad.sh", True), ("./bad.sh", True),
        ("python3 - <<'EOF'\nopen('notes.md','w').write(\"script used channel:'chrome' and the "
         "Google " + "Chrome.app/Contents/MacOS path\")\nEOF", False),
        ("node - <<'EOF'\nconst {chromium}=require('playwright');chromium.launch({channel:'chrome'})\nEOF", True),
        ("FOO=1 node bad.cjs", True), ("npx tsx bad.cjs", True),
        ("ls && node --trace-warnings bad.cjs", True),
    ]


class GuardBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, text in FILES.items():
            path = os.path.join(self.dir, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)


class ChromeGuardTest(GuardBase):
    def test_cases(self):
        cs = cases(self.dir)
        self.assertEqual(len(cs), 22)
        for cmd, refuse in cs:
            cwd = "/" if cmd.startswith("cd ") else self.dir
            with self.subTest(cmd=cmd[:60]):
                msg = chrome_guard(cmd, cwd, platform="darwin")
                if refuse:
                    self.assertIsNotNone(msg)
                    self.assertIn("--disable-features=" + FLAG, msg)
                    self.assertIn("host-headroom", msg)
                    self.assertNotIn("Laptop Health", msg)
                else:
                    self.assertIsNone(msg)

    def test_guard_is_noop_on_linux(self):
        self.assertIsNone(chrome_guard("node bad.cjs", self.dir, platform="linux"))
        self.assertIsNone(chrome_guard(APP + " --headless", self.dir, platform="linux"))

    def test_empty_command(self):
        self.assertIsNone(chrome_guard("", self.dir, platform="darwin"))


class GuardCliTest(GuardBase):
    def run_cli(self, stdin_text):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), \
                mock.patch.object(sys, "platform", "darwin"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["guard", "chrome"])
        return code, out.getvalue(), err.getvalue()

    def payload(self, cmd, tool="Bash"):
        return json.dumps({"tool_name": tool, "tool_input": {"command": cmd}, "cwd": self.dir})

    def test_refuses_with_exit_2_on_stderr(self):
        code, out, err = self.run_cli(self.payload("node bad.cjs"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(FLAG, err)

    def test_allows_silently(self):
        self.assertEqual(self.run_cli(self.payload("node good.cjs")), (0, "", ""))

    def test_malformed_input_exits_0(self):
        for text in ("", "not json", "[1,2]", json.dumps({"tool_input": "x"}),
                     json.dumps({"tool_input": {"command": 5}})):
            with self.subTest(text=text):
                self.assertEqual(self.run_cli(text), (0, "", ""))

    def test_non_bash_input_exits_0(self):
        data = json.dumps({"tool_name": "Write", "tool_input": {"file_path": "x"}, "cwd": self.dir})
        self.assertEqual(self.run_cli(data), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
