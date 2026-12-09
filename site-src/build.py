#!/usr/bin/env python3
"""Build the docs site: docs/index.html, checks.html, results.html, site.css.

    python3 site-src/build.py                      # into docs/
    python3 site-src/build.py --results FILE       # use (and copy in) another export
    python3 site-src/build.py --out DIR            # somewhere else (tests)
    python3 site-src/build.py --readme [PATH]      # only README.md's marked results blocks

Standard library only. The output depends only on the templates, site-src/checks.py,
host_headroom.py (CHECK_IDS, VERSION) and the results export, so two builds are
byte-identical. docs/assets/ is not touched: the shots and brand files are made by
hand (see capture.md).
"""
import argparse
import html
import json
import os
import shutil
import string
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import host_headroom  # noqa: E402
from checks import CHECKS, EXAMPLES  # noqa: E402

TEMPLATES = os.path.join(HERE, "templates")
DOCS = os.path.join(ROOT, "docs")
RESULTS = os.path.join(DOCS, "data", "wild-results.json")

ENV_NAMES = {"macos": "macOS", "linux": "Linux host", "container": "Container"}
ENV_ORDER = ("macos", "linux", "container")
NOW_GROUP = ("memory", "stuck_tests", "suites_at_once", "servers", "orphans", "stray_browsers")

PLANTS = {  # plant id -> (what was planted, the check that should name it)
    "big_log": ("Big log file", "logs"),
    "render_bundle": ("Remotion render bundle", "leftovers"),
    "stale_worktree": ("Stale worktree", "worktrees"),
    "busy_worktree": ("Busy worktree (must be refused)", "#worktree-command"),
    "stuck_test": ("Stuck test run", "stuck_tests"),
    "server_left": ("Dev server left running", "servers"),
    "orphan": ("Orphaned process", "orphans"),
    "chrome_copy": ("Chrome leftover copy", "chrome_copies"),
    "disk_floor": ("Disk under the floor", "disk"),
    "test_db": ("Leftover test database", "test_dbs"),
}
STATUS = {"named": "Named", "flagged_unnamed": "Flagged, not named", "missed": "Missed",
          "known_gap": "Known gap", "n/a": "Not applicable"}
# The busy worktree is not a check finding: the harness runs
# `host-headroom worktree PATH`, which must exit 1 and name the busy pid
# (hhwild/score.py _grade_worktree). Its statuses read accordingly.
# Kept short so six runs still fit across at 1280; the definition spells it out.
PLANT_STATUS = {"busy_worktree": {"named": "Refused, named it",
                                  "flagged_unnamed": "Refused, unnamed",
                                  "missed": "Not refused"}}
FIT = {"correct": "Correct", "false_room": "False room", "false_no_room": "False no room",
       "n/a": "Not graded"}

# Monochrome line icons (currentColor), so status never rests on color alone.
_SVG = ('<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">%s</svg>')
ICONS = {
    "good": _SVG % '<path d="M3 8.5l3 3 7-7"/>',
    "warn": _SVG % '<circle cx="8" cy="8" r="6"/><path d="M8 5v3.5M8 11h0"/>',
    "bad": _SVG % '<path d="M4 4l8 8M12 4l-8 8"/>',
    "none": _SVG % '<path d="M4 8h8"/>',
}
TONE = {"named": "good", "flagged_unnamed": "warn", "known_gap": "warn", "missed": "bad",
        "n/a": "none", "correct": "good", "false_room": "bad", "false_no_room": "warn",
        "PASS": "good", "FAIL": "bad"}
ARROW = ('<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
         'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
         'aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>')

COPY_SCRIPT = """<script>
document.querySelectorAll("[data-copy]").forEach(function (b) {
  b.addEventListener("click", function () {
    var t = document.getElementById(b.getAttribute("data-copy")).textContent;
    var label = b.querySelector("span");
    navigator.clipboard.writeText(t).then(function () {
      label.textContent = "Copied";
      setTimeout(function () { label.textContent = "Copy"; }, 2000);
    });
  });
});
var hero = document.querySelector("#hero-shot video");
if (hero && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
  hero.removeAttribute("autoplay");
  hero.pause();
}
</script>"""

e = html.escape


def _template(name):
    with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
        return string.Template(f.read())


def platforms(ids):
    ids = tuple(i for i in ENV_ORDER if i in ids)
    if ids == ENV_ORDER:
        return "macOS, Linux, containers"
    if ids == ("macos",):
        return "macOS only"
    return ", ".join(ENV_NAMES[i] for i in ids)


def status_cell(value, labels):
    tone = TONE.get(value, "none")
    cls = "na" if value == "n/a" else value
    return '<span class="st s-%s">%s%s</span>' % (e(cls), ICONS[tone],
                                                   e(labels.get(value, value)))


