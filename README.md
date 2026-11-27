# host-headroom

Is there room for another AI coding agent on this machine? One read-only Python
file (standard library only) that answers in one line, then shows what the running
agents cost and what is left behind.

```
host-headroom 1.0 · Mac, 8 GB · Nov 24, 8:31 PM

ROOM IF YOU FREE 1.4 GB
  1 more agent fits after: delete the leftover Chrome copies (1.4 GB)

Running now         memory   where                  age     state
  claude            1.1 GB   wt-feature-x           3 h     active
    └ bin/ci        2.3 GB                          21 min
  claude            0.6 GB   myapp                  5 h     idle

Problems
  ✗ Chrome leftover copies   1.4 GB
      Chrome left 1 copy of itself
      Quit Chrome, then delete the copies. To stop new ones, start Chrome with --disable-features=MacAppCodeSignClone.
      $ rm -rf "/private/var/folders/xy/abc123/X/com.google.Chrome.code_sign_clone"
  ! Old worktrees            2 stale · wt-old-1, wt-old-2
      safe to remove: wt-old-1 (merged, clean, idle 7+ days), wt-old-2 (merged, clean, idle 7+ days)
      Remove worktrees whose branch is merged and that have no changes.
      $ git -C /Users/alex/code/myapp worktree remove /Users/alex/code/wt-old-1
      $ git -C /Users/alex/code/myapp worktree remove /Users/alex/code/wt-old-2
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

That works once the repository is public. Until then, clone it and run
`pipx install .` from the clone.

Or install the single file by hand (no dependencies, Python 3.9 or newer):

```
mkdir -p ~/.local/bin
cp host_headroom.py ~/.local/bin/host-headroom
chmod +x ~/.local/bin/host-headroom
```

Make sure `~/.local/bin` is on your PATH.

```
host-headroom              # the verdict and problems, as text
host-headroom --json       # everything, for scripts
host-headroom --html OUT   # a dashboard page
host-headroom --brief      # Claude Code SessionStart JSON; silent unless red
host-headroom worktree PATH  # exit 1 if a process is running in that worktree
host-headroom guard chrome   # Claude Code PreToolUse hook (see below)
```

## Chrome guard

On macOS, Chrome copies its whole app (1 GB or more) into a temporary folder each
time it starts, and removes the copy only on a clean quit. Browser scripts that get
killed or crash leave one behind every time. `host-headroom guard chrome` is an
opt-in Claude Code `PreToolUse` hook that refuses a Bash command which launches
Chrome (directly, or through a Playwright or Puppeteer script it runs) without
`--disable-features=MacAppCodeSignClone`. A script whose local helper
(`require('./launch.cjs')` and the like) passes the flag is allowed. It does
nothing on Linux. To turn it on, add this to the `PreToolUse` hooks in your Claude
Code settings:

```json
{"matcher": "Bash", "hooks": [{"type": "command", "command": "host-headroom guard chrome"}]}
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
value has a default that works with no file.

`roots` are the folders scanned for worktrees and big logs: each root and every
folder one level down is checked for a git repository. Without a config, the roots
are whichever of `~/code`, `~/src`, `~/projects` and `~/Developer` exist. With no
roots at all (a fresh machine), worktrees and logs report "no repos": nothing exists
to check, so they are not "couldn't check", and the note says where to set roots.

`disk_floor` is the free space a new agent needs. Unset, it is 5 GB inside a
container and otherwise 20% of the disk, at least 2 GB and at most 15 GB (15 GB
when the disk size can't be read).

`disabled` turns checks off by id: `memory`, `stuck_tests`, `suites_at_once`,
`servers`, `orphans`, `disk`, `worktrees`, `logs`, `test_dbs`, `chrome_copies`,
`leftovers`, `agent_files`, `claude_scratch`, and `watch:<label>` for a watched folder.

`claude_scratch` sizes Claude Code's scratch area (`/tmp/claude-<uid>`, or
`/private/tmp/claude-<uid>` on macOS) and names each session folder where no file
has changed in 36 hours, with an `rm -rf` for that exact folder. It warns when those
stale folders add up to 1 GB or more.

For example, to set the roots, turn off one check and watch a folder:

```toml
roots = ["~/code"]
disabled = ["test_dbs"]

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
