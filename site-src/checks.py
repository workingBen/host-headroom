"""The text the docs site (and the README) shows for each check.

CHECKS has one entry per host_headroom.CHECK_IDS id, in report order:
  title           the name host-headroom prints
  what            what it looks at, in one or two plain sentences
  why_it_matters  why a full or busy machine cares
  fix_kind        what the printed fix does
  platforms       where it runs: "macos", "linux", "container"

EXAMPLES holds a short sample of each check's Problems entry. They are stand-ins
written from the tool's own message formats with demo paths (/Users/alex); see
"Stand-ins to replace" in capture.md.
"""

ALL = ("macos", "linux", "container")

CHECKS = {
    "memory": {
        "title": "Memory",
        "what": "How much memory is really available, the swap in use and, on a Mac, "
                "the memory pressure level and how much the compressor is holding.",
        "why_it_matters": "A new agent that does not fit pushes the machine into swap, and "
                          "then every session slows down at once.",
        "fix_kind": "No command of its own. The verdict lists the other fixes that free "
                    "memory, biggest first.",
        "platforms": ALL,
    },
    "stuck_tests": {
        "title": "Stuck test runs",
        "what": "Test runs (rails test, bin/ci, pytest and the like) that have been going "
                "for more than two hours.",
        "why_it_matters": "A hung suite holds gigabytes of memory and never lets go. It is "
                          "a hard stop: there is no plain “room” while one runs.",
        "fix_kind": "Stop the stuck run (kill, with its process id).",
        "platforms": ALL,
    },
    "suites_at_once": {
        "title": "Test suites at once",
        "what": "More than one full test suite running at the same time on a machine "
                "with 16 GB of memory or less.",
        "why_it_matters": "Two full suites on a small machine is the most common way to run "
                          "out of memory. It is a hard stop.",
        "fix_kind": "Run one suite at a time: stop all but the biggest (kill).",
        "platforms": ALL,
    },
    "servers": {
        "title": "Dev servers left running",
        "what": "Dev servers listening on ports 3000 to 9999 that have been up for more "
                "than 12 hours. On Linux without ss, the listeners are read from /proc.",
        "why_it_matters": "A forgotten server keeps its memory and its port, and the next "
                          "agent starts a second one beside it.",
        "fix_kind": "Stop the server (kill, with its process id and port).",
        "platforms": ALL,
    },
    "orphans": {
        "title": "Orphaned processes",
        "what": "Test runs and servers still running after the agent that started them "
                "has exited.",
        "why_it_matters": "Nobody is watching them, so nothing will ever stop them.",
        "fix_kind": "Stop the leftover process (kill).",
        "platforms": ALL,
    },
    "stray_browsers": {
        "title": "Stray render browsers",
        "what": "Headless Chrome browsers (Remotion, Puppeteer, Playwright) whose "
                "parent process died, so they run on with nothing in charge, for more "
                "than an hour. A browser whose render is still running is not counted.",
        "why_it_matters": "A killed render leaves its browser behind. It holds its "
                          "memory for days and never exits on its own.",
        "fix_kind": "Stop the leftover browsers (kill, with their process ids). Their "
                    "child processes exit with them.",
        "platforms": ALL,
    },
    "disk": {
        "title": "Disk space",
        "what": "Free space on the main volume against a floor: 20% of the disk, at "
                "least 2 GB and at most 15 GB, on a computer; 5 GB in a container.",
        "why_it_matters": "Each agent needs room for installs, builds and logs. Below the "
                          "floor, a new one is likely to fail partway through.",
        "fix_kind": "No command of its own. The verdict lists the disk fixes, biggest "
                    "first, and when space is short the check names the biggest space "
                    "users it measured, even ones under their own warn line.",
        "platforms": ALL,
    },
    "worktrees": {
        "title": "Old worktrees",
        "what": "Git worktrees under your roots whose branch is merged, that have no "
                "changes, and that nobody has edited for seven days or more.",
        "why_it_matters": "Each worktree is a full copy of the project, often with its own "
                          "installs. They pile up quietly.",
        "fix_kind": "Remove the worktree (git worktree remove). Busy or changed ones are "
                    "never listed.",
        "platforms": ALL,
    },
    "logs": {
        "title": "Big logs",
        "what": "Log files over 100 MB in the log folders of the projects under your "
                "roots.",
        "why_it_matters": "Development logs grow without limit and nobody reads the old "
                          "lines.",
        "fix_kind": "Empty the log file (it stays in place, at zero bytes).",
        "platforms": ALL,
    },
    "test_dbs": {
        "title": "Test databases",
        "what": "Postgres test databases, and the ones whose worktree is gone. Runs only "
                "when psql is installed.",
        "why_it_matters": "Every worktree that ran its tests left a database behind; "
                          "removing the worktree does not drop it.",
        "fix_kind": "Drop the leftover database (dropdb --if-exists).",
        "platforms": ALL,
    },
    "chrome_copies": {
        "title": "Chrome leftover copies",
        "what": "Copies of the whole Chrome app that macOS Chrome makes each time it "
                "starts and leaves behind when it is killed.",
        "why_it_matters": "Each copy is a gigabyte or more. Browser scripts that crash "
                          "leave one every time.",
        "fix_kind": "Quit Chrome, then delete the copies (rm -rf). The Chrome guard hook "
                    "stops new ones.",
        "platforms": ("macos",),
    },
    "leftovers": {
        "title": "Render leftovers",
        "what": "Remotion render folders left in the temporary folder. Playwright's "
                "browsers are shown too, for information only.",
        "why_it_matters": "A video render copies its whole bundle into a temporary folder; "
                          "a crashed render never cleans it up.",
        "fix_kind": "Delete old render folders once no render is running (rm -rf).",
        "platforms": ALL,
    },
    "claude_scratch": {
        "title": "Claude Code scratch",
        "what": "Claude Code's scratch folder (/tmp/claude-<uid>, or /private/tmp on a "
                "Mac), and the session folders in it where no file has changed in 36 "
                "hours.",
        "why_it_matters": "Each session keeps its scratch files there, and they are not "
                          "cleaned up when the session ends. One Mac held 4.9 GB.",
        "fix_kind": "Delete each stale session folder (rm -rf, one exact folder per line). "
                    "Warns at 1 GB of stale folders.",
        "platforms": ALL,
    },
    "agent_files": {
        "title": "Agent files",
        "what": "The size of ~/.claude, ~/.codex and agent scratch folders.",
        "why_it_matters": "Old sessions and transcripts add up to many gigabytes over a "
                          "few months.",
        "fix_kind": "Change a setting: lower Claude Code's cleanupPeriodDays so old "
                    "sessions are removed sooner.",
        "platforms": ALL,
    },
    "context_files": {
        "title": "Instruction files",
        "what": "The files Claude Code loads into every session: each project's memory "
                "index (MEMORY.md, cut off near 200 lines), ~/.claude/CLAUDE.md and the "
                "CLAUDE.md in each repo under your roots (over 20 KB).",
        "why_it_matters": "A memory index past its limit silently loses its newest "
                          "entries, and a huge CLAUDE.md spends context on every turn.",
        "fix_kind": "Change the file: archive finished memory entries into one line, or "
                    "move detail into files that are read on demand. Warns at 180 lines "
                    "or 20 KB (thresholds memory_index_lines and instructions_bytes). "
                    "Skipped when there is no ~/.claude.",
        "platforms": ALL,
    },
    "dev_caches": {
        "title": "Dev caches",
        "what": "Old Playwright browser revisions (the newest of each family is kept), "
                "and node_modules and Python virtualenvs inside stale worktrees and "
                "stale Claude Code scratch folders.",
        "why_it_matters": "Each is a full reinstall's worth of disk that nothing will "
                          "use again, and each can be rebuilt.",
        "fix_kind": "Delete each leftover folder (rm -rf, one exact folder per line). "
                    "Warns at 1 GB. Busy worktrees and the main checkout are never "
                    "touched.",
        "platforms": ALL,
    },
    "sandboxes": {
        "title": "Daytona sandboxes",
        "what": "Daytona sandboxes that are running, with their age and size. Off unless "
                "the config has cloud = [\"daytona\"]; needs the daytona CLI, logged in.",
        "why_it_matters": "A sandbox left started keeps billing and holding resources "
                          "after the work is done.",
        "fix_kind": "Delete the sandbox (daytona sandbox delete, with its id). Warns "
                    "when one has been started more than 12 hours. Never part of --brief.",
        "platforms": ALL,
    },
    "open_prs": {
        "title": "Open pull requests",
        "what": "Your open GitHub pull requests, and the ones not updated for seven days "
                "or more. Off unless the config has cloud = [\"github\"]; needs gh, "
                "logged in.",
        "why_it_matters": "A pull request nobody is moving is finished work that never "
                          "shipped, or a branch that will rot.",
        "fix_kind": "No command: the links are listed so you can merge, close or update "
                    "them. Never part of --brief.",
        "platforms": ALL,
    },
}

