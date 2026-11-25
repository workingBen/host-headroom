# Contributing

- **Standard library only.** No runtime dependencies. Python 3.9 is the floor.
- **Read-only.** Nothing may kill, delete or truncate; print commands instead.
- **Never a false clean.** A check that could not run is "unknown", never "ok".
- American English in code, comments and docs.

Run the tests from the repo root, with the oldest and newest Python you have:

```
python3 -m unittest discover -s tests -v
```

Before every pull request, run the privacy scan. It checks tracked files and the whole
git history for private terms and for generic leaks (home-directory paths, personal
email addresses):

```
scripts/privacy_scan.sh                # needs a private-terms file, see the script header
scripts/privacy_scan.sh --generic-only # generic checks only (what CI runs)
```

CI runs only on request (the "Run workflow" button), so run the tests locally first.
