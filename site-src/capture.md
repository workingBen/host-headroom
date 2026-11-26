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

The animated terminal-only before-and-after SVG (first and last capture only) (kept as a lightweight alternative to the
hero GIF; nothing links it now) is made from the same two files, never by hand:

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

## Animated hero (GIF and MP4)

The README's top picture (`hero.gif`, `hero-dark.gif`) and the site hero video
(`hero.mp4`, `hero-poster.png`) show the terminal and the web dashboard side by side.
Both panes come from the raw captures, never by hand: the terminal is
`raw/before.txt` and `raw/after.txt`, and the dashboard is `raw/before.html` and
`raw/after.html`, which are `host-headroom --html` for the same two moments:

```
rm -f docs/assets/shots/raw/*   # the sample's captures, its step files and its DEMO marker
host-headroom > docs/assets/shots/raw/before.txt
host-headroom --html docs/assets/shots/raw/before.html
# run ONE of the fix commands it printed, then capture the next step:
host-headroom > docs/assets/shots/raw/step1.txt
host-headroom --html docs/assets/shots/raw/step1.html
# ...one more printed fix per step (step2, step3, ...); the last capture is `after`:
host-headroom > docs/assets/shots/raw/after.txt
host-headroom --html docs/assets/shots/raw/after.html

PLAYWRIGHT=/path/to/node_modules/playwright \
  python3 site-src/record_hero.py --dark --master ~/hero-master
```

`record_hero.py` builds the 1600x900 stage (`site-src/hero_stage.py`; open its output
with `?t=4.6` to freeze a moment), steps it frame by frame in Chromium, and encodes with
ffmpeg. It refuses a GIF over 9 MB or a poster over 300 KB. `--master` also writes a
1920x1080 `hero-1080.mp4` for the video edit; keep that out of the repo. The stage
plays the captures in order: before, step1, step2, ..., after. Between two captures
exactly one printed `$ ` line must disappear (the fix that step pastes and runs), and
the earlier page must have a Copy button for it; the stage and the recorder fail
otherwise. host-headroom does not live-update, so nothing on the old capture moves:
each step taps Copy, pastes and runs the fix, runs `host-headroom` again, and then one
wipe sweeps across both panes to the next capture. A heading with what the fix saved
(the difference between the two pages' memory and disk tiles, paired by label, e.g.
"+1.2 GB Memory") lands and flies into the tile that changed. A fix that frees both gets
a line each and flies to the larger; a fix that frees neither gets no heading.
The loop is 5.6 s of intro, 6.5 s per step and 5 s of end card.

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

- `docs/assets/shots/raw/{before,step1,step2,after}.{txt,html}`: a SAMPLE made by
  `python3 site-src/demo_capture.py docs/assets/shots/raw`, which runs host-headroom's own
  `readings()`, `render_text()` and `render_html()` on canned readings: an 8 GB Mac with
  a 256 GB disk, a `bin/rails test` stuck for 3 days (1.2 GB), a 14.6 GB `log/test.log`
  and a `bin/rails s` up for 2 days (0.6 GB). Each step runs one printed fix in turn
  (`kill 4242`, `: > .../test.log`, `kill 5150`), and the verdict climbs ROOM IF YOU FREE
  1.2 GB, ROOM FOR 1, 2, 3. `tests/test_demo_capture.py` checks that each step's numbers
  are the step before plus exactly what its fix frees. `demo_capture.py` also writes
  `raw/DEMO`; the tests that pin the sample's numbers and captions run only while that
  marker is there. Replace them with the real captures by clearing `raw/` first (the
  `rm` above: the stage plays every `raw/step*` it finds, so an old step left behind
  would play too, and a leftover `DEMO` would keep the sample tests on). No test needs
  editing; then re-render `verdict-before-*`,
  `verdict-after-*` and `verdict-animated-*` with the commands above (tests check all
  six match the raw text) and re-record the hero.
- `site-src/checks.py` `EXAMPLES`: one sample Problems entry per check, written from the
  tool's own message formats with demo paths and pids. Replace each with the matching
  lines from the raw captures (a check that was not red or amber in the capture keeps
  its sample, and the page labels it "Sample output").
- The hero caption on `docs/index.html` ("Sample output on a demo Mac; a real capture
  replaces it before launch.") lives in `site-src/templates/index.html`, and the README
  caption under the GIF says "Sample output on a demo Mac."; change both when the real
  capture goes in.
- Not made yet, so the site has no slot for them: `dashboard-1440.png`,
  `dashboard-390.png`, `brief-warning.png`.
