"""scripts/privacy_scan.sh: planted terms are caught, clean repos pass."""
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN = os.path.join(ROOT, "scripts", "privacy_scan.sh")
GIT_ENV = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@users.noreply.github.com",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@users.noreply.github.com"}


def git(cwd, *args):
    env = dict(os.environ, **GIT_ENV)
    subprocess.run(["git"] + list(args), cwd=cwd, env=env, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class PrivacyScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        os.mkdir(self.repo)
        git(self.repo, "init", "-q")
        self.terms = os.path.join(self.tmp.name, "terms")
        with open(self.terms, "w") as f:
            f.write("zebracorn\n")

    def commit(self, name, text):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)
        git(self.repo, "add", name)
        git(self.repo, "commit", "-q", "-m", "c")

    def scan(self, *args, terms="default"):
        env = dict(os.environ)
        env.pop("HOST_HEADROOM_PRIVATE_TERMS", None)
        env["HOST_HEADROOM_PRIVATE_TERMS"] = self.terms if terms == "default" else terms
        return subprocess.run(["bash", SCAN] + list(args), cwd=self.repo, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)

    def test_privacy_scan_catches_planted_string(self):
        self.commit("a.txt", "hello ZebraCorn here\n")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("a.txt", r.stdout)
        self.assertNotIn("zebracorn", (r.stdout + r.stderr).lower())

    def test_catches_term_only_in_history(self):
        self.commit("a.txt", "zebracorn\n")
        self.commit("a.txt", "clean now\n")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_clean_repo_passes(self):
        self.commit("a.txt", "see /Users/alex/code and /home/alex, noreply@anthropic.com\n")
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_terms_file_exits_2(self):
        self.commit("a.txt", "fine\n")
        r = self.scan(terms=os.path.join(self.tmp.name, "nope"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("no private-terms file", r.stderr + r.stdout)

    def test_generic_leaks(self):
        self.commit("a.txt", "path /" + "Users/bob/x\n")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 1)
        self.commit("a.txt", "mail bob@" + "example.com\n")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 1)

    def test_generic_only_needs_no_terms_file(self):
        self.commit("a.txt", "fine zebracorn\n")
        r = self.scan("--generic-only", terms=os.path.join(self.tmp.name, "nope"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
