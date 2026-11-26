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

The animated before-and-after (README top and the site hero) is made from the same two
files, never by hand:

```
python3 site-src/term_svg.py docs/assets/shots/raw/before.txt \
  docs/assets/shots/verdict-animated-light.svg docs/assets/shots/verdict-animated-dark.svg \
  --title host-headroom --then docs/assets/shots/raw/after.txt
```

Its final frame is the after run, and the fix it lights up is every `$ ` line in
before.txt. Then refresh the README results block: `python3 site-src/build.py --readme`.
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

## Stand-ins to replace

The docs site shipped before the real captures (steps above) were made. These are
stand-ins; replace each with the real thing, keeping the file name, then run
`python3 site-src/build.py` and `python3 -m unittest discover -s tests`.

- `docs/assets/shots/raw/before.txt`, `raw/after.txt`: a SAMPLE made by
  `python3 site-src/demo_capture.py docs/assets/shots/raw`, which runs host-headroom's own
  `readings()` and `render_text()` on canned readings (8 GB Mac, disk under the 15 GB
  floor, a 3.6 GB log; the printed fix empties it). Replace both with the real captures
  (and drop `test_raw_text_is_the_demo_capture`), then re-render `verdict-before-*`, `verdict-after-*` and
  `verdict-animated-*` with the commands above (tests check all six match the raw text).
- `site-src/checks.py` `EXAMPLES`: one sample Problems entry per check, written from the
  tool's own message formats with demo paths and pids. Replace each with the matching
  lines from the raw captures (a check that was not red or amber in the capture keeps
  its sample, and the page labels it "Sample output").
- The hero caption on `docs/index.html` ("Sample output on a demo Mac. A real capture
  replaces it before launch.") lives in `site-src/templates/index.html`; change it when
  the real capture (or the animated SVG) goes in.
- Not made yet, so the site has no slot for them: `dashboard-1440.png`,
  `dashboard-390.png`, `brief-warning.png`.
