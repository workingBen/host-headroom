# AGENTS.md

host-headroom is a read-only command-line tool and Claude Code plugin. It reports whether another AI coding agent fits on this machine (memory, disk, worktrees, caches), names the reason, and prints the fix. It is written in Python 3.9+ with the standard library only.

## Setup

- Use Python 3.9 or newer; the package has no dependencies.
- Run the tool from a clone with `python3 host_headroom.py`.

## Commands

Run these from the repo root:

- Run the tests with `python3 -m unittest discover -s tests -v`.
- Run one test file with `python3 -m unittest tests.test_memory`.
- Run the generic privacy scan with `scripts/privacy_scan.sh --generic-only`.
- Run the full privacy scan with `scripts/privacy_scan.sh` and a private-terms file (see the script header).

## Layout

- `host_headroom.py` holds the whole tool, with entry point `main`.
- `tests/` holds the unittest suite and its fixtures.
- `plugin/` holds the Claude Code plugin (skill, hooks, wrapper).
- `scripts/` holds the privacy scan and the PyPI README builder.
- `docs/` and `site-src/` hold the project site.
- `pyproject.toml` holds the package version.

## Conventions

- Use the standard library only; add no runtime dependencies.
- Keep the tool read-only: print commands for the user, and delete, kill or truncate nothing.
- Report a check that could not run as "unknown", never as "ok".
- Write American English in code, comments and docs.
- Add a test for every behavior change.
- See `CONTRIBUTING.md` for details.

## Pull requests

- Branch from the latest `main` and keep one concern per PR.
- Run the unit tests and the privacy scan before opening a PR.
- Add a `CHANGELOG.md` entry for user-visible changes.
- CI runs on request only (Actions, Run workflow), so run the tests locally first.
- Leave changes to `AGENTS.md`, `CLAUDE.md` and `.claude/` for the code owner to review.
