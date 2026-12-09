# Changelog

## Unreleased

- New `stray_browsers` check (Stray render browsers): finds headless Chrome browsers (`chrome-headless-shell`, or Chrome/Chromium with `--headless`) whose parent died (ppid 1) and that have run over an hour, the leftovers of a killed Remotion, Puppeteer or Playwright render. Reports the count, the memory of each browser with its child processes, the oldest age and the tool, and prints one `kill <pid> ...` line for you to run. A browser with a live parent (an active render) and your normal Chrome are never flagged. New threshold `stray_browser_secs` (3600).

## 1.2.0

- Old worktrees now also reports work that exists nowhere else: an idle worktree (no process in it, untouched for `worktree_stale_days`) with commits on no remote branch, or uncommitted changes to tracked files. The fix names the worktree and what is unsaved ("2 commits never pushed", "uncommitted changes, last touched 4 weeks ago") and prints no `rm`: push it or review it. Commits are compared by patch against the upstream, so a rebased or amended branch that was pushed is not reported; a repo with no remote at all is not reported either. A merged, clean worktree that still holds unpushed commits is no longer offered for removal. `--json` worktrees gain `unpushed` and `uncommitted`.
- New `context_files` check: warns when a Claude Code memory index (`~/.claude/projects/*/memory/MEMORY.md`) reaches 180 lines (Claude Code cuts it off near 200), or when `~/.claude/CLAUDE.md` or a scanned repo's `CLAUDE.md` is over 20 KB. New thresholds `memory_index_lines` and `instructions_bytes`. Skipped when there is no `~/.claude`.
- New `dev_caches` check: old Playwright browser revisions (the highest revision of each family is kept), and `node_modules` and Python virtualenvs (`pyvenv.cfg`) inside stale worktrees and stale Claude Code scratch folders, each with its exact `rm -rf`. Warns at 1 GB; its size joins the disk check's biggest space users.
- New opt-in `sandboxes` and `open_prs` checks, on only when the config has `cloud = ["daytona", "github"]`. `sandboxes` lists running Daytona sandboxes and warns when one has been started over 12 hours, with `daytona sandbox delete <id> --yes`. `open_prs` warns on your open pull requests untouched for `pr_stale_days` (7) and lists their links. Both time out after 15 seconds, report "couldn't check" when the CLI is missing or logged out, and stay out of `--brief`.

## 1.1.0

- New `brief_always` setting (off by default). When it's on, `host-headroom --brief` shows memory and disk at every session start (`host-headroom: Memory 5.1 GB free of 16 GB · Disk 120.4 GB free.`), not only when something is red. The green line goes to you only, never into the agent's context. When something is red, the warning is unchanged and the readings that aren't red come first.
- Published on PyPI: `pipx install host-headroom`. Releases are published from GitHub by a release workflow with trusted publishing, so no token is stored.

## Plugin 1.0.6 (command unchanged at 1.0.5)

- The Claude Code plugin ships its own copy of the command (`plugin/bin/host-headroom`), so it works right after `/plugin install` with no pipx step. The session-start hook and the skill use an installed `host-headroom` when there is one, and the bundled copy otherwise. Before, the plugin did nothing until the command was installed separately.
- README: removed the leftover "until the repository is public" install note.

## 1.0.5

- On Linux without `ss` (slim images often lack it, and `lsof` too), the dev-server check reads `/proc/net/tcp` and `/proc/net/tcp6` and matches listening sockets to processes through `/proc/<pid>/fd`. It says "couldn't check" only when `/proc` itself can't be read.
- With no repo folders to scan (none of `~/code`, `~/src`, `~/projects` or `~/Developer` exist, as on a fresh VM), Old worktrees and Big logs report "no repos" instead of landing in "Couldn't check". A git failure in a real repo is still "couldn't check".
- New `claude_scratch` check: sizes Claude Code's scratch area (`/tmp/claude-<uid>`, or `/private/tmp/claude-<uid>` on macOS) and names each session folder where no file has changed in 36 hours, with an `rm -rf` for that exact folder. It warns when those folders total 1 GB or more. Agent files no longer counts that folder too.
- When disk space is red or warn, the disk check lists the five biggest space users this run already measured (watched folders, Claude Code scratch, agent files, render folders, test databases, logs, worktrees), even when each is under its own warn line.
- The default disk floor scales with the disk: 20% of the checked volume, at least 2 GB and at most 15 GB (15 GB if the size can't be read). Containers keep 5 GB, and a `disk_floor` in the config still wins. A fixed 15 GB was most of a 10 GB VM's disk.
- "Room if you free X GB" now says how many agents fit once you do ("3 more agents fit after: ..."); it always said 1 before. `--json` has the number as a new key, `verdict.fits_after` (0 unless the verdict is "room if"). The text output's first line shows the full version (1.0.5), the same as the dashboard.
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
