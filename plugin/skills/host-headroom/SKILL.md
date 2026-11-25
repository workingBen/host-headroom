---
name: host-headroom
description: Use when the user asks to "check the machine", "is there room for another agent", "can I start another agent", or "why is my laptop slow" or "why is my laptop full". Reports whether this machine has room for another AI coding agent, and what to fix if not.
---

# host-headroom

Answers one question: is there room for another AI coding agent on this machine? It is read-only.

## How to run it

- For the text answer, run `host-headroom`.
- For a shareable page, run `host-headroom --html <file>`, then open the file or publish it.
- For machine-readable output, run `host-headroom --json`.

If `host-headroom` is not found, tell the user to install it with `pipx install host-headroom`.

## Reporting

Lead with the verdict, then the one or two findings that drive it. State every fix as a command for the user to run. Never run `kill`, `rm` or any other cleanup yourself, and never offer to on the user's behalf without them asking.

## Optional: Chrome guard (opt-in)

`host-headroom guard chrome` can stop a Bash command that would pile up browser copies while the machine is short on memory. It is off by default. To turn it on, the user adds this to the `PreToolUse` hooks in their Claude Code settings:

```json
{"matcher": "Bash", "hooks": [{"type": "command", "command": "host-headroom guard chrome"}]}
```

Do not edit their settings for them; show the snippet and let them add it.

## Worktrunk

`wt headroom install-hook` prints a `pre-remove` hook that refuses to remove a worktree something is still running in. The user pastes it into their Worktrunk config.
