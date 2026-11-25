# Changelog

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