# ------------------------------------------------------------------ index
def render_check_groups():
    out = []
    for heading, ids in (("Right now", [c for c in host_headroom.CHECK_IDS
                                        if c in NOW_GROUP]),
                         ("On disk", [c for c in host_headroom.CHECK_IDS
                                      if c not in NOW_GROUP])):
        rows = "\n".join(
            '<li><a href="checks.html#%s"><span>%s</span><span class="tag">%s</span></a></li>'
            % (cid, e(CHECKS[cid]["title"]),
               "macOS only" if CHECKS[cid]["platforms"] == ("macos",) else "")
            for cid in ids)
        out.append('<div><p class="group-h">%s</p><ul class="ruled">\n%s\n</ul></div>'
                   % (heading, rows))
    return "\n".join(out)


def _coverage(data):
    """A paragraph saying which environments have no runs yet ("" when none)."""
    seen = {m.get("environment") for m in data.get("machines", [])}
    if all(k in seen for k in ENV_ORDER):
        return ""
    done = [ENV_NAMES[k] for k in ENV_ORDER if k in seen]
    have = (" and ".join(done) + " only, so far") if done else "No machine has run yet"
    where = {"macos": "on macOS", "linux": "on a Linux host", "container": "in containers"}
    return ('<p class="callout"><b>%s.</b> Runs %s are still to come.</p>'
            % (e(have), e(" and ".join(where[k] for k in ENV_ORDER if k not in seen))))


def render_stats(data):
    t = data.get("totals", {})
    return ('<ul class="stats">'
            '<li><b>%d of %d</b><span>planted problems named</span></li>'
            '<li><b>%d</b><span>full runs</span></li>'
            '<li><b>%d</b><span>false all-clears</span></li></ul>'
            % (t.get("plants_named", 0), t.get("plants_applicable", 0),
               t.get("full_runs", 0), t.get("false_cleans", 0)))


def render_teaser(data):
    return render_stats(data) + "\n" + _coverage(data)


# ----------------------------------------------------------------- checks
def _sample(cid):
    lines = EXAMPLES[cid].split("\n")
    return "\n".join("  " + line for line in lines)


def render_checks():
    toc = "\n".join('<li><a href="#%s">%s</a></li>' % (cid, e(CHECKS[cid]["title"]))
                    for cid in host_headroom.CHECK_IDS)
    sections = []
    for cid in host_headroom.CHECK_IDS:
        c = CHECKS[cid]
        sections.append(
            '<section class="check" id="%s"><div class="wrap narrow">\n'
            '<h2>%s <code>%s</code></h2>\n'
            '<p class="where">%s</p>\n'
            '<dl class="defs">\n'
            '<div><dt>What it looks at</dt><dd>%s</dd></div>\n'
            '<div><dt>Why it matters</dt><dd>%s</dd></div>\n'
            '<div><dt>The fix</dt><dd>%s</dd></div>\n'
            '</dl>\n'
            '<div class="sample"><p class="label">Sample output</p>'
            '<pre><code>%s</code></pre></div>\n'
            '</div></section>'
            % (cid, e(c["title"]), cid, platforms(c["platforms"]), e(c["what"]),
               e(c["why_it_matters"]), e(c["fix_kind"]), e(_sample(cid))))
    return toc, "\n\n".join(sections)


# ---------------------------------------------------------------- results
def _labels(plant):
    return dict(STATUS, **PLANT_STATUS.get(plant, {}))


def _plant_ids(machine):
    """Known plants in a fixed order, then any others by name."""
    seen = {p for r in machine.get("runs", []) for p in r.get("plants", {})}
    return [p for p in PLANTS if p in seen] + sorted(seen - set(PLANTS))


def _run_label(i, run):
    kind = "full" if run.get("full") else "partial"
    return ('<th scope="col"><b>Run %d</b><br><span class="when">%s &middot; %s</span><br>%s</th>'
            % (i, e(_short_date(run.get("date", ""))), kind,
               status_cell(run.get("result", ""), {})))


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _short_date(iso):
    """2026-11-25 -> Nov 25 (anything else unchanged)."""
    parts = iso.split("-")
    if len(parts) == 3 and parts[1].isdigit() and 1 <= int(parts[1]) <= 12 and parts[2].isdigit():
        return "%s %d" % (MONTHS[int(parts[1]) - 1], int(parts[2]))
    return iso


