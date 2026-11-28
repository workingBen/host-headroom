---
name: host-headroom
description: Use when the user asks to "check the machine", "is there room for another agent", "can I start another agent", or "why is my laptop slow" or "why is my laptop full". Reports whether this machine has room for another AI coding agent, and what to fix if not.
---

# host-headroom

Answers one question: is there room for another AI coding agent on this machine? It changes nothing on your system; it only writes its report (when you ask for one) and a small cache file.

## How to run it

This plugin ships its own copy of the command, so nothing else needs installing. If `command -v host-headroom` finds an installed copy, use `host-headroom`; otherwise use `python3 "${CLAUDE_PLUGIN_ROOT}/bin/host-headroom"` with the same options below (it needs Python 3.9 or newer).

- For the text answer, run `host-headroom`.
- For a shareable page, run `host-headroom --html <file>`. Open or publish the page only when the user asks, because it lists process names and paths.
- For machine-readable output, run `host-headroom --json`.

If `python3` is missing, tell the user to install Python 3.9 or newer. To use the command outside Claude Code, they can install it with `pipx install git+https://github.com/workingBen/host-headroom`.

## Reporting

Lead with the verdict, then the one or two findings that drive it. State every fix as a command for the user to run. Never run `kill`, `rm` or any other cleanup yourself, and never offer to on the user's behalf without them asking.

## Optional: Chrome guard (opt-in)

`host-headroom guard chrome` refuses any Bash command that launches Chrome on macOS without `--disable-features=MacAppCodeSignClone`, whatever the machine's memory, because each killed or crashed run otherwise leaves a 1 GB+ copy of Chrome behind. It is off by default. To turn it on, the user adds this to the `PreToolUse` hooks in their Claude Code settings:

```json
{"matcher": "Bash", "hooks": [{"type": "command", "command": "host-headroom guard chrome"}]}
```

If `host-headroom` is not installed, put `python3 <path>` in the snippet instead, with `<path>` the full path of this plugin's `bin/host-headroom`. Do not edit their settings for them; show the snippet and let them add it.

## Worktrunk

`wt headroom install-hook` prints a `pre-remove.busy` hook that refuses to remove a worktree something is still running in. The user pastes it into their Worktrunk config.
