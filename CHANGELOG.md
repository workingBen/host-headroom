# Changelog

## Unreleased

- "Room if you free X GB" now says how many agents fit once you do ("3 more agents fit after: ..."); it always said 1 before. `--json` has the number as a new key, `verdict.fits_after` (0 unless the verdict is "room if"). The text output's first line shows the full version (1.0.4), the same as the dashboard.
- The HTML dashboard (`--html`) has a new header with the host-headroom mark, colors its main numbers and verdict by state, adds line icons to problems, OK checks and Copy buttons, drops the colored rules above the memory, swap and disk tiles, and makes the tile and section labels darker and heavier.
- An unknown check id in the config's `disabled` list is now an error (it used to be ignored silently, so a typo left the check on).
- New README, with an animated sample of the verdict before and after a fix, and a docs site (`docs/`) built from `site-src/`.

## 1.0.4

- On a Mac, available memory no longer counts inactive memory that isn't backed by files. That memory can only be compressed or swapped out, so counting it made host-headroom say "room" on a busy 8 GB Mac where one more agent pushed memory pressure to warning. Expect smaller (more honest) "room" numbers on Macs that have been running for a while.
- On a Mac whose memory compressor already takes up 20% or more of RAM, the memory safety floor rises from 15% to 25%. A new agent's memory would come from compressing even more, so the verdict now says "memory is already heavily compressed".
- The test-database check finds leftover databases even when Postgres is too slow to report their sizes. Names come from a quick query; sizes are a second, best-effort query. If sizing times out, the leftovers and their `dropdb` commands are still listed and the size is shown as unknown. It still waits at most about 20 seconds in total.

## 1.0.3

- The test-database check waits up to 20 seconds for Postgres instead of 5. On a Mac busy writing files the size query took 12 seconds, and host-headroom reported "couldn't check".

## 1.0.2

- Render leftovers now name the biggest Remotion folders and their sizes.
- Test databases from deleted worktrees (`<app>_test_wt_<topic>`) are named, flagged,
  and come with `dropdb --if-exists` commands. Nothing is called leftover if
  worktrees can't be listed.
- Repos one folder deeper (`root/org/repo`) are found when listing worktrees.
- A process is ignored as host-headroom only when it really is host-headroom,
  not when a path in its command line merely contains the name.

## 1.0.1

- `--json` now carries `verdict.footprint_idle` and `verdict.footprint_tests` (bytes):
  the exact per-session sizes the verdict divided by.
- Reads processes from `/proc` when `ps` is missing (Linux containers).

## 1.0.0 (unreleased)

- One verdict first: room for another agent, room if you free something, or no room.
- A row per running agent with memory including children, location, age, active or idle.
- Leftover checks (stuck test runs, idle servers, Chrome copies, large logs, stale
  worktrees, and folders you choose to watch), each with a fix command.
- Worktree verdict for any tool's worktrees: busy, real last edit, stale.
- macOS, Linux and Linux containers (reads the container's own limits).
- Outputs: text, `--json`, `--html`, `--brief` for Claude Code session start.
- `wt-headroom` Worktrunk add-on and a busy-worktree `pre-remove` hook.
- Claude Code plugin with its own marketplace.
- Read-only: never kills or deletes; says "couldn't check" instead of guessing.