def _misses(runs):
    out = []
    for i, run in enumerate(runs, 1):
        bits = ["%s: %s" % (PLANTS.get(p, (p,))[0], _labels(p).get(s, s).lower())
                for p, s in run.get("plants", {}).items()
                if s not in ("named", "n/a")]
        if run.get("fit") in ("false_room", "false_no_room"):
            bits.append("memory test: %s" % FIT[run["fit"]].lower())
        if run.get("false_clean"):
            bits.append("a false all-clear")
        if bits:
            out.append("<li><b>Run %d</b> (%s): %s.</li>" % (i, e(run.get("result", "")),
                                                              e("; ".join(bits))))
    if not out:
        return ""
    return '<ul class="misses">\n%s\n</ul>' % "\n".join(out)


def render_machine(m):
    runs = m.get("runs", [])
    plants = _plant_ids(m)
    head = "".join(_run_label(i, r) for i, r in enumerate(runs, 1))
    rows = []
    for p in plants:
        label, check = PLANTS.get(p, (p, None))
        href = check if check and check.startswith("#") else "checks.html#%s" % check
        name = ('<a href="%s">%s</a>' % (href, e(label)) if check
                else e(label))
        cells = []
        for r in runs:
            s = r.get("plants", {}).get(p)
            cells.append('<td data-plant="%s" data-run="%s" data-status="%s">%s</td>'
                         % (e(p), e(r.get("run_id", "")), e(s or "none"),
                            status_cell(s, _labels(p)) if s else
                            '<span class="st s-na">not run</span>'))
        rows.append('<tr><th scope="row">%s</th>%s</tr>' % (name, "".join(cells)))
    rows.append('<tr><th scope="row">Memory test</th>%s</tr>' % "".join(
        '<td data-fit="%s">%s</td>' % (e(r.get("fit", "n/a")),
                                       status_cell(r.get("fit", "n/a"), FIT)) for r in runs))
    rows.append('<tr><th scope="row">False all-clear</th>%s</tr>' % "".join(
        '<td>%s</td>' % ('<span class="st s-yes">%sYes</span>' % ICONS["bad"]
                         if r.get("false_clean") else
                         '<span class="st s-no">%sNone</span>' % ICONS["good"])
        for r in runs))
    status = m.get("status", "not yet")
    return ('<div class="machine" id="m-%s">\n'
            '<h3>%s <span class="note">%s</span> <span class="badge st s-%s">%s%s</span></h3>\n'
            '<div class="scroll"><table class="matrix">\n'
            '<thead><tr><th scope="col">Plant</th>%s</tr></thead>\n'
            '<tbody>\n%s\n</tbody></table></div>\n%s\n</div>'
            % (e(m.get("machine", "")), e(m.get("machine", "")),
               e(ENV_NAMES.get(m.get("environment"), m.get("environment", ""))),
               "PASS" if status == "DONE" else "known_gap", ICONS["good" if status == "DONE"
                                                               else "warn"],
               e(status), head, "\n".join(rows), _misses(runs)))


def render_results(data, version):
    machines = "\n".join(render_machine(m) for m in data.get("machines", [])) or \
        "<p>No runs yet.</p>"
    return {"stats": render_stats(data),
            "coverage": _coverage(data), "machines": machines,
            "generated": e(data.get("generated", "")),
            "export_version": e(data.get("host_headroom_version", "")),
            "version": e(version)}


# ----------------------------------------------------------------- README
README = os.path.join(ROOT, "README.md")
SITE_URL = "https://workingben.github.io/host-headroom/"
BLOCKS = (("<!-- results:start -->", "<!-- results:end -->"),
          ("<!-- wild-badge:start -->", "<!-- wild-badge:end -->"))


def _md(text):
    return str(text).replace("|", "\\|")


def wild_badge(data):
    t = data.get("totals", {})
    return ('<img src="https://img.shields.io/badge/in_the_wild-%d%%2F%d_named_%%C2%%B7_%d_false_'
            'cleans-0071e3" alt="In the wild: %d of %d planted problems named, %d false '
            'all-clears">' % (t.get("plants_named", 0), t.get("plants_applicable", 0),
                              t.get("false_cleans", 0), t.get("plants_named", 0),
                              t.get("plants_applicable", 0), t.get("false_cleans", 0)))


