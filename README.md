# host-headroom

Is there room for another AI coding agent on this machine? One read-only Python
file (standard library only) that answers in one line, then shows what the running
agents cost and what is left behind.

```
host-headroom 1.0 · MacBook, 8 GB · Nov 24, 8:31 PM

ROOM IF YOU FREE 1.4 GB
  1 more agent fits after: delete the leftover Chrome copy (1.4 GB)

Running now        memory   where                  age     state
  claude           1.1 GB   wt-feature-x           3 h     active
    └ bin/ci       2.3 GB                          21 min
  claude           0.6 GB   myapp                  5 h     idle

Problems
  ✗ Chrome leftover copies  1.4 GB   Quit Chrome, then: rm -rf …/code_sign_clone
  ! Worktrees               3 stale  wt-old-1, wt-old-2, …  (merged, clean, idle 9+ days)
```

The verdict is one of: room for another (with roughly how many), room if you free
something (the fixes, biggest first), or no room and why. It works on macOS, Linux,
and inside Linux containers (where it reads the container's own limits).

## The promise

- **Read-only.** It never kills a process and never deletes a file. Fixes are
  printed as commands for you to run. The only things it writes are a small cache in
  `~/.cache/host-headroom/` and the `--html` file you ask for.
- **No guessing.** If a check cannot run, it says "couldn't check" and the verdict
  names it. It never reports all clear while something is unknown.

## Install

```
pipx install git+https://github.com/workingBen/host-headroom
```

Or copy `host_headroom.py` somewhere on your PATH: it is a single file with no
dependencies (Python 3.9 or newer).

```
host-headroom              # the verdict and problems, as text
host-headroom --json       # everything, for scripts
host-headroom --html OUT   # a dashboard page
host-headroom --brief      # Claude Code SessionStart JSON; silent unless red
host-headroom worktree PATH  # exit 1 if a process is running in that worktree
```

## Worktrunk add-on

Copy `wt-headroom` onto your PATH (for example `~/.local/bin`), then Worktrunk finds
it as `wt headroom`. To refuse removing a busy worktree:

```
wt headroom install-hook     # prints the pre-remove hook to paste into your config
```

## Claude Code plugin

```
/plugin marketplace add workingBen/host-headroom
/plugin install host-headroom@host-headroom
```

It adds a "check the machine" skill and a session-start warning that stays silent
unless something is red.

## Config

Optional. `~/.config/host-headroom/config.toml` (or `$HOST_HEADROOM_CONFIG`). Every
value has a default that works with no file. For example, to watch a folder:

```toml
roots = ["~/code"]

[[watch]]
label = "Build cache"
paths = ["~/.cache/myapp/*"]
warn = "600MB"
red = "2GB"
fix = "Clear it when no build is running"
cmd = "rm -rf ~/.cache/myapp/*"
```

## Recipes

- A worktree's "last edit" ignores logs, `tmp`, `node_modules` and build folders, so
  they do not make an idle worktree look busy.
- A test-run lock (one full suite at a time) and a two-hour timer for test runs belong
  in your project's own test setup, not in this tool.

## Related tools

- Mole: cleans a whole Mac.
- zclean: kills orphaned agent processes.
- cc-reaper: also cleans up orphaned agents.
- claude-code-cleaner: trims `~/.claude`.

host-headroom only tells you where the room went; use these to reclaim it.

## License

MIT. See `LICENSE`.
