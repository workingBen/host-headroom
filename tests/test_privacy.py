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

    def fresh(self, name):
        self.repo = os.path.join(self.tmp.name, name)
        os.mkdir(self.repo)
        git(self.repo, "init", "-q")

    def test_generic_path_leak(self):
        self.commit("a.txt", "path /" + "Users/bob/x\n")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 1)

    def commit_bytes(self, name, data):
        with open(os.path.join(self.repo, name), "wb") as f:
            f.write(data)
        git(self.repo, "add", name)
        git(self.repo, "commit", "-q", "-m", "c")

    def test_media_bytes_skip_only_the_email_rule(self):
        # Compressed image data can hold an email-shaped run by chance; that alone
        # must not fail the scan, in the tree or in history.
        noise = b"GIF89a\x00\x01\xff" + b"ab@" + b"cd.efg" + b"\x00\xfe\n"
        self.fresh("media-ok")
        self.commit_bytes("hero.gif", noise)
        self.commit_bytes("shot.PNG", noise)
        self.commit_bytes("clip.mp4", noise)
        self.commit_bytes("photo.jpg", noise)
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # the same bytes in a text file still fail
        self.commit_bytes("notes.txt", b"ab@" + b"cd.efg\n")
        self.assertEqual(self.scan().returncode, 1)
        # a real path or a private term inside media still fails
        for i, leak in enumerate((b"/" + b"Users/bob/x", b"ZebraCorn")):
            self.fresh("media-leak%d" % i)
            self.commit_bytes("hero.gif", noise + leak + b"\x00")
            r = self.scan()
            self.assertEqual(r.returncode, 1, (leak, r.stdout + r.stderr))
            self.assertIn("hero.gif", r.stdout)
            # gone from the tree, the leak is still in history and still caught there
            git(self.repo, "rm", "-q", "hero.gif")
            git(self.repo, "commit", "-q", "-m", "c")
            r = self.scan()
            self.assertEqual(r.returncode, 1, (leak, r.stdout + r.stderr))
            hits = r.stdout.splitlines()[:-1]
            self.assertTrue(hits, r.stdout)
            self.assertTrue(all(h.startswith("history ") and "hero.gif" in h for h in hits), hits)

    def test_generic_email_leak(self):
        self.fresh("email")
        self.commit("a.txt", "mail bob@" + "gmail.com\n")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 1)

    def test_reserved_example_domains_allowed(self):
        self.commit("a.txt", "a@example.com b@example.org c@mail.example.net\n")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 0)

    def test_generic_leak_only_in_history(self):
        self.commit("a.txt", "x@" + "gmail.com\n")
        self.commit("a.txt", "clean\n")
        r = self.scan("--generic-only", terms="")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("history", r.stdout)

    def test_empty_or_comment_only_terms_file_exits_2(self):
        self.commit("a.txt", "fine\n")
        with open(self.terms, "w") as f:
            f.write("# nothing\n\n")
        self.assertEqual(self.scan().returncode, 2)
        with open(self.terms, "w") as f:
            f.write("")
        self.assertEqual(self.scan().returncode, 2)

    def test_terms_match_literally(self):
        with open(self.terms, "w") as f:
            f.write("a.b* (c)\n")
        self.commit("a.txt", "axb (c)\naab (c)\n")
        self.assertEqual(self.scan().returncode, 0)
        self.commit("a.txt", "x a.b* (c) y\n")
        self.assertEqual(self.scan().returncode, 1)

    def test_non_ascii_filename_is_scanned(self):
        self.commit("caf\u00e9 \"q\".txt", "zebracorn\n")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("tree ", r.stdout)

    def test_binary_file_is_scanned(self):
        path = os.path.join(self.repo, "b.bin")
        with open(path, "wb") as f:
            f.write(b"\x00\x01\xffzebracorn\x00\x02")
        git(self.repo, "add", "b.bin")
        git(self.repo, "commit", "-q", "-m", "c")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("tree b.bin", r.stdout)
        self.assertIn("history", r.stdout)

    def test_failing_awk_is_not_clean(self):
        self.commit("a.txt", "fine\n")
        shim = os.path.join(self.tmp.name, "shim")
        os.mkdir(shim)
        with open(os.path.join(shim, "awk"), "w") as f:
            f.write("#!/bin/sh\ncat >/dev/null\nexit 3\n")
        os.chmod(os.path.join(shim, "awk"), 0o755)
        env = dict(os.environ, HOST_HEADROOM_PRIVATE_TERMS=self.terms,
                   PATH=shim + os.pathsep + os.environ["PATH"])
        r = subprocess.run(["bash", SCAN], cwd=self.repo, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("scan failed", r.stderr)
        self.assertNotIn("clean", r.stdout)

    def test_tracked_but_missing_file_exits_2(self):
        self.commit("a.txt", "fine\n")
        os.remove(os.path.join(self.repo, "a.txt"))
        r = self.scan()
        self.assertEqual(r.returncode, 2)
        self.assertIn("a.txt", r.stderr)

    def test_generic_only_needs_no_terms_file(self):
        self.commit("a.txt", "fine zebracorn\n")
        r = self.scan("--generic-only", terms=os.path.join(self.tmp.name, "nope"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def commit_as_committer(self, committer_email):
        self.fresh("committer")
        with open(os.path.join(self.repo, "a.txt"), "w") as f:
            f.write("fine\n")
        git(self.repo, "add", "a.txt")
        env = dict(os.environ, GIT_AUTHOR_NAME="x", GIT_AUTHOR_EMAIL="1+x@users.noreply.github.com",
                   GIT_COMMITTER_NAME="GitHub", GIT_COMMITTER_EMAIL=committer_email)
        subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=self.repo, env=env, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_github_web_merge_committer_is_allowed(self):
        self.commit_as_committer("noreply@github.com")
        r = self.scan("--generic-only", terms="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.strip().endswith("privacy scan: clean"), r.stdout)

    def test_other_github_addresses_still_flagged(self):
        self.commit_as_committer("support@" + "github.com")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 1)

    def test_lookalike_noreply_still_flagged(self):
        self.commit_as_committer("noreply@github.com." + "evil.io")
        self.assertEqual(self.scan("--generic-only", terms="").returncode, 1)


if __name__ == "__main__":
    unittest.main()