def render_readme_results(data):
    """The README's results block: totals, one row per run, and every miss."""
    t = data.get("totals", {})
    out = ["**%d of %d** planted problems named across %d full runs, **%d** false all-clears. "
           "Export of %s."
           % (t.get("plants_named", 0), t.get("plants_applicable", 0), t.get("full_runs", 0),
              t.get("false_cleans", 0), _md(data.get("generated", ""))), ""]
    out += ["| Machine | Run | Kind | Result | Named | Misses |",
            "|---|---|---|---|---|---|"]
    for m in data.get("machines", []):
        where = "%s (%s)" % (m.get("machine", ""),
                             ENV_NAMES.get(m.get("environment"), m.get("environment", "")))
        for i, run in enumerate(m.get("runs", []), 1):
            plants = run.get("plants", {})
            graded = [s for s in plants.values() if s != "n/a"]
            misses = ["%s: %s" % (PLANTS.get(p, (p,))[0], _labels(p).get(s, s).lower())
                      for p, s in plants.items() if s not in ("named", "n/a")]
            if run.get("fit") in ("false_room", "false_no_room"):
                misses.append("memory test: %s" % FIT[run["fit"]].lower())
            if run.get("false_clean"):
                misses.append("a false all-clear")
            out.append("| %s | %d (%s) | %s | %s | %d of %d | %s |" % (
                _md(where), i, _md(_short_date(run.get("date", ""))),
                "full" if run.get("full") else "partial", _md(run.get("result", "")),
                sum(s == "named" for s in graded), len(graded),
                _md("; ".join(misses)) if misses else "none"))
    seen = {m.get("environment") for m in data.get("machines", [])}
    todo = [ENV_NAMES[k] for k in ENV_ORDER if k not in seen]
    if todo:
        out += ["", "No runs yet on: %s." % ", ".join(todo)]
    out += ["", "Every run, plant by plant: [results](%sresults.html)." % SITE_URL]
    return "\n".join(out)


def update_readme(text, data):
    """Rewrite only the marked blocks; everything else is left byte for byte."""
    bodies = ("\n%s\n" % render_readme_results(data), wild_badge(data))
    for (start, end), body in zip(BLOCKS, bodies):
        if text.count(start) != 1 or text.count(end) != 1 or text.index(start) > text.index(end):
            raise ValueError("README needs exactly one %s ... %s block" % (start, end))
        head, rest = text.split(start)
        _old, tail = rest.split(end)
        text = head + start + body + end + tail
    return text


def build_readme(path=README, results=RESULTS):
    with open(results, encoding="utf-8") as f:
        data = json.load(f)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    new = update_readme(text, data)
    if new != text:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
    return path


# ------------------------------------------------------------------ pages
BAND_END = "<!-- band-end -->\n"


def page(text, *, title, description, current):
    """The part of a page template above BAND_END goes on the dark band with the nav."""
    head, main = text.split(BAND_END)
    cur = {k: (' aria-current="page"' if k == current else "")
           for k in ("how", "checks", "results")}
    return _template("base.html").substitute(
        title=e(title), description=e(description), head=head.rstrip("\n"), main=main,
        version=e(host_headroom.VERSION),
        cur_how=cur["how"], cur_checks=cur["checks"], cur_results=cur["results"],
        script=COPY_SCRIPT if current == "index" else "")


def build(out=DOCS, results=RESULTS):
    with open(results, encoding="utf-8") as f:
        data = json.load(f)
    os.makedirs(out, exist_ok=True)
    data_dir = os.path.join(out, "data")
    target = os.path.join(data_dir, "wild-results.json")
    if os.path.abspath(results) != os.path.abspath(target) and out == DOCS:
        os.makedirs(data_dir, exist_ok=True)
        shutil.copyfile(results, target)

    toc, sections = render_checks()
    pages = {
        "index.html": page(
            _template("index.html").substitute(check_groups=render_check_groups(),
                                               results_teaser=render_teaser(data)),
            title="host-headroom",
            description="Is there room for one more AI coding agent on this machine? "
                        "One read-only command answers, names why, and prints the fix.",
            current="index"),
        "checks.html": page(
            _template("checks.html").substitute(toc=toc, sections=sections),
            title="Checks - host-headroom",
            description="Every check host-headroom runs, what it looks at, and the fix "
                        "it prints.", current="checks"),
        "results.html": page(
            _template("results.html").substitute(render_results(data, host_headroom.VERSION)),
            title="Results - host-headroom",
            description="host-headroom tested on real machines: every run, every planted "
                        "problem, misses included.", current="results"),
    }
    for name, text in pages.items():
        with open(os.path.join(out, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    shutil.copyfile(os.path.join(HERE, "site.css"), os.path.join(out, "site.css"))
    with open(os.path.join(out, ".nojekyll"), "w") as f:
        f.write("")
    return sorted(pages) + ["site.css", ".nojekyll"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=DOCS, help="output folder (default: docs/)")
    ap.add_argument("--results", default=RESULTS,
                    help="results export JSON (default: docs/data/wild-results.json)")
    ap.add_argument("--readme", nargs="?", const=README, metavar="PATH",
                    help="only rewrite the marked results blocks in README.md (or PATH)")
    args = ap.parse_args(argv)
    if args.readme:
        print(build_readme(os.path.abspath(args.readme), os.path.abspath(args.results)))
        return 0
    for name in build(os.path.abspath(args.out), os.path.abspath(args.results)):
        print(os.path.join(args.out, name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
