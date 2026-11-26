# Capturing the README and docs-site shots

How each shot is made, so it can be re-shot at the next version. Never capture under a
personal account: use the clean macOS account (the harness's `mac8-clean` machine, user
`alex`, so paths read `/Users/alex/...`). If `mac8-clean` does not exist yet, stop and ask.

## Setup

1. Put demo repos under `~/code`.
2. Plant real problems: `bin/wild-run --machine mac8-clean` (real plants, real output).

## Terminal shots (SVG)

Capture plain text with no ANSI codes, then render it:

```
host-headroom > docs/assets/shots/raw/before.txt
# run exactly the fix commands it printed
host-headroom > docs/assets/shots/raw/after.txt
wt headroom   > docs/assets/shots/raw/worktrees.txt

python3 site-src/term_svg.py docs/assets/shots/raw/before.txt \
  docs/assets/shots/verdict-before-light.svg docs/assets/shots/verdict-before-dark.svg \
  --title host-headroom
```

Repeat for `verdict-after-*` (after.txt) and `worktrees-*` (worktrees.txt, title `wt headroom`).
The renderer colors the verdict line (the first non-blank line after the header), red
`✗` lines and amber `!` lines. Output is deterministic, so re-rendering unchanged text
produces identical files.

## Screenshots (PNG)

- `host-headroom --html dash.html`, then Playwright screenshots at 1440 and 390 wide:
  `dashboard-1440.png`, `dashboard-390.png`.
- Start a Claude Code session in a repo with a problem planted and capture the red
  `--brief` line at session start: `brief-warning.png`.
- Keep each PNG at or under 300 KB (optimize with ImageMagick).

## Finish

1. Run `bin/unplant`.
2. Open every PNG and SVG by eye: no names, hostnames or client data.
3. `scripts/privacy_scan.sh` must report 0 hits.
4. Commit `site-src/ docs/assets/shots/` (including `raw/*.txt`).