EXAMPLES = {
    "memory": "✗ Memory                   0.9 GB free of 8 GB\n"
              "    11% of memory is available; a new agent could push the machine into swap",
    "stuck_tests": "✗ Stuck test runs          1 stuck\n"
                   "    a test run has been going over 2h, so it is probably hung\n"
                   "    Stop `bin/rails test` (pid 48211) in /Users/alex/code/shop, "
                   "running 3h, holding 2.1 GB\n"
                   "    $ kill 48211",
    "suites_at_once": "✗ Test suites at once      2 running\n"
                      "    2 full suites at once on a 8 GB machine\n"
                      "    Run one suite at a time; stop `bin/ci` (pid 51007)\n"
                      "    $ kill 51007",
    "servers": "! Dev servers left running 1 listening\n"
               "    a server has been up over 12h, likely forgotten\n"
               "    Stop `bin/rails server -p 3001` (pid 3920) in /Users/alex/code/shop "
               "on port 3001, up 30h, holding 0.4 GB\n"
               "    $ kill 3920",
    "orphans": "! Orphaned processes       1 left behind\n"
               "    work was left running after its agent exited\n"
               "    Stop test run `bin/rails test` (pid 7714), its agent is gone, "
               "holding 1.2 GB\n"
               "    $ kill 7714",
    "disk": "✗ Disk space               9.6 GB free\n"
            "    under the 15 GB floor for a new agent's installs and logs\n"
            "    Biggest space users measured: Claude Code scratch 4.9 GB, "
            "wt-search (worktree) 2.1 GB, Agent files 1.8 GB, shop_test 600 MB, "
            "remotion-webpack-bundle-a1b2 600 MB",
    "worktrees": "! Old worktrees            2 stale · wt-old-1, wt-old-2\n"
                 "    Remove worktrees whose branch is merged and that have no changes.\n"
                 "    $ git -C /Users/alex/code/myapp worktree remove "
                 "/Users/alex/code/wt-old-1",
    "logs": "! Big logs                 1 over 100 MB\n"
            "    /Users/alex/code/shop/log/development.log (1.30 GB)\n"
            "    Empty the log files you don't need; they grow without limit.\n"
            "    $ : > /Users/alex/code/shop/log/development.log",
    "test_dbs": "! Test databases           6 · 1.8 GB\n"
                "    1 leftover test database (their worktree is gone): shop_test_wt_search\n"
                "    Drop the databases whose worktree is gone.\n"
                "    $ dropdb --if-exists shop_test_wt_search",
    "chrome_copies": "✗ Chrome leftover copies   1.4 GB\n"
                     "    Chrome left 1 copy of itself\n"
                     "    Quit Chrome, then delete the copies. To stop new ones, start "
                     "Chrome with --disable-features=MacAppCodeSignClone.\n"
                     "    $ rm -rf \"/private/var/folders/xy/abc123/X/"
                     "com.google.Chrome.code_sign_clone\"",
    "stray_browsers": "! Stray render browsers    3 left behind\n"
                      "    headless browsers outlived the render that started them\n"
                      "    Stop 3 stray Remotion browsers (oldest 4 days), holding 0.9 GB\n"
                      "    $ kill 53363 54453 94622",
    "leftovers": "! Render leftovers         0.9 GB\n"
                 "    2 Remotion render folders: remotion-webpack-bundle-a1b2 (0.6 GB), "
                 "remotion-webpack-bundle-c3d4 (0.3 GB)\n"
                 "    Delete old render folders once no render is running.\n"
                 "    $ rm -rf /private/var/folders/xy/abc123/T/remotion-webpack-bundle-a1b2",
    "claude_scratch": "! Claude Code scratch      4.9 GB · 3 stale\n"
                      "    /private/tmp/claude-501 holds 4.9 GB; 3 session folders idle "
                      "36+ h: -Users-alex-code-shop/5f0c2a7e (3.1 GB), …\n"
                      "    Delete session folders where no file changed in 36 hours.\n"
                      "    $ rm -rf /private/tmp/claude-501/-Users-alex-code-shop/5f0c2a7e",
    "agent_files": "! Agent files              9.4 GB\n"
                   "    ~/.claude, ~/.codex and scratch folders hold 9.4 GB\n"
                   "    Lower Claude Code's cleanupPeriodDays setting so old sessions are "
                   "removed sooner.",
    "context_files": "! Instruction files        1 over the limit\n"
                     "    -Users-alex-code-shop: MEMORY.md is 212 lines (Claude Code cuts "
                     "it off near 200)\n"
                     "    Archive finished entries into one line or move detail into the "
                     "memory files.",
    "dev_caches": "! Dev caches               2.4 GB · 3 leftovers\n"
                  "    3 leftovers: node_modules in wt-old (1.6 GB), Playwright "
                  "chromium-1100 (0.6 GB), …\n"
                  "    Delete what a newer install replaced; node_modules and "
                  "virtualenvs can be rebuilt, old Playwright browsers re-download on "
                  "demand.\n"
                  "    $ rm -rf /Users/alex/code/wt-old/node_modules",
    "sandboxes": "! Daytona sandboxes        2 running · 1 over 12 h\n"
                 "    running: dev (up 15 h, 4 vCPU/6 GiB RAM/7 GiB disk), scratch (up 2 h)\n"
                 "    Delete sandboxes you are done with: dev.\n"
                 "    $ daytona sandbox delete 3f9c1e2a --yes",
    "open_prs": "! Open pull requests      1 stale of 3 open\n"
                "    not updated for 7+ days: acme/shop#41 Add a gift card page (9 d)\n"
                "    Merge, close or update these pull requests:\n"
                "    https://github.com/acme/shop/pull/41",
}
